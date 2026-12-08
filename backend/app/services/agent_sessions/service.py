"""Agent Sessions broker: the only public API of ``app.services.agent_sessions``.

Sessions, grants, decisions, the token pause, the timeline and the expiry
sweep live here (docs/designs/agent-home-base.md, "Core model", Invariants 4-7
and the eng re-run). Nothing in this module returns a secret value; the only
vault access is ``decrypt_for_broker``, used to re-check the 16-character rule
and, from T5, to build the outbound call.

Every write runs in one ``BEGIN IMMEDIATE`` transaction (``write_transaction``),
so SQLite serializes them: pending limits, coalescing and the event ``seq``
can't race (eng review D20, D34). Bus messages are published only after the
commit.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import anyio
from fastapi import status
from sqlalchemy import delete, func, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.errors import AppError, ForbiddenError, NotFoundError, UnauthorizedError
from app.models.agent_session import AgentEvent, AgentSession, GrantStatus, SecretGrant
from app.models.base import utcnow
from app.models.mcp_token import McpToken
from app.models.secrets import Secret
from app.services.secrets.service import decrypt_for_broker

from . import _http, _scrub
from ._events import Message, bus, wait_for_grant_change
# Re-exported: secrets.service and the tests use service.normalize_host and
# service.InvalidRequestError; _http shares them without importing this module.
from ._hosts import HostNotAllowedError, InvalidRequestError, normalize_host

logger = logging.getLogger("forge.agent_sessions")

PENDING_TTL = timedelta(minutes=5)
MAX_PENDING_PER_SESSION = 3
GRANT_DURATIONS_MINUTES = (5, 15, 60)
MAX_WAIT_SECONDS = 20
# Outbound calls in flight at once (D11 bounds each call's memory to tens of
# MiB; these bound how many run together in the one Forge process).
MAX_CALLS_PER_SESSION = 4
MAX_CALLS_TOTAL = 16
# forge_grant_status waits at once per session: each is a bus subscriber
# that every publish loops over (the browser's live stream included).
# Above the 3 pending requests a session can have, with room for one retry.
MAX_WAITS_PER_SESSION = 4
MIN_SECRET_LENGTH = 16
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
EVENTS_PAGE_LIMIT = 50

_LIVE_GRANT_STATES = (GrantStatus.pending, GrantStatus.approved)


# ---------------------------------------------------------------- errors ----
# Codes reach the agent as a "[code]" prefix (eng review D18) and the browser
# in the JSON error envelope. Messages never include secret values, header
# values or query strings.


class BoundTokenRequiredError(ForbiddenError):
    def __init__(self) -> None:
        super().__init__("This tool needs a project-bound MCP token")
        self.code = "bound_token_required"


class AgentPausedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This agent is paused. The user can resume it on the Agent Sessions page.",
            status_code=status.HTTP_403_FORBIDDEN,
            code="agent_paused",
        )


class NotGrantableError(AppError):
    def __init__(self, message: str = "This secret is not available to agents") -> None:
        super().__init__(
            message, status_code=status.HTTP_403_FORBIDDEN, code="not_grantable"
        )


class PendingLimitError(AppError):
    def __init__(self) -> None:
        super().__init__(
            f"This session already has {MAX_PENDING_PER_SESSION} requests waiting for the user",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="pending_limit",
        )


class GrantRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "No approved grant for this secret, method and host; call forge_request_secret first",
            status_code=status.HTTP_403_FORBIDDEN,
            code="grant_required",
        )


class GrantDeniedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "The user denied this request",
            status_code=status.HTTP_403_FORBIDDEN,
            code="grant_denied",
        )


class GrantExpiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This grant has expired",
            status_code=status.HTTP_403_FORBIDDEN,
            code="grant_expired",
        )


class TooManyCallsError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "Too many forge_http_call requests are running; wait for one to finish and try again",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="busy",
        )


# Why Forge couldn't read a reply it did receive, by the scrubber's code...
_UNREADABLE_REASONS = {
    "unsupported_encoding": "it uses a content encoding Forge can't decode",
    "response_too_large": "it is larger than 10 MiB once decompressed",
    "upstream_error": "its compressed body is corrupt",
}
# ...or by the transport's, when it failed after the status line arrived.
_UNREAD_IN_TRANSIT_REASONS = {
    "response_too_large": "it is larger than 10 MiB",
    "upstream_timeout": "the body did not arrive in time",
    "upstream_error": "the connection failed while it was being read",
}


class ResponseUnreadableError(AppError):
    """The request went out and the host answered, but Forge could not decode
    the reply, so it can't scrub or return it. Says so, with the upstream
    status, so the agent doesn't blindly repeat a call that already took
    effect. ``cause`` is the scrubber's or (``in_transit``, the read failed
    after the status line) the transport's own code, kept on the timeline. The
    message holds only Forge's fixed text and the status code."""

    def __init__(self, upstream_status: int, cause: str, *, in_transit: bool = False) -> None:
        reasons = _UNREAD_IN_TRANSIT_REASONS if in_transit else _UNREADABLE_REASONS
        reason = reasons.get(cause, "it could not be read")
        super().__init__(
            f"The request was sent and the host answered HTTP {upstream_status}, but Forge "
            f"could not read the response: {reason}. Check whether the request took effect "
            "before repeating it.",
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="response_unreadable",
        )
        self.cause = cause
        self.details = {"sent": True, "upstream_status": upstream_status, "cause": cause}


class TooManyWaitsError(AppError):
    def __init__(self) -> None:
        super().__init__(
            f"This session already has {MAX_WAITS_PER_SESSION} forge_grant_status waits running; "
            "wait for one to return, or call without wait_seconds",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="too_many_waits",
        )


class AlreadyDecidedError(AppError):
    """A decision lost a race (another tab, the session page, the sweeper)."""

    def __init__(self, current_status: str) -> None:
        super().__init__(
            f"This request was already {current_status}",
            status_code=status.HTTP_409_CONFLICT,
            code="already_decided",
        )
        self.current_status = current_status
        # The approval card shows the real state after a lost race (2A).
        self.details = {"current_status": current_status}


# ------------------------------------------------------------ public data ----


@dataclass(frozen=True)
class SessionInfo:
    id: str
    project_id: str
    mcp_token_id: str
    client_name: str
    started_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None


@dataclass(frozen=True)
class GrantInfo:
    id: str
    session_id: str
    secret_id: str
    status: str
    method: str
    host: str
    reason: str
    requested_methods: tuple[str, ...]
    requested_at: datetime
    decided_at: datetime | None
    expires_at: datetime | None


@dataclass(frozen=True)
class EventInfo:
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
    ref_type: str | None = None
    ref_id: str | None = None
    ref_title: str | None = None


@dataclass(frozen=True)
class GrantableSecret:
    id: str
    name: str
    allowed_hosts: tuple[str, ...]
    auth_style: str


# ------------------------------------------------------------ helpers -------


