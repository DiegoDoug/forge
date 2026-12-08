from __future__ import annotations

from datetime import datetime
from enum import Enum

from sqlalchemy import Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

from .base import new_id, utcnow


class GrantStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    denied = "denied"
    expired = "expired"
    revoked = "revoked"


class AgentSession(SQLModel, table=True):
    """One live agent working in one project (Agent Sessions v1, see
    docs/designs/agent-home-base.md "Core model").

    ``project_id`` is deliberately *not* a foreign key, matching the token's
    own ``project_id``: deleting a project ends its sessions and revokes its
    tokens (eng review D16) but keeps them, and their timeline, as history.
    A foreign key would either block the project delete or silently rewrite
    the binding.

    At most one live session per token: the partial unique index on
    ``mcp_token_id WHERE ended_at IS NULL`` makes a second concurrent
    auto-create fail, and the service retries by reading the winner (D20).
    """

    __tablename__ = "agent_sessions"
    __table_args__ = (
        Index(
            "uq_agent_sessions_live_token",
            "mcp_token_id",
            unique=True,
            sqlite_where=text("ended_at IS NULL"),
        ),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(index=True, max_length=64)
    mcp_token_id: str = Field(foreign_key="mcp_tokens.id", index=True)
    client_name: str = Field(default="unknown", max_length=100)
    started_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    ended_at: datetime | None = Field(default=None)
    revoked_at: datetime | None = Field(default=None)


class SecretGrant(SQLModel, table=True):
    """Permission for one session to *use* one secret: exactly this session +
    secret + HTTP method + host, any path, until ``expires_at``.

    ``reason`` is agent-supplied and untrusted; it is only ever shown to the
    user, marked as such. Deleting a secret deletes its grants (a permission
    must not outlive what it permits); the timeline keeps the grant events.
    """

    __tablename__ = "secret_grants"
    __table_args__ = (
        # Pending queue and the expiry sweeper: WHERE status = ? ORDER BY requested_at.
        Index("ix_secret_grants_status_requested", "status", "requested_at"),
        # Grant checks and coalescing: WHERE session_id = ? AND status = ?.
        Index("ix_secret_grants_session_status", "session_id", "status"),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    session_id: str = Field(foreign_key="agent_sessions.id")
    secret_id: str = Field(foreign_key="secrets.id", ondelete="CASCADE", index=True)
    status: GrantStatus = Field(default=GrantStatus.pending, max_length=20)
    method: str = Field(max_length=10)
    host: str = Field(max_length=253)
    reason: str = Field(default="", max_length=500)
    # Extra methods the agent asked for in the same request (JSON list), pre-checked
    # on the approval card next to ``method`` (eng review D24).
    requested_methods: str = Field(default="[]")
    requested_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = Field(default=None)
    expires_at: datetime | None = Field(default=None)


class AgentEvent(SQLModel, table=True):
    """One timeline row per session action. Never holds headers, query
    strings, bodies or secret values (Invariant 1).

    ``seq`` is assigned inside the write transaction, so with SQLite's single
    writer it follows commit order; the timeline pages and catches up after a
    reconnect by ``seq``, never by ``created_at``, which is set in Python
    before commit and can arrive out of order (eng review D34).
    """

    __tablename__ = "agent_events"
    __table_args__ = (
        UniqueConstraint("seq", name="uq_agent_events_seq"),
        Index("ix_agent_events_session_seq", "session_id", "seq"),
        # A secret's "recent agent use" (newest http_call events by secret).
        Index("ix_agent_events_secret_seq", "secret_id", "seq"),
        # Retention prune: "older than the cutoff" (0013).
        Index("ix_agent_events_created_at", "created_at"),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    session_id: str = Field(foreign_key="agent_sessions.id")
    seq: int
    type: str = Field(max_length=40)
    created_at: datetime = Field(default_factory=utcnow)

    # http_call only. ``path`` never includes the query string.
    method: str | None = Field(default=None, max_length=10)
    host: str | None = Field(default=None, max_length=253)
    path: str | None = Field(default=None, max_length=2048)
    status_code: int | None = Field(default=None)
    duration_ms: int | None = Field(default=None)
    outcome: str | None = Field(
        default=None, max_length=20
    )  # "ok" | "timeout" | "error"

    # References, loose (no FK) so the timeline outlives what it mentions.
    grant_id: str | None = Field(default=None, max_length=64)
    secret_id: str | None = Field(default=None, max_length=64)
    ref_type: str | None = Field(
        default=None, max_length=20
    )  # "note" | "document" | "prompt"
    ref_id: str | None = Field(default=None, max_length=64)
    # Note/document title when the event was written (0014), so the timeline
    # names the item even after it is renamed or gone.
    ref_title: str | None = Field(default=None, max_length=200)
