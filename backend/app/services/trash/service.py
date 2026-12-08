"""Trash for deleted notes and documents.

Every delete (the browser's ``DELETE /api/notes|documents/{id}`` and every
MCP token's ``forge_delete_note`` / ``forge_delete_document``) sets
``deleted_at`` instead of deleting the row (notes/documents service
``trash_*``); ``deleted_by_token_id`` names the MCP token, None for the
browser. Every other read path treats a trashed row as missing; this
module is the only one that reaches them: list, restore, delete forever, and
the hourly purge of items trashed more than ``TRASH_RETENTION_DAYS`` ago.

Tags and knowledge links are kept while an item is in the trash (link lists
hide links whose other end is trashed), so a restore brings them back; a
purge removes them with the row. Only this module deletes notes and
documents for good, plus the Settings backup import, which replaces every
note (a whole-database restore, not a delete; it asks first).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.errors import AppError, NotFoundError
from app.models.activity import ActivityAction
from app.models.document import Document
from app.models.knowledge import DocumentTagLink, NoteTagLink
from app.models.mcp_token import McpToken
from app.models.note import Note
from app.services import activity
from app.services.knowledge import service as knowledge_service

logger = logging.getLogger(__name__)

TRASH_RETENTION_DAYS = 30
_EXCERPT_LENGTH = 140
_MODELS: dict[str, type[Note | Document]] = {"note": Note, "document": Document}


@dataclass
class TrashItem:
    type: str
    id: str
    title: str
    excerpt: str
    project_id: str | None
    deleted_at: datetime
    purge_at: datetime
    deleted_by_token_id: str | None
    deleted_by_token_name: str | None


def _aware(value: datetime) -> datetime:
    """SQLite hands datetimes back naive; every stored time is UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _model_for(item_type: str) -> type[Note | Document]:
    try:
        return _MODELS[item_type]
    except KeyError:
        raise AppError(f"Unknown item type: {item_type!r}", status_code=422, code="unknown_item_type") from None


async def _get_trashed_or_404(session: AsyncSession, item_type: str, item_id: str) -> Note | Document:
    model = _model_for(item_type)
    result = await session.execute(select(model).where(model.id == item_id, model.deleted_at.is_not(None)))
    row = result.scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"{item_type.capitalize()} not found in trash")
    return row


async def list_trash(session: AsyncSession, *, project_id: str | None = None) -> list[TrashItem]:
    """Every trashed note and document, newest deletion first."""
    # Only the columns the list shows, and a short excerpt cut in SQL: the
    # trash can hold up to 30 days of deletes, so full contents stay unread.
    rows: list[tuple[str, tuple]] = []
    for item_type, model in _MODELS.items():
        stmt = select(
            model.id,
            model.title,
            func.substr(model.content, 1, _EXCERPT_LENGTH),
            model.project_id,
            model.deleted_at,
            model.deleted_by_token_id,
        ).where(model.deleted_at.is_not(None))
        if project_id:
            stmt = stmt.where(model.project_id == project_id)
        result = await session.execute(stmt)
        rows.extend((item_type, row) for row in result.all())

    token_ids = {row[5] for _, row in rows if row[5]}
    names: dict[str, str] = {}
    if token_ids:
        result = await session.execute(select(McpToken.id, McpToken.name).where(McpToken.id.in_(token_ids)))
        names = dict(result.all())

    items = [
        TrashItem(
            type=item_type,
            id=item_id,
            title=title or "Untitled",
            excerpt=excerpt or "",
            project_id=item_project_id,
            deleted_at=_aware(deleted_at),
            purge_at=_aware(deleted_at) + timedelta(days=TRASH_RETENTION_DAYS),
            deleted_by_token_id=token_id,
            deleted_by_token_name=names.get(token_id) if token_id else None,
        )
        for item_type, (item_id, title, excerpt, item_project_id, deleted_at, token_id) in rows
    ]
    items.sort(key=lambda item: item.deleted_at, reverse=True)
    return items


async def restore(session: AsyncSession, item_type: str, item_id: str) -> Note | Document:
    """Takes an item out of the trash, with its tags and links. Its project
    is kept, or is empty if that project was deleted meanwhile.

    Runs under BEGIN IMMEDIATE like the hourly purge, so a restore racing
    the purge either wins or finds the item gone ("not found in trash")."""
    from app.services.agent_sessions.service import write_transaction

    async with write_transaction(session):
        row = await _get_trashed_or_404(session, item_type, item_id)
        row.deleted_at = None
        row.deleted_by_token_id = None
        session.add(row)
        activity.record(
            session, ActivityAction.updated, item_type, item_id, f'Restored {item_type} "{row.title or "Untitled"}" from trash'
        )
    await session.refresh(row)
    return row


async def _purge_row(session: AsyncSession, item_type: str, row: Note | Document) -> None:
    """Stages the permanent delete of a trashed row: its knowledge links,
    its tag assignments (never the tags), then the row. Caller commits."""
    await knowledge_service.purge_links_for(session, item_type, row.id)
    if item_type == "note":
        await session.execute(delete(NoteTagLink).where(NoteTagLink.note_id == row.id))
    else:
        await session.execute(delete(DocumentTagLink).where(DocumentTagLink.document_id == row.id))
    await session.delete(row)


async def delete_forever(session: AsyncSession, item_type: str, item_id: str) -> None:
    """"Delete forever" from the Trash view. Only trashed items: a live item
    is "not found in trash". Runs under BEGIN IMMEDIATE like the purge."""
    from app.services.agent_sessions.service import write_transaction

    async with write_transaction(session):
        row = await _get_trashed_or_404(session, item_type, item_id)
        title = row.title or "Untitled"
        await _purge_row(session, item_type, row)
        activity.record(session, ActivityAction.deleted, item_type, item_id, f'Permanently deleted {item_type} "{title}"')


async def purge_expired(
    session: AsyncSession, now: datetime, *, retention_days: int = TRASH_RETENTION_DAYS
) -> int:
    """Permanently deletes items trashed more than ``retention_days`` ago, in
    one transaction; returns how many went. Run hourly by the Agent Sessions
    sweeper.

    Runs under BEGIN IMMEDIATE (the broker's write_transaction), as do
    restore and delete forever, so they never interleave with the purge."""
    from app.services.agent_sessions.service import write_transaction

    cutoff = now - timedelta(days=retention_days)
    async with write_transaction(session):
        total = await _purge_older_than(session, cutoff, retention_days)
    if total:
        logger.info("Purged %d trashed notes/documents older than %s", total, cutoff.isoformat())
    return total


async def _purge_older_than(session: AsyncSession, cutoff: datetime, retention_days: int) -> int:
    total = 0
    for item_type, model in _MODELS.items():
        result = await session.execute(
            select(model).where(model.deleted_at.is_not(None), model.deleted_at < cutoff)
        )
        for row in result.scalars().all():
            await _purge_row(session, item_type, row)
            activity.record(
                session,
                ActivityAction.deleted,
                item_type,
                row.id,
                f'Purged {item_type} "{row.title or "Untitled"}" from trash after {retention_days} days',
                source="system",
            )
            total += 1
    return total
