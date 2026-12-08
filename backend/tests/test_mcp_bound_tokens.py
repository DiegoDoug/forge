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
        # Project-bound tokens need a signed-in browser session (the
        # bootstrap token can create unbound tokens only), so the client
        # carries one.
        setup = c.post("/api/setup", json={"master_password": "correct horse battery"})
        assert setup.status_code in (200, 201, 204), setup.text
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
        "forge_create_note",
        "forge_update_note",
        "forge_delete_note",
        "forge_create_document",
        "forge_update_document",
        "forge_delete_document",
        "forge_link_items",
        "forge_unlink_items",
        "forge_list_projects",
        "forge_update_project",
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
    _assert_error(
        _err(env, world["bound"], "forge_create_project", {"name": "x"}),
        "tool_not_allowed",
        "not available to project-bound tokens",
    )
    assert _db(counts) == before


def test_only_create_project_stays_off_the_allowlist():
    assert set(REGISTERED_TOOLS) - BOUND_TOKEN_TOOLS == {"forge_create_project"}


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


# Write tools (docs/designs/agent-tools-and-retention.md). Items these rows
# create avoid the word "zebra", so the search/context rows stay exact.


def _admin_item(env, world, kind, project_key, title):
    tool = "forge_create_note" if kind == "notes" else "forge_create_document"
    args = {"title": title, "content": title}
    if project_key != "none":
        args["project_id"] = world[project_key]
    return _ok(env, world["admin"], tool, args)["id"]


def _create_row(tool, kind, event):
    def row(env, world):
        out = _ok(env, world["bound"], tool, {"title": f"{tool} default", "content": "x"})
        assert out["project_id"] == world["a"]
        assert (event, kind, out["id"]) in _events(world["bound"][2])
        same = _ok(env, world["bound"], tool, {"title": f"{tool} explicit", "project_id": world["a"]})
        assert same["project_id"] == world["a"]
        text = _err(env, world["bound"], tool, {"title": f"{tool} elsewhere", "project_id": world["b"]})
        _assert_error(text, "wrong_project", "bound to one project")

    return row


def _update_row(tool, kind, arg, message):
    plural = kind + "s"

    def row(env, world):
        own = _admin_item(env, world, plural, "a", f"{tool} own")
        out = _ok(env, world["bound"], tool, {arg: own, "title": f"{tool} renamed"})
        assert out["title"] == f"{tool} renamed" and out["project_id"] == world["a"]
        assert (f"{kind}_updated", kind, own) in _events(world["bound"][2])
        for other in ("b", "none"):
            item = _admin_item(env, world, plural, other, f"{tool} {other}")
            _assert_error(_err(env, world["bound"], tool, {arg: item, "title": "taken"}), "not_found", message)
        # No moving an item out of the token's project.
        text = _err(env, world["bound"], tool, {arg: own, "project_id": world["b"]})
        _assert_error(text, "wrong_project", "bound to one project")
        get = "forge_get_note" if kind == "note" else "forge_get_document"
        assert _ok(env, world["admin"], get, {arg: own})["project_id"] == world["a"]

    return row


def _delete_row(tool, kind, arg, message):
    plural = kind + "s"

    def row(env, world):
        own = _admin_item(env, world, plural, "a", f"{tool} own")
        assert _ok(env, world["bound"], tool, {arg: own, "confirm": True}) == {"deleted": True, "id": own}
        assert (f"{kind}_deleted", kind, own) in _events(world["bound"][2])
        get = "forge_get_note" if kind == "note" else "forge_get_document"
        for other in ("b", "none"):
            item = _admin_item(env, world, plural, other, f"{tool} {other}")
            _assert_error(_err(env, world["bound"], tool, {arg: item, "confirm": True}), "not_found", message)
            assert _ok(env, world["admin"], get, {arg: item})["id"] == item

    return row


