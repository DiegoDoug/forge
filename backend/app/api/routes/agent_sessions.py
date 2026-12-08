"""REST + SSE for Agent Sessions (T8): the approval card, the sessions page
and the live stream. Every route needs the logged-in browser session
(``AuthDep``): an MCP bearer token can request a secret, never approve one
(Invariant 6). The bootstrap token is not accepted here either.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.api.deps import AuthDep, SameOriginDep, SessionDep, require_auth
from app.core.errors import AppError
from app.database.session import get_sessionmaker
from app.schemas.agent_sessions import (
    AgentEventOut,
    AgentSessionOut,
    ApproveIn,
    GrantOut,
    SessionContextOut,
)
from app.services.agent_sessions import service as agent_sessions
from app.services.agent_sessions.service import EVENTS_PAGE_LIMIT
from app.services.settings import service as settings_service

router = APIRouter(
    prefix="/agent-sessions",
    tags=["agent-sessions"],
    dependencies=[SameOriginDep, AuthDep],
)


# ------------------------------------------------------------------ stream --


def _no_transform(response: Response) -> None:
    """``no-transform`` stops compressing proxies from buffering the stream:
    `next start`'s rewrite proxy gzipped it and held it until it closed, so
    the browser never saw ``ready``. Set in a dependency because the route
    body runs only after the response has started; FastAPI keeps its own
    ``no-cache`` line and the two combine."""
    response.headers["Cache-Control"] = "no-cache, no-transform"


# A named event the page can see (keep-alive comments are invisible to
# EventSource): the client's watchdog reopens a stream that has gone silent,
# which is what a proxy that keeps the browser side open after the backend
# died looks like (found by the browser E2E). Keep it well under the
# client's STALE_MS in frontend/features/agent-sessions/live-events.ts.
PING_SECONDS = 10.0
# The stream re-checks the browser session on every ping, and before an
# event once this long has passed since the last check (a busy stream may
# never go quiet long enough to ping).
AUTH_CHECK_SECONDS = PING_SECONDS

_PING = ServerSentEvent(event="ping", data={})


async def _still_signed_in(cookie: str | None) -> bool:
    """The connect-time check (AuthDep), again, in its own short database
    session: the request's session isn't held open for the stream's life."""
    try:
        async with get_sessionmaker()() as db:
            await require_auth(db, cookie)
    except AppError:
        return False
    return True


@router.get("/stream", response_class=EventSourceResponse, dependencies=[Depends(_no_transform)])
async def stream(request: Request) -> AsyncIterable[ServerSentEvent]:
    """Live updates for the browser's one shared connection (D28). The first
    event, ``ready``, tells the client the subscription is open, so it can
    refetch the pending queue and the open timeline without a gap (D29, D32).
    Messages carry ids and states only; the client fetches details. FastAPI
    sends keep-alive comments, and a ``ping`` event goes out after
    PING_SECONDS of silence (D1: heartbeat at least every 30 seconds).

    The stream ends when the browser session stops being valid (expired, or
    the master password changed), checked on each ping and at least every
    AUTH_CHECK_SECONDS while events flow, and at once when Forge is locked
    or its password changed (``auth_changed``). The client reconnects, and
    the reconnect is authenticated like any request."""
    cookie = request.cookies.get("forge_session")  # what AuthDep read on connect
    loop = asyncio.get_running_loop()
    async with agent_sessions.subscribe() as queue:
        yield ServerSentEvent(event="ready", data={}, retry=3000)
        checked_at = loop.time()
        while not await request.is_disconnected():
            try:
                message = await asyncio.wait_for(queue.get(), timeout=PING_SECONDS)
            except TimeoutError:
                message = _PING
            if message is None:  # fell too far behind: end; the client reconnects and resyncs
                return
            if message is not _PING and message.get("kind") == agent_sessions.AUTH_CHANGED:
                return
            if message is _PING or loop.time() - checked_at >= AUTH_CHECK_SECONDS:
                if not await _still_signed_in(cookie):
                    return
                checked_at = loop.time()
            if message is _PING:
                yield _PING
            else:
                yield ServerSentEvent(event=message.get("kind", "message"), data=message)


# ---------------------------------------------------------------- requests --
# Static paths before "/{session_id}" so they aren't read as a session id.


@router.get("/pending-grants", response_model=list[GrantOut])
async def pending_grants(session: SessionDep) -> list[dict]:
    """Every pending request, oldest first: the approval card queue and the
    nav badge (finding 4)."""
    return await agent_sessions.grant_views(
        session, await agent_sessions.list_pending_grants(session)
    )


