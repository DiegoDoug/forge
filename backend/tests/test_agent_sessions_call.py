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
