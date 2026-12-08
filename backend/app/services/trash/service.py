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

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from fastapi import status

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
TRASH_PAGE_SIZE = 50
TRASH_PAGE_MAX = 200
# The purge deletes in short write transactions, PURGE_BATCH_SIZE items each,
# pausing between them so a restore or delete forever waiting on SQLite's busy
# handler gets the lock well inside its timeout. One run stops after
# PURGE_MAX_BATCHES; a larger backlog finishes over the next hourly runs.
PURGE_BATCH_SIZE = 50
PURGE_BATCH_PAUSE_SECONDS = 0.05
PURGE_MAX_BATCHES = 200
_MODELS: dict[str, type[Note | Document]] = {"note": Note, "document": Document}


class TrashBusyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "The trash is busy with another change; try again in a moment",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="trash_busy",
        )


@asynccontextmanager
async def _user_write(session: AsyncSession) -> AsyncIterator[None]:
    """The write lock for restore and delete forever. If another writer
    (the purge, an agent) holds it past SQLite's busy timeout, the user gets a
    "try again" (503 trash_busy) instead of a server error."""
    from app.services.agent_sessions.service import write_transaction

    try:
        async with write_transaction(session):
            yield
    except OperationalError as exc:
        if "locked" in str(exc.orig).lower() or "busy" in str(exc.orig).lower():
            raise TrashBusyError() from exc
        raise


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


@dataclass
class TrashPage:
    items: list[TrashItem]
    total: int
    next_offset: int | None


async def list_trash(
    session: AsyncSession,
    *,
    project_id: str | None = None,
    limit: int = TRASH_PAGE_SIZE,
    offset: int = 0,
) -> TrashPage:
    """One page of trashed notes and documents, newest deletion first (ties
    by id), with the total and the offset of the next page (None on the last)."""
    limit = max(1, min(limit, TRASH_PAGE_MAX))
    offset = max(0, offset)
    # Only the columns the list shows, and a short excerpt cut in SQL: the
    # trash can hold up to 30 days of deletes, so full contents stay unread.
    # Each table gives at most offset + limit rows in page order; the merged
    # page is a slice of their merge.
    rows: list[tuple[str, tuple]] = []
    total = 0
    for item_type, model in _MODELS.items():
        where = [model.deleted_at.is_not(None)]
        if project_id:
            where.append(model.project_id == project_id)
        total += (await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one()
        stmt = (
            select(
                model.id,
                model.title,
                func.substr(model.content, 1, _EXCERPT_LENGTH),
                model.project_id,
                model.deleted_at,
                model.deleted_by_token_id,
            )
            .where(*where)
            .order_by(model.deleted_at.desc(), model.id)
            .limit(offset + limit)
        )
        result = await session.execute(stmt)
        rows.extend((item_type, row) for row in result.all())
    rows.sort(key=lambda r: (-_aware(r[1][4]).timestamp(), r[1][0]))
    rows = rows[offset : offset + limit]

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
    end = offset + len(items)
    return TrashPage(items=items, total=total, next_offset=end if end < total else None)


async def restore(session: AsyncSession, item_type: str, item_id: str) -> Note | Document:
    """Takes an item out of the trash, with its tags and links. Its project
    is kept, or is empty if that project was deleted meanwhile.

    Runs under BEGIN IMMEDIATE like the hourly purge, so a restore racing
    the purge either wins or finds the item gone ("not found in trash"); a
    lock held past the busy timeout is a "try again" (TrashBusyError)."""
    async with _user_write(session):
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
    is "not found in trash". Runs under BEGIN IMMEDIATE like the purge (a
    lock held past the busy timeout is a "try again", TrashBusyError)."""
    async with _user_write(session):
        row = await _get_trashed_or_404(session, item_type, item_id)
        title = row.title or "Untitled"
        await _purge_row(session, item_type, row)
        activity.record(session, ActivityAction.deleted, item_type, item_id, f'Permanently deleted {item_type} "{title}"')


async def purge_expired(
    session: AsyncSession,
    now: datetime,
    *,
    retention_days: int = TRASH_RETENTION_DAYS,
    batch_size: int = PURGE_BATCH_SIZE,
    max_batches: int = PURGE_MAX_BATCHES,
) -> int:
    """Permanently deletes items trashed more than ``retention_days`` ago and
    returns how many went. Run hourly by the Agent Sessions sweeper.

    Deletes in batches of ``batch_size``, each its own short BEGIN IMMEDIATE
    transaction (the broker's write_transaction, as restore and delete
    forever use, so they never interleave), pausing between batches so a
    waiting restore gets the lock; at most ``max_batches`` per run."""
    from app.services.agent_sessions.service import write_transaction

    cutoff = now - timedelta(days=retention_days)
    total = 0
    for batch in range(max_batches):
        if batch:
            await asyncio.sleep(PURGE_BATCH_PAUSE_SECONDS)
        async with write_transaction(session):
            purged = await _purge_batch(session, cutoff, retention_days, batch_size)
        total += purged
        if purged < batch_size:
            break
    if total:
        logger.info("Purged %d trashed notes/documents older than %s", total, cutoff.isoformat())
    return total


async def _purge_batch(session: AsyncSession, cutoff: datetime, retention_days: int, batch_size: int) -> int:
    """Stages the purge of up to ``batch_size`` expired items, notes first."""
    purged = 0
    for item_type, model in _MODELS.items():
        if purged >= batch_size:
            break
        result = await session.execute(
            select(model)
            .where(model.deleted_at.is_not(None), model.deleted_at < cutoff)
            .order_by(model.deleted_at)
            .limit(batch_size - purged)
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
            purged += 1
    return purged
