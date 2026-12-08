"""Agent Sessions broker service (T4).

Each test protects one contract from docs/designs/agent-home-base.md: the
session/grant model, the eng review decisions named in the test, and the
re-run findings. A file-backed SQLite database with the app's pragmas (WAL,
foreign keys) is used so ``BEGIN IMMEDIATE`` and concurrent writers behave as
in production.
"""

from __future__ import annotations

import asyncio
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.core.errors import NotFoundError, UnauthorizedError
from app.models import *  # noqa: F401,F403 (register every table)
from app.models.agent_session import AgentEvent, AgentSession, GrantStatus, SecretGrant
from app.models.base import utcnow
from app.models.mcp_token import McpToken
from app.models.secrets import Secret
from app.schemas.projects import ProjectCreateIn
from app.schemas.secrets import AgentAccessIn, SecretCreateIn, SecretUpdateIn
from app.services.agent_sessions import service as broker
from app.services.mcp import tokens as tokens_service
from app.services.projects import service as projects_service
from app.services.secrets import service as secrets_service
from app.services.secrets.service import InvalidAgentAccessError

KEY = "ghp_" + "x" * 36  # 40 characters, like a GitHub token


@pytest.fixture
async def sm():
    tmp = Path(tempfile.mkdtemp(prefix="forge-agent-sessions-test-"))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp / 'forge.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _project(sm, name="forge") -> str:
    async with sm() as db:
        project, _ = await projects_service.create_project(
            db, ProjectCreateIn(name=name)
        )
        return project.id


async def _bound_token(
    sm, project_id: str, scopes=("forge:read", "forge:secrets")
) -> str:
    async with sm() as db:
        token, _ = await tokens_service.issue(
            db, name="Claude Code", scopes=list(scopes), project_id=project_id
        )
        return token.id


async def _secret(
    sm, project_id: str | None, *, value=KEY, hosts=("api.github.com",), enable=True
) -> str:
    async with sm() as db:
        secret = await secrets_service.create_secret(
            db, SecretCreateIn(name="GITHUB_TOKEN", value=value, project_id=project_id)
        )
        secret_id = secret.id
    if enable:
        async with sm() as db:
            await secrets_service.set_agent_access(
                db,
                secret_id,
                AgentAccessIn(
                    enabled=True, allowed_hosts=list(hosts), auth_style="bearer"
                ),
            )
    return secret_id


async def _setup(sm):
    project_id = await _project(sm)
    token_id = await _bound_token(sm, project_id)
    secret_id = await _secret(sm, project_id)
    return project_id, token_id, secret_id


async def _request(
    sm, token_id, secret_id, method="POST", host="api.github.com", **kwargs
):
    async with sm() as db:
        return await broker.request_grant(
            db, token_id, secret_id=secret_id, method=method, host=host, **kwargs
        )


async def _age_grant(sm, grant_id, minutes):
    async with sm() as db:
        await db.execute(
            update(SecretGrant)
            .where(SecretGrant.id == grant_id)
            .values(requested_at=utcnow() - timedelta(minutes=minutes))
        )
        await db.commit()


# ------------------------------------------------------------------ sessions


async def test_session_is_created_once_per_token_and_reused(sm):
    project_id, token_id, _ = await _setup(sm)
    async with sm() as db:
        first = await broker.ensure_session(db, token_id, client_name="Claude Code")
    async with sm() as db:
        second = await broker.ensure_session(db, token_id)
    assert first.id == second.id
    assert first.project_id == project_id
    assert second.client_name == "Claude Code"


async def test_a_new_session_keeps_the_agent_name_the_token_used_before(sm):
    """After End session, any tool starts the next session; the card and the
    list still name the agent instead of "unknown"."""
    _, token_id, _ = await _setup(sm)
    async with sm() as db:
        first = await broker.ensure_session(db, token_id, client_name="Claude Code")
    async with sm() as db:
        await broker.end_session(db, first.id)
    async with sm() as db:
        await broker.record_tool_event(db, token_id, "search")
    async with sm() as db:
        sessions = await broker.list_sessions(db)
    newest = next(s for s in sessions if s.id != first.id)
    assert newest.client_name == "Claude Code"


async def test_concurrent_first_calls_share_one_session_and_event_seq_has_no_gaps(sm):
    _, token_id, _ = await _setup(sm)

    async def call():
        async with sm() as db:
            return await broker.record_tool_event(db, token_id, "search")

    events = await asyncio.gather(*(call() for _ in range(8)))
    assert len({e.session_id for e in events}) == 1, "D20: one live session per token"
    async with sm() as db:
        seqs = (
            (await db.execute(select(AgentEvent.seq).order_by(AgentEvent.seq)))
            .scalars()
            .all()
        )
    assert seqs == list(range(1, len(seqs) + 1)), (
        "D34: seq is unique and follows commit order"
    )


@pytest.mark.parametrize("problem", ["unbound", "revoked", "missing"])
async def test_only_live_project_bound_tokens_get_a_session(sm, problem):
    project_id = await _project(sm)
    token_id = await _bound_token(sm, project_id)
    async with sm() as db:
        if problem == "unbound":
            await db.execute(
                update(McpToken).where(McpToken.id == token_id).values(project_id=None)
            )
        elif problem == "revoked":
            await db.execute(
                update(McpToken)
                .where(McpToken.id == token_id)
                .values(revoked_at=utcnow())
            )
        await db.commit()
    expected = {
        "unbound": broker.BoundTokenRequiredError,
        "revoked": UnauthorizedError,
        "missing": UnauthorizedError,
    }
    async with sm() as db:
        with pytest.raises(expected[problem]):
            await broker.ensure_session(
                db, "nope" if problem == "missing" else token_id
            )


# -------------------------------------------------------------- grantability