def _row_link_items(env, world):
    note = _admin_item(env, world, "notes", "a", "link note")
    doc = _admin_item(env, world, "documents", "a", "link doc")
    args = {"source_type": "note", "source_id": note, "target_type": "document", "target_id": doc}
    link = _ok(env, world["bound"], "forge_link_items", args)
    linked = [e for e in _events(world["bound"][2]) if e[0] == "items_linked" and e[2] == link["id"]]
    assert linked == [("items_linked", "link", link["id"])]
    # Re-linking returns the same link and records nothing new.
    assert _ok(env, world["bound"], "forge_link_items", args)["id"] == link["id"]
    assert [e for e in _events(world["bound"][2]) if e[2] == link["id"]] == linked
    for other in ("b", "none"):
        outside = _admin_item(env, world, "notes", other, f"link outside {other}")
        for a, b in ((note, outside), (outside, note)):
            text = _err(
                env,
                world["bound"],
                "forge_link_items",
                {"source_type": "note", "source_id": a, "target_type": "note", "target_id": b},
            )
            _assert_error(text, "not_found", "Note not found")
    self_link = {"source_type": "note", "source_id": note, "target_type": "note", "target_id": note}
    _assert_error(_err(env, world["bound"], "forge_link_items", self_link), "knowledge_link_self", "linked to itself")


def _admin_link(env, world, a, b):
    args = {"source_type": "note", "source_id": a, "target_type": "note", "target_id": b}
    return _ok(env, world["admin"], "forge_link_items", args)["id"]


def _drop_note_row(note_id):
    """Deletes a note without purging its links (as the REST delete does),
    leaving a link with one missing end."""
    from app.models.note import Note

    async def drop(sm):
        async with sm() as db:
            await db.delete(await db.get(Note, note_id))
            await db.commit()

    _db(drop)


def _row_unlink_items(env, world):
    a1 = _admin_item(env, world, "notes", "a", "unlink a1")
    a2 = _admin_item(env, world, "notes", "a", "unlink a2")
    own = _admin_link(env, world, a1, a2)
    assert _ok(env, world["bound"], "forge_unlink_items", {"link_id": own}) == {"unlinked": True, "id": own}
    assert ("items_unlinked", "link", own) in _events(world["bound"][2])
    # Reaching outside the project, or unknown: "Link not found" either way.
    for other in ("b", "none"):
        outside = _admin_item(env, world, "notes", other, f"unlink {other}")
        cross = _admin_link(env, world, a1, outside)
        _assert_error(_err(env, world["bound"], "forge_unlink_items", {"link_id": cross}), "not_found", "Link not found")
    _assert_error(_err(env, world["bound"], "forge_unlink_items", {"link_id": "nope"}), "not_found", "Link not found")
    # One end deleted: allowed when the remaining end is in the project...
    gone = _admin_item(env, world, "notes", "a", "unlink gone")
    dangling = _admin_link(env, world, a1, gone)
    _drop_note_row(gone)
    assert _ok(env, world["bound"], "forge_unlink_items", {"link_id": dangling})["unlinked"] is True
    # ...refused when it is elsewhere.
    b_note = _admin_item(env, world, "notes", "b", "unlink b end")
    gone2 = _admin_item(env, world, "notes", "a", "unlink gone 2")
    dangling_b = _admin_link(env, world, b_note, gone2)
    _drop_note_row(gone2)
    text = _err(env, world["bound"], "forge_unlink_items", {"link_id": dangling_b})
    _assert_error(text, "not_found", "Link not found")


def _row_list_projects(env, world):
    assert [p["id"] for p in _ok(env, world["bound"], "forge_list_projects")] == [world["a"]]
    assert _ok(env, world["bound"], "forge_list_projects", {"archived": True}) == []


def _row_update_project(env, world):
    out = _ok(env, world["bound"], "forge_update_project", {"project_id": world["a"], "description": "agent notes"})
    assert out["description"] == "agent notes" and out["name"] == "Alpha"
    assert ("project_updated", "project", world["a"]) in _events(world["bound"][2])
    text = _err(env, world["bound"], "forge_update_project", {"project_id": world["b"], "name": "Taken"})
    _assert_error(text, "not_found", "Project not found")
    # archived is refused whole, even alongside other fields.
    text = _err(
        env, world["bound"], "forge_update_project", {"project_id": world["a"], "name": "Hidden", "archived": True}
    )
    _assert_error(text, "bound_cannot_archive", "can't archive their project")
    after = _ok(env, world["admin"], "forge_get_project", {"project_id": world["a"]})
    assert after["name"] == "Alpha" and after["archived"] is False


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
    "forge_create_note": _create_row("forge_create_note", "note", "note_created"),
    "forge_create_document": _create_row("forge_create_document", "document", "document_created"),
    "forge_update_note": _update_row("forge_update_note", "note", "note_id", "Note not found"),
    "forge_update_document": _update_row("forge_update_document", "document", "document_id", "Document not found"),
    "forge_delete_note": _delete_row("forge_delete_note", "note", "note_id", "Note not found"),
    "forge_delete_document": _delete_row("forge_delete_document", "document", "document_id", "Document not found"),
    "forge_link_items": _row_link_items,
    "forge_unlink_items": _row_unlink_items,
    "forge_list_projects": _row_list_projects,
    "forge_update_project": _row_update_project,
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


