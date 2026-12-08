"""Guards ForgeMCPServer's tools/list and resources/list filtering against
MCP SDK changes (TODOS: "Guard the MCP tool-list filter against SDK
changes").

The filter overrides the SDK's private ``MCPServer._handle_list_tools`` /
``_handle_list_resources``; the SDK binds them as the ``tools/list`` and
``resources/list`` handlers when the server is built. If a new SDK renames
them or stops routing the requests through them, the override silently stops
running: a project-bound token would see every tool listed (calls stay
refused by the allowlist in ``call_tool``). These tests fail with a message
that names the cause. ``mcp`` is also pinned to one minor version in
requirements.txt, so such a change arrives only with a deliberate bump.
"""

from __future__ import annotations

import inspect
import os
import tempfile

import pytest
from mcp.server.mcpserver import MCPServer

from app.mcp.server import (
    BOUND_TOKEN_HIDDEN_RESOURCES,
    BOUND_TOKEN_TOOLS,
    ForgeMCPServer,
    build_mcp_server,
)

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE_PARAMS = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "guard", "version": "1"}}
OVERRIDDEN = ("_handle_list_tools", "_handle_list_resources")
SDK_CHANGED = (
    "the MCP SDK no longer routes {method} through ForgeMCPServer.{name} (a private SDK method "
    "it overrides); update the override in app/mcp/server.py for the new SDK"
)


@pytest.mark.parametrize("name", OVERRIDDEN)
def test_the_sdk_still_has_the_private_methods_forge_overrides(name):
    sdk_method = getattr(MCPServer, name, None)
    assert sdk_method is not None, f"MCPServer.{name} is gone from the MCP SDK; app/mcp/server.py overrides it"
    ours = inspect.signature(getattr(ForgeMCPServer, name))
    assert list(inspect.signature(sdk_method).parameters) == list(ours.parameters), (
        f"MCPServer.{name} changed its parameters; update ForgeMCPServer.{name}"
    )


@pytest.fixture
def spied_client(monkeypatch):
    """A fresh app whose MCP server was built after the two overrides were
    wrapped with call recorders (the SDK binds them at build time)."""
    from starlette.testclient import TestClient

    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    calls: list[str] = []
    for name in OVERRIDDEN:
        original = getattr(ForgeMCPServer, name)

        def recorder(self, ctx, params, _original=original, _name=name):
            calls.append(_name)
            return _original(self, ctx, params)

        monkeypatch.setattr(ForgeMCPServer, name, recorder)

    keys = ("FORGE_DATA_DIR", "FORGE_MCP_ENABLED", "FORGE_MCP_BOOTSTRAP_ENABLED")
    previous = {k: os.environ.get(k) for k in keys}
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-mcp-list-guard-test-")
    os.environ["FORGE_MCP_ENABLED"] = "true"
    os.environ["FORGE_MCP_BOOTSTRAP_ENABLED"] = "false"
    try:
        from app.main import create_app

        with TestClient(create_app()) as c:
            assert c.post("/api/setup", json={"master_password": "correct horse battery"}).status_code == 200
            yield c, calls
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        for cache in (get_settings, get_engine, get_sessionmaker):
            cache.cache_clear()


def _rpc(client, token, sid, method, request_id):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    if sid:
        headers["mcp-session-id"] = sid
    body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": {}}
    if method == "initialize":
        body["params"] = INITIALIZE_PARAMS
    return client.post("/mcp/", json=body, headers=headers)


def test_a_bound_tokens_lists_go_through_forges_filters(spied_client):
    client, calls = spied_client
    project = client.post("/api/projects", json={"name": "guarded"}).json()
    created = client.post(
        "/api/mcp/tokens", json={"name": "bound", "scopes": ["forge:read"], "project_id": project["id"]}
    )
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    init = _rpc(client, token, None, "initialize", 1)
    assert init.status_code == 200
    sid = init.headers["mcp-session-id"]

    import asyncio

    registered = {t.name for t in asyncio.run(build_mcp_server().list_tools())}
    hidden_tools = registered - BOUND_TOKEN_TOOLS
    assert hidden_tools, "the guard needs at least one registered tool a bound token mustn't see"

    tools = {t["name"] for t in _rpc(client, token, sid, "tools/list", 2).json()["result"]["tools"]}
    assert "_handle_list_tools" in calls, SDK_CHANGED.format(method="tools/list", name="_handle_list_tools")
    assert not tools & hidden_tools, SDK_CHANGED.format(method="tools/list", name="_handle_list_tools")

    resources = {r["uri"] for r in _rpc(client, token, sid, "resources/list", 3).json()["result"]["resources"]}
    assert "_handle_list_resources" in calls, SDK_CHANGED.format(
        method="resources/list", name="_handle_list_resources"
    )
    assert not resources & BOUND_TOKEN_HIDDEN_RESOURCES, SDK_CHANGED.format(
        method="resources/list", name="_handle_list_resources"
    )
