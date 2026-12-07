"""Index ``agent_events.created_at`` for the timeline retention prune.

The hourly prune deletes events older than the retention cutoff
(``FORGE_AGENT_EVENT_RETENTION_DAYS``); without this index every prune scans
the whole table. Guarded like 0008-0012: on a fresh install 0001's
``SQLModel.metadata.create_all()`` already built the index.
See docs/designs/agent-tools-and-retention.md.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-07
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_agent_events_created_at"


def _has_index(inspector) -> bool:
    return any(ix["name"] == _INDEX for ix in inspector.get_indexes("agent_events"))


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "agent_events" in inspector.get_table_names() and not _has_index(inspector):
        op.create_index(_INDEX, "agent_events", ["created_at"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "agent_events" in inspector.get_table_names() and _has_index(inspector):
        op.drop_index(_INDEX, table_name="agent_events")