def test_the_bootstrap_token_cannot_create_a_project_bound_token(env, world):
    # Regression: ISSUE-009 — the bootstrap token minted bound tokens, so an
    # agent holding it could replace a token paused by "Deny & end session".
    # Found by /gstack-ship's adversarial review on 2026-12-07.
    from starlette.testclient import TestClient

    headless = TestClient(env.app)  # no browser session cookie
    for scopes in (["forge:read"], ["forge:read", "forge:secrets"]):
        refused = headless.post(
            "/api/mcp/tokens", json={"name": "x", "scopes": scopes, "project_id": world["a"]}, headers=BOOTSTRAP
        )
        assert refused.status_code == 403, refused.text
        assert "signed in" in refused.json()["error"]["message"]
    # Tokens already exist here, so setup is done and the bootstrap token
    # can't create an unbound one either (its first-token-only path is in
    # test_mcp_tokens_api.py).
    unbound = headless.post("/api/mcp/tokens", json={"name": "x", "scopes": ["forge:read"]}, headers=BOOTSTRAP)
    assert unbound.status_code == 403 and unbound.json()["error"]["code"] == "bootstrap_closed"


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


# ------------------------------------------------- write tools: cross-cutting --


def _id_calls(world, kind, item):
    """Every allowlisted tool that takes an item or project id, called with
    ``item`` (a note/document/project id of the given kind)."""
    if kind == "notes":
        return [
            ("forge_get_note", {"note_id": item}),
            ("forge_update_note", {"note_id": item, "title": "t"}),
            ("forge_delete_note", {"note_id": item, "confirm": True}),
            ("forge_link_items", {"source_type": "note", "source_id": item, "target_type": "note", "target_id": world["notes"]["a"]}),
        ]
    if kind == "documents":
        return [
            ("forge_get_document", {"document_id": item}),
            ("forge_update_document", {"document_id": item, "title": "t"}),
            ("forge_delete_document", {"document_id": item, "confirm": True}),
        ]
    return [
        ("forge_get_project", {"project_id": item}),
        ("forge_update_project", {"project_id": item, "name": "t"}),
    ]


@pytest.mark.parametrize("kind", ["notes", "documents", "projects"])
def test_another_projects_item_looks_exactly_like_an_unknown_id(env, world, kind):
    """A bound token can't tell "exists elsewhere" from "doesn't exist": the
    error text is identical, for items in another project and unscoped ones."""
    outside = [world["b"]] if kind == "projects" else [world[kind]["b"], world[kind]["none"]]
    for item in outside:
        for (tool, args), (_, unknown_args) in zip(
            _id_calls(world, kind, item), _id_calls(world, kind, "does-not-exist"), strict=True
        ):
            assert _err(env, world["bound"], tool, args) == _err(env, world["bound"], tool, unknown_args), tool
    # Nothing was changed by any of those calls.
    if kind != "projects":
        get = "forge_get_note" if kind == "notes" else "forge_get_document"
        arg = "note_id" if kind == "notes" else "document_id"
        for item in outside:
            assert _ok(env, world["admin"], get, {arg: item})["id"] == item


def test_write_tools_follow_the_token_scopes(env, world):
    read_only = _connect(env, ["forge:read"], project_id=world["a"])
    text = _err(env, read_only, "forge_create_note", {"title": "x"})
    _assert_error(text, "forbidden", "lacks required scope: forge:write")
    assert "Settings → Claude / MCP access" in text
    no_delete = _connect(env, ["forge:read", "forge:write"], project_id=world["a"])
    note = _admin_item(env, world, "notes", "a", "scope check")
    text = _err(env, no_delete, "forge_delete_note", {"note_id": note, "confirm": True})
    _assert_error(text, "forbidden", "lacks required scope: forge:delete")


