"""The agent timeline retention setting, saved in Settings.

Adds ``app_config.agent_event_retention_days`` (nullable integer): the
number of days timeline events are kept, as chosen in Settings. NULL means
the ``FORGE_AGENT_EVENT_RETENTION_DAYS`` default applies; 0 keeps every
event.

Guarded like 0008-0014: on a fresh install 0001's
``SQLModel.metadata.create_all()`` already built the column. Downgrade drops
it with SQLite's native ``ALTER TABLE ... DROP COLUMN`` (3.35+); an older
Forge goes back to the env default.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "app_config"
_COLUMN = "agent_event_retention_days"


def _has_column(inspector) -> bool:
    return _COLUMN in {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE in inspector.get_table_names() and not _has_column(inspector):
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE in inspector.get_table_names() and _has_column(inspector):
        op.execute(f"ALTER TABLE {_TABLE} DROP COLUMN {_COLUMN}")
