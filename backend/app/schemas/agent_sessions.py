from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AgentSessionOut(BaseModel):
    id: str
    project_id: str
    project_name: str | None  # None once the project is deleted (D16 keeps the history)
    token_id: str
    token_name: str | None
    token_paused: bool
    token_revoked: bool
    client_name: str
    started_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None
    live: bool
    # Session detail only: FORGE_AGENT_EVENT_RETENTION_DAYS, so the timeline
    # can say "Older events were removed after N days." (0 = kept forever).
    event_retention_days: int | None = None


class GrantOut(BaseModel):
    id: str
    session_id: str
    secret_id: str
    secret_name: str | None
    client_name: str | None = Field(
        description="Agent-supplied (forge_start_session) and untrusted"
    )
    token_name: str | None = Field(
        description="The name the user gave the MCP token: who is asking"
    )
    project_id: str | None
    project_name: str | None
    status: str
    method: str
    host: str
    reason: str = Field(
        description="Agent-supplied and untrusted; show it marked as such"
    )
    requested_methods: list[str]
    requested_at: datetime
    decided_at: datetime | None
    expires_at: datetime | None
    pending_expires_at: datetime | None = Field(
        description="When a pending request lapses"
    )
    past_sessions_using_secret: int


class EventRefItemOut(BaseModel):
    type: str
    id: str
    title: str | None  # None once the item is deleted
    state: Literal["live", "trashed", "deleted"]


class AgentEventOut(BaseModel):
    id: str
    session_id: str
    seq: int
    type: str
    created_at: datetime
    method: str | None = None
    host: str | None = None
    path: str | None = None
    status_code: int | None = None
    duration_ms: int | None = None
    outcome: str | None = None
    grant_id: str | None = None
    secret_id: str | None = None
    secret_name: str | None = None
    ref_type: str | None = None
    ref_id: str | None = None
    ref_title: str | None = Field(default=None, description="Note/document title when the event was written")
    # Timeline rows link to the item they mention: "live", "trashed" (in the
    # Trash) or "deleted"; None for rows that mention no note/document/link.
    ref_state: Literal["live", "trashed", "deleted"] | None = None
    # Link rows, while the link exists: its two items and their states.
    link_items: list[EventRefItemOut] | None = None


class ApproveIn(BaseModel):
    methods: list[str] = Field(min_length=1, max_length=7)
    duration_minutes: int


class AgentUseOut(BaseModel):
    """One row of a secret's "Recent agent use" list (design review 7C)."""

    session_id: str
    client_name: str | None
    method: str | None
    host: str | None
    path: str | None
    status_code: int | None
    outcome: str | None
    created_at: datetime


class SessionContextOut(BaseModel):
    """What the session's project offers its agent, by count (design review
    4A; the same numbers as forge_start_session's ``counts``)."""

    grantable_secrets: int
    memories: int
    prompts: int
