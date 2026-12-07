from __future__ import annotations

from datetime import datetime

from sqlmodel import Field, SQLModel

from .base import new_id, utcnow


class McpToken(SQLModel, table=True):
    """A persistent, individually-revocable credential for the MCP server
    (Phase 11). Never confused with the bootstrap credential
    (FORGE_MCP_BOOTSTRAP_TOKEN), which authenticates provisioning only and is
    never stored here - see ADR-0019.

    ``token_hash`` is a salted hash; the raw token is generated once, shown
    once to the caller of POST /api/mcp/tokens, and never persisted or
    logged - mirroring how AppConfig.master_password_hash never stores the
    master password itself.
    """

    __tablename__ = "mcp_tokens"

    id: str = Field(default_factory=new_id, primary_key=True)
    name: str = Field(max_length=100)
    token_hash: str = Field(index=True)
    scopes: str
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = Field(default=None)
    revoked_at: datetime | None = Field(default=None)

    # Agent Sessions v1. A token with ``project_id`` set is a project-bound
    # token; only the user sets it, in the UI, at creation. Not a foreign key
    # on purpose: deleting the project revokes the token but keeps the
    # binding (eng review D16), so a revoked token can never turn into an
    # unbound one. ``paused_at`` is set by "Deny & end session" and cleared
    # by "Resume agent" (D27); while set, every call is refused.
    project_id: str | None = Field(default=None, index=True, max_length=64)
    paused_at: datetime | None = Field(default=None)
