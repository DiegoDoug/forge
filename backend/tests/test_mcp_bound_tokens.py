"""Project-bound MCP tokens and the Agent Sessions tools (T7).

docs/designs/agent-home-base.md: "How a session's project is fixed",
Invariant 4 (the fail-closed allowlist, eng review D2/D17), "MCP surface
(v1)" and D27 (paused tokens). Every call goes through the mounted MCP app
over real JSON-RPC, like test_mcp_tools_*.py.

Test data that has no MCP tool (secrets, prompts, pausing a token, approving
a grant) and every database read use their own unpooled engine
(``create_background_sessionmaker``) on a fresh event loop: the TestClient
runs the app on another loop, and pooled connections must not cross loops.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest
from sqlalchemy import func, select, update

from app.mcp.server import AGENT_SESSION_TOOLS, BOUND_TOKEN_TOOLS, build_mcp_server

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE_PARAMS = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test-client", "version": "1.0"}}
BOOTSTRAP = {"Authorization": "Bearer bootstrap-secret"}
KEY = "ghp_" + "k" * 36  # 40 characters, like a GitHub token
ALL_SCOPES = ["forge:read", "forge:write", "forge:delete", "forge:secrets"]


def _registered_tools() -> list[str]:
    return sorted(t.name for t in asyncio.run(build_mcp_server().list_tools()))


REGISTERED_TOOLS = _registered_tools()


# ---------------------------------------------------------------- harness --


def _fresh_app():
    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    previous = {
        k: os.environ.get(k)
        for k in ("FORGE_DATA_DIR", "FORGE_MCP_ENABLED", "FORGE_MCP_BOOTSTRAP_TOKEN", "FORGE_MCP_BOOTSTRAP_ENABLED")
    }
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-mcp-bound-tokens-test-")
    os.environ["FORGE_MCP_ENABLED"] = "true"
    os.environ["FORGE_MCP_BOOTSTRAP_TOKEN"] = "bootstrap-secret"
    os.environ["FORGE_MCP_BOOTSTRAP_ENABLED"] = "true"

    from app.main import create_app

    return create_app(), previous


def _restore_env(previous):
    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


def _db(fn):
    """Runs ``await fn(sessionmaker)`` on a fresh loop with an unpooled engine."""
    from app.database.session import create_background_sessionmaker

    async def main():
        engine, sm = create_background_sessionmaker()
        try:
            return await fn(sm)
        finally:
            await engine.dispose()

    return asyncio.run(main())


def _call(client, session_id, token, method, params, request_id=1):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    if session_id:
        headers["mcp-session-id"] = session_id
    return client.post("/mcp/", json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}, headers=headers)


def _issue(client, scopes, project_id=None, name="test"):
    body = {"name": name, "scopes": scopes}
    if project_id is not None:
        body["project_id"] = project_id
    response = client.post("/api/mcp/tokens", json=body, headers=BOOTSTRAP)
    assert response.status_code == 201, response.text
    return response.json()


def _connect(client, scopes, project_id=None):
    created = _issue(client, scopes, project_id)
    init = _call(client, None, created["token"], "initialize", INITIALIZE_PARAMS)
    assert init.status_code == 200
    return created["token"], init.headers["mcp-session-id"], created["id"]


def _raw_tool(client, conn, name, arguments, request_id=2):
    token, sid = conn[0], conn[1]
    return _call(client, sid, token, "tools/call", {"name": name, "arguments": arguments}, request_id)


def _ok(client, conn, name, arguments=None):
    body = _raw_tool(client, conn, name, arguments or {}).json()["result"]
    assert not body.get("isError"), body
    structured = body.get("structuredContent")
    if structured is not None:
        if set(structured.keys()) == {"result"}:
            return structured["result"]
        return structured
    return json.loads(body["content"][0]["text"])


def _err(client, conn, name, arguments=None) -> str:
    body = _raw_tool(client, conn, name, arguments or {}).json()["result"]
    assert body.get("isError"), body
    return body["content"][0]["text"]


def _assert_error(text: str, code: str, fragment: str) -> None:
    """``code`` is the AppError code the refusal carries; ``fragment`` is
    part of its message."""
    assert fragment in text, text
    assert f"[{code}] " in text, text


def _resource(client, conn, uri, request_id=3):
    token, sid = conn[0], conn[1]
    return _call(client, sid, token, "resources/read", {"uri": uri}, request_id).json()


def _events(token_id: str) -> list[tuple[str, str | None, str | None]]:
    from app.models.agent_session import AgentEvent, AgentSession

    async def read(sm):
        async with sm() as db:
            rows = await db.execute(
                select(AgentEvent.type, AgentEvent.ref_type, AgentEvent.ref_id)
                .join(AgentSession, AgentSession.id == AgentEvent.session_id)
                .where(AgentSession.mcp_token_id == token_id)
                .order_by(AgentEvent.seq)
            )
            return [tuple(r) for r in rows]

    return _db(read)


# ------------------------------------------------------------------ world --


@pytest.fixture(scope="module")
def env():
    from starlette.testclient import TestClient

    app, previous = _fresh_app()
    with TestClient(app) as c:
        yield c
    _restore_env(previous)


@pytest.fixture(scope="module")
def world(env):
    """Two projects (A is the bound one) plus unscoped items, one of each
    kind per place, all matching the search word "zebra"."""
    admin = _connect(env, ["forge:read", "forge:write", "forge:delete"])
    a = _ok(env, admin, "forge_create_project", {"name": "Alpha"})["id"]
    b = _ok(env, admin, "forge_create_project", {"name": "Beta"})["id"]

    def note(title, project_id):
        args = {"title": title, "content": f"{title} zebra"}
        if project_id:
            args["project_id"] = project_id
        return _ok(env, admin, "forge_create_note", args)["id"]

    def document(title, project_id):
        args = {"title": title, "content": f"<p>{title} zebra</p>"}
        if project_id:
            args["project_id"] = project_id
        return _ok(env, admin, "forge_create_document", args)["id"]

    notes = {"a": note("alpha note", a), "b": note("beta note", b), "none": note("loose note", None)}
    documents = {"a": document("alpha doc", a), "b": document("beta doc", b), "none": document("loose doc", None)}

    async def seed(sm):
        from app.schemas.prompt_studio import PromptCreate
        from app.schemas.secrets import AgentAccessIn, SecretCreateIn
        from app.services.prompt_studio import service as prompt_studio_service
        from app.services.secrets import service as secrets_service

        prompts = {}
        for key, project_id in (("a", a), ("b", b), ("none", None)):
            async with sm() as db:
                prompt = await prompt_studio_service.create(
                    db, PromptCreate(name=f"prompt {key}", body="Summarize the repo", project_id=project_id)
                )
                prompts[key] = prompt.id
        secrets = {}
        for key, project_id, enable in (("a", a, True), ("a_off", a, False), ("b", b, True), ("none", None, False)):
            async with sm() as db:
                secret = await secrets_service.create_secret(
                    db, SecretCreateIn(name=f"TOKEN_{key.upper()}", value=KEY, project_id=project_id)
                )
                secrets[key] = secret.id
            if enable:
                async with sm() as db:
                    await secrets_service.set_agent_access(
                        db,
                        secrets[key],
                        AgentAccessIn(enabled=True, allowed_hosts=["api.github.com"], auth_style="bearer"),
                    )
        return prompts, secrets

    prompts, secrets = _db(seed)
    bound = _connect(env, ALL_SCOPES, project_id=a)
    return {
        "admin": admin,
        "a": a,
        "b": b,
        "notes": notes,
        "documents": documents,
        "prompts": prompts,
        "secrets": secrets,
        "bound": bound,
    }


# ------------------------------------------------- the allowlist (D2/D17) --


def test_allowlist_is_exactly_the_invariant_4_table():
    """Growing the allowlist must be a deliberate change to this test too."""
    assert BOUND_TOKEN_TOOLS == {
        "forge_start_session",
        "forge_list_grantable_secrets",
        "forge_request_secret",
        "forge_grant_status",
        "forge_http_call",
        "forge_list_prompts",
        "forge_get_prompt",
        "forge_capture_decision",
        "forge_capture_session",
        "forge_search",
        "forge_context",
        "forge_get_note",
        "forge_get_document",
        "forge_get_project",
    }
    # Every allowed tool exists, and every allowed tool has a scoping row
    # below.
    assert BOUND_TOKEN_TOOLS <= set(REGISTERED_TOOLS)
    assert BOUND_TOKEN_TOOLS == set(_SCOPING_ROWS)


@pytest.mark.parametrize("name", [t for t in REGISTERED_TOOLS if t not in BOUND_TOKEN_TOOLS])
def test_every_tool_off_the_allowlist_is_refused_for_bound_tokens(env, world, name):
    """Iterates every registered tool, so a tool added later is refused
    until it is put on the allowlist (fail closed)."""
    text = _err(env, world["bound"], name, {})
    _assert_error(text, "tool_not_allowed", "not available to project-bound tokens")


def test_refused_tools_change_nothing(env, world):
    from app.models.note import Note
    from app.models.project import Project

    async def counts(sm):
        async with sm() as db:
            notes = (await db.execute(select(func.count()).select_from(Note))).scalar_one()
            projects = (await db.execute(select(func.count()).select_from(Project))).scalar_one()
            return notes, projects

    before = _db(counts)
    _err(env, world["bound"], "forge_create_note", {"title": "x", "project_id": world["a"]})
    _err(env, world["bound"], "forge_create_project", {"name": "x"})
    _err(env, world["bound"], "forge_delete_note", {"note_id": world["notes"]["a"], "confirm": True})
    assert _db(counts) == before


def test_tools_list_shows_a_bound_token_only_its_allowed_tools(env, world):
    token, sid = world["bound"][0], world["bound"][1]
    names = {t["name"] for t in _call(env, sid, token, "tools/list", {}, 9).json()["result"]["tools"]}
    assert names == BOUND_TOKEN_TOOLS & set(REGISTERED_TOOLS)


def test_tools_list_for_unbound_tokens_is_unchanged(env, world):
    token, sid = world["admin"][0], world["admin"][1]
    names = {t["name"] for t in _call(env, sid, token, "tools/list", {}, 9).json()["result"]["tools"]}
    assert names == set(REGISTERED_TOOLS) - AGENT_SESSION_TOOLS


# ------------------------------------------- one scoping row per allowed tool --


def _row_start_session(env, world):
    out = _ok(env, world["bound"], "forge_start_session", {"client_name": "Claude Code"})
    assert out["project"]["id"] == world["a"]
    assert out["client_name"] == "Claude Code"
    # Only project A's grantable secret, notes and prompts are counted: not
    # B's, not the unscoped ones, not A's secret without agent access.
    assert out["counts"] == {"grantable_secrets": 1, "memories": out["project"]["note_count"], "prompts": 1}
    assert out["project"]["note_count"] >= 1
    assert out["session_id"]


def _row_list_grantable_secrets(env, world):
    out = _ok(env, world["bound"], "forge_list_grantable_secrets")
    assert [s["id"] for s in out] == [world["secrets"]["a"]]
    assert set(out[0]) == {"id", "name", "allowed_hosts", "auth_style"}
    assert out[0]["allowed_hosts"] == ["api.github.com"]
    assert KEY not in json.dumps(out)


def _row_request_secret(env, world):
    args = {"method": "POST", "host": "api.github.com", "reason": "open a PR"}
    out = _ok(env, world["bound"], "forge_request_secret", {**args, "secret_id": world["secrets"]["a"], "methods": ["GET"]})
    assert out["status"] == "pending"
    assert out["requested_methods"] == ["GET"]
    assert KEY not in json.dumps(out)
    for other in ("b", "none"):
        text = _err(env, world["bound"], "forge_request_secret", {**args, "secret_id": world["secrets"][other]})
        _assert_error(text, "not_found", "Secret not found")


def _row_grant_status(env, world):
    grant = _ok(
        env,
        world["bound"],
        "forge_request_secret",
        {"secret_id": world["secrets"]["a"], "method": "GET", "host": "api.github.com", "reason": "read issues"},
    )
    out = _ok(env, world["bound"], "forge_grant_status", {"grant_id": grant["grant_id"], "wait_seconds": 0.2})
    assert out["status"] == "pending"

    async def approve(sm):
        from app.services.agent_sessions import service as broker

        async with sm() as db:
            await broker.approve_grant(db, grant["grant_id"], methods=["GET"], duration_minutes=5)

    _db(approve)
    out = _ok(env, world["bound"], "forge_grant_status", {"grant_id": grant["grant_id"]})
    assert out["status"] == "approved" and out["expires_at"]
    # Another token (even one bound to the same project) can't see the grant.
    other = _connect(env, ALL_SCOPES, project_id=world["a"])
    text = _err(env, other, "forge_grant_status", {"grant_id": grant["grant_id"]})
    _assert_error(text, "not_found", "Grant not found")


def _row_http_call(env, world):
    """Project scoping and the grant gate; nothing here reaches the network
    (the transport and the scrubber are tested in test_agent_sessions_call.py).
    DELETE: the module-scoped world has GET/POST grants from other rows, and
    a matching grant would send a real request."""
    args = {"method": "DELETE", "url": "https://api.github.com/user"}
    for other in ("b", "none"):
        text = _err(env, world["bound"], "forge_http_call", {**args, "secret_id": world["secrets"][other]})
        _assert_error(text, "not_found", "Secret not found")
    text = _err(env, world["bound"], "forge_http_call", {**args, "secret_id": world["secrets"]["a"]})
    _assert_error(text, "grant_required", "No approved grant")
    text = _err(env, world["bound"], "forge_http_call", {**args, "secret_id": world["secrets"]["a_off"]})
    _assert_error(text, "not_grantable", "not available to agents")


def _row_list_prompts(env, world):
    out = _ok(env, world["bound"], "forge_list_prompts")
    assert [p["id"] for p in out] == [world["prompts"]["a"]]


def _row_get_prompt(env, world):
    out = _ok(env, world["bound"], "forge_get_prompt", {"prompt_id": world["prompts"]["a"]})
    assert out["body"] == "Summarize the repo"
    assert ("prompt_fetched", "prompt", world["prompts"]["a"]) in _events(world["bound"][2])
    for other in ("b", "none"):
        text = _err(env, world["bound"], "forge_get_prompt", {"prompt_id": world["prompts"][other]})
        _assert_error(text, "not_found", "Prompt not found")


def _capture_row(tool):
    def row(env, world):
        note = _ok(env, world["bound"], tool, {"summary": f"{tool} default"})
        assert note["project_id"] == world["a"]
        assert ("memory_written", "note", note["id"]) in _events(world["bound"][2])
        same = _ok(env, world["bound"], tool, {"summary": f"{tool} explicit", "project_id": world["a"]})
        assert same["project_id"] == world["a"]
        text = _err(env, world["bound"], tool, {"summary": f"{tool} elsewhere", "project_id": world["b"]})
        _assert_error(text, "wrong_project", "bound to one project")

    return row


def _row_search(env, world):
    out = _ok(env, world["bound"], "forge_search", {"query": "zebra"})
    assert {r["id"] for r in out} == {world["notes"]["a"], world["documents"]["a"]}
    assert all(r["project_id"] == world["a"] for r in out)
    assert ("search", None, None) in _events(world["bound"][2])
    text = _err(env, world["bound"], "forge_search", {"query": "zebra", "project_id": world["b"]})
    _assert_error(text, "wrong_project", "bound to one project")


def _row_context(env, world):
    out = _ok(env, world["bound"], "forge_context", {"topic": "zebra"})
    assert out["project"]["id"] == world["a"]
    assert [n["id"] for n in out["notes"]] == [world["notes"]["a"]]
    assert [d["id"] for d in out["documents"]] == [world["documents"]["a"]]
    text = _err(env, world["bound"], "forge_context", {"topic": "zebra", "project_id": world["b"]})
    _assert_error(text, "wrong_project", "bound to one project")


def _get_row(tool, arg, kind, message):
    def row(env, world):
        items = world[kind]
        assert _ok(env, world["bound"], tool, {arg: items["a"]})["id"] == items["a"]
        for other in ("b", "none"):
            _assert_error(_err(env, world["bound"], tool, {arg: items[other]}), "not_found", message)

    return row


def _row_get_project(env, world):
    assert _ok(env, world["bound"], "forge_get_project", {"project_id": world["a"]})["id"] == world["a"]
    text = _err(env, world["bound"], "forge_get_project", {"project_id": world["b"]})
    _assert_error(text, "not_found", "Project not found")


_SCOPING_ROWS = {
    "forge_start_session": _row_start_session,
    "forge_list_grantable_secrets": _row_list_grantable_secrets,
    "forge_request_secret": _row_request_secret,
    "forge_grant_status": _row_grant_status,
    "forge_http_call": _row_http_call,
    "forge_list_prompts": _row_list_prompts,
    "forge_get_prompt": _row_get_prompt,
    "forge_capture_decision": _capture_row("forge_capture_decision"),
    "forge_capture_session": _capture_row("forge_capture_session"),
    "forge_search": _row_search,
    "forge_context": _row_context,
    "forge_get_note": _get_row("forge_get_note", "note_id", "notes", "Note not found"),
    "forge_get_document": _get_row("forge_get_document", "document_id", "documents", "Document not found"),
    "forge_get_project": _row_get_project,
}


@pytest.mark.parametrize("name", sorted(_SCOPING_ROWS))
def test_allowed_tool_is_limited_to_the_token_project(env, world, name):
    _SCOPING_ROWS[name](env, world)


# ------------------------------------------------------------- resources --


def test_project_resource_template_only_reaches_the_token_project(env, world):
    ok = _resource(env, world["bound"], f"forge://projects/{world['a']}")
    assert json.loads(ok["result"]["contents"][0]["text"])["id"] == world["a"]
    other = _resource(env, world["bound"], f"forge://projects/{world['b']}")
    assert "Project not found" in other["error"]["message"]


def test_static_projects_resource_is_refused_and_hidden_for_bound_tokens(env, world):
    refused = _resource(env, world["bound"], "forge://projects")
    assert "not available to project-bound tokens" in refused["error"]["message"]
    token, sid = world["bound"][0], world["bound"][1]
    uris = {r["uri"] for r in _call(env, sid, token, "resources/list", {}, 4).json()["result"]["resources"]}
    assert "forge://projects" not in uris


def test_static_projects_resource_is_unchanged_for_unbound_tokens(env, world):
    listed = _resource(env, world["admin"], "forge://projects")
    assert {p["id"] for p in json.loads(listed["result"]["contents"][0]["text"])} >= {world["a"], world["b"]}
    token, sid = world["admin"][0], world["admin"][1]
    uris = {r["uri"] for r in _call(env, sid, token, "resources/list", {}, 4).json()["result"]["resources"]}
    assert "forge://projects" in uris


# ------------------------------------------------------ refusals and pause --


@pytest.mark.parametrize("name", sorted(AGENT_SESSION_TOOLS))
def test_unbound_token_calling_a_new_tool_needs_a_bound_token(env, world, name):
    args = {
        "forge_request_secret": {"secret_id": "x", "method": "GET", "host": "api.github.com", "reason": "r"},
        "forge_grant_status": {"grant_id": "x"},
        "forge_get_prompt": {"prompt_id": world["prompts"]["none"]},
        "forge_http_call": {"secret_id": "x", "method": "GET", "url": "https://api.github.com/user"},
    }.get(name, {})
    unbound = _connect(env, ["forge:read", "forge:write", "forge:delete"])
    _assert_error(_err(env, unbound, name, args), "bound_token_required", "needs a project-bound MCP token")


@pytest.mark.parametrize(
    "name,args",
    [
        ("forge_list_grantable_secrets", {}),
        ("forge_request_secret", {"secret_id": "x", "method": "GET", "host": "api.github.com", "reason": "r"}),
        ("forge_grant_status", {"grant_id": "x"}),
    ],
)
def test_secret_tools_need_the_secrets_scope(env, world, name, args):
    read_only = _connect(env, ["forge:read", "forge:write"], project_id=world["a"])
    text = _err(env, read_only, name, args)
    _assert_error(text, "forbidden", "lacks required scope: forge:secrets")


def test_paused_token_is_refused_on_every_call(env, world):
    """D27: after "Deny & end session" every call answers agent_paused until
    the user resumes the agent; the token itself stays valid."""
    from app.models.base import utcnow
    from app.models.mcp_token import McpToken

    conn = _connect(env, ALL_SCOPES, project_id=world["a"])
    _ok(env, conn, "forge_start_session", {"client_name": "Cursor"})

    async def pause(sm):
        async with sm() as db:
            await db.execute(update(McpToken).where(McpToken.id == conn[2]).values(paused_at=utcnow()))
            await db.commit()

    _db(pause)
    for name, args in (
        ("forge_start_session", {}),
        ("forge_get_project", {"project_id": world["a"]}),
        ("forge_search", {"query": "zebra"}),
        ("forge_list_prompts", {}),
    ):
        _assert_error(_err(env, conn, name, args), "agent_paused", "agent is paused")
    paused = _resource(env, conn, f"forge://projects/{world['a']}")
    assert "agent is paused" in paused["error"]["message"]

    async def resume(sm):
        from app.services.agent_sessions import service as broker

        async with sm() as db:
            await broker.resume_token(db, conn[2])

    _db(resume)
    assert _ok(env, conn, "forge_get_project", {"project_id": world["a"]})["id"] == world["a"]


def test_secrets_scope_needs_a_project_bound_token(env, world):
    response = env.post("/api/mcp/tokens", json={"name": "x", "scopes": ["forge:secrets"]}, headers=BOOTSTRAP)
    assert response.status_code == 422
    assert "project-bound" in response.json()["error"]["message"]
    unknown = env.post(
        "/api/mcp/tokens", json={"name": "x", "scopes": ["forge:read"], "project_id": "nope"}, headers=BOOTSTRAP
    )
    assert unknown.status_code == 404
    bound = _issue(env, ["forge:read", "forge:secrets"], project_id=world["a"])
    assert bound["project_id"] == world["a"] and bound["paused_at"] is None


# ----------------------------------------------------- unbound regression --


def test_unbound_token_calls_write_no_agent_events(env, world):
    """D10: unbound tokens keep today's behaviour and never touch the
    Agent Sessions tables."""
    from app.models.agent_session import AgentEvent, AgentSession

    async def counts(sm):
        async with sm() as db:
            events = (await db.execute(select(func.count()).select_from(AgentEvent))).scalar_one()
            sessions = (await db.execute(select(func.count()).select_from(AgentSession))).scalar_one()
            return events, sessions

    before = _db(counts)
    unbound = _connect(env, ["forge:read", "forge:write"])
    _ok(env, unbound, "forge_search", {"query": "zebra"})
    _ok(env, unbound, "forge_context", {"topic": "zebra", "project_id": world["b"]})
    _ok(env, unbound, "forge_capture_decision", {"summary": "unbound decision", "project_id": world["b"]})
    _ok(env, unbound, "forge_get_note", {"note_id": world["notes"]["none"]})
    _resource(env, unbound, "forge://projects")
    assert _db(counts) == before


def test_unbound_token_still_reaches_every_project(env, world):
    unbound = _connect(env, ["forge:read"])
    found = {r["id"] for r in _ok(env, unbound, "forge_search", {"query": "zebra"})}
    assert {world["notes"]["a"], world["notes"]["b"], world["notes"]["none"]} <= found