@router.post("/grants/{grant_id}/approve", response_model=list[GrantOut])
async def approve(grant_id: str, body: ApproveIn, session: SessionDep) -> list[dict]:
    grants = await agent_sessions.approve_grant(
        session, grant_id, methods=body.methods, duration_minutes=body.duration_minutes
    )
    return await agent_sessions.grant_views(session, grants)


@router.post("/grants/{grant_id}/deny", response_model=GrantOut)
async def deny(grant_id: str, session: SessionDep) -> dict:
    grant = await agent_sessions.deny_grant(session, grant_id)
    return (await agent_sessions.grant_views(session, [grant]))[0]


@router.post("/grants/{grant_id}/deny-and-end", response_model=AgentSessionOut)
async def deny_and_end(grant_id: str, session: SessionDep) -> dict:
    """ "Deny & end session" (3A, D27, D31): always stops the agent."""
    ended = await agent_sessions.deny_and_end(session, grant_id)
    return (await agent_sessions.session_views(session, [ended]))[0]


@router.post("/grants/{grant_id}/revoke", response_model=GrantOut)
async def revoke(grant_id: str, session: SessionDep) -> dict:
    grant = await agent_sessions.revoke_grant(session, grant_id)
    return (await agent_sessions.grant_views(session, [grant]))[0]


@router.post("/tokens/{token_id}/resume", status_code=204)
async def resume(token_id: str, session: SessionDep) -> None:
    """ "Resume agent" (D27, D33)."""
    await agent_sessions.resume_token(session, token_id)


# ---------------------------------------------------------------- sessions --


@router.get("", response_model=list[AgentSessionOut])
async def list_sessions(
    session: SessionDep, limit: int = Query(default=100, ge=1, le=500)
) -> list[dict]:
    """Live sessions first, then recent. Each paused token's latest session
    (by started_at) is added even when ``limit`` cuts it, so the PAUSED group
    (D33) is never missing one; the list can then be longer than ``limit``.
    The page shows only that session under Paused, and the token's older
    sessions under Recent (frontend ``groupSessions``)."""
    sessions = await agent_sessions.list_sessions(session, limit=limit)
    seen = {s.id for s in sessions}
    sessions += [
        s
        for s in await agent_sessions.list_paused_sessions(session)
        if s.id not in seen
    ]
    return await agent_sessions.session_views(session, sessions)


@router.get("/{session_id}", response_model=AgentSessionOut)
async def get_session(session_id: str, session: SessionDep) -> dict:
    found = await agent_sessions.get_session(session, session_id)
    view = (await agent_sessions.session_views(session, [found]))[0]
    days = await settings_service.agent_event_retention_days(session)
    return {**view, "event_retention_days": days}


@router.post("/{session_id}/end", response_model=AgentSessionOut)
async def end_session(session_id: str, session: SessionDep) -> dict:
    """ "End session": ends it and revokes its grants; no pause."""
    ended = await agent_sessions.end_session(session, session_id)
    return (await agent_sessions.session_views(session, [ended]))[0]


@router.get("/{session_id}/context", response_model=SessionContextOut)
async def context(session_id: str, session: SessionDep) -> dict:
    """The project line on the session page (design review 4A): the same
    counts forge_start_session gives the agent (zeros once the project is
    deleted: the session keeps its id)."""
    info = await agent_sessions.get_session(session, session_id)
    return await agent_sessions.project_context_counts(session, info.project_id)


@router.get("/{session_id}/events", response_model=list[AgentEventOut])
async def events(
    session_id: str,
    session: SessionDep,
    before: int | None = Query(default=None, ge=1),
    after: int | None = Query(default=None, ge=0),
    limit: int = Query(default=EVENTS_PAGE_LIMIT, ge=1, le=EVENTS_PAGE_LIMIT),
) -> list[dict]:
    """Newest first. ``before=<seq>``: "Load 50 older" (7B). ``after=<seq>``:
    catch up after a reconnect (D29, D34)."""
    await agent_sessions.get_session(session, session_id)
    page = await agent_sessions.list_events(
        session, session_id, before=before, after=after, limit=limit
    )
    return await agent_sessions.event_views(session, page)


@router.get("/{session_id}/grants", response_model=list[GrantOut])
async def session_grants(session_id: str, session: SessionDep) -> list[dict]:
    await agent_sessions.get_session(session, session_id)
    return await agent_sessions.grant_views(
        session, await agent_sessions.list_session_grants(session, session_id)
    )
