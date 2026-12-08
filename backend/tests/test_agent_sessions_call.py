"""``forge_http_call`` end to end through the broker (T5 transport + T6
scrubber + the three-phase orchestration in service.http_call, eng review D5).

Uses T5's local HTTPS twin (a real TLS server on 127.0.0.1 behind a stub
resolver that answers with a public address, so the D19 check runs for real)
and T4's file-backed database fixture. ``_http.send`` is wrapped only to hand
it those test seams; the production call passes none.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import json

import pytest
from sqlalchemy import select, text, update

from app.models.agent_session import AgentEvent, SecretGrant
from app.models.base import utcnow
from app.models.mcp_token import McpToken
from app.schemas.secrets import AgentAccessIn, SecretCreateIn
from app.services.agent_sessions import _http
from app.services.agent_sessions import service as broker
from app.services.secrets import service as secrets_service
from tests.test_agent_sessions_http import (  # noqa: F401 (pytest fixtures)
    HOST,
    PUBLIC_IP,
    SECRET,
    Resolver,
    TwinBackend,
    client_ssl,
    pki,
    start_twin,
)
from tests.test_agent_sessions_service import _bound_token, _project, sm  # noqa: F401 (pytest fixture)

QUERY = "page_token=private-cursor-7"


async def _granted(sm, *, method="POST", approve=True):
    project_id = await _project(sm)
    token_id = await _bound_token(sm, project_id)
    async with sm() as db:
        secret = await secrets_service.create_secret(
            db, SecretCreateIn(name="API_KEY", value=SECRET, project_id=project_id)
        )
        secret_id = secret.id
    async with sm() as db:
        await secrets_service.set_agent_access(
            db,
            secret_id,
            AgentAccessIn(enabled=True, allowed_hosts=[HOST], auth_style="bearer"),
        )
    async with sm() as db:
        grant = await broker.request_grant(
            db, token_id, secret_id=secret_id, method=method, host=HOST
        )
    if approve:
        async with sm() as db:
            await broker.approve_grant(
                db, grant.id, methods=[method], duration_minutes=15
            )
    return token_id, secret_id, grant.id


@pytest.fixture
def route_to(monkeypatch, client_ssl):  # noqa: F811
    """Points the broker's transport at a twin, with short test timeouts."""

    def route(twin, *, total_timeout=5.0):
        backend = TwinBackend(twin.port)
        monkeypatch.setattr(
            broker._http,
            "send",
            functools.partial(
                _http.send,
                resolver=Resolver(PUBLIC_IP),
                network_backend=backend,
                ssl_context=client_ssl,
                connect_timeout=2.0,
                total_timeout=total_timeout,
            ),
        )
        return backend

    return route


def _reply(body: bytes, *, status=b"200 OK", extra=b""):
    async def reply(writer):
        writer.write(
            b"HTTP/1.1 "
            + status
            + b"\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n"
            + extra
            + b"\r\n"
            + body
        )

    return reply


async def _call(sm, token_id, secret_id, *, method="POST", path="/v1/items", body=None):  # noqa: F811
    return await broker.http_call(
        sm,
        token_id,
        secret_id=secret_id,
        method=method,
        url=f"https://{HOST}{path}?{QUERY}",
        body=body,
    )


async def _events(sm, type_="http_call"):  # noqa: F811
    async with sm() as db:
        return (
            (await db.execute(select(AgentEvent).where(AgentEvent.type == type_)))
            .scalars()
            .all()
        )


