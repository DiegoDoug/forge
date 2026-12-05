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
import json
import logging
import re
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from typing import Any

from fastapi import status
from sqlalchemy import func, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.errors import AppError, ForbiddenError, NotFoundError, UnauthorizedError
from app.models.agent_session import AgentEvent, AgentSession, GrantStatus, SecretGrant
from app.models.base import utcnow
from app.models.mcp_token import McpToken
from app.models.secrets import Secret
from app.services.secrets.service import decrypt_for_broker

from ._events import Message, bus, wait_for_grant_change

logger = logging.getLogger("forge.agent_sessions")

PENDING_TTL = timedelta(minutes=5)
MAX_PENDING_PER_SESSION = 3
GRANT_DURATIONS_MINUTES = (5, 15, 60)
MAX_WAIT_SECONDS = 20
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


class HostNotAllowedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            "This host is not on the secret's allowed hosts",
            status_code=status.HTTP_403_FORBIDDEN,
            code="host_not_allowed",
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


class AlreadyDecidedError(AppError):
    """A decision lost a race (another tab, the session page, the sweeper)."""

    def __init__(self, current_status: str) -> None:
        super().__init__(
            f"This request was already {current_status}",
            status_code=status.HTTP_409_CONFLICT,
            code="already_decided",
        )
        self.current_status = current_status


class InvalidRequestError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message, status_code=status.HTTP_400_BAD_REQUEST, code="invalid_request"
        )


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


def _effective_status(grant: SecretGrant, now: datetime) -> GrantStatus:
    """Status as of ``now``, so correctness never waits for the sweeper (D20)."""
    if (
        grant.status == GrantStatus.pending
        and _aware(grant.requested_at) + PENDING_TTL <= now
    ):
        return GrantStatus.expired
    if grant.status == GrantStatus.approved and (
        grant.expires_at is None or _aware(grant.expires_at) <= now
    ):
        return GrantStatus.expired
    return GrantStatus(grant.status)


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
    )


def normalize_host(raw: str) -> str:
    """One normalization for allowed hosts and request hosts (eng review D8):
    lowercase, one trailing dot stripped, IDNA-encoded. Rejects anything that
    is not a bare DNS name: ports, userinfo, paths, IP literals."""
    host = (raw or "").strip()
    if (
        not host
        or any(c in host for c in "/:@?#[]\\ \t")
        or any(ord(c) < 0x21 for c in host)
    ):
        raise InvalidRequestError("Host must be a bare hostname such as api.github.com")
    host = host.removesuffix(".")
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        raise InvalidRequestError(
            "IP addresses are not allowed; use the API's hostname"
        )
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise InvalidRequestError("Host is not a valid hostname") from None
    labels = host.split(".")
    if (
        len(labels) < 2
        or any(not label or len(label) > 63 for label in labels)
        or len(host) > 253
    ):
        raise InvalidRequestError("Host is not a valid hostname")
    if not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) for label in labels
    ):
        raise InvalidRequestError("Host is not a valid hostname")
    return host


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
    immediate lock is what makes ``seq`` follow commit order (D34)."""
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


async def record_tool_event(
    db: AsyncSession,
    token_id: str,
    type_: str,
    *,
    ref_type: str | None = None,
    ref_id: str | None = None,
) -> EventInfo:
    """Timeline row for an existing tool used by a project-bound token
    (memory_written, prompt_fetched, search)."""
    async with write_transaction(db) as txn:
        row = await _ensure_session_in_txn(db, txn, token_id)
        event = await add_event(
            db, txn, row.id, type_, ref_type=ref_type, ref_id=ref_id
        )
    return _event_info(event)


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
        new_status = (
            GrantStatus.denied
            if grant.status == GrantStatus.pending
            else GrantStatus.revoked
        )
        grant.status = new_status
        grant.decided_at = now
        db.add(grant)
        await add_event(
            db,
            txn,
            row.id,
            f"grant_{new_status.value}",
            grant_id=grant.id,
            secret_id=grant.secret_id,
        )
        _grant_message(txn, grant, new_status)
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
            if allowed_hosts(s) and s.agent_auth_style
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
    the bus for a decision with **no database session open** (D4)."""
    wait = max(0.0, min(float(wait_seconds or 0), MAX_WAIT_SECONDS))
    async with (
        bus.subscribe() as queue
    ):  # before the read, so no decision slips between
        async with sessionmaker() as db:
            info = _grant_info(await _grant_for_token(db, token_id, grant_id))
        if info.status != GrantStatus.pending.value or wait == 0:
            return info
        await wait_for_grant_change(queue, {grant_id}, wait)
    async with sessionmaker() as db:
        return _grant_info(await _grant_for_token(db, token_id, grant_id))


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
    session, ends it, revokes its grants and pauses the token, in one
    transaction. Only the denials depend on a request still being pending; the
    stop always happens, even on an expired card."""
    async with write_transaction(db) as txn:
        grant = await _load_grant(db, grant_id)
        session_row = (
            await db.execute(
                select(AgentSession).where(AgentSession.id == grant.session_id)
            )
        ).scalar_one()
        await _end_session_in_txn(db, txn, session_row)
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
) -> int:
    """For callers inside ``write_transaction``: the secret was deleted, moved,
    turned off or shortened (D16). Pending requests are denied, approved
    grants revoked."""
    now = utcnow()
    rows = (
        (
            await db.execute(
                select(SecretGrant).where(
                    SecretGrant.secret_id == secret_id,
                    SecretGrant.status.in_(_LIVE_GRANT_STATES),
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
        new_status = (
            GrantStatus.denied
            if grant.status == GrantStatus.pending
            else GrantStatus.revoked
        )
        grant.status = new_status
        grant.decided_at = now
        db.add(grant)
        await add_event(
            db,
            txn,
            grant.session_id,
            f"grant_{new_status.value}",
            grant_id=grant.id,
            secret_id=secret_id,
        )
        _grant_message(txn, grant, new_status)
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
    the lifespan sweeper; reads never depend on it."""
    now = utcnow()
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


async def run_expiry_sweeper(
    sessionmaker: Callable[[], AsyncSession],
    *,
    interval_seconds: float = SWEEP_INTERVAL_SECONDS,
) -> None:
    """Lifespan task (D20): expire due grants every few seconds so the UI and
    timeline see expiry without anyone asking. Errors are logged and the loop
    keeps going; cancellation stops it."""
    while True:
        try:
            async with sessionmaker() as db:
                await expire_due(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Agent grant expiry sweep failed")
        await asyncio.sleep(interval_seconds)