def _aware(value: datetime | None) -> datetime | None:
    """SQLite hands datetimes back naive; everything here is UTC."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _status_at(
    status_: str,
    requested_at: datetime,
    expires_at: datetime | None,
    now: datetime,
) -> GrantStatus:
    """Status as of ``now``, so correctness never waits for the sweeper (D20)."""
    if status_ == GrantStatus.pending and _aware(requested_at) + PENDING_TTL <= now:
        return GrantStatus.expired
    if status_ == GrantStatus.approved and (
        expires_at is None or _aware(expires_at) <= now
    ):
        return GrantStatus.expired
    return GrantStatus(status_)


def _effective_status(grant: SecretGrant, now: datetime) -> GrantStatus:
    return _status_at(grant.status, grant.requested_at, grant.expires_at, now)


def _session_info(row: AgentSession) -> SessionInfo:
    return SessionInfo(
        id=row.id,
        project_id=row.project_id,
        mcp_token_id=row.mcp_token_id,
        client_name=row.client_name,
        started_at=_aware(row.started_at),
        last_seen_at=_aware(row.last_seen_at),
        ended_at=_aware(row.ended_at),
    )


def _grant_info(row: SecretGrant, now: datetime | None = None) -> GrantInfo:
    return GrantInfo(
        id=row.id,
        session_id=row.session_id,
        secret_id=row.secret_id,
        status=_effective_status(row, now or utcnow()).value,
        method=row.method,
        host=row.host,
        reason=row.reason,
        requested_methods=tuple(json.loads(row.requested_methods or "[]")),
        requested_at=_aware(row.requested_at),
        decided_at=_aware(row.decided_at),
        expires_at=_aware(row.expires_at),
    )


def _event_info(row: AgentEvent) -> EventInfo:
    return EventInfo(
        id=row.id,
        session_id=row.session_id,
        seq=row.seq,
        type=row.type,
        created_at=_aware(row.created_at),
        method=row.method,
        host=row.host,
        path=row.path,
        status_code=row.status_code,
        duration_ms=row.duration_ms,
        outcome=row.outcome,
        grant_id=row.grant_id,
        secret_id=row.secret_id,
        ref_type=row.ref_type,
        ref_id=row.ref_id,
        ref_title=row.ref_title,
    )


def _normalize_method(raw: str) -> str:
    method = (raw or "").strip().upper()
    if method not in HTTP_METHODS:
        raise InvalidRequestError(f"Method must be one of {', '.join(HTTP_METHODS)}")
    return method


def allowed_hosts(secret: Secret) -> tuple[str, ...]:
    try:
        hosts = json.loads(secret.agent_allowed_hosts or "[]")
    except ValueError:
        return ()
    return tuple(h for h in hosts if isinstance(h, str))


# ------------------------------------------------------- write transaction --


@dataclass
class WriteTxn:
    """Collects bus messages; they're published only after the commit."""

    messages: list[Message] = field(default_factory=list)

    def publish(self, message: Message) -> None:
        self.messages.append(message)


@asynccontextmanager
async def write_transaction(db: AsyncSession) -> AsyncIterator[WriteTxn]:
    """Runs the block in one ``BEGIN IMMEDIATE`` transaction and commits it.

    The session must not hold uncommitted changes from elsewhere: a read-only
    transaction left open by an earlier query is committed (a no-op) so the
    immediate BEGIN can be the transaction's first statement.
    """
    if db.in_transaction():
        if db.new or db.dirty or db.deleted:
            raise RuntimeError(
                "write_transaction needs a session with no pending changes"
            )
        await db.commit()
    txn = WriteTxn()
    await db.execute(text("BEGIN IMMEDIATE"))
    try:
        yield txn
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    for message in txn.messages:
        bus.publish(message)


async def add_event(
    db: AsyncSession, txn: WriteTxn, session_id: str, type_: str, **fields: Any
) -> AgentEvent:
    """Appends a timeline row. Must run inside ``write_transaction``: the
    immediate lock is what makes ``seq`` follow commit order (D34).

    Invariant: ``seq`` is ``max(seq) + 1``, so the row holding the highest
    ``seq`` must never be deleted. If it were, the next event would reuse a
    number a live timeline has already seen, and a client catching up "after
    seq N" would miss it. ``prune_agent_events`` keeps that row; anything
    else that deletes agent_events rows must keep it too."""
    current = (await db.execute(select(func.max(AgentEvent.seq)))).scalar_one()
    event = AgentEvent(
        session_id=session_id, seq=(current or 0) + 1, type=type_, **fields
    )
    db.add(event)
    await db.flush()
    txn.publish(
        {
            "kind": "event",
            "session_id": session_id,
            "seq": event.seq,
            "type": type_,
            "event_id": event.id,
        }
    )
    return event


def _grant_message(txn: WriteTxn, grant: SecretGrant, status_: GrantStatus) -> None:
    txn.publish(
        {
            "kind": "grant",
            "grant_id": grant.id,
            "session_id": grant.session_id,
            "status": status_.value,
        }
    )


# ------------------------------------------------------------- sessions -----


async def _load_bound_token(db: AsyncSession, token_id: str) -> McpToken:
    token = (
        await db.execute(select(McpToken).where(McpToken.id == token_id))
    ).scalar_one_or_none()
    if token is None or token.revoked_at is not None:
        raise UnauthorizedError("MCP token is not valid")
    if token.project_id is None:
        raise BoundTokenRequiredError()
    return token


async def _live_session_for_token(
    db: AsyncSession, token_id: str
) -> AgentSession | None:
    result = await db.execute(
        select(AgentSession).where(
            AgentSession.mcp_token_id == token_id, AgentSession.ended_at.is_(None)
        )
    )
    return result.scalar_one_or_none()