async def test_the_agent_gets_a_scrubbed_response_and_the_call_is_on_the_timeline(
    sm, start_twin, route_to
):  # noqa: F811
    echoed = json.dumps(
        {"auth": f"Bearer {SECRET}", "b64": base64.b64encode(SECRET.encode()).decode()}
    ).encode()
    twin = await start_twin(
        reply=_reply(
            echoed, extra=b"Set-Cookie: s=1\r\nX-Echo: " + SECRET.encode() + b"\r\n"
        )
    )
    route_to(twin)
    token_id, secret_id, grant_id = await _granted(sm)

    result = await _call(sm, token_id, secret_id, body='{"title": "failing test"}')

    assert twin.requests[0].header("Authorization") == [f"Bearer {SECRET}"]
    assert result.status_code == 200 and result.body_encoding == "utf-8"
    assert json.loads(result.body) == {
        "auth": f"Bearer [REDACTED:{secret_id}]",
        "b64": f"[REDACTED:{secret_id}]",
    }
    assert ("X-Echo", f"[REDACTED:{secret_id}]") in result.headers
    assert not [n for n, _ in result.headers if n.lower() == "set-cookie"]
    assert SECRET not in repr(result)

    [event] = await _events(sm)
    assert (event.method, event.host, event.path, event.status_code, event.outcome) == (
        "POST",
        HOST,
        "/v1/items",
        200,
        "ok",
    )
    assert (event.grant_id, event.secret_id) == (grant_id, secret_id)
    async with sm() as db:
        rows = (await db.execute(text("SELECT * FROM agent_events"))).all()
    dump = repr(rows)
    assert SECRET not in dump and "private-cursor" not in dump, (
        "no key and no query string in the timeline"
    )


async def test_no_database_connection_is_held_during_the_outbound_call(
    sm, start_twin, route_to
):  # noqa: F811
    """D5: SQLite's single writer must not wait on an agent's network call."""
    engine = sm.kw["bind"]
    seen: list[int] = []

    async def reply(writer):
        seen.append(engine.sync_engine.pool.checkedout())
        await _reply(b"ok")(writer)

    twin = await start_twin(reply=reply)
    route_to(twin)
    token_id, secret_id, _ = await _granted(sm)
    await _call(sm, token_id, secret_id)
    assert seen == [0]


@pytest.mark.parametrize(
    ("setup", "error"),
    [
        ("never_asked", broker.GrantRequiredError),
        ("wrong_method", broker.GrantRequiredError),
        ("pending", broker.GrantRequiredError),
        ("denied", broker.GrantDeniedError),
        ("expired", broker.GrantExpiredError),
        ("revoked", broker.GrantExpiredError),
    ],
)
async def test_calls_need_an_approved_unexpired_grant_for_this_exact_scope(
    sm, start_twin, route_to, setup, error
):  # noqa: F811
    twin = await start_twin()
    route_to(twin)
    token_id, secret_id, grant_id = await _granted(
        sm, approve=setup not in ("pending", "denied")
    )
    async with sm() as db:
        if setup == "never_asked":
            await db.execute(update(SecretGrant).values(method="PATCH"))
        elif setup == "denied":
            await broker.deny_grant(db, grant_id)
        elif setup == "expired":
            await db.execute(update(SecretGrant).values(expires_at=utcnow()))
        elif setup == "revoked":
            await broker.revoke_grant(db, grant_id)
        await db.commit()
    method = "GET" if setup == "wrong_method" else "POST"
    with pytest.raises(error):
        await _call(sm, token_id, secret_id, method=method)
    assert twin.requests == [], "nothing is sent without a matching grant"


async def test_a_host_off_the_list_is_refused_before_anything_is_sent(
    sm, start_twin, route_to
):  # noqa: F811
    twin = await start_twin()
    route_to(twin)
    token_id, secret_id, _ = await _granted(sm)
    with pytest.raises(broker.HostNotAllowedError):
        await broker.http_call(
            sm,
            token_id,
            secret_id=secret_id,
            method="POST",
            url="https://evil.example.test/",
        )
    assert twin.requests == []


async def test_access_turned_off_after_approval_stops_the_next_call(
    sm, start_twin, route_to
):  # noqa: F811
    """D16: the call re-checks the secret, not just the grant."""
    twin = await start_twin()
    route_to(twin)
    token_id, secret_id, _ = await _granted(sm)
    async with sm() as db:
        await secrets_service.set_agent_access(
            db, secret_id, AgentAccessIn(enabled=False)
        )
    with pytest.raises(broker.NotGrantableError):
        await _call(sm, token_id, secret_id)


