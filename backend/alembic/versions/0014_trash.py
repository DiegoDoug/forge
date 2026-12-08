"""Trash for deleted notes and documents, and item
titles on timeline events.

Adds to ``notes`` and ``documents``:

- ``deleted_at`` (nullable, indexed): set when the item is deleted (at
  first only by project-bound MCP tokens; later every delete). The row stays, hidden from every list, search and get,
  until the user restores it or it is purged (explicitly, or 30 days later).
- ``deleted_by_token_id`` (nullable, no FK): the token that deleted it, so
  the Trash view can say which agent did it after the token is gone.

Adds ``ref_title`` to ``agent_events``: the note/document title at the time
of a create/update/delete, so the timeline says which item changed.

Guarded like 0008-0013: on a fresh install 0001's
``SQLModel.metadata.create_all()`` already built these columns.

Downgrade uses SQLite's native ``ALTER TABLE ... DROP COLUMN`` (3.35+), not
a batch table copy: copying ``notes``/``documents`` would drop their FTS
triggers and renumber the rowids the FTS index points at. Trashed rows are
deleted first, so an older Forge never shows them as live items.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ITEM_TABLES = ("notes", "documents")
_TAG_LINKS = {"notes": ("note_tag_links", "note_id", "note"), "documents": ("document_tag_links", "document_id", "document")}


def _columns(inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def _indexes(inspector, table: str) -> set[str]:
    return {ix["name"] for ix in inspector.get_indexes(table)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    for table in _ITEM_TABLES:
        if table not in tables:
            continue
        columns = _columns(inspector, table)
        if "deleted_at" not in columns:
            op.add_column(table, sa.Column("deleted_at", sa.DateTime(), nullable=True))
        if "deleted_by_token_id" not in columns:
            op.add_column(table, sa.Column("deleted_by_token_id", sa.String(length=64), nullable=True))
        if f"ix_{table}_deleted_at" not in _indexes(sa.inspect(op.get_bind()), table):
            op.create_index(f"ix_{table}_deleted_at", table, ["deleted_at"])
    if "agent_events" in tables and "ref_title" not in _columns(inspector, "agent_events"):
        op.add_column("agent_events", sa.Column("ref_title", sa.String(length=200), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    for table in _ITEM_TABLES:
        if table not in tables:
            continue
        columns = _columns(inspector, table)
        if "deleted_at" in columns:
            # Trashed items are purged, with their tags and links, exactly as
            # "Delete forever" does.
            link_table, link_column, item_type = _TAG_LINKS[table]
            trashed = f"SELECT id FROM {table} WHERE deleted_at IS NOT NULL"
            if link_table in tables:
                op.execute(f"DELETE FROM {link_table} WHERE {link_column} IN ({trashed})")
            if "knowledge_links" in tables:
                op.execute(
                    f"DELETE FROM knowledge_links WHERE (source_type = '{item_type}' AND source_id IN ({trashed})) "
                    f"OR (target_type = '{item_type}' AND target_id IN ({trashed}))"
                )
            op.execute(f"DELETE FROM {table} WHERE deleted_at IS NOT NULL")
        if f"ix_{table}_deleted_at" in _indexes(inspector, table):
            op.drop_index(f"ix_{table}_deleted_at", table_name=table)
        for column in ("deleted_by_token_id", "deleted_at"):
            if column in columns:
                op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    if "agent_events" in tables and "ref_title" in _columns(inspector, "agent_events"):
        op.execute("ALTER TABLE agent_events DROP COLUMN ref_title")
