"""Shared helpers for MCP tool handlers - not a verifier-agnostic-style
"no cross-imports" package (unlike tools/fdk_verification/verifiers/), since
every tool handler legitimately needs the same two things: a DB session and
the calling token's scope context."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import status
from mcp.server.mcpserver import Context
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFoundError, UnauthorizedError
from app.database.session import get_sessionmaker
from app.mcp.auth import _extract_bearer
from app.services.agent_sessions import service as agent_sessions
from app.services.agent_sessions.service import BoundTokenRequiredError
from app.services.mcp import tokens as tokens_service
from app.services.mcp.tokens import McpTokenContext
from app.services.projects import service as projects_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def tool_session() -> AsyncIterator[AsyncSession]:
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        yield session


async def validate_project_id(session: AsyncSession, project_id: str | None) -> None:
    """Confirms project_id (if given) actually exists before it's handed to
    notes_service/documents_service, which would otherwise fail deep inside
    a DB flush with an unhandled `sqlite3.IntegrityError` - one that reached
    the tool caller as a raw, unmapped exception carrying the full SQL
    statement and the submitted note/document content (Milestone 2 Agentic
    Review MAJOR finding). Raises the existing, clean NotFoundError instead,
    matching 06_API.md's documented "unknown project_id -> not-found error,
    not a silently-orphaned note" contract. A no-op when project_id is None."""
    if project_id is None:
        return
    await projects_service.get_project(session, project_id)


def filtered_update_kwargs(**kwargs) -> dict:
    """Only fields the caller actually supplied become part of a partial
    update - a value of None is treated as "not supplied," matching how a
    flat MCP tool-argument surface (no distinct "omitted" vs "explicitly
    null" signal once mapped to Python keyword defaults) can express partial
    updates. Documented v1 limitation, shared by every *_update_* tool: this
    surface cannot explicitly null out a nullable field (e.g. un-scope an
    item from its project by setting project_id to null) - a caller who
    wants that must currently do it through the existing REST/UI path."""
    return {k: v for k, v in kwargs.items() if v is not None}


async def current_scope(ctx: Context, session: AsyncSession) -> McpTokenContext:
    """Re-derives the calling token's scope context from the current tool
    call's HTTP Authorization header (Context.headers - the MCP SDK's own
    documented mechanism for a tool to reach the current request's headers).

    Deliberately independent of McpBearerAuthMiddleware's own verification,
    which already ran and is why this tool call reached this far at all -
    relying on ASGI scope state the middleware set would depend on
    undocumented propagation behavior through the SDK's internal
    session/dispatch layers, whereas ctx.headers is the supported surface.
    The extra indexed DB lookup this causes (one more `token_hash` exact
    match per tool call) is cheap and worth the simplicity/correctness
    tradeoff - see app/mcp/auth.py's module docstring for the same
    reasoning applied to the transport-level check."""
    headers = ctx.headers or {}
    token = _extract_bearer(headers.get("authorization"))
    if token is None:
        raise UnauthorizedError("Missing MCP bearer token")
    token_ctx = await tokens_service.verify(session, token)
    if token_ctx is None:
        raise UnauthorizedError("Invalid or revoked MCP token")
    return token_ctx


async def token_context_from_headers(headers: Mapping[str, str] | None) -> McpTokenContext | None:
    """The calling token's context for the server-level hooks (call_tool,
    read_resource, the list overrides), or None when the request carries no
    valid token. None never widens access: every tool and resource still runs
    current_scope() itself and fails with the same unauthorized error as
    before. Uses its own short session, closed before the tool runs."""
    token = _extract_bearer((headers or {}).get("authorization"))
    if token is None:
        return None
    async with tool_session() as db:
        return await tokens_service.verify(db, token)


# ---------------------------------------------------------------------------
# Project-bound tokens (Agent Sessions v1, Invariant 4). Unbound tokens go
# through every helper below unchanged: same arguments out, no AgentEvents.


class ProjectMismatchError(AppError):
    """A project-bound token named a project other than its own."""

    def __init__(self) -> None:
        super().__init__(
            "This token is bound to one project; omit project_id or pass the token's own project",
            status_code=status.HTTP_403_FORBIDDEN,
            code="wrong_project",
        )


def require_bound(scope: McpTokenContext) -> str:
    """The token's project, or ``bound_token_required`` for an unbound token
    (every new Agent Sessions tool)."""
    if scope.project_id is None:
        raise BoundTokenRequiredError()
    return scope.project_id


def project_for_call(scope: McpTokenContext, project_id: str | None) -> str | None:
    """The project a tool call works in. A bound token always works in its
    own project, and a different ``project_id`` is rejected (not ignored).
    An unbound token's argument passes through untouched."""
    if scope.project_id is None:
        return project_id
    if project_id is not None and project_id != scope.project_id:
        raise ProjectMismatchError()
    return scope.project_id


def check_item_project(scope: McpTokenContext, item_project_id: str | None, not_found_message: str) -> None:
    """For a bound token, items in other projects and unscoped items
    (project_id NULL) behave exactly as if they did not exist."""
    if scope.project_id is not None and item_project_id != scope.project_id:
        # Debug aid only: the agent sees "not found" either way, so a user
        # asking "why can't my agent see X?" can find the answer here.
        logger.debug(
            "Bound token %s: item in project %s hidden (token project %s)",
            scope.token_id,
            item_project_id,
            scope.project_id,
        )
        raise NotFoundError(not_found_message)


class BoundCannotArchiveError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "Project-bound tokens can't archive their project; ask the user to archive it in Forge",
            status_code=status.HTTP_403_FORBIDDEN,
            code="bound_cannot_archive",
        )


async def record_bound_event(
    session: AsyncSession,
    scope: McpTokenContext,
    type_: str,
    *,
    ref_type: str | None = None,
    ref_id: str | None = None,
    ref_title: str | None = None,
) -> None:
    """Timeline row for a bound token's tool call; a no-op for an unbound
    token, which records no AgentEvents. The broker opens a BEGIN IMMEDIATE
    transaction, so callers call this only after their own writes are
    committed, with the result already built.

    The timeline is best-effort: the item change has already committed, so
    a failed event write is logged at ERROR and the tool still succeeds.
    Failing the call would tell the agent its write didn't happen when it
    did, and a retry would write it twice."""
    if scope.project_id is None:
        return
    try:
        await agent_sessions.record_tool_event(
            session, scope.token_id, type_, ref_type=ref_type, ref_id=ref_id, ref_title=ref_title
        )
    except Exception:
        logger.exception(
            "Timeline event %s (%s %s) for token %s was not recorded; the tool call itself succeeded",
            type_,
            ref_type,
            ref_id,
            scope.token_id,
        )
        await session.rollback()
