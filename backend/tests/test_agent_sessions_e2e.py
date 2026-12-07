"""Headless end-to-end test of Agent Sessions v1 (T10).

One agent's whole journey through the real app: the browser (REST, session
cookie) and the agent (MCP over Streamable HTTP, project-bound token) share
one in-process app and event loop, and forge_http_call reaches T5's local
HTTPS twin, a real TLS server, through a stub resolver that answers with a
public address, so the SSRF check runs for real. The only seams are the
transport's resolver, network backend and CA (see route_to).

Covers: start session -> list grantable secrets -> request -> the browser
sees it in the queue -> the agent waits while the browser approves two
methods -> calls with the key attached by Forge and redacted from the reply
-> a method it wasn't granted is refused -> the timeline shows it all ->
"Deny & end session" pauses the agent -> Resume -> a new session with the
same name. Throughout: the key never appears in a tool result, a REST
response, a bus message or a log line.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import tempfile
import time

import httpx

from app.services.agent_sessions import service as broker
from tests.test_agent_sessions_call import route_to  # noqa: F401 (pytest fixture)
from tests.test_agent_sessions_http import (  # noqa: F401 (pytest fixtures)
    HOST,
    SECRET,
    client_ssl,
    pki,
    start_twin,
)

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1"}}
ENV_KEYS = ("FORGE_DATA_DIR", "FORGE_MCP_ENABLED", "FORGE_MCP_BOOTSTRAP_ENABLED")


@contextlib.asynccontextmanager
async def running_forge():
    """The real app (lifespan included: migrations, MCP session manager,
    expiry sweeper) behind an in-process client with a browser session.
    A context manager, not a fixture, so the lifespan's task group is
    entered and exited in the same task."""
    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker
    from app.main import create_app

    previous = {k: os.environ.get(k) for k in ENV_KEYS}
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-agent-e2e-")
    os.environ["FORGE_MCP_ENABLED"] = "true"
    os.environ["FORGE_MCP_BOOTSTRAP_ENABLED"] = "false"

    try:
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://forge.test", headers={"X-Forge-Request": "1"}
            ) as client:
                setup = await client.post("/api/setup", json={"master_password": "correct horse battery"})
                assert setup.status_code == 200, setup.text
                yield client
    finally:
        _restore(previous)


def _restore(previous: dict) -> None:
    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()


def _ok(response, status=200):
    assert response.status_code == status, response.text
    assert SECRET not in response.text, "a REST response carried the key"
    return response.json() if response.content else None


class Agent:
    """An MCP client holding a project-bound token."""

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self.client = client
        self.headers = {**MCP_HEADERS, "Authorization": f"Bearer {token}"}
        self.results: list[str] = []

    async def connect(self) -> None:
        init = await self.client.post(
            "/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INITIALIZE}, headers=self.headers
        )
        assert init.status_code == 200, init.text
        self.headers["mcp-session-id"] = init.headers["mcp-session-id"]

    async def tool(self, name: str, arguments: dict | None = None):
        """Returns (result, is_error)."""
        response = await self.client.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}},
            headers=self.headers,
        )
        self.results.append(response.text)
        body = response.json()["result"]
        if body.get("isError"):
            return body["content"][0]["text"], True
        structured = body.get("structuredContent")
        if structured is not None:
            return (structured["result"] if set(structured) == {"result"} else structured), False
        return json.loads(body["content"][0]["text"]), False


def _echo_key_reply(writer):
    """An API that reflects the credential it received, as debug endpoints do."""
    body = json.dumps({"id": 42, "seen_auth": f"Bearer {SECRET}"}).encode()

    async def reply(w):
        w.write(
            b"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\nSet-Cookie: s=1\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n"
            + body
        )

    return reply(writer)


async def test_an_agent_asks_waits_calls_and_is_stopped(start_twin, route_to, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    async with running_forge() as browser:
        await _journey(browser, start_twin, route_to)
    assert SECRET not in caplog.text, "a log line carried the key"


async def _journey(browser, start_twin, route_to):  # noqa: F811

    # The user sets things up in the browser.
    project = _ok(await browser.post("/api/projects", json={"name": "forge"}), 201)
    secret = _ok(
        await browser.post(
            "/api/secrets/secrets",
            json={"name": "API_KEY", "type": "api_key", "value": SECRET, "project_id": project["id"]},
        ),
        201,
    )
    access = _ok(
        await browser.put(
            f"/api/secrets/secrets/{secret['id']}/agent-access",
            json={"enabled": True, "allowed_hosts": [HOST], "auth_style": "bearer"},
        )
    )
    assert access["enabled"] and access["unavailable_reason"] is None
    token = _ok(
        await browser.post(
            "/api/mcp/tokens",
            json={"name": "laptop", "scopes": ["forge:read", "forge:secrets"], "project_id": project["id"]},
        ),
        201,
    )

    bus_messages: list[dict] = []

    async def listen():
        async with broker.subscribe() as queue:
            while True:
                message = await queue.get()
                if message is None:
                    return
                bus_messages.append(message)

    listener = asyncio.create_task(listen())
    await asyncio.sleep(0)
    try:
        await _agent_flow(browser, start_twin, route_to, secret, token, bus_messages)
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener
    kinds = {m["kind"] for m in bus_messages}
    assert {"event", "grant", "session", "token"} <= kinds, kinds
    assert SECRET not in json.dumps(bus_messages), "a bus message carried the key"


async def _agent_flow(browser, start_twin, route_to, secret, token, bus_messages):  # noqa: F811

    # The agent connects and looks around.
    agent = Agent(browser, token["token"])
    await agent.connect()
    started, error = await agent.tool("forge_start_session", {"client_name": "Claude Code"})
    assert not error, started
    started = json.loads(started) if isinstance(started, str) else started
    session_id = started["session_id"]
    assert started["counts"]["grantable_secrets"] == 1
    grantable, error = await agent.tool("forge_list_grantable_secrets")
    assert not error and [s["id"] for s in grantable] == [secret["id"]]

    # It asks; the request reaches the browser's queue with its reason.
    requested, error = await agent.tool(
        "forge_request_secret",
        {"secret_id": secret["id"], "method": "POST", "host": HOST, "reason": "create the item", "methods": ["GET"]},
    )
    assert not error and requested["status"] == "pending", requested
    queue = _ok(await browser.get("/api/agent-sessions/pending-grants"))
    assert [g["id"] for g in queue] == [requested["grant_id"]]
    assert queue[0]["client_name"] == "Claude Code" and queue[0]["reason"] == "create the item"
    assert queue[0]["requested_methods"] == ["GET"]

    # The agent waits while the user allows POST and GET for 15 minutes.
    async def approve_soon():
        await asyncio.sleep(0.3)
        return _ok(
            await browser.post(
                f"/api/agent-sessions/grants/{requested['grant_id']}/approve",
                json={"methods": ["POST", "GET"], "duration_minutes": 15},
            )
        )

    began = time.monotonic()
    (status, error), approved = await asyncio.gather(
        agent.tool("forge_grant_status", {"grant_id": requested["grant_id"], "wait_seconds": 20}), approve_soon()
    )
    assert not error and status["status"] == "approved", status
    assert time.monotonic() - began < 10, "the wait returns as soon as the user decides"
    assert sorted(g["method"] for g in approved) == ["GET", "POST"]
    assert _ok(await browser.get("/api/agent-sessions/pending-grants")) == []

    # The call goes out with the key attached by Forge and comes back redacted.
    twin = await start_twin(reply=_echo_key_reply)
    route_to(twin)
    result, error = await agent.tool(
        "forge_http_call",
        {"secret_id": secret["id"], "method": "POST", "url": f"https://{HOST}/v1/items", "body": '{"name":"x"}'},
    )
    assert not error, result
    assert result["status"] == 201
    assert SECRET not in json.dumps(result) and f"[REDACTED:{secret['id']}]" in result["body"]
    assert "set-cookie" not in {k.lower() for k, _ in result["headers"]}
    sent = {k.lower(): v for k, v in twin.requests[-1].headers}
    assert sent["authorization"] == f"Bearer {SECRET}" and sent["host"] == HOST
    assert twin.requests[-1].method == "POST", "a JSON-looking body string goes through as a string"

    got, error = await agent.tool(
        "forge_http_call", {"secret_id": secret["id"], "method": "GET", "url": f"https://{HOST}/v1/items/42"}
    )
    assert not error and got["status"] == 201
    refused, error = await agent.tool(
        "forge_http_call", {"secret_id": secret["id"], "method": "DELETE", "url": f"https://{HOST}/v1/items/42"}
    )
    assert error and "[grant_required]" in refused
    assert len(twin.requests) == 2, "a refused call sends nothing"

    # The timeline shows the journey, newest first, and never the key.
    events = _ok(await browser.get(f"/api/agent-sessions/{session_id}/events"))
    types = [e["type"] for e in reversed(events)]
    assert types[:2] == ["session_bound", "grant_requested"]
    assert types.count("grant_approved") == 2
    assert types.count("http_call") == 2, "calls refused before anything is sent aren't calls"
    calls = [e for e in events if e["type"] == "http_call"]
    assert {(e["method"], e["status_code"]) for e in calls} >= {("POST", 201), ("GET", 201)}
    grants = _ok(await browser.get(f"/api/agent-sessions/{session_id}/grants"))
    assert {g["status"] for g in grants} == {"approved"}

    # Something looks wrong: Deny & end session stops the agent.
    again, _ = await agent.tool(
        "forge_request_secret", {"secret_id": secret["id"], "method": "PUT", "host": HOST, "reason": "trust me"}
    )
    ended = _ok(await browser.post(f"/api/agent-sessions/grants/{again['grant_id']}/deny-and-end"))
    assert ended["token_paused"] is True and ended["live"] is False
    for name, args in (
        ("forge_http_call", {"secret_id": secret["id"], "method": "GET", "url": f"https://{HOST}/v1/items"}),
        ("forge_start_session", {}),
    ):
        out, error = await agent.tool(name, args)
        assert error and "[agent_paused]" in out, (name, out)
    assert len(twin.requests) == 2, "the brake stops calls with grants that were still live"
    sessions = _ok(await browser.get("/api/agent-sessions"))
    assert [s["id"] for s in sessions if s["token_paused"]] == [session_id], "the paused agent is listed"

    # Resume: the next call opens a new session, still named, with no grants.
    _ok(await browser.post(f"/api/agent-sessions/tokens/{token['id']}/resume"), 204)
    fresh, error = await agent.tool("forge_start_session", {})
    fresh = json.loads(fresh) if isinstance(fresh, str) else fresh
    assert not error and fresh["session_id"] != session_id and fresh["client_name"] == "Claude Code"
    blocked, error = await agent.tool(
        "forge_http_call", {"secret_id": secret["id"], "method": "GET", "url": f"https://{HOST}/v1/items"}
    )
    assert error and "[grant_required]" in blocked, "old grants don't carry over"

    await asyncio.sleep(0.05)  # let the bus deliver the last messages
    assert all(SECRET not in text for text in agent.results), "a tool result carried the key"
