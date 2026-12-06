"""Agent Sessions v1: project-bound MCP tokens, agent sessions, secret grants,
the agent timeline, and per-secret agent-access settings.

- ``mcp_tokens``: nullable ``project_id`` (a token with it set is project-bound)
  and nullable ``paused_at`` ("Deny & end session", eng review D27). Existing
  tokens stay unbound with their scopes untouched (eng review D10).
- ``agent_sessions``: one live session per token, enforced by a partial unique
  index on ``mcp_token_id WHERE ended_at IS NULL`` (D20).
- ``secret_grants``: session + secret + method + host grants; deleted with
  their secret.
- ``agent_events``: the timeline, ordered by a commit-ordered ``seq`` (D7, D34).
- ``secrets``: agent-access columns, off by default.

Purely additive. Every step is guarded so it is a no-op on a fresh install,
where 0001's ``SQLModel.metadata.create_all()`` already built the current
schema (same convention as 0008-0011). See docs/designs/agent-home-base.md.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SECRET_AGENT_COLUMNS = (
    ("agent_enabled", lambda: sa.Column("agent_enabled", sa.Boolean(), nullable=False, server_default=sa.false())),
    ("agent_allowed_hosts", lambda: sa.Column("agent_allowed_hosts", sa.String(), nullable=False, server_default="[]")),
    ("agent_auth_style", lambda: sa.Column("agent_auth_style", sa.String(length=10), nullable=True)),
    ("agent_auth_header", lambda: sa.Column("agent_auth_header", sa.String(length=100), nullable=True)),
    ("agent_basic_role", lambda: sa.Column("agent_basic_role", sa.String(length=10), nullable=True)),
    ("agent_basic_username", lambda: sa.Column("agent_basic_username", sa.String(length=200), nullable=True)),
)


def _columns(inspector: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Guarded by table existence as well as column existence: migration test
    # fixtures stamped at an earlier revision build only the tables they
    # exercise (see 0010's note on activity_log).
    if "mcp_tokens" in tables:
        columns = _columns(inspector, "mcp_tokens")
        if "project_id" not in columns:
            op.add_column("mcp_tokens", sa.Column("project_id", sa.String(length=64), nullable=True))
            op.create_index("ix_mcp_tokens_project_id", "mcp_tokens", ["project_id"])
        if "paused_at" not in columns:
            op.add_column("mcp_tokens", sa.Column("paused_at", sa.DateTime(), nullable=True))

    if "secrets" in tables:
        columns = _columns(inspector, "secrets")
        for name, make_column in _SECRET_AGENT_COLUMNS:
            if name not in columns:
                op.add_column("secrets", make_column())

    if "agent_sessions" not in tables:
        op.create_table(
            "agent_sessions",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("project_id", sa.String(length=64), nullable=False),
            sa.Column("mcp_token_id", sa.String(), sa.ForeignKey("mcp_tokens.id"), nullable=False),
            sa.Column("client_name", sa.String(length=100), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(), nullable=False),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_agent_sessions_project_id", "agent_sessions", ["project_id"])
        op.create_index("ix_agent_sessions_mcp_token_id", "agent_sessions", ["mcp_token_id"])
        op.create_index(
            "uq_agent_sessions_live_token",
            "agent_sessions",
            ["mcp_token_id"],
            unique=True,
            sqlite_where=sa.text("ended_at IS NULL"),
        )

    if "secret_grants" not in tables:
        op.create_table(
            "secret_grants",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("session_id", sa.String(), sa.ForeignKey("agent_sessions.id"), nullable=False),
            sa.Column("secret_id", sa.String(), sa.ForeignKey("secrets.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("method", sa.String(length=10), nullable=False),
            sa.Column("host", sa.String(length=253), nullable=False),
            sa.Column("reason", sa.String(length=500), nullable=False),
            sa.Column("requested_methods", sa.String(), nullable=False, server_default="[]"),
            sa.Column("requested_at", sa.DateTime(), nullable=False),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("expires_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_secret_grants_secret_id", "secret_grants", ["secret_id"])
        op.create_index("ix_secret_grants_status_requested", "secret_grants", ["status", "requested_at"])
        op.create_index("ix_secret_grants_session_status", "secret_grants", ["session_id", "status"])

    if "agent_events" not in tables:
        op.create_table(
            "agent_events",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("session_id", sa.String(), sa.ForeignKey("agent_sessions.id"), nullable=False),
            sa.Column("seq", sa.Integer(), nullable=False),
            sa.Column("type", sa.String(length=40), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("method", sa.String(length=10), nullable=True),
            sa.Column("host", sa.String(length=253), nullable=True),
            sa.Column("path", sa.String(length=2048), nullable=True),
            sa.Column("status_code", sa.Integer(), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("outcome", sa.String(length=20), nullable=True),
            sa.Column("grant_id", sa.String(length=64), nullable=True),
            sa.Column("secret_id", sa.String(length=64), nullable=True),
            sa.Column("ref_type", sa.String(length=20), nullable=True),
            sa.Column("ref_id", sa.String(length=64), nullable=True),
            sa.UniqueConstraint("seq", name="uq_agent_events_seq"),
        )
        op.create_index("ix_agent_events_session_seq", "agent_events", ["session_id", "seq"])
        op.create_index("ix_agent_events_secret_seq", "agent_events", ["secret_id", "seq"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    for table in ("agent_events", "secret_grants", "agent_sessions"):
        if table in tables:
            op.drop_table(table)

    if "secrets" in tables:
        columns = _columns(inspector, "secrets")
        present = [name for name, _ in _SECRET_AGENT_COLUMNS if name in columns]
        if present:
            # Explicit batch_alter_table: plain op.drop_column mis-recreates an
            # FK-bearing table on SQLite (see 0008's downgrade).
            with op.batch_alter_table("secrets") as batch_op:
                for name in present:
                    batch_op.drop_column(name)

    if "mcp_tokens" in tables:
        columns = _columns(inspector, "mcp_tokens")
        # Before 0012 every token is unbound (cross-project): dropping
        # project_id would widen a project-bound token, and dropping paused_at
        # would resume a token the user stopped. Revoke both kinds first.
        stopped = [
            f"{name} IS NOT NULL"
            for name in ("project_id", "paused_at")
            if name in columns
        ]
        if stopped:
            op.execute(
                sa.text(
                    "UPDATE mcp_tokens SET revoked_at = CURRENT_TIMESTAMP "
                    f"WHERE revoked_at IS NULL AND ({' OR '.join(stopped)})"
                )
            )
        if {"project_id", "paused_at"} & columns:
            with op.batch_alter_table("mcp_tokens") as batch_op:
                if "project_id" in columns:
                    batch_op.drop_index("ix_mcp_tokens_project_id")
                    batch_op.drop_column("project_id")
                if "paused_at" in columns:
                    batch_op.drop_column("paused_at")