async def test_secrets_outside_the_project_behave_as_not_found(sm):
    _, token_id, _ = await _setup(sm)
    other_project = await _project(sm, "other")
    other_secret = await _secret(sm, other_project)
    unscoped = await _secret(sm, None, enable=False)
    for secret_id in (other_secret, unscoped):
        with pytest.raises(NotFoundError):
            await _request(sm, token_id, secret_id)


async def test_request_refuses_disabled_secrets_and_hosts_off_the_list(sm):
    project_id, token_id, secret_id = await _setup(sm)
    with pytest.raises(broker.HostNotAllowedError):
        await _request(sm, token_id, secret_id, host="evil.example")
    disabled = await _secret(sm, project_id, enable=False)
    with pytest.raises(broker.NotGrantableError):
        await _request(sm, token_id, disabled)


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("API.GitHub.com.", "api.github.com"),
        ("bücher.example", "xn--bcher-kva.example"),
    ],
)
def test_host_normalization(raw, normalized):
    assert broker.normalize_host(raw) == normalized


@pytest.mark.parametrize(
    "raw",
    [
        "api.github.com@evil.example",
        "api.github.com:8443",
        "93.184.216.34",
        "[::1]",
        "https://api.github.com",
        "localhost",
        "",
    ],
)
def test_host_normalization_rejects_anything_but_a_hostname(raw):
    with pytest.raises(broker.InvalidRequestError):
        broker.normalize_host(raw)


async def test_agent_access_needs_a_project_a_long_value_and_valid_auth(sm):
    project_id = await _project(sm)
    unscoped = await _secret(sm, None, enable=False)
    short = await _secret(sm, project_id, value="short-key", enable=False)
    ok = await _secret(sm, project_id, enable=False)
    cases = [
        (
            unscoped,
            AgentAccessIn(
                enabled=True, allowed_hosts=["api.github.com"], auth_style="bearer"
            ),
        ),
        (
            short,
            AgentAccessIn(
                enabled=True, allowed_hosts=["api.github.com"], auth_style="bearer"
            ),
        ),
        (ok, AgentAccessIn(enabled=True, allowed_hosts=[], auth_style="bearer")),
        (
            ok,
            AgentAccessIn(
                enabled=True,
                allowed_hosts=["api.github.com"],
                auth_style="header",
                auth_header="Host",
            ),
        ),
        (
            ok,
            AgentAccessIn(
                enabled=True,
                allowed_hosts=["api.github.com"],
                auth_style="basic",
                basic_role="password",
            ),
        ),
    ]
    for secret_id, data in cases:
        async with sm() as db:
            with pytest.raises(InvalidAgentAccessError):
                await secrets_service.set_agent_access(db, secret_id, data)


@pytest.mark.parametrize(
    "name",
    ["Host", "Cookie", "Proxy-Anything", "X-Forwarded-For", "X-HTTP-Method-Override", "Forwarded"],
)
async def test_a_secret_header_forge_controls_is_refused_when_saved(sm, name):
    """One rule for the header a key is sent under: the agent-access form
    refuses exactly what the transport would refuse at call time, so a saved
    setting never makes every call fail."""
    from app.services.agent_sessions import _http

    project_id = await _project(sm)
    secret_id = await _secret(sm, project_id, enable=False)
    async with sm() as db:
        with pytest.raises(InvalidAgentAccessError):
            await secrets_service.set_agent_access(
                db,
                secret_id,
                AgentAccessIn(
                    enabled=True,
                    allowed_hosts=["api.github.com"],
                    auth_style="header",
                    auth_header=name,
                ),
            )
    with pytest.raises(_http.SecretNotSendableError):
        _http.auth_header(_http.AuthConfig(style="header", header_name=name), KEY)


# ------------------------------------------------------------------- grants


async def test_duplicate_requests_coalesce_and_a_fourth_pending_is_refused(sm):
    _, token_id, secret_id = await _setup(sm)
    first = await _request(sm, token_id, secret_id, method="POST")
    again = await _request(
        sm, token_id, secret_id, method="post", host="API.GITHUB.COM"
    )
    assert again.id == first.id and again.status == "pending"
    await _request(sm, token_id, secret_id, method="GET")
    await _request(sm, token_id, secret_id, method="PATCH")
    with pytest.raises(broker.PendingLimitError):
        await _request(sm, token_id, secret_id, method="DELETE")


async def test_allow_creates_one_grant_per_checked_method_and_scope_is_exact(sm):
    _, token_id, secret_id = await _setup(sm)
    pending = await _request(
        sm, token_id, secret_id, method="POST", extra_methods=["get"]
    )
    assert pending.requested_methods == ("GET",)
    async with sm() as db:
        approved = await broker.approve_grant(
            db, pending.id, methods=["POST", "GET"], duration_minutes=15
        )
    assert {(g.method, g.status) for g in approved} == {
        ("POST", "approved"),
        ("GET", "approved"),
    }
    assert all(
        timedelta(minutes=14) < g.expires_at - utcnow() <= timedelta(minutes=15)
        for g in approved
    )

    # Same scope again: the live grant comes back, no new popup.
    again = await _request(sm, token_id, secret_id, method="GET")
    assert again.status == "approved"
    # Unchecked method stays refused: a DELETE request is a new pending one.
    assert (
        await _request(sm, token_id, secret_id, method="DELETE")
    ).status == "pending"


async def test_unchecking_the_requested_method_denies_it(sm):
    _, token_id, secret_id = await _setup(sm)
    pending = await _request(sm, token_id, secret_id, method="DELETE")
    async with sm() as db:
        approved = await broker.approve_grant(
            db, pending.id, methods=["GET"], duration_minutes=5
        )
    assert [g.method for g in approved] == ["GET"]
    async with sm() as db:
        original = (
            await db.execute(select(SecretGrant).where(SecretGrant.id == pending.id))
        ).scalar_one()
    assert original.status == GrantStatus.denied