async def test_a_paused_agent_cannot_call(sm, start_twin, route_to):  # noqa: F811
    twin = await start_twin()
    route_to(twin)
    token_id, secret_id, _ = await _granted(sm)
    async with sm() as db:
        await db.execute(update(McpToken).values(paused_at=utcnow()))
        await db.commit()
    with pytest.raises(broker.AgentPausedError):
        await _call(sm, token_id, secret_id)


async def test_a_timeout_is_returned_and_recorded_as_timeout(sm, start_twin, route_to):  # noqa: F811
    """D6: the tool fails with upstream_timeout and the timeline says so."""

    async def hang(writer):
        await asyncio.sleep(30)

    twin = await start_twin(reply=hang)
    route_to(twin, total_timeout=0.5)
    token_id, secret_id, _ = await _granted(sm)
    with pytest.raises(_http.UpstreamTimeoutError):
        await _call(sm, token_id, secret_id)
    [event] = await _events(sm)
    assert (event.outcome, event.status_code, event.path) == (
        "timeout",
        None,
        "/v1/items",
    )


async def test_a_binary_body_comes_back_as_base64(sm, start_twin, route_to):  # noqa: F811
    blob = bytes(range(256))
    twin = await start_twin(
        reply=_reply(blob, extra=b"Content-Type: application/octet-stream\r\n")
    )
    route_to(twin)
    token_id, secret_id, _ = await _granted(sm)
    result = await _call(sm, token_id, secret_id)
    assert result.body_encoding == "base64" and base64.b64decode(result.body) == blob


# ------------------------------------------------ phase 3 always records --


def _stub_send(monkeypatch, *, block=None, status=200, body=b'{"ok": true}'):
    """Replaces the transport: returns a canned reply, or waits on ``block``
    after the request would have gone out."""
    sent = asyncio.Event()

    async def send(**_kwargs):
        sent.set()
        if block is not None:
            await block.wait()
        return _http.RawResponse(
            status_code=status, headers=(), body=body, duration_ms=3, path="/v1/items"
        )

    monkeypatch.setattr(broker._http, "send", send)
    return sent


async def test_a_call_cancelled_after_sending_is_still_on_the_timeline(sm, monkeypatch):  # noqa: F811
    """An MCP client can cancel a tool call (notifications/cancelled) once the
    key-bearing request is out: the timeline must still show it."""
    import anyio

    sent = _stub_send(monkeypatch, block=asyncio.Event())
    token_id, secret_id, _ = await _granted(sm)

    with anyio.CancelScope() as scope:

        async def cancel_once_sent():
            await sent.wait()
            scope.cancel()

        canceller = asyncio.create_task(cancel_once_sent())
        await _call(sm, token_id, secret_id)
    await canceller
    assert scope.cancelled_caught
    [event] = await _events(sm)
    assert event.outcome == "cancelled"


async def test_a_crash_after_sending_is_recorded_as_error_not_ok(sm, monkeypatch):  # noqa: F811
    _stub_send(monkeypatch)
    token_id, secret_id, _ = await _granted(sm)

    def boom(*_args, **_kwargs):
        raise RuntimeError("scrubber bug")

    monkeypatch.setattr(broker._scrub, "scrub", boom)
    with pytest.raises(RuntimeError):
        await _call(sm, token_id, secret_id)
    [event] = await _events(sm)
    assert (event.outcome, event.status_code) == ("error", 200)


async def test_a_failed_timeline_write_does_not_hide_a_successful_call(sm, monkeypatch):  # noqa: F811
    """The upstream request already ran: reporting a failure would invite the
    agent to repeat a POST that succeeded."""
    _stub_send(monkeypatch)
    token_id, secret_id, _ = await _granted(sm)
    real_add_event = broker.add_event

    async def failing_add_event(db, txn, session_id, type_, **kwargs):
        if type_ == "http_call":
            raise RuntimeError("database is locked")
        return await real_add_event(db, txn, session_id, type_, **kwargs)

    monkeypatch.setattr(broker, "add_event", failing_add_event)
    result = await _call(sm, token_id, secret_id)
    assert result.status_code == 200 and result.body == '{"ok": true}'