def test_a_failed_timeline_write_does_not_fail_the_tool(env, world, monkeypatch, caplog):
    """The item change has committed; the agent is told it succeeded and the
    lost event is logged at ERROR (best-effort timeline)."""
    from app.services.agent_sessions import service as broker

    async def broken(*args, **kwargs):
        raise RuntimeError("timeline down")

    monkeypatch.setattr(broker, "record_tool_event", broken)
    with caplog.at_level("ERROR"):
        out = _ok(env, world["bound"], "forge_create_note", {"title": "survives a timeline failure"})
    assert out["project_id"] == world["a"]
    assert _ok(env, world["admin"], "forge_get_note", {"note_id": out["id"]})["id"] == out["id"]
    assert ("note_created", "note", out["id"]) not in _events(world["bound"][2])
    assert any("was not recorded" in r.getMessage() and r.levelname == "ERROR" for r in caplog.records)


def test_unbound_write_tools_are_unchanged(env, world):
    """Same arguments, same results, every project reachable, no events."""
    from app.models.agent_session import AgentEvent

    async def count(sm):
        async with sm() as db:
            return (await db.execute(select(func.count()).select_from(AgentEvent))).scalar_one()

    before = _db(count)
    unbound = _connect(env, ["forge:read", "forge:write", "forge:delete"])
    b_note = _ok(env, unbound, "forge_create_note", {"title": "unbound b", "project_id": world["b"]})["id"]
    loose = _ok(env, unbound, "forge_create_document", {"title": "unbound loose"})["id"]
    assert _ok(env, unbound, "forge_update_note", {"note_id": b_note, "project_id": world["a"]})["project_id"] == world["a"]
    link = _ok(
        env,
        unbound,
        "forge_link_items",
        {"source_type": "note", "source_id": b_note, "target_type": "document", "target_id": loose},
    )["id"]
    assert _ok(env, unbound, "forge_unlink_items", {"link_id": link})["unlinked"] is True
    assert _ok(env, unbound, "forge_delete_document", {"document_id": loose, "confirm": True})["deleted"] is True
    listed = {p["id"] for p in _ok(env, unbound, "forge_list_projects")}
    assert {world["a"], world["b"]} <= listed
    extra = _ok(env, unbound, "forge_create_project", {"name": "Archivable"})["id"]
    assert _ok(env, unbound, "forge_update_project", {"project_id": extra, "archived": True})["archived"] is True
    assert _db(count) == before


def test_link_errors_dont_reveal_whether_an_outside_id_exists(env, world):
    """Review finding: an unknown id and another project's id give the same
    forge_link_items error, whichever end is checked first."""
    foreign_note = _admin_item(env, world, "notes", "b", "hidden note")
    foreign_doc = _admin_item(env, world, "documents", "b", "hidden doc")
    real = _err(
        env,
        world["bound"],
        "forge_link_items",
        {"source_type": "note", "source_id": foreign_note, "target_type": "document", "target_id": foreign_doc},
    )
    unknown = _err(
        env,
        world["bound"],
        "forge_link_items",
        {"source_type": "note", "source_id": "does-not-exist", "target_type": "document", "target_id": foreign_doc},
    )
    assert real == unknown


def test_unlink_refuses_a_link_whose_items_are_both_gone(env, world):
    b1 = _admin_item(env, world, "notes", "b", "orphan 1")
    b2 = _admin_item(env, world, "notes", "b", "orphan 2")
    orphan = _admin_link(env, world, b1, b2)
    _drop_note_row(b1)
    _drop_note_row(b2)
    text = _err(env, world["bound"], "forge_unlink_items", {"link_id": orphan})
    _assert_error(text, "not_found", "Link not found")


@pytest.mark.parametrize(
    "tool,arg,kind,event",
    [
        ("forge_update_note", "note_id", "notes", "note_updated"),
        ("forge_update_document", "document_id", "documents", "document_updated"),
        ("forge_update_project", "project_id", "projects", "project_updated"),
    ],
)
def test_an_update_that_changes_nothing_records_no_event(env, world, tool, arg, kind, event):
    """Review finding: an update call with no fields must not put "edited"
    on the timeline."""
    item = world["a"] if kind == "projects" else _admin_item(env, world, kind, "a", f"{tool} no-op")
    before = [e for e in _events(world["bound"][2]) if e[0] == event and e[2] == item]
    _ok(env, world["bound"], tool, {arg: item})
    after = [e for e in _events(world["bound"][2]) if e[0] == event and e[2] == item]
    assert after == before