async def test_a_decision_on_a_decided_or_expired_request_is_already_decided(sm):
    _, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id)
    async with sm() as db:
        await broker.deny_grant(db, grant.id)
    async with sm() as db:
        with pytest.raises(broker.AlreadyDecidedError) as exc:
            await broker.approve_grant(
                db, grant.id, methods=["POST"], duration_minutes=15
            )
    assert exc.value.current_status == "denied"

    stale = await _request(sm, token_id, secret_id, method="GET")
    await _age_grant(sm, stale.id, 6)
    async with sm() as db:
        with pytest.raises(broker.AlreadyDecidedError) as exc:
            await broker.approve_grant(
                db, stale.id, methods=["GET"], duration_minutes=15
            )
    assert exc.value.current_status == "expired"


async def test_grant_status_wakes_on_a_decision_without_waiting_out_the_timeout(sm):
    _, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id)

    async def approve_soon():
        await asyncio.sleep(0.2)
        async with sm() as db:
            await broker.approve_grant(
                db, grant.id, methods=["POST"], duration_minutes=15
            )

    loop = asyncio.get_running_loop()
    started = loop.time()
    status, _ = await asyncio.gather(
        broker.grant_status(sm, token_id, grant.id, wait_seconds=60), approve_soon()
    )
    assert status.status == "approved"
    assert loop.time() - started < 5, "D4: returns as soon as the grant is decided"


async def test_a_session_has_at_most_4_grant_status_waits_at_once(sm):
    """Each wait is a bus subscriber that every publish loops over (the
    browser's live stream included): an agent can't open them without limit."""
    from app.services.agent_sessions._events import bus

    _, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id)
    baseline = len(bus._subscribers)
    waits = [
        asyncio.create_task(broker.grant_status(sm, token_id, grant.id, wait_seconds=20))
        for _ in range(broker.MAX_WAITS_PER_SESSION)
    ]
    for _ in range(200):
        if sum(broker._waits_in_flight.values()) == broker.MAX_WAITS_PER_SESSION:
            break
        await asyncio.sleep(0.01)
    assert sum(broker._waits_in_flight.values()) == broker.MAX_WAITS_PER_SESSION
    assert len(bus._subscribers) - baseline == broker.MAX_WAITS_PER_SESSION

    subscribe = bus.subscribe
    subscribed: list[int] = []

    def counting_subscribe():
        subscribed.append(1)
        return subscribe()

    bus.subscribe = counting_subscribe
    try:
        with pytest.raises(broker.TooManyWaitsError) as caught:
            await broker.grant_status(sm, token_id, grant.id, wait_seconds=20)
        # A plain status check never waits or subscribes: never limited.
        assert (await broker.grant_status(sm, token_id, grant.id)).status == "pending"
    finally:
        del bus.subscribe
    assert caught.value.code == "too_many_waits" and caught.value.status_code == 429
    assert subscribed == [], "refused before it subscribes"
    assert len(bus._subscribers) - baseline == broker.MAX_WAITS_PER_SESSION

    async with sm() as db:
        await broker.approve_grant(db, grant.id, methods=["POST"], duration_minutes=15)
    assert {w.status for w in await asyncio.gather(*waits)} == {"approved"}
    assert len(bus._subscribers) == baseline and not broker._waits_in_flight
    # A decided grant answers at once, whatever else is waiting.
    assert (await broker.grant_status(sm, token_id, grant.id, wait_seconds=20)).status == "approved"


async def test_a_cancelled_wait_gives_its_slot_back(sm):
    _, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id)
    task = asyncio.create_task(broker.grant_status(sm, token_id, grant.id, wait_seconds=20))
    for _ in range(200):
        if broker._waits_in_flight:
            break
        await asyncio.sleep(0.01)
    assert sum(broker._waits_in_flight.values()) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not broker._waits_in_flight


async def test_grant_status_is_only_visible_to_the_requesting_token(sm):
    project_id, token_id, secret_id = await _setup(sm)
    other_token = await _bound_token(sm, project_id)
    grant = await _request(sm, token_id, secret_id)
    with pytest.raises(NotFoundError):
        await broker.grant_status(sm, other_token, grant.id)


def _count_write_transactions(monkeypatch) -> list[int]:
    opened = [0]
    real = broker.write_transaction

    def counting(db):
        opened[0] += 1
        return real(db)

    monkeypatch.setattr(broker, "write_transaction", counting)
    return opened


async def test_an_idle_sweep_only_reads(sm, monkeypatch):
    """The sweeper runs every 5 seconds: with nothing due it must not take
    SQLite's write lock (BEGIN IMMEDIATE)."""
    _, token_id, secret_id = await _setup(sm)
    live = await _request(sm, token_id, secret_id)
    opened = _count_write_transactions(monkeypatch)
    async with sm() as db:
        assert await broker.expire_due(db) == 0
    assert opened[0] == 0
    await _age_grant(sm, live.id, 10)
    async with sm() as db:
        assert await broker.expire_due(db) == 1
    assert opened[0] == 1