# ------------------------------------- sent, but the reply was unreadable --


def _bomb() -> bytes:
    import zlib

    packer = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    return packer.compress(b"\0" * (11 * 1024 * 1024)) + packer.flush()


@pytest.mark.parametrize(
    ("encoding", "body", "cause"),
    [
        ("zstd", b"\x28\xb5\x2f\xfd", "unsupported_encoding"),
        ("gzip", b"\x1f\x8b not really gzip", "upstream_error"),
        ("gzip", None, "response_too_large"),
    ],
    ids=["unknown-encoding", "corrupt-gzip", "over-10-mib-decoded"],
)
async def test_an_unreadable_reply_tells_the_agent_the_request_was_sent(
    sm, monkeypatch, encoding, body, cause
):  # noqa: F811
    """The POST already ran upstream: a bare decode error would invite the
    agent to repeat it. The agent learns it was sent, and the status; the
    timeline keeps the specific cause."""
    body = _bomb() if body is None else body

    async def send(**_kwargs):
        return _http.RawResponse(
            status_code=201,
            headers=(("Content-Encoding", encoding), ("X-Echo", SECRET)),
            body=body,
            duration_ms=3,
            path="/v1/items",
        )

    monkeypatch.setattr(broker._http, "send", send)
    token_id, secret_id, _ = await _granted(sm)
    with pytest.raises(broker.ResponseUnreadableError) as caught:
        await _call(sm, token_id, secret_id)
    error = caught.value
    assert error.code == "response_unreadable"
    assert "was sent" in error.message and "HTTP 201" in error.message
    assert SECRET not in error.message and QUERY not in error.message
    assert error.details == {"sent": True, "upstream_status": 201, "cause": cause}
    assert error.__cause__ is None and error.__context__ is None
    [event] = await _events(sm)
    assert (event.outcome, event.status_code) == (cause, 201)


async def _status_then_stall(writer):
    writer.write(b"HTTP/1.1 202 Accepted\r\nContent-Length: 100\r\n\r\npartial")
    await writer.drain()
    await asyncio.sleep(30)


async def _status_then_11_mib(writer):
    writer.write(b"HTTP/1.1 201 Created\r\nConnection: close\r\n\r\n")
    for _ in range(11):
        writer.write(b"x" * (1024 * 1024))
        await writer.drain()


async def _declared_11_mib(writer):
    writer.write(b"HTTP/1.1 201 Created\r\nContent-Length: " + str(11 * 1024 * 1024).encode() + b"\r\n\r\n")


@pytest.mark.parametrize(
    ("reply", "status", "cause", "outcome"),
    [
        (_status_then_stall, 202, "upstream_timeout", "timeout"),
        (_status_then_11_mib, 201, "response_too_large", "response_too_large"),
        (_declared_11_mib, 201, "response_too_large", "response_too_large"),
    ],
    ids=["timeout-mid-body", "over-10-mib-streaming", "declared-over-10-mib"],
)
async def test_a_transport_failure_after_the_status_line_says_sent(
    sm, start_twin, route_to, reply, status, cause, outcome
):  # noqa: F811
    """The status line arrived, so the request ran upstream: the agent hears
    it was sent and the status, and the timeline records the status."""
    twin = await start_twin(reply=reply)
    route_to(twin, total_timeout=1.0)
    token_id, secret_id, _ = await _granted(sm)
    with pytest.raises(broker.ResponseUnreadableError) as caught:
        await _call(sm, token_id, secret_id)
    error = caught.value
    assert error.code == "response_unreadable"
    assert "was sent" in error.message and f"HTTP {status}" in error.message
    assert SECRET not in error.message and QUERY not in error.message
    assert error.details == {"sent": True, "upstream_status": status, "cause": cause}
    assert error.__cause__ is None and error.__context__ is None
    [event] = await _events(sm)
    assert (event.outcome, event.status_code) == (outcome, status)


