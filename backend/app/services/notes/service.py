from __future__ import annotations

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.errors import NotFoundError
from app.models.activity import ActivityAction
from app.models.base import utcnow
from app.models.knowledge import NoteTagLink
from app.models.note import Note
from app.services import activity


async def _get_or_404(session: AsyncSession, note_id: str) -> Note:
    # Trashed items (deleted_at set) are not found: only services/trash
    # reaches them.
    result = await session.execute(select(Note).where(Note.id == note_id, Note.deleted_at.is_(None)))
    note = result.scalar_one_or_none()
    if note is None:
        raise NotFoundError("Note not found")
    return note


async def list_notes(session: AsyncSession, *, archived: bool = False, project_id: str | None = None) -> list[Note]:
    stmt = select(Note).where(Note.archived == archived, Note.deleted_at.is_(None))
    if project_id:
        stmt = stmt.where(Note.project_id == project_id)
    result = await session.execute(stmt.order_by(Note.pinned.desc(), Note.updated_at.desc()))
    return list(result.scalars().all())


async def search_notes(session: AsyncSession, query: str, *, project_id: str | None = None) -> list[Note]:
    """FTS5 full-text search over note title/content, joined back to the
    live rows via SQLite's implicit rowid (the external-content FTS5 index
    is kept in sync by triggers created in the initial migration).

    ``project_id``, when given, is applied inside this query (before the
    LIMIT), not as a post-filter on the returned rows - a project with more
    than 50 matching notes would otherwise lose relevant results to the cap
    before project-filtering ever ran (01_SPEC.md SS5.2, Phase 11 M3-T0a)."""
    if not query.strip():
        return []
    sql = (
        "SELECT notes.* FROM notes "
        "JOIN notes_fts ON notes.rowid = notes_fts.rowid "
        "WHERE notes_fts MATCH :query AND notes.deleted_at IS NULL"
    )
    params: dict[str, str] = {"query": f'"{query}"*'}
    if project_id is not None:
        sql += " AND notes.project_id = :project_id"
        params["project_id"] = project_id
    sql += " ORDER BY rank LIMIT 50"
    rows = await session.execute(text(sql), params)
    ids = [row.id for row in rows]
    if not ids:
        return []
    result = await session.execute(select(Note).where(Note.id.in_(ids), Note.deleted_at.is_(None)))
    by_id = {n.id: n for n in result.scalars().all()}
    return [by_id[i] for i in ids if i in by_id]


async def create_note(session: AsyncSession, data, *, source: str = "ui") -> Note:
    note = Note(**data.model_dump())
    session.add(note)
    activity.record(
        session, ActivityAction.created, "note", note.id, f'Created note "{note.title or "Untitled"}"', source=source
    )
    await session.commit()
    await session.refresh(note)
    return note


async def update_note(session: AsyncSession, note_id: str, data) -> Note:
    # No activity.record call here, matching this function's existing
    # behavior exactly (confirmed against the pre-Phase-11 baseline) - only
    # create_note/delete_note log to ActivityLog for Notes today. Adding
    # update-logging would be a new behavior change to the existing REST
    # PATCH /api/notes/{id} path too (every UI edit would start appearing in
    # Recent Activity when it doesn't today), not merely "threading a
    # parameter through" - out of Milestone 2's scope per IMPLEMENT.md's own
    # "any change to the audit-logging design is a new decision" rule. No
    # `source` param here for the same reason: there is nothing to thread it
    # into. forge_update_note (MCP) therefore produces no ActivityLog row,
    # exactly matching what a UI-driven note edit does today (08_ACCEPTANCE.md
    # AC6's "same ActivityLog pattern" is satisfied literally, not assumed).
    note = await _get_or_404(session, note_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(note, field, value)
    note.updated_at = utcnow()
    session.add(note)
    await session.commit()
    await session.refresh(note)
    return note


async def delete_note(session: AsyncSession, note_id: str, *, source: str = "ui") -> None:
    note = await _get_or_404(session, note_id)
    title = note.title or "Untitled"
    # Tag assignments first: note/document_tag_links has a real foreign key
    # (PRAGMA foreign_keys=ON), so deleting a tagged item failed before.
    await session.execute(delete(NoteTagLink).where(NoteTagLink.note_id == note_id))
    await session.delete(note)
    activity.record(session, ActivityAction.deleted, "note", note_id, f'Deleted note "{title}"', source=source)
    await session.commit()


async def get_note(session: AsyncSession, note_id: str) -> Note:
    return await _get_or_404(session, note_id)


async def trash_note(session: AsyncSession, note_id: str, *, token_id: str | None, source: str = "mcp") -> Note:
    """Moves a note to the trash instead of deleting it (project-bound MCP
    deletes). Tags and knowledge links stay, so a restore brings them back;
    services/trash restores or purges it. Returns the trashed row."""
    note = await _get_or_404(session, note_id)
    title = note.title or "Untitled"
    note.deleted_at = utcnow()
    note.deleted_by_token_id = token_id
    session.add(note)
    activity.record(
        session, ActivityAction.deleted, "note", note_id, f'Moved note "{title}" to trash', source=source
    )
    await session.commit()
    await session.refresh(note)
    return note