async def test_sweeper_expires_stale_pending_and_lapsed_grants(sm):
    _, token_id, secret_id = await _setup(sm)
    stale = await _request(sm, token_id, secret_id, method="GET")
    live = await _request(sm, token_id, secret_id, method="POST")
    async with sm() as db:
        await broker.approve_grant(db, live.id, methods=["POST"], duration_minutes=5)
        await db.execute(
            update(SecretGrant)
            .where(SecretGrant.id == live.id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await db.commit()
    await _age_grant(sm, stale.id, 6)
    async with sm() as db:
        assert await broker.expire_due(db) == 2
    async with sm() as db:
        statuses = (await db.execute(select(SecretGrant.status))).scalars().all()
        types = (await db.execute(select(AgentEvent.type))).scalars().all()
    assert set(statuses) == {GrantStatus.expired}
    assert types.count("grant_expired") == 2


async def test_pending_queue_is_oldest_first_across_projects_and_skips_stale(sm):
    _, token_a, secret_a = await _setup(sm)
    project_b = await _project(sm, "b")
    token_b = await _bound_token(sm, project_b)
    secret_b = await _secret(sm, project_b)
    first = await _request(sm, token_a, secret_a)
    second = await _request(sm, token_b, secret_b)
    stale = await _request(sm, token_a, secret_a, method="GET")
    await _age_grant(sm, stale.id, 6)
    async with sm() as db:
        queue = await broker.list_pending_grants(db)
    assert [g.id for g in queue] == [first.id, second.id]


# ---------------------------------------------------- stopping an agent (D27)


async def test_deny_and_end_denies_pending_revokes_grants_ends_and_pauses(sm):
    _, token_id, secret_id = await _setup(sm)
    approved = await _request(sm, token_id, secret_id, method="GET")
    async with sm() as db:
        await broker.approve_grant(
            db, approved.id, methods=["GET"], duration_minutes=15
        )
    clicked = await _request(sm, token_id, secret_id, method="POST")
    other = await _request(sm, token_id, secret_id, method="PATCH")

    async with sm() as db:
        ended = await broker.deny_and_end(db, clicked.id)
    assert ended.ended_at is not None
    async with sm() as db:
        by_id = {
            g.id: g.status for g in (await db.execute(select(SecretGrant))).scalars()
        }
        token = (
            await db.execute(select(McpToken).where(McpToken.id == token_id))
        ).scalar_one()
    assert by_id[clicked.id] == by_id[other.id] == GrantStatus.denied
    assert by_id[approved.id] == GrantStatus.revoked
    assert token.paused_at is not None and token.revoked_at is None

    async with sm() as db:
        with pytest.raises(broker.AgentPausedError):
            await broker.ensure_session(db, token_id)
    async with sm() as db:
        await broker.resume_token(db, token_id)
    async with sm() as db:
        fresh = await broker.ensure_session(db, token_id)
    assert fresh.id != ended.id
    async with sm() as db:
        assert await broker.list_session_grants(db, fresh.id) == []


async def test_deny_and_end_still_stops_the_agent_when_the_request_expired(sm):
    """D31: the brake must not depend on the request still being pending."""
    _, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id)
    await _age_grant(sm, grant.id, 6)
    async with sm() as db:
        ended = await broker.deny_and_end(db, grant.id)
    assert ended.ended_at is not None
    async with sm() as db:
        with pytest.raises(broker.AgentPausedError):
            await broker.ensure_session(db, token_id)


async def test_deny_and_end_on_an_old_session_still_ends_the_live_one(sm):
    """Deny & end on a card whose session already ended (decided elsewhere)
    must still stop the agent's current session and revoke its grants."""
    _, token_id, secret_id = await _setup(sm)
    old = await _request(sm, token_id, secret_id, method="GET")
    async with sm() as db:
        await broker.end_session(db, old.session_id)
    new = await _request(sm, token_id, secret_id, method="POST")
    assert new.session_id != old.session_id
    async with sm() as db:
        await broker.approve_grant(db, new.id, methods=["POST"], duration_minutes=60)

    async with sm() as db:
        await broker.deny_and_end(db, old.id)
    async with sm() as db:
        live = (
            await db.execute(
                select(AgentSession).where(AgentSession.id == new.session_id)
            )
        ).scalar_one()
        status = (
            await db.execute(select(SecretGrant.status).where(SecretGrant.id == new.id))
        ).scalar_one()
    assert live.ended_at is not None
    assert status == GrantStatus.revoked

    async with sm() as db:
        await broker.resume_token(db, token_id)
    async with sm() as db:
        fresh = await broker.ensure_session(db, token_id)
    assert fresh.id not in (old.session_id, new.session_id)


@pytest.mark.parametrize("action", ["end_session", "deny_and_end", "agent_access_off"])
async def test_closing_a_lapsed_request_records_it_as_expired(sm, action):
    """A request past its 5-minute TTL that the sweeper hasn't reached yet
    already expired: closing it must not relabel it as a denial."""
    _, token_id, secret_id = await _setup(sm)
    lapsed = await _request(sm, token_id, secret_id, method="GET")
    await _age_grant(sm, lapsed.id, 6)
    pending = await _request(sm, token_id, secret_id, method="POST")

    async with sm() as db:
        if action == "end_session":
            await broker.end_session(db, lapsed.session_id)
        elif action == "deny_and_end":
            await broker.deny_and_end(db, pending.id)
        else:
            await secrets_service.set_agent_access(
                db, secret_id, AgentAccessIn(enabled=False)
            )
    async with sm() as db:
        by_id = {
            g.id: g.status for g in (await db.execute(select(SecretGrant))).scalars()
        }
        types = [
            e.type
            for e in (
                await db.execute(
                    select(AgentEvent).where(AgentEvent.session_id == lapsed.session_id)
                )
            ).scalars()
            if e.grant_id == lapsed.id
        ]
    assert by_id[lapsed.id] == GrantStatus.expired
    assert by_id[pending.id] == GrantStatus.denied
    assert "grant_denied" not in types and "grant_expired" in types
    status = await broker.grant_status(sm, token_id, lapsed.id)
    assert status.status == "expired"


async def test_plain_end_session_never_pauses_the_token(sm):
    _, token_id, _ = await _setup(sm)
    async with sm() as db:
        session = await broker.ensure_session(db, token_id)
    async with sm() as db:
        await broker.end_session(db, session.id)
    async with sm() as db:
        token = (
            await db.execute(select(McpToken).where(McpToken.id == token_id))
        ).scalar_one()
        fresh = await broker.ensure_session(db, token_id)
    assert token.paused_at is None
    assert fresh.id != session.id


# ----------------------------------------------------------------- timeline


async def test_timeline_pages_back_and_catches_up_by_seq(sm):
    _, token_id, _ = await _setup(sm)
    for _ in range(59):
        async with sm() as db:
            await broker.record_tool_event(db, token_id, "search")
    async with sm() as db:
        session = await broker.ensure_session(db, token_id)
        newest = await broker.list_events(db, session.id)
        older = await broker.list_events(db, session.id, before=newest[-1].seq)
        caught_up = await broker.list_events(db, session.id, after=newest[5].seq)
    assert len(newest) == 50 and len(older) == 10  # session_bound + 59 searches
    assert [e.seq for e in newest + older] == sorted(
        (e.seq for e in newest + older), reverse=True
    )
    assert [e.seq for e in caught_up] == [e.seq for e in newest[:5]]


# --------------------------------------------------- lifecycle re-checks (D16)


async def test_moving_or_shortening_a_secret_turns_off_access_and_revokes_grants(sm):
    project_id, token_id, secret_id = await _setup(sm)
    other = await _project(sm, "other")
    short_secret = await _secret(sm, project_id)
    g1 = await _request(sm, token_id, secret_id)
    g2 = await _request(sm, token_id, short_secret)

    async with sm() as db:
        await secrets_service.update_secret(
            db, secret_id, SecretUpdateIn(project_id=other)
        )
    async with sm() as db:
        await secrets_service.update_secret(
            db, short_secret, SecretUpdateIn(value="too-short")
        )
    async with sm() as db:
        secrets = {s.id: s for s in (await db.execute(select(Secret))).scalars()}
        grants = {
            g.id: g.status for g in (await db.execute(select(SecretGrant))).scalars()
        }
    assert (
        not secrets[secret_id].agent_enabled and not secrets[short_secret].agent_enabled
    )
    assert grants[g1.id] == grants[g2.id] == GrantStatus.denied


async def test_a_move_and_its_agent_access_shutoff_commit_together(sm, monkeypatch):
    """D16: a secret is never agent-enabled in its new project, not even
    between two commits. If turning access off fails, the move fails too."""
    project_id, _, secret_id = await _setup(sm)
    other = await _project(sm, "other")

    async def fail(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(broker, "revoke_grants_for_secret", fail)
    async with sm() as db:
        with pytest.raises(RuntimeError):
            await secrets_service.update_secret(
                db, secret_id, SecretUpdateIn(project_id=other, name="RENAMED")
            )
    async with sm() as db:
        secret = (
            await db.execute(select(Secret).where(Secret.id == secret_id))
        ).scalar_one()
    assert (secret.project_id, secret.agent_enabled, secret.name) == (
        project_id,
        True,
        "GITHUB_TOKEN",
    )


async def test_removing_a_host_revokes_only_that_hosts_grants(sm):
    _, token_id, secret_id = await _setup(sm)
    async with sm() as db:
        await secrets_service.set_agent_access(
            db,
            secret_id,
            AgentAccessIn(
                enabled=True,
                allowed_hosts=["api.github.com", "uploads.github.com"],
                auth_style="bearer",
            ),
        )
    keep = await _request(sm, token_id, secret_id, host="api.github.com")
    drop = await _request(sm, token_id, secret_id, host="uploads.github.com")
    async with sm() as db:
        await secrets_service.set_agent_access(
            db,
            secret_id,
            AgentAccessIn(
                enabled=True, allowed_hosts=["api.github.com"], auth_style="bearer"
            ),
        )
    async with sm() as db:
        grants = {
            g.id: g.status for g in (await db.execute(select(SecretGrant))).scalars()
        }
    assert (
        grants[keep.id] == GrantStatus.pending and grants[drop.id] == GrantStatus.denied
    )


async def _approved_and_pending(sm, token_id, secret_id):
    approved = await _request(sm, token_id, secret_id, method="POST")
    async with sm() as db:
        await broker.approve_grant(db, approved.id, methods=["POST"], duration_minutes=60)
    pending = await _request(sm, token_id, secret_id, method="GET")
    return approved.id, pending.id


async def _grant_statuses(sm):
    async with sm() as db:
        return {g.id: g.status for g in (await db.execute(select(SecretGrant))).scalars()}


async def _grant_event_types(sm, grant_id):
    async with sm() as db:
        rows = (
            await db.execute(
                select(AgentEvent).where(AgentEvent.grant_id == grant_id).order_by(AgentEvent.seq)
            )
        ).scalars()
        return [e.type for e in rows]


@pytest.mark.parametrize(
    "access",
    [
        AgentAccessIn(enabled=True, allowed_hosts=["api.github.com"], auth_style="header", auth_header="X-Api-Key"),
        AgentAccessIn(enabled=True, allowed_hosts=["api.github.com"], auth_style="basic", basic_role="username"),
        AgentAccessIn(
            enabled=True,
            allowed_hosts=["api.github.com"],
            auth_style="basic",
            basic_role="password",
            basic_username="octocat",
        ),
    ],
    ids=["style-and-header", "basic-username", "basic-password"],
)
async def test_changing_how_the_key_is_sent_revokes_approved_grants(sm, access):
    """The user approved sending the key one way: a new form needs a fresh
    approval. Pending requests stay for the user to decide under the new
    settings (a denial would tell the agent not to ask again)."""
    _, token_id, secret_id = await _setup(sm)
    approved, pending = await _approved_and_pending(sm, token_id, secret_id)
    async with sm() as db:
        await secrets_service.set_agent_access(db, secret_id, access)
    statuses = await _grant_statuses(sm)
    assert statuses[approved] == GrantStatus.revoked
    assert statuses[pending] == GrantStatus.pending
    assert (await _grant_event_types(sm, approved))[-1] == "grant_revoked"


async def test_changing_only_the_basic_username_or_header_name_revokes_too(sm):
    _, token_id, secret_id = await _setup(sm)
    base = dict(enabled=True, allowed_hosts=["api.github.com"])
    async with sm() as db:
        await secrets_service.set_agent_access(
            db, secret_id, AgentAccessIn(**base, auth_style="header", auth_header="X-Api-Key")
        )
    first, _ = await _approved_and_pending(sm, token_id, secret_id)
    async with sm() as db:
        await secrets_service.set_agent_access(
            db, secret_id, AgentAccessIn(**base, auth_style="header", auth_header="X-Other-Key")
        )
    async with sm() as db:
        await secrets_service.set_agent_access(
            db, secret_id,
            AgentAccessIn(**base, auth_style="basic", basic_role="password", basic_username="octocat"),
        )
    second = await _request(sm, token_id, secret_id, method="PUT")
    async with sm() as db:
        await broker.approve_grant(db, second.id, methods=["PUT"], duration_minutes=60)
    async with sm() as db:
        await secrets_service.set_agent_access(
            db, secret_id,
            AgentAccessIn(**base, auth_style="basic", basic_role="password", basic_username="hubot"),
        )
    statuses = await _grant_statuses(sm)
    assert statuses[first] == statuses[second.id] == GrantStatus.revoked


async def test_saving_the_same_auth_settings_keeps_grants(sm):
    """Adding a host (or re-saving) changes nothing the user approved."""
    _, token_id, secret_id = await _setup(sm)
    approved, pending = await _approved_and_pending(sm, token_id, secret_id)
    async with sm() as db:
        await secrets_service.set_agent_access(
            db,
            secret_id,
            AgentAccessIn(
                enabled=True, allowed_hosts=["api.github.com", "uploads.github.com"], auth_style="bearer"
            ),
        )
    statuses = await _grant_statuses(sm)
    assert (statuses[approved], statuses[pending]) == (GrantStatus.approved, GrantStatus.pending)


async def test_rotating_the_value_revokes_approved_grants_in_the_same_commit(sm):
    """The user approved a specific key; a new one needs a fresh approval.
    Access stays on (the new value is usable), pending requests stay."""
    _, token_id, secret_id = await _setup(sm)
    approved, pending = await _approved_and_pending(sm, token_id, secret_id)
    async with sm() as db:
        await secrets_service.update_secret(db, secret_id, SecretUpdateIn(value="ghp_" + "y" * 36))
    statuses = await _grant_statuses(sm)
    assert statuses[approved] == GrantStatus.revoked
    assert statuses[pending] == GrantStatus.pending
    assert (await _grant_event_types(sm, approved))[-1] == "grant_revoked"
    async with sm() as db:
        secret = (await db.execute(select(Secret).where(Secret.id == secret_id))).scalar_one()
    assert secret.agent_enabled


async def test_saving_the_same_value_or_other_fields_keeps_grants(sm):
    _, token_id, secret_id = await _setup(sm)
    approved, _ = await _approved_and_pending(sm, token_id, secret_id)
    async with sm() as db:
        await secrets_service.update_secret(db, secret_id, SecretUpdateIn(value=KEY, name="RENAMED"))
    assert (await _grant_statuses(sm))[approved] == GrantStatus.approved


async def test_a_rotation_and_its_revocation_commit_together(sm, monkeypatch):
    _, token_id, secret_id = await _setup(sm)
    approved, _ = await _approved_and_pending(sm, token_id, secret_id)

    async def fail(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(broker, "revoke_grants_for_secret", fail)
    async with sm() as db:
        with pytest.raises(RuntimeError):
            await secrets_service.update_secret(db, secret_id, SecretUpdateIn(value="ghp_" + "y" * 36))
    async with sm() as db:
        value = await secrets_service.decrypt_for_broker(db, secret_id)
    assert value == KEY
    assert (await _grant_statuses(sm))[approved] == GrantStatus.approved


async def test_deleting_a_secret_records_the_revocation_and_removes_its_grants(sm):
    _, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id)
    async with sm() as db:
        await secrets_service.delete_secret(db, secret_id)
    async with sm() as db:
        assert (await db.execute(select(SecretGrant))).scalars().all() == []
        events = (
            (
                await db.execute(
                    select(AgentEvent).where(AgentEvent.grant_id == grant.id)
                )
            )
            .scalars()
            .all()
        )
    assert [e.type for e in events] == ["grant_requested", "grant_denied"]


async def test_deleting_a_project_revokes_its_tokens_without_unbinding_them(sm):
    project_id, token_id, secret_id = await _setup(sm)
    await _request(sm, token_id, secret_id)
    async with sm() as db:
        await projects_service.delete_project(db, project_id)
    async with sm() as db:
        token = (
            await db.execute(select(McpToken).where(McpToken.id == token_id))
        ).scalar_one()
        session = (await db.execute(select(AgentSession))).scalar_one()
        secret = (
            await db.execute(select(Secret).where(Secret.id == secret_id))
        ).scalar_one()
    assert token.revoked_at is not None and token.project_id == project_id, (
        "never silently unbound (D16)"
    )
    assert session.ended_at is not None
    assert secret.project_id is None and not secret.agent_enabled


async def test_revoking_a_token_ends_its_session(sm):
    _, token_id, _ = await _setup(sm)
    async with sm() as db:
        session = await broker.ensure_session(db, token_id)
    async with sm() as db:
        await tokens_service.revoke(db, token_id)
    async with sm() as db:
        assert (await broker.get_session(db, session.id)).ended_at is not None


# --------------------------------------------------------------- invariant 1


async def test_no_public_broker_result_contains_the_secret_value(sm):
    _, token_id, secret_id = await _setup(sm)
    results: list[object] = []
    async with sm() as db:
        results.append(await broker.ensure_session(db, token_id))
        results.append(await broker.list_grantable_secrets(db, token_id))
    pending = await _request(sm, token_id, secret_id, reason="open an issue")
    results.append(pending)
    async with sm() as db:
        results.append(
            await broker.approve_grant(
                db, pending.id, methods=["POST"], duration_minutes=15
            )
        )
        results.append(await broker.list_pending_grants(db))
        results.append(await broker.list_events(db, pending.session_id))
    results.append(await broker.grant_status(sm, token_id, pending.id))
    assert all(KEY not in repr(r) for r in results)


# Saving agent access uses the transport's own header check (T5 report: the
# rules used to differ, so a secret could be turned on and then fail every
# call with not_grantable).
@pytest.mark.parametrize(
    ("value", "access"),
    [
        (KEY + " ", AgentAccessIn(enabled=True, allowed_hosts=["api.github.com"], auth_style="bearer")),
        ("ключ-" + KEY, AgentAccessIn(enabled=True, allowed_hosts=["api.github.com"], auth_style="bearer")),
        (
            KEY,
            AgentAccessIn(
                enabled=True, allowed_hosts=["api.github.com"], auth_style="header", auth_header="Proxy-Foo"
            ),
        ),
    ],
    ids=["trailing-space", "non-ascii", "proxy-header-name"],
)
async def test_access_the_transport_would_refuse_cannot_be_turned_on(sm, value, access):
    project_id = await _project(sm)
    secret_id = await _secret(sm, project_id, value=value, enable=False)
    async with sm() as db:
        with pytest.raises(InvalidAgentAccessError) as exc:
            await secrets_service.set_agent_access(db, secret_id, access)
    assert value.strip() not in exc.value.message


async def test_a_new_value_the_transport_would_refuse_turns_access_off(sm):
    project_id, _, secret_id = await _setup(sm)
    async with sm() as db:
        await secrets_service.update_secret(db, secret_id, SecretUpdateIn(value=KEY + "\n"))
    async with sm() as db:
        secret = (await db.execute(select(Secret).where(Secret.id == secret_id))).scalar_one()
    assert not secret.agent_enabled


# ------------------------------------------------------------ backup -------


async def test_backup_keeps_agent_access_settings_but_restores_them_off(sm):
    """A backup carries each secret's agent access (hosts, how the key is
    sent), but not its project, and agent access needs a project: a restore
    brings the settings back turned off, for the user to turn on again."""
    from app.services.settings import backup

    _, _, secret_id = await _setup(sm)
    async with sm() as db:
        await secrets_service.set_agent_access(
            db,
            secret_id,
            AgentAccessIn(
                enabled=True,
                allowed_hosts=["api.github.com", "uploads.github.com"],
                auth_style="header",
                auth_header="X-Api-Key",
            ),
        )
    async with sm() as db:
        bundle = await backup.export_backup(db)
    [exported] = [s for s in bundle["secrets"] if s["id"] == secret_id]
    assert exported["agent_access"]["allowed_hosts"] == [
        "api.github.com",
        "uploads.github.com",
    ]

    async with sm() as db:
        await backup.import_backup(db, bundle)
        await db.commit()
    async with sm() as db:
        restored = (
            await db.execute(select(Secret).where(Secret.id == secret_id))
        ).scalar_one()
    assert restored.agent_enabled is False
    assert (restored.agent_auth_style, restored.agent_auth_header) == (
        "header",
        "X-Api-Key",
    )
    assert broker.allowed_hosts(restored) == ("api.github.com", "uploads.github.com")


# --------------------------------------------------- bus after commit -------


async def test_messages_are_published_only_after_the_commit(sm):
    """A subscriber that reads the database on a message must see the new
    state: nothing is on the bus while the transaction is open, and nothing
    at all if it rolls back."""
    _, token_id, secret_id = await _setup(sm)
    async with broker.subscribe() as queue:
        grant = await _request(sm, token_id, secret_id)
        while not queue.empty():
            queue.get_nowait()

        # Rolled back: the decision's message never goes out.
        async with sm() as db:
            with pytest.raises(RuntimeError):
                async with broker.write_transaction(db) as txn:
                    txn.publish({"kind": "grant", "grant_id": grant.id, "status": "x"})
                    raise RuntimeError("boom")
        assert queue.empty()

        # Committed: published after the commit, and the row is readable then.
        seen_during = []
        async with sm() as db:
            async with broker.write_transaction(db) as txn:
                await broker._close_live_grant(db, txn, await db.get(SecretGrant, grant.id), utcnow())
                seen_during.append(queue.qsize())
        assert seen_during == [0]
        published = [await asyncio.wait_for(queue.get(), 1)]
        while not queue.empty():
            published.append(queue.get_nowait())
        [message] = [m for m in published if m.get("kind") == "grant"]
        assert message["grant_id"] == grant.id and message["status"] == "denied"
        async with sm() as db:
            assert (await db.get(SecretGrant, grant.id)).status == GrantStatus.denied


# ------------------------------------------------------- state matrix -------
# Rows the state-machines review found untested. A "lapsed" request is
# pending past its 5-minute TTL that the sweeper hasn't reached yet.


async def _in_state(sm, state):
    project_id, token_id, secret_id = await _setup(sm)
    grant = await _request(sm, token_id, secret_id, method="POST")
    if state == "approved":
        async with sm() as db:
            await broker.approve_grant(db, grant.id, methods=["POST"], duration_minutes=15)
    elif state == "lapsed":
        await _age_grant(sm, grant.id, 6)
    return project_id, token_id, secret_id, grant


async def _grant_row(sm, grant_id):
    async with sm() as db:
        return await db.get(SecretGrant, grant_id)


@pytest.mark.parametrize(
    ("state", "action", "reported"),
    [
        ("pending", "revoke", "pending"),
        ("lapsed", "approve", "expired"),
        ("lapsed", "deny", "expired"),
        ("lapsed", "revoke", "expired"),
        ("approved", "approve", "approved"),
        ("approved", "deny", "approved"),
    ],
)
async def test_a_decision_on_the_wrong_state_reports_it_and_changes_nothing(
    sm, state, action, reported
):
    _, _, _, grant = await _in_state(sm, state)
    before = await _grant_row(sm, grant.id)
    async with sm() as db:
        with pytest.raises(broker.AlreadyDecidedError) as caught:
            if action == "approve":
                await broker.approve_grant(db, grant.id, methods=["POST"], duration_minutes=5)
            elif action == "deny":
                await broker.deny_grant(db, grant.id)
            else:
                await broker.revoke_grant(db, grant.id)
    assert caught.value.current_status == reported
    after = await _grant_row(sm, grant.id)
    assert (after.status, after.decided_at, after.expires_at) == (
        before.status,
        before.decided_at,
        before.expires_at,
    )
    async with sm() as db:
        assert len((await db.execute(select(SecretGrant))).scalars().all()) == 1


@pytest.mark.parametrize(
    ("state", "action", "expected"),
    [
        ("pending", "end_session", "denied"),
        ("approved", "end_session", "revoked"),
        ("pending", "token_revoked", "denied"),
        ("approved", "token_revoked", "revoked"),
        ("lapsed", "token_revoked", "expired"),
        ("pending", "project_deleted", "denied"),
        ("approved", "project_deleted", "revoked"),
        ("lapsed", "project_deleted", "expired"),
        ("approved", "agent_access_off", "revoked"),
        ("approved", "secret_moved", "revoked"),
        ("lapsed", "secret_moved", "expired"),
    ],
)
async def test_a_lifecycle_change_closes_the_grant_as_its_state_requires(
    sm, state, action, expected
):
    project_id, token_id, secret_id, grant = await _in_state(sm, state)
    async with sm() as db:
        if action == "end_session":
            await broker.end_session(db, grant.session_id)
        elif action == "token_revoked":
            await tokens_service.revoke(db, token_id)
        elif action == "project_deleted":
            await projects_service.delete_project(db, project_id)
        elif action == "agent_access_off":
            await secrets_service.set_agent_access(db, secret_id, AgentAccessIn(enabled=False))
        else:
            other = await _project(sm, "elsewhere")
            await secrets_service.update_secret(db, secret_id, SecretUpdateIn(project_id=other))
    row = await _grant_row(sm, grant.id)
    assert row.status == expected
    async with sm() as db:
        types = [
            e.type
            for e in (await db.execute(select(AgentEvent))).scalars()
            if e.grant_id == grant.id
        ]
        session = await db.get(AgentSession, grant.session_id)
    assert types[-1] == f"grant_{expected}"
    if action in ("end_session", "token_revoked", "project_deleted"):
        assert session.ended_at is not None
    if action == "token_revoked":
        assert session.revoked_at is not None


async def test_deleting_a_secret_records_its_approved_grant_as_revoked(sm):
    _, _, secret_id, grant = await _in_state(sm, "approved")
    async with sm() as db:
        await secrets_service.delete_secret(db, secret_id)
    assert await _grant_row(sm, grant.id) is None
    async with sm() as db:
        types = [
            e.type
            for e in (await db.execute(select(AgentEvent))).scalars()
            if e.grant_id == grant.id
        ]
    assert types[-1] == "grant_revoked"


async def test_ending_an_ended_session_again_records_nothing(sm):
    _, _, _, grant = await _in_state(sm, "pending")
    async with sm() as db:
        await broker.end_session(db, grant.session_id)
    async with broker.subscribe() as queue:
        async with sm() as db:
            await broker.end_session(db, grant.session_id)
        assert queue.empty()
    async with sm() as db:
        ended = [
            e
            for e in (await db.execute(select(AgentEvent))).scalars()
            if e.type == "session_ended"
        ]
    assert len(ended) == 1


async def test_resuming_a_token_that_is_not_paused_does_nothing(sm):
    _, token_id, _, _ = await _in_state(sm, "pending")
    async with broker.subscribe() as queue:
        async with sm() as db:
            await broker.resume_token(db, token_id)
        assert queue.empty()


# Regression: ISSUE-006 — a backup restore deleted grants with no events
# Found by /qa on 2026-12-06
# Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
async def test_a_restore_closes_live_grants_on_the_timeline_first(sm):
    """A restore replaces every secret, and the foreign key deletes their
    grants with them: each live grant must first be closed the normal way
    (event on the timeline, message to open approval cards)."""
    from app.services.settings import backup

    _, _, _, approved = await _in_state(sm, "approved")
    async with sm() as db:
        token_id = (await db.get(AgentSession, approved.session_id)).mcp_token_id
        secret_id = approved.secret_id
    pending = await _request(sm, token_id, secret_id, method="GET")
    async with sm() as db:
        bundle = await backup.export_backup(db)

    async with broker.subscribe() as queue:
        async with sm() as db:
            await backup.import_backup(db, bundle)
        published = []
        while not queue.empty():
            published.append(queue.get_nowait())
    closed = {m["grant_id"]: m["status"] for m in published if m.get("kind") == "grant"}
    assert closed == {approved.id: "revoked", pending.id: "denied"}
    async with sm() as db:
        types = {
            e.grant_id: e.type
            for e in (await db.execute(select(AgentEvent).order_by(AgentEvent.seq))).scalars()
            if e.grant_id in (approved.id, pending.id)
        }
        assert (await db.get(Secret, secret_id)) is not None  # restored
    assert types == {approved.id: "grant_revoked", pending.id: "grant_denied"}