async def test_a_timeout_before_the_status_line_stays_a_plain_timeout(sm, start_twin, route_to):  # noqa: F811
    """No status line: Forge can't tell whether it ran, so no "sent" claim."""

    async def hang(writer):
        await asyncio.sleep(30)

    twin = await start_twin(reply=hang)
    route_to(twin, total_timeout=0.5)
    token_id, secret_id, _ = await _granted(sm)
    with pytest.raises(_http.UpstreamTimeoutError) as caught:
        await _call(sm, token_id, secret_id)
    assert not isinstance(caught.value, broker.ResponseUnreadableError)


# ----------------------------------------------- concurrent call limit ------


async def _hold_calls(sm, monkeypatch, n):  # noqa: F811
    """Starts n calls that stay in flight until the returned event is set."""
    release = asyncio.Event()
    _stub_send(monkeypatch, block=release)
    token_id, secret_id, _ = await _granted(sm)
    tasks = [asyncio.create_task(_call(sm, token_id, secret_id)) for _ in range(n)]
    for _ in range(200):
        if broker._calls_in_flight() == n:
            break
        await asyncio.sleep(0.01)
    assert broker._calls_in_flight() == n
    return token_id, secret_id, release, tasks


async def test_a_session_runs_at_most_4_calls_at_once(sm, monkeypatch):  # noqa: F811
    """D11 bounds one call's memory; this bounds how many run together."""
    token_id, secret_id, release, tasks = await _hold_calls(
        sm, monkeypatch, broker.MAX_CALLS_PER_SESSION
    )
    with pytest.raises(broker.TooManyCallsError) as caught:
        await _call(sm, token_id, secret_id)
    assert caught.value.code == "busy"
    release.set()
    await asyncio.gather(*tasks)
    assert broker._calls_in_flight() == 0
    result = await _call(sm, token_id, secret_id)  # a slot is free again
    assert result.status_code == 200
    # Refused calls never reached the network, so they aren't on the timeline.
    assert len(await _events(sm)) == broker.MAX_CALLS_PER_SESSION + 1


async def test_a_busy_session_is_refused_before_any_write_or_decrypt(sm, monkeypatch):  # noqa: F811
    """A call that will be refused as busy must not queue for the write lock
    or decrypt the key first."""
    token_id, secret_id, release, tasks = await _hold_calls(
        sm, monkeypatch, broker.MAX_CALLS_PER_SESSION
    )
    work: list[str] = []
    real_plan, real_decrypt = broker._plan_call, broker.decrypt_for_broker

    async def plan(*args, **kwargs):
        work.append("plan")
        return await real_plan(*args, **kwargs)

    async def decrypt(*args, **kwargs):
        work.append("decrypt")
        return await real_decrypt(*args, **kwargs)

    monkeypatch.setattr(broker, "_plan_call", plan)
    monkeypatch.setattr(broker, "decrypt_for_broker", decrypt)
    with pytest.raises(broker.TooManyCallsError):
        await _call(sm, token_id, secret_id)
    monkeypatch.setattr(broker, "MAX_CALLS_PER_SESSION", 100)
    monkeypatch.setattr(broker, "MAX_CALLS_TOTAL", broker._calls_in_flight())
    with pytest.raises(broker.TooManyCallsError):
        await _call(sm, token_id, secret_id)
    assert work == []
    release.set()
    await asyncio.gather(*tasks)


async def test_forge_runs_at_most_16_calls_at_once(sm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(broker, "MAX_CALLS_PER_SESSION", 100)
    monkeypatch.setattr(broker, "MAX_CALLS_TOTAL", 3)
    token_id, secret_id, release, tasks = await _hold_calls(sm, monkeypatch, 3)
    with pytest.raises(broker.TooManyCallsError):
        await _call(sm, token_id, secret_id)
    release.set()
    await asyncio.gather(*tasks)
    assert broker.MAX_CALLS_TOTAL == 3 and broker._calls_in_flight() == 0
