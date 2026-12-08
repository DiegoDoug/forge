from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.errors import AppError, ForbiddenError, NotFoundError
from app.core.security import generate_mcp_token, hash_mcp_token
from app.models.base import utcnow
from app.models.mcp_token import McpToken
from app.models.project import Project

# Write-throttling window for last_used_at (01_SPEC.md SS4.3) - avoids a DB
# write on every /mcp request under SQLite's single-writer model, for a field
# that only needs staleness-level precision.
_LAST_USED_THROTTLE_SECONDS = 5 * 60


@dataclass(frozen=True)
class McpTokenContext:
    """Returned by verify() on a successful check. Deliberately not the
    McpToken ORM row itself - matches the existing convention of never
    exposing ORM objects directly (07_CODING_STANDARDS.md SS1)."""

    token_id: str
    name: str
    scopes: frozenset[str]
    # Agent Sessions v1: set for a project-bound token, None for an unbound
    # one (every token issued before v1). The MCP server's call_tool override
    # reads it for the bound-token allowlist (eng review D2, D17).
    project_id: str | None = None

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    @property
    def is_bound(self) -> bool:
        return self.project_id is not None


def _parse_scopes(raw: str) -> frozenset[str]:
    return frozenset(s.strip() for s in raw.split(",") if s.strip())


def _serialize_scopes(scopes: list[str]) -> str:
    return ",".join(sorted(set(scopes)))


# Where a person creates, lists and revokes tokens; named in every refusal
# the bootstrap token gets (api/routes/mcp_tokens.py).
SETTINGS_PATH = "Settings → Claude / MCP access"


class BootstrapClosedError(ForbiddenError):
    def __init__(self) -> None:
        super().__init__(
            "Forge already has an MCP token, so the bootstrap token can't create another; "
            f"create tokens while signed in to Forge ({SETTINGS_PATH})"
        )
        self.code = "bootstrap_closed"


async def issue(
    session: AsyncSession,
    *,
    name: str,
    scopes: list[str],
    project_id: str | None = None,
    only_if_first: bool = False,
) -> tuple[McpToken, str]:
    """Creates a persistent token row and returns (row, raw_token). The raw
    value is never stored - the caller (POST /api/mcp/tokens) must return it
    to the requester now; it cannot be recovered after this call returns.

    ``project_id`` makes a project-bound token (Agent Sessions v1, "How a
    session's project is fixed"); the project must exist. ``forge:secrets``
    is only granted to project-bound tokens, so an unbound token can never
    reach the agent-secret tools.

    ``only_if_first`` is the bootstrap token's path: it raises
    BootstrapClosedError if any token row (revoked ones too) exists."""
    if "forge:secrets" in scopes and project_id is None:
        raise AppError(
            "forge:secrets can only be granted to a project-bound token",
            status_code=422,
            code="validation_error",
        )
    if project_id is not None:
        project = (await session.execute(select(Project.id).where(Project.id == project_id))).scalar_one_or_none()
        if project is None:
            raise NotFoundError("Project not found")
    raw = generate_mcp_token()
    token = McpToken(
        name=name, token_hash=hash_mcp_token(raw), scopes=_serialize_scopes(scopes), project_id=project_id
    )
    if only_if_first:
        # The bootstrap token's path: it may create the first token only.
        # Any row counts, revoked ones too, so setup never "reopens". The
        # check and the insert share one BEGIN IMMEDIATE so two concurrent
        # bootstrap requests can't both see an empty table.
        from app.services.agent_sessions import service as agent_sessions

        async with agent_sessions.write_transaction(session):
            if (await session.execute(select(McpToken.id).limit(1))).first() is not None:
                raise BootstrapClosedError()
            session.add(token)
    else:
        session.add(token)
        await session.commit()
    await session.refresh(token)
    return token, raw


async def list_tokens(session: AsyncSession) -> list[McpToken]:
    result = await session.execute(select(McpToken).order_by(McpToken.created_at.desc()))
    return list(result.scalars().all())


async def revoke(session: AsyncSession, token_id: str) -> McpToken | None:
    """Sets revoked_at rather than hard-deleting the row, so revocation
    history survives for audit purposes (01_SPEC.md SS4.3.1). Returns None if
    no such token exists; idempotent if already revoked."""
    from app.services.agent_sessions import service as agent_sessions

    # Revoking a token also ends its live agent session and grants, in the
    # same transaction (Agent Sessions v1, "Revoke token").
    async with agent_sessions.write_transaction(session) as txn:
        result = await session.execute(select(McpToken).where(McpToken.id == token_id))
        token = result.scalar_one_or_none()
        if token is None:
            return None
        if token.revoked_at is None:
            token.revoked_at = utcnow()
            session.add(token)
            await agent_sessions.end_sessions_for_token(session, txn, token.id, revoked=True)
    await session.refresh(token)
    return token


async def verify(session: AsyncSession, raw_token: str) -> McpTokenContext | None:
    """Hashing is deterministic (HMAC keyed on the server's root key), so a
    valid token's hash can be looked up by exact equality against the
    indexed token_hash column - O(1), not a per-row scan. Revoked tokens
    never match (checked in the same query, so revocation is immediate with
    no caching window)."""
    candidate_hash = hash_mcp_token(raw_token)
    result = await session.execute(
        select(McpToken).where(McpToken.token_hash == candidate_hash, McpToken.revoked_at.is_(None))
    )
    token = result.scalar_one_or_none()
    if token is None:
        return None
    return McpTokenContext(
        token_id=token.id, name=token.name, scopes=_parse_scopes(token.scopes), project_id=token.project_id
    )


async def touch_last_used(session: AsyncSession, token_id: str) -> None:
    """Write-throttled - see module docstring. Silently no-ops if the token
    no longer exists (e.g. revoked-and-since-deleted in a future phase);
    verify() has already run by the time this is called, so a missing row
    here is not itself an auth failure."""
    result = await session.execute(select(McpToken).where(McpToken.id == token_id))
    token = result.scalar_one_or_none()
    if token is None:
        return
    now = utcnow()
    last_used = token.last_used_at
    if last_used is not None:
        # SQLite has no native datetime type - a freshly-created utcnow()
        # value is timezone-aware, but the same value reloaded from the DB
        # comes back naive (aiosqlite/sqlite3 strip tzinfo on read). Normalize
        # before subtracting so this doesn't crash on the second call ever
        # made against a given token.
        if last_used.tzinfo is None:
            last_used = last_used.replace(tzinfo=timezone.utc)
        if (now - last_used).total_seconds() < _LAST_USED_THROTTLE_SECONDS:
            return
    token.last_used_at = now
    session.add(token)
    await session.commit()