async def _ensure_session_in_txn(
    db: AsyncSession, txn: WriteTxn, token_id: str, *, client_name: str | None = None
) -> AgentSession:
    """The live session of a project-bound token, created on first use. A
    paused token gets ``agent_paused`` instead of a new session (D27)."""
    token = await _load_bound_token(db, token_id)
    if token.paused_at is not None:
        raise AgentPausedError()
    now = utcnow()
    row = await _live_session_for_token(db, token_id)
    if row is None:
        # The immediate lock serializes creators, so the partial unique index
        # (one live session per token, D20) can't be hit from this process; it
        # still guards any other writer.
        if not client_name:
            # A token belongs to one agent: a session started by any tool
            # after "End session" or a pause keeps the name it gave before.
            client_name = (
                await db.execute(
                    select(AgentSession.client_name)
                    .where(AgentSession.mcp_token_id == token.id)
                    .order_by(AgentSession.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        row = AgentSession(
            project_id=token.project_id,
            mcp_token_id=token.id,
            client_name=(client_name or "unknown")[:100],
            started_at=now,
            last_seen_at=now,
        )
        db.add(row)
        await db.flush()
        await add_event(db, txn, row.id, "session_bound")
    else:
        row.last_seen_at = now
        if client_name:
            row.client_name = client_name[:100]
        db.add(row)
    return row


async def ensure_session(
    db: AsyncSession, token_id: str, *, client_name: str | None = None
) -> SessionInfo:
    async with write_transaction(db) as txn:
        row = await _ensure_session_in_txn(db, txn, token_id, client_name=client_name)
    return _session_info(row)


# How stale a live session's last-seen time may get before a call refreshes
# it: the sessions list shows "last activity", not a precise clock.
TOUCH_INTERVAL = timedelta(seconds=30)


async def touch_session(db: AsyncSession, token_id: str) -> None:
    """Before every project-bound tool call: refuse a paused token, and start
    or refresh the live session. A call within TOUCH_INTERVAL of the last one
    only reads, so a busy agent doesn't queue for the write lock (BEGIN
    IMMEDIATE) on every call."""
    token = await _load_bound_token(db, token_id)
    if token.paused_at is not None:
        raise AgentPausedError()
    row = await _live_session_for_token(db, token_id)
    if row is not None and utcnow() - _aware(row.last_seen_at) < TOUCH_INTERVAL:
        return
    await ensure_session(db, token_id)


async def record_tool_event(
    db: AsyncSession,
    token_id: str,
    type_: str,
    *,
    ref_type: str | None = None,
    ref_id: str | None = None,
    ref_title: str | None = None,
) -> EventInfo:
    """Timeline row for an existing tool used by a project-bound token
    (memory_written, prompt_fetched, search, note/document writes).
    ``ref_title`` is the item's title at the time (cut to 200 characters)."""
    async with write_transaction(db) as txn:
        row = await _ensure_session_in_txn(db, txn, token_id)
        event = await add_event(
            db,
            txn,
            row.id,
            type_,
            ref_type=ref_type,
            ref_id=ref_id,
            ref_title=ref_title[:200] if ref_title is not None else None,
        )
    return _event_info(event)


async def _close_live_grant(
    db: AsyncSession, txn: WriteTxn, grant: SecretGrant, now: datetime
) -> GrantStatus:
    """Closes a pending or approved grant on the user's or Forge's behalf: a
    pending request is denied, an approved grant revoked. One that already
    lapsed (the sweeper hasn't reached it yet) is recorded as expired, as the
    sweeper would, never as a decision nobody made."""
    current = _effective_status(grant, now)
    if current == GrantStatus.expired:
        new_status = GrantStatus.expired
    elif current == GrantStatus.pending:
        new_status = GrantStatus.denied
        grant.decided_at = now
    else:
        new_status = GrantStatus.revoked
        grant.decided_at = now
    grant.status = new_status
    db.add(grant)
    await add_event(
        db,
        txn,
        grant.session_id,
        f"grant_{new_status.value}",
        grant_id=grant.id,
        secret_id=grant.secret_id,
    )
    _grant_message(txn, grant, new_status)
    return new_status


async def _end_session_in_txn(
    db: AsyncSession, txn: WriteTxn, row: AgentSession, *, revoked: bool = False
) -> None:
    now = utcnow()
    grants = (
        (
            await db.execute(
                select(SecretGrant).where(
                    SecretGrant.session_id == row.id,
                    SecretGrant.status.in_(_LIVE_GRANT_STATES),
                )
            )
        )
        .scalars()
        .all()
    )
    for grant in grants:
        await _close_live_grant(db, txn, grant, now)
    if row.ended_at is None:
        row.ended_at = now
        if revoked:
            row.revoked_at = now
        db.add(row)
        await add_event(db, txn, row.id, "session_ended")
        txn.publish({"kind": "session", "session_id": row.id, "state": "ended"})


async def end_session(db: AsyncSession, session_id: str) -> SessionInfo:
    """ "End session" on the session page: ends it and revokes its grants. The
    token's next call starts a fresh session with no grants (no pause)."""
    async with write_transaction(db) as txn:
        row = (
            await db.execute(select(AgentSession).where(AgentSession.id == session_id))
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("Session not found")
        await _end_session_in_txn(db, txn, row)
    return _session_info(row)


async def end_sessions_for_token(
    db: AsyncSession, txn: WriteTxn, token_id: str, *, revoked: bool
) -> None:
    """For callers already inside ``write_transaction`` (token revoke,
    project delete)."""
    row = await _live_session_for_token(db, token_id)
    if row is not None:
        await _end_session_in_txn(db, txn, row, revoked=revoked)


async def resume_token(db: AsyncSession, token_id: str) -> None:
    """ "Resume agent" (D27): clears the pause; the next call opens a session."""
    async with write_transaction(db) as txn:
        token = (
            await db.execute(select(McpToken).where(McpToken.id == token_id))
        ).scalar_one_or_none()
        if token is None:
            raise NotFoundError("Token not found")
        if token.paused_at is not None:
            token.paused_at = None
            db.add(token)
            txn.publish({"kind": "token", "token_id": token.id, "state": "resumed"})


async def get_session(db: AsyncSession, session_id: str) -> SessionInfo:
    row = (
        await db.execute(select(AgentSession).where(AgentSession.id == session_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Session not found")
    return _session_info(row)


async def list_sessions(db: AsyncSession, *, limit: int = 100) -> list[SessionInfo]:
    """Live sessions first, then recent ones, newest first."""
    result = await db.execute(
        select(AgentSession)
        .order_by(AgentSession.ended_at.is_not(None), AgentSession.last_seen_at.desc())
        .limit(limit)
    )
    return [_session_info(row) for row in result.scalars()]


# --------------------------------------------------------------- events -----


async def list_events(
    db: AsyncSession,
    session_id: str,
    *,
    before: int | None = None,
    after: int | None = None,
    limit: int = EVENTS_PAGE_LIMIT,
) -> list[EventInfo]:
    """Timeline page ordered by ``seq``, newest first. ``before`` pages back
    ("Load 50 older", 7B); ``after`` catches up after a reconnect (D29, D34)."""
    if before is not None and after is not None:
        raise InvalidRequestError("Use either before or after, not both")
    limit = max(1, min(limit, EVENTS_PAGE_LIMIT))
    query = select(AgentEvent).where(AgentEvent.session_id == session_id)
    if before is not None:
        query = query.where(AgentEvent.seq < before)
    if after is not None:
        # Oldest-first so a long gap is filled from the reconnect point
        # forward; returned newest-first like every other page.
        rows = list(
            (
                await db.execute(
                    query.where(AgentEvent.seq > after)
                    .order_by(AgentEvent.seq)
                    .limit(limit)
                )
            ).scalars()
        )
        return [_event_info(row) for row in reversed(rows)]
    rows = (
        (await db.execute(query.order_by(AgentEvent.seq.desc()).limit(limit)))
        .scalars()
        .all()
    )
    return [_event_info(row) for row in rows]


# ----------------------------------------------------------- grantability ---


async def _secret_in_project(
    db: AsyncSession, secret_id: str, project_id: str
) -> Secret:
    """Secrets outside the session's project, and unscoped ones, behave as
    not found (Invariant 4)."""
    secret = (
        await db.execute(
            select(Secret).where(
                Secret.id == secret_id, Secret.project_id == project_id
            )
        )
    ).scalar_one_or_none()
    if secret is None:
        raise NotFoundError("Secret not found")
    return secret


async def _check_grantable(
    db: AsyncSession, secret: Secret, host: str | None, *, check_value: bool
) -> None:
    """Re-checked on every request and every call (D16): agent access on, a
    project, an allowed host, and a value of at least 16 characters (D9)."""
    hosts = allowed_hosts(secret)
    if (
        not secret.agent_enabled
        or not hosts
        or secret.project_id is None
        or not secret.agent_auth_style
    ):
        raise NotGrantableError()
    if host is not None and host not in hosts:
        raise HostNotAllowedError()
    if check_value and len(await decrypt_for_broker(db, secret.id)) < MIN_SECRET_LENGTH:
        raise NotGrantableError()


def _is_grantable(secret: Secret) -> bool:
    return bool(secret.agent_enabled and allowed_hosts(secret) and secret.agent_auth_style)


async def project_context_counts(db: AsyncSession, project_id: str) -> dict[str, int]:
    """What an agent bound to the project can use, by count (design review
    4A): grantable secrets, memories (the project's notes, what
    forge_capture_* writes and forge_search/forge_context read) and prompts.
    One definition for forge_start_session and the session page."""
    from app.models.note import Note
    from app.models.prompt_studio import Prompt

    secrets = (
        await db.execute(
            select(Secret).where(Secret.project_id == project_id, Secret.agent_enabled.is_(True))
        )
    ).scalars().all()
    memories = (
        await db.execute(
            select(func.count()).select_from(Note).where(Note.project_id == project_id, Note.deleted_at.is_(None))
        )
    ).scalar_one()
    prompts = (
        await db.execute(select(func.count()).select_from(Prompt).where(Prompt.project_id == project_id))
    ).scalar_one()
    return {
        "grantable_secrets": sum(1 for s in secrets if _is_grantable(s)),
        "memories": memories,
        "prompts": prompts,
    }


async def list_grantable_secrets(
    db: AsyncSession, token_id: str
) -> list[GrantableSecret]:
    """For ``forge_list_grantable_secrets``: id, name, allowed hosts and auth
    style only. Never values, never the encrypted metadata."""
    async with write_transaction(db) as txn:
        row = await _ensure_session_in_txn(db, txn, token_id)
        secrets = (
            (
                await db.execute(
                    select(Secret)
                    .where(
                        Secret.project_id == row.project_id,
                        Secret.agent_enabled.is_(True),
                    )
                    .order_by(Secret.name)
                )
            )
            .scalars()
            .all()
        )
        out = [
            GrantableSecret(
                id=s.id,
                name=s.name,
                allowed_hosts=allowed_hosts(s),
                auth_style=s.agent_auth_style,
            )
            for s in secrets
            if _is_grantable(s)
        ]
    return out


# --------------------------------------------------------------- grants -----


async def _pending_query(
    db: AsyncSession, session_id: str, now: datetime
) -> list[SecretGrant]:
    rows = (
        (
            await db.execute(
                select(SecretGrant).where(
                    SecretGrant.session_id == session_id,
                    SecretGrant.status == GrantStatus.pending,
                )
            )
        )
        .scalars()
        .all()
    )
    return [g for g in rows if _effective_status(g, now) == GrantStatus.pending]


async def _live_approved(
    db: AsyncSession,
    session_id: str,
    secret_id: str,
    method: str,
    host: str,
    now: datetime,
) -> SecretGrant | None:
    rows = (
        (
            await db.execute(
                select(SecretGrant).where(
                    SecretGrant.session_id == session_id,
                    SecretGrant.secret_id == secret_id,
                    SecretGrant.method == method,
                    SecretGrant.host == host,
                    SecretGrant.status == GrantStatus.approved,
                )
            )
        )
        .scalars()
        .all()
    )
    live = [g for g in rows if _effective_status(g, now) == GrantStatus.approved]
    return max(live, key=lambda g: _aware(g.expires_at), default=None)


async def request_grant(
    db: AsyncSession,
    token_id: str,
    *,
    secret_id: str,
    method: str,
    host: str,
    reason: str = "",
    extra_methods: Iterable[str] = (),
) -> GrantInfo:
    """``forge_request_secret``. Returns an existing live grant for the same
    scope as approved, coalesces a duplicate pending request, and refuses a
    fourth pending one."""
    method = _normalize_method(method)
    host = normalize_host(host)
    extras = sorted({_normalize_method(m) for m in extra_methods} - {method})
    now = utcnow()
    async with write_transaction(db) as txn:
        session_row = await _ensure_session_in_txn(db, txn, token_id)
        secret = await _secret_in_project(db, secret_id, session_row.project_id)
        await _check_grantable(db, secret, host, check_value=True)

        existing = await _live_approved(
            db, session_row.id, secret.id, method, host, now
        )
        if existing is not None:
            return _grant_info(existing, now)

        pending = await _pending_query(db, session_row.id, now)
        for grant in pending:
            if (grant.secret_id, grant.method, grant.host) == (secret.id, method, host):
                return _grant_info(grant, now)
        if len(pending) >= MAX_PENDING_PER_SESSION:
            raise PendingLimitError()

        grant = SecretGrant(
            session_id=session_row.id,
            secret_id=secret.id,
            status=GrantStatus.pending,
            method=method,
            host=host,
            reason=(reason or "")[:500],
            requested_methods=json.dumps(extras),
            requested_at=now,
        )
        db.add(grant)
        await db.flush()
        await add_event(
            db,
            txn,
            session_row.id,
            "grant_requested",
            grant_id=grant.id,
            secret_id=secret.id,
            method=method,
            host=host,
        )
        _grant_message(txn, grant, GrantStatus.pending)
    return _grant_info(grant, now)


async def _grant_for_token(
    db: AsyncSession, token_id: str, grant_id: str
) -> SecretGrant:
    row = (
        await db.execute(
            select(SecretGrant)
            .join(AgentSession, AgentSession.id == SecretGrant.session_id)
            .where(SecretGrant.id == grant_id, AgentSession.mcp_token_id == token_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Grant not found")
    return row


async def grant_status(
    sessionmaker: Callable[[], AsyncSession],
    token_id: str,
    grant_id: str,
    *,
    wait_seconds: float = 0,
) -> GrantInfo:
    """``forge_grant_status``. With ``wait_seconds`` (capped at 20), waits on
    the bus for a decision with **no database session open** (D4).

    A check without a wait only reads and never subscribes. A wait claims
    one of the token's ``MAX_WAITS_PER_SESSION`` slots before it subscribes
    (a token has one live session, and only its grants can be pending), so
    an agent never holds more bus subscribers than that; more fail at once
    with ``too_many_waits``."""
    wait = max(0.0, min(float(wait_seconds or 0), MAX_WAIT_SECONDS))
    if wait == 0:
        async with sessionmaker() as db:
            return _grant_info(await _grant_for_token(db, token_id, grant_id))
    with _wait_slot(token_id):
        async with (
            bus.subscribe() as queue
        ):  # before the read, so no decision slips between
            async with sessionmaker() as db:
                info = _grant_info(await _grant_for_token(db, token_id, grant_id))
            if info.status != GrantStatus.pending.value:
                return info
            await wait_for_grant_change(queue, {grant_id}, wait)
    async with sessionmaker() as db:
        return _grant_info(await _grant_for_token(db, token_id, grant_id))


_waits_in_flight: dict[str, int] = {}


@contextmanager
def _wait_slot(token_id: str):
    """Claims one of the token's (its live session's) grant-status wait
    slots, or fails at once with ``too_many_waits``. No await between the
    check and the claim, so the event loop can't interleave two claims."""
    if _waits_in_flight.get(token_id, 0) >= MAX_WAITS_PER_SESSION:
        raise TooManyWaitsError()
    _waits_in_flight[token_id] = _waits_in_flight.get(token_id, 0) + 1
    try:
        yield
    finally:
        left = _waits_in_flight[token_id] - 1
        if left:
            _waits_in_flight[token_id] = left
        else:
            del _waits_in_flight[token_id]


async def _load_grant(db: AsyncSession, grant_id: str) -> SecretGrant:
    row = (
        await db.execute(select(SecretGrant).where(SecretGrant.id == grant_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Request not found")
    return row


async def _decide(
    db: AsyncSession,
    grant: SecretGrant,
    new_status: GrantStatus,
    now: datetime,
    **values: Any,
) -> None:
    """Conditional decision: only a still-pending, unexpired grant changes; a
    lost race raises ``already_decided`` with the real state (finding 5)."""
    current = _effective_status(grant, now)
    if current != GrantStatus.pending:
        raise AlreadyDecidedError(current.value)
    result = await db.execute(
        update(SecretGrant)
        .where(SecretGrant.id == grant.id, SecretGrant.status == GrantStatus.pending)
        .values(status=new_status, decided_at=now, **values)
    )
    if result.rowcount != 1:
        raise AlreadyDecidedError("decided")
    await db.refresh(grant)


async def approve_grant(
    db: AsyncSession, grant_id: str, *, methods: Iterable[str], duration_minutes: int
) -> list[GrantInfo]:
    """Allow on the approval card. One grant per checked method, same session,
    secret, host and duration (D24); the requested method is denied if the
    user unchecked it."""
    if duration_minutes not in GRANT_DURATIONS_MINUTES:
        raise InvalidRequestError(
            f"Duration must be one of {GRANT_DURATIONS_MINUTES} minutes"
        )
    checked = sorted({_normalize_method(m) for m in methods})
    if not checked:
        raise InvalidRequestError("Choose at least one method")
    now = utcnow()
    expires_at = now + timedelta(minutes=duration_minutes)
    out: list[SecretGrant] = []
    async with write_transaction(db) as txn:
        grant = await _load_grant(db, grant_id)
        session_row = (
            await db.execute(
                select(AgentSession).where(AgentSession.id == grant.session_id)
            )
        ).scalar_one()
        if session_row.ended_at is not None:
            raise AlreadyDecidedError("ended")
        secret = await _secret_in_project(db, grant.secret_id, session_row.project_id)
        await _check_grantable(db, secret, grant.host, check_value=False)

        if grant.method in checked:
            await _decide(db, grant, GrantStatus.approved, now, expires_at=expires_at)
            await add_event(
                db,
                txn,
                session_row.id,
                "grant_approved",
                grant_id=grant.id,
                secret_id=grant.secret_id,
                method=grant.method,
                host=grant.host,
            )
            _grant_message(txn, grant, GrantStatus.approved)
            out.append(grant)
        else:
            await _decide(db, grant, GrantStatus.denied, now)
            await add_event(
                db,
                txn,
                session_row.id,
                "grant_denied",
                grant_id=grant.id,
                secret_id=grant.secret_id,
                method=grant.method,
                host=grant.host,
            )
            _grant_message(txn, grant, GrantStatus.denied)

        for method in checked:
            if method == grant.method:
                continue
            extra = SecretGrant(
                session_id=session_row.id,
                secret_id=grant.secret_id,
                status=GrantStatus.approved,
                method=method,
                host=grant.host,
                reason=grant.reason,
                requested_at=now,
                decided_at=now,
                expires_at=expires_at,
            )
            db.add(extra)
            await db.flush()
            await add_event(
                db,
                txn,
                session_row.id,
                "grant_approved",
                grant_id=extra.id,
                secret_id=extra.secret_id,
                method=method,
                host=extra.host,
            )
            _grant_message(txn, extra, GrantStatus.approved)
            out.append(extra)
    return [_grant_info(g, now) for g in out]


async def deny_grant(db: AsyncSession, grant_id: str) -> GrantInfo:
    """ "Deny only": refuses just this request."""
    now = utcnow()
    async with write_transaction(db) as txn:
        grant = await _load_grant(db, grant_id)
        await _decide(db, grant, GrantStatus.denied, now)
        await add_event(
            db,
            txn,
            grant.session_id,
            "grant_denied",
            grant_id=grant.id,
            secret_id=grant.secret_id,
            method=grant.method,
            host=grant.host,
        )
        _grant_message(txn, grant, GrantStatus.denied)
    return _grant_info(grant, now)


async def deny_and_end(db: AsyncSession, grant_id: str) -> SessionInfo:
    """ "Deny & end session" (3A, D27, D31): denies every pending request of the
    session, ends it and the token's current session if that is a newer one,
    revokes their grants and pauses the token, in one transaction. Only the denials depend on a request still being pending; the
    stop always happens, even on an expired card."""
    async with write_transaction(db) as txn:
        grant = await _load_grant(db, grant_id)
        session_row = (
            await db.execute(
                select(AgentSession).where(AgentSession.id == grant.session_id)
            )
        ).scalar_one()
        await _end_session_in_txn(db, txn, session_row)
        # The card may belong to a session that has already ended (decided
        # elsewhere) while the agent works in a newer one: the brake stops
        # that one too.
        live = await _live_session_for_token(db, session_row.mcp_token_id)
        if live is not None:
            await _end_session_in_txn(db, txn, live)
        token = (
            await db.execute(
                select(McpToken).where(McpToken.id == session_row.mcp_token_id)
            )
        ).scalar_one()
        if token.paused_at is None:
            token.paused_at = utcnow()
            db.add(token)
            await add_event(db, txn, session_row.id, "token_paused")
            txn.publish({"kind": "token", "token_id": token.id, "state": "paused"})
    return _session_info(session_row)


async def revoke_grant(db: AsyncSession, grant_id: str) -> GrantInfo:
    """Revoke on the Active grants card."""
    now = utcnow()
    async with write_transaction(db) as txn:
        grant = await _load_grant(db, grant_id)
        current = _effective_status(grant, now)
        if current != GrantStatus.approved:
            raise AlreadyDecidedError(current.value)
        grant.status = GrantStatus.revoked
        grant.decided_at = now
        db.add(grant)
        await add_event(
            db,
            txn,
            grant.session_id,
            "grant_revoked",
            grant_id=grant.id,
            secret_id=grant.secret_id,
        )
        _grant_message(txn, grant, GrantStatus.revoked)
    return _grant_info(grant, now)


async def revoke_grants_for_secret(
    db: AsyncSession,
    txn: WriteTxn,
    secret_id: str,
    *,
    keep_hosts: frozenset[str] = frozenset(),
    approved_only: bool = False,
) -> int:
    """For callers inside ``write_transaction``: the secret was deleted, moved,
    turned off or shortened (D16). Pending requests are denied, approved
    grants revoked.

    ``approved_only`` (the value was rotated, or how the key is sent
    changed): only approved grants are revoked, since the user approved
    sending a specific key in a specific form. Pending requests stay for the
    user to decide under the new settings; denying them would tell the agent
    not to ask again."""
    now = utcnow()
    states = (GrantStatus.approved,) if approved_only else _LIVE_GRANT_STATES
    rows = (
        (
            await db.execute(
                select(SecretGrant).where(
                    SecretGrant.secret_id == secret_id,
                    SecretGrant.status.in_(states),
                )
            )
        )
        .scalars()
        .all()
    )
    count = 0
    for grant in rows:
        if grant.host in keep_hosts:
            continue
        await _close_live_grant(db, txn, grant, now)
        count += 1
    return count


async def list_pending_grants(db: AsyncSession) -> list[GrantInfo]:
    """Every pending request across projects, oldest first (finding 4): the
    approval card queue and the nav badge."""
    now = utcnow()
    rows = (
        (
            await db.execute(
                select(SecretGrant)
                .where(
                    SecretGrant.status == GrantStatus.pending,
                    SecretGrant.requested_at > now - PENDING_TTL,
                )
                .order_by(SecretGrant.requested_at, SecretGrant.id)
            )
        )
        .scalars()
        .all()
    )
    return [_grant_info(g, now) for g in rows]


async def list_session_grants(db: AsyncSession, session_id: str) -> list[GrantInfo]:
    now = utcnow()
    rows = (
        (
            await db.execute(
                select(SecretGrant)
                .where(SecretGrant.session_id == session_id)
                .order_by(SecretGrant.requested_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_grant_info(g, now) for g in rows]


# ------------------------------------------------------------------ sweep ---


async def expire_due(db: AsyncSession) -> int:
    """Marks due grants expired and records it (D20). Run every few seconds by
    the lifespan sweeper; reads never depend on it. Reads first and takes
    the write lock (BEGIN IMMEDIATE) only when something is due, so an idle
    sweep never makes a writer wait."""
    now = utcnow()
    live = (
        (
            await db.execute(
                select(SecretGrant.status, SecretGrant.requested_at, SecretGrant.expires_at).where(
                    SecretGrant.status.in_(_LIVE_GRANT_STATES)
                )
            )
        )
        .all()
    )
    if not any(
        _status_at(status_, requested_at, expires_at, now) == GrantStatus.expired
        for status_, requested_at, expires_at in live
    ):
        await db.commit()  # ends the read transaction (nothing was written)
        return 0
    async with write_transaction(db) as txn:
        rows = (
            (
                await db.execute(
                    select(SecretGrant).where(
                        SecretGrant.status.in_(_LIVE_GRANT_STATES)
                    )
                )
            )
            .scalars()
            .all()
        )
        count = 0
        for grant in rows:
            if _effective_status(grant, now) != GrantStatus.expired:
                continue
            grant.status = GrantStatus.expired
            db.add(grant)
            await add_event(
                db,
                txn,
                grant.session_id,
                "grant_expired",
                grant_id=grant.id,
                secret_id=grant.secret_id,
            )
            _grant_message(txn, grant, GrantStatus.expired)
            count += 1
    return count


# ------------------------------------------------------ project lifecycle ---


async def detach_project(db: AsyncSession, txn: WriteTxn, project_id: str) -> None:
    """Inside the project delete's transaction (D16): revoke the project's
    bound tokens, end their sessions and grants, and clear agent access on its
    secrets. Tokens keep their ``project_id`` so they can't become unbound."""
    now = utcnow()
    tokens = (
        (await db.execute(select(McpToken).where(McpToken.project_id == project_id)))
        .scalars()
        .all()
    )
    for token in tokens:
        await end_sessions_for_token(db, txn, token.id, revoked=True)
        if token.revoked_at is None:
            token.revoked_at = now
            db.add(token)
            txn.publish({"kind": "token", "token_id": token.id, "state": "revoked"})
    secrets = (
        (await db.execute(select(Secret).where(Secret.project_id == project_id)))
        .scalars()
        .all()
    )
    for secret in secrets:
        await revoke_grants_for_secret(db, txn, secret.id)
        clear_agent_access(secret)
        db.add(secret)


def clear_agent_access(secret: Secret) -> None:
    secret.agent_enabled = False
    secret.agent_allowed_hosts = "[]"
    secret.agent_auth_style = None
    secret.agent_auth_header = None
    secret.agent_basic_role = None
    secret.agent_basic_username = None


SWEEP_INTERVAL_SECONDS = 5.0
PRUNE_BATCH_SIZE = 5000
# Between batches the prune sleeps briefly so a writer waiting on SQLite's
# busy handler gets the lock, and one run stops after PRUNE_MAX_BATCHES
# (200,000 rows); a larger backlog finishes over the next hourly runs.
PRUNE_BATCH_PAUSE_SECONDS = 0.05
PRUNE_MAX_BATCHES = 40
PRUNE_INITIAL_DELAY_SECONDS = 60.0
PRUNE_INTERVAL_SECONDS = 3600.0


async def prune_agent_events(
    db: AsyncSession,
    now: datetime,
    *,
    retention_days: int,
    batch_size: int = PRUNE_BATCH_SIZE,
    max_batches: int = PRUNE_MAX_BATCHES,
) -> int:
    """Deletes timeline events older than ``retention_days`` (0 keeps all)
    and returns how many went. Sessions and grants stay.

    Deletes in batches, one short write transaction each, with a short pause
    between them so other writers get the lock, and at most ``max_batches``
    per run. Never deletes the row with the highest ``seq`` (see
    ``add_event``)."""
    if retention_days <= 0:
        return 0
    cutoff = now - timedelta(days=retention_days)
    total = 0
    for batch in range(max_batches):
        if batch:
            await asyncio.sleep(PRUNE_BATCH_PAUSE_SECONDS)
        async with write_transaction(db):
            top = (await db.execute(select(func.max(AgentEvent.seq)))).scalar_one()
            if top is None:
                break
            ids = (
                (
                    await db.execute(
                        select(AgentEvent.id)
                        .where(AgentEvent.created_at < cutoff, AgentEvent.seq != top)
                        .limit(batch_size)
                    )
                )
                .scalars()
                .all()
            )
            if ids:
                await db.execute(delete(AgentEvent).where(AgentEvent.id.in_(ids)))
        total += len(ids)
        if len(ids) < batch_size:
            break
    if total:
        logger.info("Pruned %d agent timeline events older than %s", total, cutoff.isoformat())
    return total


async def _retention_days(db: AsyncSession) -> int:
    """Read on every prune, so a value saved in Settings applies without a
    restart: the saved value, else FORGE_AGENT_EVENT_RETENTION_DAYS."""
    from app.services.settings import service as settings_service

    return await settings_service.agent_event_retention_days(db)


async def run_expiry_sweeper(
    sessionmaker: Callable[[], AsyncSession],
    *,
    interval_seconds: float = SWEEP_INTERVAL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    prune_initial_delay: float = PRUNE_INITIAL_DELAY_SECONDS,
    prune_interval: float = PRUNE_INTERVAL_SECONDS,
) -> None:
    """Lifespan task (D20): expire due grants every few seconds so the UI and
    timeline see expiry without anyone asking. Errors are logged and the loop
    keeps going; cancellation stops it.

    The first sweep waits one interval: at startup the database may still be
    in the default journal mode, and two first connections switching it to
    WAL at once fail with "database is locked" (SQLite doesn't wait for that
    lock), so the app's own first requests go first.

    The same loop prunes old timeline events and purges notes/documents in
    the trash past its retention (services/trash): first about a minute after
    startup (so a Forge that restarts often still prunes), then hourly."""
    next_prune = clock() + prune_initial_delay
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with sessionmaker() as db:
                await expire_due(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Agent grant expiry sweep failed")
        if clock() < next_prune:
            continue
        next_prune = clock() + prune_interval
        now = utcnow()
        days: int | None = None
        try:
            async with sessionmaker() as db:
                days = await _retention_days(db)
                await prune_agent_events(db, now, retention_days=days)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Agent timeline prune failed (cutoff %s); will retry next hour",
                (now - timedelta(days=days)).isoformat() if days is not None else "unknown: retention not read",
            )
        try:
            from app.services.trash import service as trash_service

            async with sessionmaker() as db:
                await trash_service.purge_expired(db, now)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Trash purge failed; will retry next hour")


def is_reserved_secret_header(name: str) -> bool:
    """For the agent-access form: header names a key can't be sent under (the
    transport's own rule, so a saved setting never fails every call)."""
    return _http.is_reserved_secret_header(name)


def agent_access_problem(
    *,
    value: str,
    auth_style: str | None,
    auth_header: str | None = None,
    basic_role: str | None = None,
    basic_username: str | None = None,
) -> str | None:
    """Why the broker could not send ``value`` with these settings, or None.

    The Secrets UI runs this when agent access is saved and when the value
    changes; it is the same header check the transport applies before every
    call (D9, D14), so a secret can't be turned on and then fail every call.
    The message never includes the value."""
    if len(value) < MIN_SECRET_LENGTH:
        return f"Agents can only use secrets of at least {MIN_SECRET_LENGTH} characters"
    config = _http.AuthConfig(
        style=auth_style or "", header_name=auth_header, basic_role=basic_role, basic_username=basic_username
    )
    try:
        _http.auth_header(config, value)
    except _http.SecretNotSendableError:
        return (
            "This value can't be sent in an HTTP header with these settings: it must be visible ASCII "
            "with no spaces at either end, and the header name and username must be valid"
        )
    return None


# ------------------------------------------------------------ call-through --


@dataclass(frozen=True)
class HttpCallResult:
    """What ``forge_http_call`` returns: the upstream reply after scrubbing
    (Invariant 1). ``body`` is UTF-8 text, or base64 when it isn't text
    (``body_encoding``). Never contains the secret value Forge attached."""

    status_code: int
    headers: tuple[tuple[str, str], ...]
    body: str
    body_encoding: str  # "utf-8" | "base64"
    truncated: bool
    redactions: int
    duration_ms: int


@dataclass(frozen=True)
class _CallPlan:
    session_id: str
    grant_id: str
    secret_id: str
    method: str
    host: str
    auth: _http.AuthConfig
    secret_value: str = field(repr=False)


def _url_host(url: str) -> str:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        host = None
    if not host:
        raise InvalidRequestError("The URL must be an https URL on an allowed host")
    return normalize_host(host)


async def _refusal_for(db: AsyncSession, session_id: str, secret_id: str, method: str, host: str, now: datetime) -> AppError:
    """Why there is no usable grant: the latest decision for this exact scope
    decides between denied, expired and never asked."""
    latest = (
        await db.execute(
            select(SecretGrant)
            .where(
                SecretGrant.session_id == session_id,
                SecretGrant.secret_id == secret_id,
                SecretGrant.method == method,
                SecretGrant.host == host,
            )
            .order_by(SecretGrant.requested_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is not None:
        current = _effective_status(latest, now)
        if current == GrantStatus.denied:
            return GrantDeniedError()
        if current in (GrantStatus.expired, GrantStatus.revoked):
            return GrantExpiredError()
    return GrantRequiredError()


async def _plan_call(db: AsyncSession, token_id: str, secret_id: str, method: str, host: str) -> _CallPlan:
    """Phase 1 (D5): one short transaction. The session must be live and the
    token not paused; the grant must match session + secret + method + host
    and be unexpired; the secret is re-checked (D16) and decrypted here."""
    now = utcnow()
    async with write_transaction(db) as txn:
        session_row = await _ensure_session_in_txn(db, txn, token_id)
        secret = await _secret_in_project(db, secret_id, session_row.project_id)
        await _check_grantable(db, secret, host, check_value=False)
        grant = await _live_approved(db, session_row.id, secret.id, method, host, now)
        if grant is None:
            raise await _refusal_for(db, session_row.id, secret.id, method, host, now)
        value = await decrypt_for_broker(db, secret.id)
        auth = _http.AuthConfig(
            style=secret.agent_auth_style or "",
            header_name=secret.agent_auth_header,
            basic_role=secret.agent_basic_role,
            basic_username=secret.agent_basic_username,
        )
        if agent_access_problem(
            value=value,
            auth_style=auth.style,
            auth_header=auth.header_name,
            basic_role=auth.basic_role,
            basic_username=auth.basic_username,
        ):
            raise NotGrantableError()
    return _CallPlan(
        session_id=session_row.id,
        grant_id=grant.id,
        secret_id=secret.id,
        method=method,
        host=host,
        auth=auth,
        secret_value=value,
    )


def _result_body(body: bytes, truncated: bool) -> tuple[str, str]:
    try:
        return body.decode("utf-8"), "utf-8"
    except UnicodeDecodeError as exc:
        # A cut at 1 MiB can split the last character; that alone isn't binary.
        if truncated and exc.start >= len(body) - 3:
            try:
                return body[: exc.start].decode("utf-8"), "utf-8"
            except UnicodeDecodeError:
                pass
    return base64.b64encode(body).decode("ascii"), "base64"


_in_flight: dict[str, int] = {}


def _calls_in_flight() -> int:
    return sum(_in_flight.values())


@contextmanager
def _call_slot(session_id: str):
    """Claims one of the session's and Forge's outbound call slots, or fails
    at once with ``busy``. No await between the check and the claim, so the
    event loop can't interleave two claims."""
    if (
        _calls_in_flight() >= MAX_CALLS_TOTAL
        or _in_flight.get(session_id, 0) >= MAX_CALLS_PER_SESSION
    ):
        raise TooManyCallsError()
    _in_flight[session_id] = _in_flight.get(session_id, 0) + 1
    try:
        yield
    finally:
        left = _in_flight[session_id] - 1
        if left:
            _in_flight[session_id] = left
        else:
            del _in_flight[session_id]


async def _record_http_call(
    sessionmaker: Callable[[], AsyncSession],
    plan: _CallPlan,
    *,
    method: str,
    path: str,
    status_code: int | None,
    duration_ms: int | None,
    outcome: str,
) -> None:
    """Phase 3 of ``http_call``: the timeline event, in its own short write."""
    async with sessionmaker() as db:
        async with write_transaction(db) as txn:
            await add_event(
                db,
                txn,
                plan.session_id,
                "http_call",
                method=method,
                host=plan.host,
                path=path[:2048],
                status_code=status_code,
                duration_ms=duration_ms,
                outcome=outcome[:20],
                grant_id=plan.grant_id,
                secret_id=plan.secret_id,
            )
            row = (
                await db.execute(select(AgentSession).where(AgentSession.id == plan.session_id))
            ).scalar_one()
            row.last_seen_at = utcnow()
            db.add(row)


async def http_call(
    sessionmaker: Callable[[], AsyncSession],
    token_id: str,
    *,
    secret_id: str,
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    body: str | None = None,
) -> HttpCallResult:
    """``forge_http_call`` in three phases (eng review D5): a short
    transaction that checks the grant and decrypts; the outbound call and the
    scrub with **no database session open**; then a new short transaction for
    the ``http_call`` timeline event. Failures after phase 1 are recorded on
    the timeline too (D6: a timeout shows as ``timeout``), then re-raised."""
    method = _normalize_method(method)
    host = _url_host(url)
    async with sessionmaker() as db:
        # A call that would be refused as busy is refused before phase 1,
        # which takes the write lock and decrypts. _call_slot checks again
        # (and claims) once the plan names the session.
        if _calls_in_flight() >= MAX_CALLS_TOTAL:
            raise TooManyCallsError()
        live = await _live_session_for_token(db, token_id)
        if live is not None and _in_flight.get(live.id, 0) >= MAX_CALLS_PER_SESSION:
            raise TooManyCallsError()
        plan = await _plan_call(db, token_id, secret_id, method, host)
    with _call_slot(plan.session_id):
        return await _send_and_record(
            sessionmaker, plan, method=method, url=url, headers=headers, body=body
        )


async def _send_and_record(
    sessionmaker: Callable[[], AsyncSession],
    plan: _CallPlan,
    *,
    method: str,
    url: str,
    headers: dict[str, str] | None,
    body: str | None,
) -> HttpCallResult:
    """Phases 2 and 3 of ``http_call``."""
    path = urlsplit(url).path or "/"
    status_code: int | None = None
    duration_ms: int | None = None
    # Anything but a clean finish is recorded as a failure, never as "ok".
    outcome = "error"
    try:
        sent_status: int | None = None
        try:
            raw = await _http.send(
                method=method,
                url=url,
                expected_host=plan.host,
                auth=plan.auth,
                secret_value=plan.secret_value,
                headers=headers,
                content=body.encode("utf-8") if body is not None else None,
            )
        except AppError as exc:
            sent_status = getattr(exc, "upstream_status", None)
            if sent_status is None:
                raise
            transit_cause = exc.code
        if sent_status is not None:
            # The host answered before the read failed: the request ran.
            # Raised outside the except block, like the scrub case below.
            status_code = sent_status
            raise ResponseUnreadableError(sent_status, transit_cause, in_transit=True)
        path, status_code, duration_ms = raw.path, raw.status_code, raw.duration_ms
        unreadable: str | None = None
        try:
            scrubbed = _scrub.scrub(raw, secret_id=plan.secret_id, secret_value=plan.secret_value, auth=plan.auth)
        except AppError as exc:
            unreadable = exc.code
        if unreadable is not None:
            # The request already ran upstream: say so, with the status,
            # rather than a bare decode error the agent might retry on.
            # Raised outside the except block so no library exception
            # (a zlib/brotli error under upstream_error) rides along.
            raise ResponseUnreadableError(raw.status_code, unreadable)
        outcome = "ok"
    except ResponseUnreadableError as exc:
        # The timeline keeps the specific reason (a timeout reads "timeout",
        # as for any other call).
        outcome = "timeout" if exc.cause == "upstream_timeout" else exc.cause
        raise
    except AppError as exc:
        outcome = "timeout" if exc.code == "upstream_timeout" else exc.code
        raise
    except anyio.get_cancelled_exc_class():
        # An MCP client can cancel the tool call after the request went out.
        outcome = "cancelled"
        raise
    finally:
        # Shielded: a cancelled call is still recorded (the SDK's cancel
        # scope would otherwise cancel this write too). A failed write is
        # logged, not raised: on success the upstream call already ran, and
        # an error would invite the agent to repeat it.
        with anyio.CancelScope(shield=True):
            try:
                await _record_http_call(
                    sessionmaker,
                    plan,
                    method=method,
                    path=path,
                    status_code=status_code,
                    duration_ms=duration_ms,
                    outcome=outcome,
                )
            except Exception:
                logger.exception("Could not record an http_call on the agent timeline")

    text_body, encoding = _result_body(scrubbed.body, scrubbed.truncated)
    return HttpCallResult(
        status_code=scrubbed.status_code,
        headers=scrubbed.headers,
        body=text_body,
        body_encoding=encoding,
        truncated=scrubbed.truncated,
        redactions=scrubbed.redactions,
        duration_ms=raw.duration_ms,
    )


# ------------------------------------------------------- views for the UI --
# Plain dicts for the REST routes (T8): names joined in, never a secret value.


async def _name_map(db: AsyncSession, model: Any, ids: Iterable[str]) -> dict[str, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (await db.execute(select(model.id, model.name).where(model.id.in_(wanted)))).all()
    return {row[0]: row[1] for row in rows}


async def session_views(db: AsyncSession, sessions: list[SessionInfo]) -> list[dict]:
    from app.models.project import Project

    projects = await _name_map(db, Project, (s.project_id for s in sessions))
    token_ids = {s.mcp_token_id for s in sessions}
    tokens = {
        t.id: t
        for t in (await db.execute(select(McpToken).where(McpToken.id.in_(token_ids)))).scalars().all()
    } if token_ids else {}
    out = []
    for s in sessions:
        token = tokens.get(s.mcp_token_id)
        out.append(
            {
                "id": s.id,
                "project_id": s.project_id,
                "project_name": projects.get(s.project_id),
                "token_id": s.mcp_token_id,
                "token_name": token.name if token else None,
                "token_paused": bool(token and token.paused_at),
                "token_revoked": bool(token and token.revoked_at),
                "client_name": s.client_name,
                "started_at": s.started_at,
                "last_seen_at": s.last_seen_at,
                "ended_at": s.ended_at,
                "live": s.ended_at is None,
            }
        )
    return out


async def list_paused_sessions(db: AsyncSession) -> list[SessionInfo]:
    """The last session of every paused token, for the PAUSED group in the
    sessions list (D33)."""
    paused = (
        await db.execute(select(McpToken.id).where(McpToken.paused_at.is_not(None), McpToken.revoked_at.is_(None)))
    ).scalars().all()
    out = []
    for token_id in paused:
        row = (
            await db.execute(
                select(AgentSession)
                .where(AgentSession.mcp_token_id == token_id)
                .order_by(AgentSession.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is not None:
            out.append(_session_info(row))
    return out


async def grant_views(db: AsyncSession, grants: list[GrantInfo]) -> list[dict]:
    """Grants as the approval card and the Active grants rail show them:
    who (client, project), which secret, the scope, the agent's reason
    (untrusted) and how many earlier sessions used this secret."""
    from app.models.project import Project

    if not grants:
        return []
    sessions = {
        s.id: s
        for s in (
            await db.execute(select(AgentSession).where(AgentSession.id.in_({g.session_id for g in grants})))
        ).scalars().all()
    }
    secrets = await _name_map(db, Secret, (g.secret_id for g in grants))
    projects = await _name_map(db, Project, (s.project_id for s in sessions.values()))
    tokens = await _name_map(db, McpToken, (s.mcp_token_id for s in sessions.values()))
    past_use: dict[tuple[str, str], int] = {}
    for g in grants:
        key = (g.secret_id, g.session_id)
        if key not in past_use:
            past_use[key] = (
                await db.execute(
                    select(func.count(func.distinct(SecretGrant.session_id))).where(
                        SecretGrant.secret_id == g.secret_id,
                        SecretGrant.expires_at.is_not(None),  # was approved at some point
                        SecretGrant.session_id != g.session_id,
                    )
                )
            ).scalar_one()
    out = []
    for g in grants:
        session = sessions.get(g.session_id)
        out.append(
            {
                "id": g.id,
                "session_id": g.session_id,
                "secret_id": g.secret_id,
                "secret_name": secrets.get(g.secret_id),
                "client_name": session.client_name if session else None,
                "token_name": tokens.get(session.mcp_token_id) if session else None,
                "project_id": session.project_id if session else None,
                "project_name": projects.get(session.project_id) if session else None,
                "status": g.status,
                "method": g.method,
                "host": g.host,
                "reason": g.reason,
                "requested_methods": list(g.requested_methods),
                "requested_at": g.requested_at,
                "decided_at": g.decided_at,
                "expires_at": g.expires_at,
                "pending_expires_at": g.requested_at + PENDING_TTL if g.status == GrantStatus.pending.value else None,
                "past_sessions_using_secret": past_use[(g.secret_id, g.session_id)],
            }
        )
    return out


_ITEM_REF_TYPES = ("note", "document")


async def _item_states(
    db: AsyncSession, refs: Iterable[tuple[str, str]]
) -> dict[tuple[str, str], tuple[str, str]]:
    """(type, id) -> (state, current title) for notes/documents that still
    exist: "live", or "trashed" (services/trash). Missing ones are absent."""
    from app.models.document import Document
    from app.models.note import Note

    by_type: dict[str, set[str]] = {}
    for ref_type, ref_id in refs:
        if ref_type in _ITEM_REF_TYPES and ref_id:
            by_type.setdefault(ref_type, set()).add(ref_id)
    out: dict[tuple[str, str], tuple[str, str]] = {}
    for ref_type, ids in by_type.items():
        model = Note if ref_type == "note" else Document
        rows = await db.execute(
            select(model.id, model.title, model.deleted_at).where(model.id.in_(ids))
        )
        for row_id, title, deleted_at in rows.all():
            out[(ref_type, row_id)] = ("trashed" if deleted_at else "live", title or "Untitled")
    return out


async def event_views(db: AsyncSession, events: list[EventInfo]) -> list[dict]:
    """Events plus what the browser needs to render them: the secret's name,
    and for note/document/link rows the state of the item they mention
    (``ref_state``: "live", "trashed" or "deleted") so a row can open it or
    its trash entry. A link row also lists the link's two items
    (``link_items``) while the link exists."""
    from app.models.knowledge import KnowledgeLink

    secrets = await _name_map(db, Secret, (e.secret_id for e in events))
    link_ids = {e.ref_id for e in events if e.ref_type == "link" and e.ref_id}
    links: dict[str, KnowledgeLink] = {}
    if link_ids:
        rows = await db.execute(select(KnowledgeLink).where(KnowledgeLink.id.in_(link_ids)))
        links = {link.id: link for link in rows.scalars().all()}
    refs = [(e.ref_type, e.ref_id) for e in events if e.ref_type and e.ref_id]
    for link in links.values():
        refs += [(link.source_type, link.source_id), (link.target_type, link.target_id)]
    states = await _item_states(db, refs)

    def item(ref_type: str, ref_id: str) -> dict:
        state, title = states.get((ref_type, ref_id), ("deleted", None))
        return {"type": ref_type, "id": ref_id, "title": title, "state": state}

    views = []
    for e in events:
        ref_state: str | None = None
        link_items: list[dict] | None = None
        if e.ref_type in _ITEM_REF_TYPES and e.ref_id:
            ref_state = states.get((e.ref_type, e.ref_id), ("deleted", None))[0]
        elif e.ref_type == "link" and e.ref_id:
            link = links.get(e.ref_id)
            ref_state = "live" if link else "deleted"
            if link:
                link_items = [item(link.source_type, link.source_id), item(link.target_type, link.target_id)]
        views.append(
            {
                **e.__dict__,
                "secret_name": secrets.get(e.secret_id),
                "ref_state": ref_state,
                "link_items": link_items,
            }
        )
    return views


async def recent_agent_use(db: AsyncSession, secret_id: str, *, limit: int = 10) -> list[dict]:
    """The secret's last calls through the broker (design review 7C)."""
    rows = (
        await db.execute(
            select(AgentEvent, AgentSession.client_name)
            .join(AgentSession, AgentSession.id == AgentEvent.session_id)
            .where(AgentEvent.secret_id == secret_id, AgentEvent.type == "http_call")
            .order_by(AgentEvent.seq.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "session_id": event.session_id,
            "client_name": client_name,
            "method": event.method,
            "host": event.host,
            "path": event.path,
            "status_code": event.status_code,
            "outcome": event.outcome,
            "created_at": _aware(event.created_at),
        }
        for event, client_name in rows
    ]


def subscribe():
    """Live bus subscription for the SSE route: an async context manager
    yielding a queue of messages (``None`` = dropped for falling behind)."""
    return bus.subscribe()


# Bus message kind that ends every open SSE stream (never sent to the
# browser): Forge was locked or its master password changed.
AUTH_CHANGED = "auth_changed"


def close_live_streams() -> None:
    """Ends every open Agent Sessions stream; each browser reconnects and is
    authenticated again. Called on lock and password change: lock only
    deletes the browser's cookie copy, so the stream can't tell by itself."""
    bus.publish({"kind": AUTH_CHANGED})
