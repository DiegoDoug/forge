"""Agent Sessions REST + SSE (T8), driven like the product: the browser uses
/api with its session cookie, the agent uses /mcp with a project-bound token.

Every route is browser-session only (Invariant 6: an MCP token can request,
never approve; the bootstrap token can't approve either).
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time

import pytest

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
INITIALIZE = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "t", "version": "1"},
}
KEY = "ghp_" + "k" * 36
BOOTSTRAP = {"Authorization": "Bearer api-test-bootstrap"}


@pytest.fixture(scope="module")
def client():
    from starlette.testclient import TestClient

    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    keys = (
        "FORGE_DATA_DIR",
        "FORGE_MCP_ENABLED",
        "FORGE_MCP_BOOTSTRAP_TOKEN",
        "FORGE_MCP_BOOTSTRAP_ENABLED",
    )
    previous = {k: os.environ.get(k) for k in keys}
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(
        prefix="forge-agent-sessions-api-test-"
    )
    os.environ["FORGE_MCP_ENABLED"] = "true"
    os.environ["FORGE_MCP_BOOTSTRAP_TOKEN"] = "api-test-bootstrap"
    os.environ["FORGE_MCP_BOOTSTRAP_ENABLED"] = "true"

    from app.main import create_app

    # X-Forge-Request: what the app's own API client sends on every request.
    with TestClient(create_app(), headers={"X-Forge-Request": "1"}) as c:
        assert (
            c.post(
                "/api/setup", json={"master_password": "correct horse battery"}
            ).status_code
            == 200
        )
        yield c

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()


def _ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json() if response.content else None


@pytest.fixture
def agent(client):
    """A project, an agent-enabled secret, and a connected project-bound
    agent; returns helpers for its MCP calls."""
    project = _ok(client.post("/api/projects", json={"name": "forge"}), 201)
    secret = _ok(
        client.post(
            "/api/secrets/secrets",
            json={"name": "GITHUB_TOKEN", "value": KEY, "project_id": project["id"]},
        ),
        201,
    )
    _ok(
        client.put(
            f"/api/secrets/secrets/{secret['id']}/agent-access",
            json={
                "enabled": True,
                "allowed_hosts": ["api.github.com"],
                "auth_style": "bearer",
            },
        )
    )
    token = _ok(
        client.post(
            "/api/mcp/tokens",
            json={
                "name": "claude",
                "scopes": ["forge:read", "forge:secrets"],
                "project_id": project["id"],
            },
        ),
        201,
    )
    raw = token["token"]
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {raw}"}
    init = client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INITIALIZE},
        headers=headers,
    )
    headers["mcp-session-id"] = init.headers["mcp-session-id"]

    def tool(name, arguments=None):
        body = client.post(
            "/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            },
            headers=headers,
        ).json()["result"]
        if body.get("isError"):
            return body["content"][0]["text"], True
        structured = body.get("structuredContent")
        if structured is not None:
            return (
                structured["result"] if set(structured) == {"result"} else structured
            ), False
        return json.loads(body["content"][0]["text"]), False

    def request(method="POST", reason="open an issue for the failing test"):
        out, error = tool(
            "forge_request_secret",
            {
                "secret_id": secret["id"],
                "method": method,
                "host": "api.github.com",
                "reason": reason,
                "methods": ["GET"],
            },
        )
        assert not error, out
        return out["grant_id"]

    return {
        "project": project,
        "secret": secret,
        "token": token,
        "raw": raw,
        "tool": tool,
        "request": request,
    }


def test_every_route_needs_the_browser_session(client, agent):
    from starlette.testclient import TestClient

    anonymous = TestClient(client.app, headers={"X-Forge-Request": "1"})  # passes the CSRF guard; no cookie
    grant_id = agent["request"]()
    attempts = [
        ("get", "/api/agent-sessions", None),
        ("get", "/api/agent-sessions/pending-grants", None),
        ("get", "/api/agent-sessions/stream", None),
        (
            "post",
            f"/api/agent-sessions/grants/{grant_id}/approve",
            {"methods": ["POST"], "duration_minutes": 15},
        ),
        ("post", f"/api/agent-sessions/grants/{grant_id}/deny-and-end", None),
        ("post", f"/api/agent-sessions/tokens/{agent['token']['id']}/resume", None),
        (
            "put",
            f"/api/secrets/secrets/{agent['secret']['id']}/agent-access",
            {"enabled": False},
        ),
    ]
    for credentials in ({}, BOOTSTRAP, {"Authorization": f"Bearer {agent['raw']}"}):
        for method, url, body in attempts:
            response = (
                getattr(anonymous, method)(url, json=body, headers=credentials)
                if body
                else getattr(anonymous, method)(url, headers=credentials)
            )
            assert response.status_code == 401, (credentials, url, response.status_code)
    # Nothing was decided by those attempts.
    pending = _ok(client.get("/api/agent-sessions/pending-grants"))
    assert grant_id in {g["id"] for g in pending}


def test_the_approval_card_gets_everything_it_shows(client, agent):
    grant_id = agent["request"]()
    [card] = [
        g
        for g in _ok(client.get("/api/agent-sessions/pending-grants"))
        if g["id"] == grant_id
    ]
    assert card["client_name"] == "unknown" and card["project_name"] == "forge"
    # The name the user gave the token: the agent can't change it, unlike
    # client_name, which forge_start_session overwrites at will.
    assert card["token_name"] == "claude"
    assert card["secret_name"] == "GITHUB_TOKEN"
    assert (card["method"], card["host"], card["requested_methods"]) == (
        "POST",
        "api.github.com",
        ["GET"],
    )
    assert card["reason"] == "open an issue for the failing test"
    assert card["pending_expires_at"] and card["past_sessions_using_secret"] == 0
    assert KEY not in json.dumps(card)


def test_allow_reaches_the_agent_and_a_second_decision_is_409(client, agent):
    grant_id = agent["request"]()
    approved = _ok(
        client.post(
            f"/api/agent-sessions/grants/{grant_id}/approve",
            json={"methods": ["POST", "GET"], "duration_minutes": 15},
        )
    )
    assert {(g["method"], g["status"]) for g in approved} == {
        ("POST", "approved"),
        ("GET", "approved"),
    }
    status, _ = agent["tool"]("forge_grant_status", {"grant_id": grant_id})
    assert status["status"] == "approved"

    again = client.post(f"/api/agent-sessions/grants/{grant_id}/deny")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_decided"
    assert again.json()["error"]["details"] == {"current_status": "approved"}, (
        "the card shows the real state after a lost race"
    )


def test_deny_and_end_pauses_the_agent_until_resumed(client, agent):
    grant_id = agent["request"]()
    ended = _ok(client.post(f"/api/agent-sessions/grants/{grant_id}/deny-and-end"))
    assert ended["live"] is False and ended["token_paused"] is True

    text, error = agent["tool"]("forge_list_grantable_secrets")
    assert error and "[agent_paused]" in text

    sessions = _ok(client.get("/api/agent-sessions"))
    assert ended["id"] in {s["id"] for s in sessions if s["token_paused"]}, (
        "PAUSED group (D33)"
    )

    _ok(client.post(f"/api/agent-sessions/tokens/{agent['token']['id']}/resume"), 204)
    listed, error = agent["tool"]("forge_list_grantable_secrets")
    assert not error and listed[0]["id"] == agent["secret"]["id"]
    tokens = _ok(client.get("/api/mcp/tokens"))
    assert [t["paused_at"] for t in tokens if t["id"] == agent["token"]["id"]] == [None]


def test_a_paused_token_with_two_sessions_lists_its_latest_beyond_limit(client, agent):
    """The sessions list shows one PAUSED entry per paused token: the latest
    session by started_at (frontend groupSessions picks the same one, and
    puts the token's older sessions under Recent). The list adds that
    session even when ``limit`` cuts it, and only that one."""
    first, error = agent["tool"]("forge_start_session", {"client_name": "Claude Code"})
    assert not error, first
    _ok(client.post(f"/api/agent-sessions/{first['session_id']}/end"))
    second, error = agent["tool"]("forge_start_session", {"client_name": "Claude Code"})
    assert not error, second
    assert second["session_id"] != first["session_id"]
    _ok(client.post(f"/api/agent-sessions/grants/{agent['request']()}/deny-and-end"))

    token_id = agent["token"]["id"]
    sessions = [
        s for s in _ok(client.get("/api/agent-sessions")) if s["token_id"] == token_id
    ]
    assert {s["id"] for s in sessions} == {first["session_id"], second["session_id"]}
    assert all(s["token_paused"] for s in sessions)
    latest = max(sessions, key=lambda s: s["started_at"])
    assert latest["id"] == second["session_id"]

    cut = [
        s["id"]
        for s in _ok(client.get("/api/agent-sessions", params={"limit": 1}))
        if s["token_id"] == token_id
    ]
    assert cut == [second["session_id"]], "only the latest session is added beyond limit"
    _ok(client.post(f"/api/agent-sessions/tokens/{token_id}/resume"), 204)


@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_a_form_post_from_another_site_cannot_resume_or_decide(client, agent, site):
    """Security.md (CSRF): these routes take no JSON body, so a plain form
    post (text/plain, no preflight) from another page on the same host, which
    SameSite=Lax lets through, must be refused by Sec-Fetch-Site."""
    grant_id = agent["request"]()
    _ok(client.post(f"/api/agent-sessions/grants/{grant_id}/deny-and-end"))
    token_id = agent["token"]["id"]
    forged = {"Sec-Fetch-Site": site, "Content-Type": "text/plain"}

    for path in (
        f"/api/agent-sessions/tokens/{token_id}/resume",
        f"/api/agent-sessions/grants/{grant_id}/deny",
        f"/api/agent-sessions/grants/{grant_id}/deny-and-end",
        f"/api/agent-sessions/grants/{grant_id}/revoke",
    ):
        response = client.post(path, content=b"x=1", headers=forged)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "cross_site_request"
    tokens = _ok(client.get("/api/mcp/tokens"))
    assert [t["paused_at"] is not None for t in tokens if t["id"] == token_id] == [True]

    # The app's own same-origin requests, and clients that send no
    # Sec-Fetch-Site at all (curl, older browsers) but do send
    # X-Forge-Request, still work.
    _ok(
        client.post(
            f"/api/agent-sessions/tokens/{token_id}/resume",
            headers={"Sec-Fetch-Site": "same-origin"},
        ),
        204,
    )


def test_a_form_post_without_fetch_metadata_is_refused(client, agent):
    """Regression: ISSUE-010 — on Forge's default plain-HTTP LAN deployment
    browsers send no Sec-Fetch-Site, so a same-site form post carried the
    Lax cookie straight through. Found by /gstack-ship's adversarial review on
    2026-12-07. Without X-Forge-Request (or a JSON body) the post is refused."""
    grant_id = agent["request"]()
    _ok(client.post(f"/api/agent-sessions/grants/{grant_id}/deny-and-end"))
    token_id = agent["token"]["id"]
    from starlette.testclient import TestClient

    form_post = TestClient(client.app, cookies=client.cookies)  # no X-Forge-Request
    response = form_post.post(
        f"/api/agent-sessions/tokens/{token_id}/resume", content=b"x=1", headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "cross_site_request"
    tokens = _ok(client.get("/api/mcp/tokens"))
    assert [t["paused_at"] is not None for t in tokens if t["id"] == token_id] == [True]
    # The app's own client (it sends the header) still resumes.
    _ok(client.post(f"/api/agent-sessions/tokens/{token_id}/resume"), 204)


def test_only_a_json_body_stands_in_for_the_forge_request_header(client, agent):
    """The three content types a cross-site form can send without a CORS
    preflight are refused without X-Forge-Request; application/json (which
    needs a preflight) passes."""
    grant_id = agent["request"]()
    _ok(client.post(f"/api/agent-sessions/grants/{grant_id}/deny-and-end"))
    token_id = agent["token"]["id"]
    url = f"/api/agent-sessions/tokens/{token_id}/resume"
    from starlette.testclient import TestClient

    bare = TestClient(client.app, cookies=client.cookies)  # no X-Forge-Request
    for kwargs in ({"data": {"x": "1"}}, {"files": {"f": ("a.txt", b"x")}}):
        response = bare.post(url, **kwargs)
        assert response.status_code == 403, response.text
        assert response.json()["error"]["code"] == "cross_site_request"
    _ok(bare.post(url, json={}), 204)


def test_end_session_does_not_pause(client, agent):
    agent["request"]()
    [live] = [
        s
        for s in _ok(client.get("/api/agent-sessions"))
        if s["token_id"] == agent["token"]["id"] and s["live"]
    ]
    ended = _ok(client.post(f"/api/agent-sessions/{live['id']}/end"))
    assert ended["live"] is False and ended["token_paused"] is False
    _, error = agent["tool"]("forge_list_grantable_secrets")
    assert not error


def test_timeline_pages_back_and_catches_up(client, agent):
    for method in ("POST", "PATCH"):
        agent["request"](method)
    [live] = [
        s
        for s in _ok(client.get("/api/agent-sessions"))
        if s["token_id"] == agent["token"]["id"] and s["live"]
    ]
    newest = _ok(client.get(f"/api/agent-sessions/{live['id']}/events"))
    assert [e["type"] for e in newest] == [
        "grant_requested",
        "grant_requested",
        "session_bound",
    ]
    assert newest[0]["secret_name"] == "GITHUB_TOKEN"
    older = _ok(
        client.get(
            f"/api/agent-sessions/{live['id']}/events",
            params={"before": newest[0]["seq"]},
        )
    )
    assert [e["seq"] for e in older] == [e["seq"] for e in newest[1:]]
    newer = _ok(
        client.get(
            f"/api/agent-sessions/{live['id']}/events",
            params={"after": newest[-1]["seq"]},
        )
    )
    assert [e["seq"] for e in newer] == [e["seq"] for e in newest[:2]]
    both = client.get(
        f"/api/agent-sessions/{live['id']}/events", params={"before": 5, "after": 1}
    )
    assert both.status_code == 400


def test_agent_access_round_trip_and_validation(client, agent):
    url = f"/api/secrets/secrets/{agent['secret']['id']}/agent-access"
    current = _ok(client.get(url))
    assert (
        current["enabled"]
        and current["allowed_hosts"] == ["api.github.com"]
        and current["recent_use"] == []
    )
    bad = client.put(
        url,
        json={"enabled": True, "allowed_hosts": ["10.0.0.1"], "auth_style": "bearer"},
    )
    assert (
        bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_agent_access"
    )
    off = _ok(
        client.put(
            url,
            json={
                "enabled": False,
                "allowed_hosts": ["api.github.com"],
                "auth_style": "bearer",
            },
        )
    )
    assert off["enabled"] is False and off["allowed_hosts"] == ["api.github.com"], (
        "turning off keeps the settings"
    )
    assert current["unavailable_reason"] is None


def test_agent_access_says_why_it_is_unavailable(client):
    """Design review 7C: the Switch is disabled with the reason shown."""
    loose = _ok(
        client.post(
            "/api/secrets/secrets", json={"name": "LOOSE", "value": "x" * 20}
        ),
        201,
    )
    view = _ok(client.get(f"/api/secrets/secrets/{loose['id']}/agent-access"))
    assert "project" in view["unavailable_reason"]
    project = _ok(client.post("/api/projects", json={"name": "short"}), 201)
    short = _ok(
        client.post(
            "/api/secrets/secrets",
            json={"name": "SHORT", "value": "abc", "project_id": project["id"]},
        ),
        201,
    )
    view = _ok(client.get(f"/api/secrets/secrets/{short['id']}/agent-access"))
    assert "16 characters" in view["unavailable_reason"]
    assert "abc" not in view["unavailable_reason"]


def test_an_idle_stream_sends_a_ping_the_page_can_see(client, monkeypatch):
    """Keep-alive comments are invisible to EventSource; the client watchdog
    needs a named event to tell a silent stream from a dead one."""
    from app.api.routes import agent_sessions as routes

    monkeypatch.setattr(routes, "PING_SECONDS", 0.05)
    with _live_stream(client) as (_, stream_lines):
        lines = []
        for line in stream_lines:
            lines.append(line)
            if line == "event: ping":
                break
    assert lines[0] == "event: ready" and "event: ping" in lines


def _drain(lines):
    """Reads the stream until it ends; the helper fails the test after 10s
    if it never does."""
    return list(lines)


def test_the_stream_closes_once_the_browser_session_expires(client, monkeypatch):
    # Auth used to be checked only on connect: an expired session kept
    # receiving grant/session/token ids and states until it disconnected.
    import types

    from app.api.routes import agent_sessions as routes
    from app.core import security

    monkeypatch.setattr(routes, "PING_SECONDS", 0.05)
    with _live_stream(client) as (_, lines):
        assert _next_event(lines)[0] == "ready"
        later = time.time() + 365 * 24 * 3600
        monkeypatch.setattr(security, "time", types.SimpleNamespace(time=lambda: later))
        _drain(lines)  # ends; the helper fails the test if it doesn't within 10s


def test_the_stream_re_checks_auth_while_events_keep_coming(client, agent, monkeypatch):
    # A busy stream never goes silent long enough to ping, so the check
    # can't hang off the ping alone.
    import types

    from app.api.routes import agent_sessions as routes
    from app.core import security

    monkeypatch.setattr(routes, "PING_SECONDS", 30.0)  # no ping in this test
    monkeypatch.setattr(routes, "AUTH_CHECK_SECONDS", 0.0)  # check on every event
    with _live_stream(client) as (_, lines):
        assert _next_event(lines)[0] == "ready"
        later = time.time() + 365 * 24 * 3600
        monkeypatch.setattr(security, "time", types.SimpleNamespace(time=lambda: later))
        agent["request"]()
        rest = _drain(lines)
    assert "event: grant" not in rest and "event: ping" not in rest


def test_locking_forge_closes_open_streams(client):
    # Lock only deletes the browser's cookie copy; the open stream must not
    # outlive it.
    try:
        with _live_stream(client) as (_, lines):
            assert _next_event(lines)[0] == "ready"
            assert client.post("/api/auth/lock").status_code == 200
            rest = _drain(lines)
        assert "event: ping" not in rest
    finally:
        _ok(client.post("/api/auth/unlock", json={"master_password": "correct horse battery"}))


def test_changing_the_master_password_closes_open_streams_at_once(client, monkeypatch):
    # Generated by /gstack-ship test coverage audit.
    # Value: protects=PUT /api/auth/password ends open SSE streams at once (close_live_streams);
    # fails_when=the change-password call site stops closing streams (only the lock test covers
    # the other call site); why_new=test_locking_forge_closes_open_streams covers /auth/lock only;
    # seam=none; no_claim=the per-ping recheck path (pinged out of this test by PING_SECONDS=30)
    from app.api.routes import agent_sessions as routes

    # No ping (and so no auth recheck) within the helper's 10s: only the
    # change-password hook can end this stream in time.
    monkeypatch.setattr(routes, "PING_SECONDS", 30.0)
    new = "a different horse battery"
    try:
        with _live_stream(client) as (_, lines):
            assert _next_event(lines)[0] == "ready"
            _ok(client.put("/api/auth/password", json={"current_password": "correct horse battery", "new_password": new}))
            rest = _drain(lines)  # ends; the helper fails the test if it doesn't within 10s
        assert "event: ping" not in rest
    finally:
        _ok(client.put("/api/auth/password", json={"current_password": new, "new_password": "correct horse battery"}))


def test_the_stream_says_ready_then_carries_grant_events(client, agent):
    with _live_stream(client) as (headers, lines):
        assert headers["content-type"].startswith("text/event-stream")
        assert headers.get("x-accel-buffering") == "no", (
            "nginx must not buffer the stream"
        )
        assert "no-transform" in headers.get("cache-control", ""), (
            "compressing proxies (next start's rewrites) must not buffer the stream"
        )
        assert _next_event(lines)[0] == "ready"
        grant_id = agent["request"]()
        seen = [_next_event(lines) for _ in range(3)]
    grant_events = [data for kind, data in seen if kind == "grant"]
    assert (
        grant_events
        and grant_events[0]["grant_id"] == grant_id
        and grant_events[0]["status"] == "pending"
    )
    assert KEY not in json.dumps(seen)


@contextlib.contextmanager
def _live_stream(client, path="/api/agent-sessions/stream"):
    """Runs the SSE route on the TestClient's own event loop and yields its
    response headers and an iterator over its lines as they are sent.
    TestClient.stream() can't read this route: it waits for the whole
    response, and the stream only ends when the client goes away. Leaving
    the block disconnects the client. Every wait has a timeout, so a broken
    stream fails the test instead of hanging the suite."""
    import queue

    import anyio

    portal = client.portal
    received: queue.Queue = queue.Queue()
    gone = portal.call(anyio.Event)
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), (b"cookie", cookie.encode()), (b"x-forge-request", b"1")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "extensions": {},
        "state": client.app_state.copy(),
    }
    request_sent = False
    pending = b""

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal pending
        if message["type"] == "http.response.start":
            headers = {k.decode().lower(): v.decode() for k, v in message.get("headers", [])}
            received.put(("start", (message["status"], headers)))
        elif message["type"] == "http.response.body":
            pending += message.get("body", b"")
            *complete, pending = pending.split(b"\n")
            for line in complete:
                received.put(("line", line.decode().rstrip("\r")))
            if not message.get("more_body", False):
                received.put(("end", None))

    def lines():
        deadline = time.monotonic() + 10
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError("the stream didn't send what the test waited for within 10s")
            kind, value = received.get(timeout=remaining)
            if kind == "end":
                return
            yield value

    task = portal.start_task_soon(client.app, scope, receive, send)
    try:
        kind, value = received.get(timeout=10)
        assert kind == "start", kind
        status, headers = value
        assert status == 200, status
        yield headers, lines()
    finally:
        portal.call(gone.set)
        task.result(timeout=10)


def _next_event(lines):
    kind, data = None, None
    for line in lines:
        if line.startswith("event: "):
            kind = line.removeprefix("event: ")
        elif line.startswith("data: "):
            data = json.loads(line.removeprefix("data: "))
        elif line == "" and kind:
            return kind, data
    raise AssertionError("stream ended")


def test_startup_migrations_leave_the_app_loggers_enabled(client):
    """alembic's fileConfig used to disable every logger created before the
    startup migrations, silencing forge.errors (unhandled exceptions) and the
    grant sweeper's error log."""
    import logging

    for name in ("forge.errors", "forge.agent_sessions"):
        assert not logging.getLogger(name).disabled, name


# Regression: ISSUE-004 — every project-bound tool call took the write lock
# Found by /qa on 2026-12-06
# Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
def test_back_to_back_read_calls_do_not_take_the_write_lock(client, agent):
    """Before each bound-token call Forge checks the pause and keeps the live
    session's last-seen time. A call right after another one has nothing to
    write: it must not queue behind other writers for BEGIN IMMEDIATE."""
    from sqlalchemy import event

    from app.database.session import get_engine

    project_id = agent["project"]["id"]
    out, error = agent["tool"]("forge_get_project", {"project_id": project_id})
    assert not error, out

    begins = []

    def count(_conn, _cursor, statement, *_args):
        if statement.strip().upper().startswith("BEGIN IMMEDIATE"):
            begins.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        out, error = agent["tool"]("forge_get_project", {"project_id": project_id})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert not error, out
    assert begins == []


def test_a_paused_agent_is_refused_even_right_after_a_call(client, agent):
    """The read-only path still checks the pause on every call."""
    project_id = agent["project"]["id"]
    agent["tool"]("forge_get_project", {"project_id": project_id})
    grant_id = agent["request"]()
    _ok(client.post(f"/api/agent-sessions/grants/{grant_id}/deny-and-end"))
    text, error = agent["tool"]("forge_get_project", {"project_id": project_id})
    assert error and "[agent_paused]" in text
    _ok(client.post(f"/api/agent-sessions/tokens/{agent['token']['id']}/resume"), 204)


# Regression: ISSUE-005 — the session page counted all secrets, not the grantable ones the agent sees
# Found by /qa on 2026-12-06
# Report: .gstack/qa-reports/qa-report-agent-sessions-2026-12-06.md
def test_the_session_context_gives_the_counts_the_agent_gets(client, agent):
    """Design review 4A: the session page's project line and forge_start_session
    report the same grantable secrets / memories / prompts."""
    project_id = agent["project"]["id"]
    _ok(
        client.post(
            "/api/secrets/secrets",
            json={"name": "NOT_FOR_AGENTS", "value": "n" * 40, "project_id": project_id},
        ),
        201,
    )
    _ok(client.post("/api/notes", json={"title": "Decision: x", "content": "y", "project_id": project_id}), 201)
    started, error = agent["tool"]("forge_start_session", {"client_name": "Claude Code"})
    assert not error, started
    context = _ok(client.get(f"/api/agent-sessions/{started['session_id']}/context"))
    assert context == started["counts"]
    assert context["grantable_secrets"] == 1
    listed = {s["name"]: s["agent_enabled"] for s in _ok(client.get(f"/api/secrets/secrets?project_id={project_id}"))}
    assert listed["NOT_FOR_AGENTS"] is False and listed["GITHUB_TOKEN"] is True


def test_session_detail_says_how_long_events_are_kept(client, agent):
    """The timeline's "Older events were removed after N days." line reads
    this (docs/designs/agent-tools-and-retention.md)."""
    from app.core.config import get_settings

    agent["request"]()
    [live] = [
        s
        for s in _ok(client.get("/api/agent-sessions"))
        if s["token_id"] == agent["token"]["id"] and s["live"]
    ]
    detail = _ok(client.get(f"/api/agent-sessions/{live['id']}"))
    assert detail["event_retention_days"] == get_settings().agent_event_retention_days == 90
    # The list doesn't carry it.
    assert all(s.get("event_retention_days") is None for s in _ok(client.get("/api/agent-sessions")))


@pytest.mark.parametrize("days", [7, 0])
def test_session_detail_reports_the_configured_retention(client, agent, monkeypatch, days):
    from app.core.config import get_settings

    agent["request"]()
    [live] = [
        s
        for s in _ok(client.get("/api/agent-sessions"))
        if s["token_id"] == agent["token"]["id"] and s["live"]
    ]
    monkeypatch.setenv("FORGE_AGENT_EVENT_RETENTION_DAYS", str(days))
    get_settings.cache_clear()
    try:
        assert _ok(client.get(f"/api/agent-sessions/{live['id']}"))["event_retention_days"] == days
    finally:
        monkeypatch.delenv("FORGE_AGENT_EVENT_RETENTION_DAYS")
        get_settings.cache_clear()
