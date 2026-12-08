"""Trash for notes and documents a project-bound agent deletes (TODOS.md
"Undo or trash for agent writes and deletes"; deferred E5 of
docs/designs/agent-tools-and-retention.md).

A bound token's forge_delete_note/forge_delete_document moves the item to
the trash: hidden from every read path (and "not found" to every tool, like
an unknown id), restorable with its tags and links from /api/trash, purged
by "Delete forever" or 30 days later. Browser and unbound-token deletes stay
permanent. Delete/update/create timeline events carry the item's title.

Same harness as test_mcp_bound_tokens.py: the browser uses /api with its
session cookie, agents use /mcp over real JSON-RPC, and direct database
access uses an unpooled engine on a fresh loop.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import select, update

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE_PARAMS = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "trash-test", "version": "1"}}
BOOTSTRAP = {"Authorization": "Bearer trash-bootstrap"}
ALL = ["forge:read", "forge:write", "forge:delete"]
BACKEND_DIR = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- harness --


@pytest.fixture(scope="module")
def env():
    from starlette.testclient import TestClient

    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    keys = ("FORGE_DATA_DIR", "FORGE_MCP_ENABLED", "FORGE_MCP_BOOTSTRAP_TOKEN", "FORGE_MCP_BOOTSTRAP_ENABLED")
    previous = {k: os.environ.get(k) for k in keys}
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-trash-test-")
    os.environ["FORGE_MCP_ENABLED"] = "true"
    os.environ["FORGE_MCP_BOOTSTRAP_TOKEN"] = "trash-bootstrap"
    os.environ["FORGE_MCP_BOOTSTRAP_ENABLED"] = "true"

    from app.main import create_app

    with TestClient(create_app(), headers={"X-Forge-Request": "1"}) as c:
        setup = c.post("/api/setup", json={"master_password": "correct horse battery"})
        assert setup.status_code in (200, 201, 204), setup.text
        yield c
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()


def _db(fn):
    from app.database.session import create_background_sessionmaker

    async def main():
        engine, sm = create_background_sessionmaker()
        try:
            return await fn(sm)
        finally:
            await engine.dispose()

    return asyncio.run(main())


def _rpc(client, conn, method, params, request_id=2):
    token, sid = conn[0], conn[1]
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    if sid:
        headers["mcp-session-id"] = sid
    return client.post("/mcp/", json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}, headers=headers)


def _connect(client, scopes, project_id=None, name="agent"):
    body = {"name": name, "scopes": scopes}
    if project_id is not None:
        body["project_id"] = project_id
    created = client.post("/api/mcp/tokens", json=body, headers=BOOTSTRAP)
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    init = _rpc(client, (token, None), "initialize", INITIALIZE_PARAMS, 1)
    assert init.status_code == 200
    return token, init.headers["mcp-session-id"], created.json()["id"]


def _ok(client, conn, name, arguments=None):
    body = _rpc(client, conn, "tools/call", {"name": name, "arguments": arguments or {}}).json()["result"]
    assert not body.get("isError"), body
    structured = body.get("structuredContent")
    if structured is not None:
        return structured["result"] if set(structured) == {"result"} else structured
    return json.loads(body["content"][0]["text"])


def _err(client, conn, name, arguments=None) -> str:
    body = _rpc(client, conn, "tools/call", {"name": name, "arguments": arguments or {}}).json()["result"]
    assert body.get("isError"), body
    return body["content"][0]["text"]


def _events(token_id):
    from app.models.agent_session import AgentEvent, AgentSession

    async def read(sm):
        async with sm() as db:
            rows = await db.execute(
                select(AgentEvent.type, AgentEvent.ref_type, AgentEvent.ref_id, AgentEvent.ref_title)
                .join(AgentSession, AgentSession.id == AgentEvent.session_id)
                .where(AgentSession.mcp_token_id == token_id)
                .order_by(AgentEvent.seq)
            )
            return [tuple(r) for r in rows]

    return _db(read)


@pytest.fixture(scope="module")
def world(env):
    admin = _connect(env, ALL, name="admin")
    a = _ok(env, admin, "forge_create_project", {"name": "Alpha"})["id"]
    b = _ok(env, admin, "forge_create_project", {"name": "Beta"})["id"]
    bound = _connect(env, ALL, project_id=a, name="laptop agent")
    _ok(env, bound, "forge_start_session")
    return {"admin": admin, "a": a, "b": b, "bound": bound}


def _note(env, world, title, project="a", content=None):
    args = {"title": title, "content": content or f"{title} quokka"}
    if project:
        args["project_id"] = world[project]
    return _ok(env, world["admin"], "forge_create_note", args)["id"]


def _document(env, world, title, project="a"):
    args = {"title": title, "content": f"<p>{title} quokka</p>"}
    if project:
        args["project_id"] = world[project]
    return _ok(env, world["admin"], "forge_create_document", args)["id"]


def _trash(env, **params):
    response = env.get("/api/trash", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _trash_ids(env, **params):
    return {(i["type"], i["id"]) for i in _trash(env, **params)["items"]}


# ------------------------------------------------------- bound deletes ---


def test_bound_note_delete_goes_to_trash_and_restores_with_tags_and_links(env, world):
    note = _note(env, world, "trash me")
    other = _note(env, world, "stays")
    link = _ok(env, world["admin"], "forge_link_items", {
        "source_type": "note", "source_id": note, "target_type": "note", "target_id": other,
    })
    assert env.post(f"/api/knowledge/note/{note}/tags", json={"name": "keep-me"}).status_code in (200, 201)

    assert _ok(env, world["bound"], "forge_delete_note", {"note_id": note, "confirm": True}) == {"deleted": True, "id": note}

    # Gone from every read path...
    assert note not in {n["id"] for n in env.get("/api/notes").json()}
    assert note not in {n["id"] for n in env.get("/api/notes/search", params={"q": "trash"}).json()}
    assert note not in {i["id"] for i in env.get("/api/knowledge").json()["items"]}
    assert note not in {i["id"] for i in env.get("/api/knowledge", params={"q": "quokka"}).json()["items"]}
    assert note not in {r["id"] for r in _ok(env, world["bound"], "forge_search", {"query": "quokka"})}
    assert "keep-me" not in {t["name"] for t in env.get("/api/knowledge/tags").json()}
    assert env.get(f"/api/knowledge/note/{other}/links").json() == []
    assert env.patch(f"/api/notes/{note}", json={"title": "x"}).status_code == 404
    project = env.get(f"/api/projects/{world['a']}").json()
    # ...and looks exactly like an unknown id to every tool.
    for tool, args in (
        ("forge_get_note", {"note_id": "{id}"}),
        ("forge_update_note", {"note_id": "{id}", "title": "t"}),
        ("forge_delete_note", {"note_id": "{id}", "confirm": True}),
        ("forge_link_items", {"source_type": "note", "source_id": "{id}", "target_type": "note", "target_id": other}),
    ):
        trashed_args = {k: (note if v == "{id}" else v) for k, v in args.items()}
        unknown_args = {k: ("does-not-exist" if v == "{id}" else v) for k, v in args.items()}
        for conn in (world["bound"], world["admin"]):
            assert _err(env, conn, tool, trashed_args) == _err(env, conn, tool, unknown_args), tool

    # In the trash, with who deleted it and when it will be purged.
    items = {i["id"]: i for i in _trash(env)["items"]}
    item = items[note]
    assert item["type"] == "note" and item["title"] == "trash me"
    assert item["project_id"] == world["a"]
    assert item["deleted_by_token_id"] == world["bound"][2]
    assert item["deleted_by_token_name"] == "laptop agent"
    assert _trash(env)["retention_days"] == 30
    assert (("note", note) in _trash_ids(env, project_id=world["a"])) and ("note", note) not in _trash_ids(
        env, project_id=world["b"]
    )

    # The timeline names the item.
    assert ("note_deleted", "note", note, "trash me") in _events(world["bound"][2])

    restored = env.post(f"/api/trash/note/{note}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json() == {"type": "note", "id": note, "title": "trash me"}
    assert ("note", note) not in _trash_ids(env)
    assert _ok(env, world["bound"], "forge_get_note", {"note_id": note})["id"] == note
    assert [lk["link_id"] for lk in env.get(f"/api/knowledge/note/{other}/links").json()] == [link["id"]]
    assert "keep-me" in {t["name"] for t in env.get("/api/knowledge/tags").json()}
    assert env.get(f"/api/projects/{world['a']}").json()["note_count"] == project["note_count"] + 1


def test_bound_document_delete_forever_removes_row_links_and_tags(env, world):
    from app.models.document import Document
    from app.models.knowledge import DocumentTagLink, KnowledgeLink

    doc = _document(env, world, "doc to purge")
    note = _note(env, world, "linked to doc")
    _ok(env, world["admin"], "forge_link_items", {
        "source_type": "document", "source_id": doc, "target_type": "note", "target_id": note,
    })
    assert env.post(f"/api/knowledge/document/{doc}/tags", json={"name": "doc-tag"}).status_code in (200, 201)
    # Extended by /gstack-ship test coverage audit (document search + project count).
    # Value: protects=a trashed document leaves document search and its project's document_count;
    # fails_when=the deleted_at filter is dropped from search_documents or _counts_for;
    # why_new=only the note search and note_count were checked; seam=none;
    # no_claim=MCP-side document search (forge_search covers notes above)
    assert doc in {d["id"] for d in env.get("/api/documents/search", params={"q": "doc to purge"}).json()}
    doc_count = env.get(f"/api/projects/{world['a']}").json()["document_count"]

    _ok(env, world["bound"], "forge_delete_document", {"document_id": doc, "confirm": True})
    assert env.get(f"/api/documents/{doc}").status_code == 404
    assert doc not in {d["id"] for d in env.get("/api/documents").json()}
    assert doc not in {d["id"] for d in env.get("/api/documents/search", params={"q": "doc to purge"}).json()}
    assert env.get(f"/api/projects/{world['a']}").json()["document_count"] == doc_count - 1
    assert env.get(f"/api/documents/{doc}/export", params={"format": "txt"}).status_code == 404
    assert ("document", doc) in _trash_ids(env)
    assert ("document_deleted", "document", doc, "doc to purge") in _events(world["bound"][2])

    assert env.delete(f"/api/trash/document/{doc}").status_code == 204
    assert ("document", doc) not in _trash_ids(env)
    assert env.delete(f"/api/trash/document/{doc}").status_code == 404
    assert env.post(f"/api/trash/document/{doc}/restore").status_code == 404

    async def leftovers(sm):
        async with sm() as db:
            row = await db.get(Document, doc)
            tags = (await db.execute(select(DocumentTagLink).where(DocumentTagLink.document_id == doc))).all()
            links = (
                await db.execute(
                    select(KnowledgeLink).where(
                        (KnowledgeLink.source_id == doc) | (KnowledgeLink.target_id == doc)
                    )
                )
            ).all()
            return row, tags, links

    assert _db(leftovers) == (None, [], [])


def test_unbound_and_browser_deletes_go_to_the_trash_too(env, world):
    """TODOS "Trash for browser and unbound-token deletes": every delete path
    is recoverable. The trash says who deleted the item (a token's name, or
    nobody for the browser), and a tagged, linked item comes back whole."""
    from app.models.note import Note

    by_unbound = _note(env, world, "unbound delete", project=None)
    _ok(env, world["admin"], "forge_delete_note", {"note_id": by_unbound, "confirm": True})
    by_browser = _note(env, world, "browser delete", project=None)
    other = _note(env, world, "browser delete partner", project=None)
    link = _ok(env, world["admin"], "forge_link_items", {
        "source_type": "note", "source_id": by_browser, "target_type": "note", "target_id": other,
    })["id"]
    # Tagged: tag assignments have a real foreign key.
    assert env.post(f"/api/knowledge/note/{by_browser}/tags", json={"name": "doomed"}).status_code in (200, 201)
    assert env.delete(f"/api/notes/{by_browser}").status_code == 204
    tagged_doc = _document(env, world, "tagged doc delete", project=None)
    assert env.post(f"/api/knowledge/document/{tagged_doc}/tags", json={"name": "doomed"}).status_code in (200, 201)
    assert env.delete(f"/api/documents/{tagged_doc}").status_code == 204
    unbound_doc = _document(env, world, "unbound doc delete", project=None)
    _ok(env, world["admin"], "forge_delete_document", {"document_id": unbound_doc, "confirm": True})

    # Hidden everywhere, like an agent's delete...
    for path in (f"/api/notes/{by_browser}", f"/api/documents/{tagged_doc}"):
        assert env.patch(path, json={"title": "x"}).status_code == 404
    assert env.delete(f"/api/notes/{by_browser}").status_code == 404
    assert env.get(f"/api/documents/{tagged_doc}").status_code == 404
    assert env.get(f"/api/knowledge/note/{other}/links").json() == []
    assert "not found" in _err(env, world["admin"], "forge_get_note", {"note_id": by_unbound}).lower()

    # ...and in the trash, with who deleted it.
    items = {(i["type"], i["id"]): i for i in _trash(env)["items"]}
    assert items[("note", by_unbound)]["deleted_by_token_name"] == "admin"
    assert items[("document", unbound_doc)]["deleted_by_token_id"] == world["admin"][2]
    for key in (("note", by_browser), ("document", tagged_doc)):
        assert items[key]["deleted_by_token_id"] is None and items[key]["deleted_by_token_name"] is None

    async def rows(sm):
        async with sm() as db:
            return [(await db.get(Note, i)).deleted_at is not None for i in (by_unbound, by_browser)]

    assert _db(rows) == [True, True]

    # Restore brings the browser-deleted note back with its tag and link.
    assert env.post(f"/api/trash/note/{by_browser}/restore").status_code == 200
    assert [lk["link_id"] for lk in env.get(f"/api/knowledge/note/{other}/links").json()] == [link]
    assert "doomed" in {t["name"] for t in env.get("/api/knowledge/tags").json()}
    # Delete forever still removes a tagged item for good.
    assert env.delete(f"/api/trash/document/{tagged_doc}").status_code == 204
    assert env.get(f"/api/documents/{tagged_doc}").status_code == 404
    assert ("document", tagged_doc) not in _trash_ids(env)


def test_trash_routes_refuse_live_items_unknown_types_and_cross_site_posts(env, world):
    live = _note(env, world, "live one")
    assert env.post(f"/api/trash/note/{live}/restore").status_code == 404
    assert env.delete(f"/api/trash/note/{live}").status_code == 404
    assert _ok(env, world["admin"], "forge_get_note", {"note_id": live})["id"] == live
    assert env.post(f"/api/trash/secret/{live}/restore").status_code == 422

    trashed = _note(env, world, "csrf target")
    _ok(env, world["bound"], "forge_delete_note", {"note_id": trashed, "confirm": True})
    from starlette.testclient import TestClient

    bare = TestClient(env.app, cookies=env.cookies)  # no X-Forge-Request, no JSON body
    assert bare.post(f"/api/trash/note/{trashed}/restore").status_code == 403
    assert bare.delete(f"/api/trash/note/{trashed}").status_code == 403
    assert ("note", trashed) in _trash_ids(env)


def test_trashed_end_is_still_scoped_for_unlink(env, world):
    """A link whose other end is in the trash still belongs to that end's
    project: a token bound elsewhere can't remove it."""
    a_note = _note(env, world, "a end")
    b_note = _note(env, world, "b end", project="b")
    link = _ok(env, world["admin"], "forge_link_items", {
        "source_type": "note", "source_id": a_note, "target_type": "note", "target_id": b_note,
    })["id"]
    _ok(env, world["bound"], "forge_delete_note", {"note_id": a_note, "confirm": True})
    bound_b = _connect(env, ALL, project_id=world["b"], name="beta agent")
    assert "Link not found" in _err(env, bound_b, "forge_unlink_items", {"link_id": link})
    # The token whose project holds both live and trashed ends may.
    own = _note(env, world, "own end")
    gone = _note(env, world, "own trashed end")
    own_link = _ok(env, world["admin"], "forge_link_items", {
        "source_type": "note", "source_id": own, "target_type": "note", "target_id": gone,
    })["id"]
    _ok(env, world["bound"], "forge_delete_note", {"note_id": gone, "confirm": True})
    assert _ok(env, world["bound"], "forge_unlink_items", {"link_id": own_link})["unlinked"] is True


def test_create_and_update_events_carry_the_title(env, world):
    created = _ok(env, world["bound"], "forge_create_note", {"title": "first title"})
    _ok(env, world["bound"], "forge_update_note", {"note_id": created["id"], "title": "second title"})
    doc = _ok(env, world["bound"], "forge_create_document", {"title": "doc title", "content": "<p>x</p>"})
    _ok(env, world["bound"], "forge_update_document", {"document_id": doc["id"], "pinned": True})
    events = _events(world["bound"][2])
    assert ("note_created", "note", created["id"], "first title") in events
    assert ("note_updated", "note", created["id"], "second title") in events
    assert ("document_created", "document", doc["id"], "doc title") in events
    assert ("document_updated", "document", doc["id"], "doc title") in events
    # The timeline API returns the title too.
    sessions = env.get("/api/agent-sessions").json()
    sid = next(s["id"] for s in sessions if s["token_id"] == world["bound"][2])
    rows = env.get(f"/api/agent-sessions/{sid}/events").json()
    assert any(r["ref_id"] == created["id"] and r["ref_title"] == "second title" for r in rows)


# ------------------------------------------------------------- retention ---


def test_purge_expired_removes_only_items_past_retention(env, world):
    from app.models.base import utcnow
    from app.models.note import Note
    from app.services.trash import service as trash_service

    old = _note(env, world, "old trash")
    recent = _note(env, world, "recent trash")
    for note in (old, recent):
        _ok(env, world["bound"], "forge_delete_note", {"note_id": note, "confirm": True})

    async def age_and_purge(sm):
        async with sm() as db:
            await db.execute(update(Note).where(Note.id == old).values(deleted_at=utcnow() - timedelta(days=31)))
            await db.execute(update(Note).where(Note.id == recent).values(deleted_at=utcnow() - timedelta(days=29)))
            await db.commit()
        async with sm() as db:
            purged = await trash_service.purge_expired(db, utcnow())
        async with sm() as db:
            return purged, await db.get(Note, old), (await db.get(Note, recent)) is not None

    purged, old_row, recent_kept = _db(age_and_purge)
    assert purged >= 1 and old_row is None and recent_kept
    ids = _trash_ids(env)
    assert ("note", old) not in ids and ("note", recent) in ids


def test_trash_list_shows_a_140_character_excerpt(env, world):
    # Value: protects=the Trash list excerpt is the item's first 140 characters (now cut in SQL);
    # fails_when=the substr length or column changes; why_new=no test read the excerpt; seam=none;
    # no_claim=memory use of the list (not measured)
    body = "x" * 500
    note = _note(env, world, "long trash", content=body)
    _ok(env, world["bound"], "forge_delete_note", {"note_id": note, "confirm": True})
    item = next(i for i in _trash(env)["items"] if i["id"] == note)
    assert item["excerpt"] == body[:140]
    assert env.post(f"/api/trash/note/{note}/restore").status_code == 200


def test_trash_list_pages_newest_first_across_notes_and_documents(env, world):
    # Value: protects=GET /api/trash returns one page (limit/offset) of the merged notes+documents
    # list, newest deletion first, with total and next_offset; fails_when=the page slices each
    # table instead of the merge, drops the order, or next_offset is off by one at the end;
    # why_new=review note: the list had no pagination; seam=none; no_claim=performance on large trashes
    from app.models.base import utcnow
    from app.models.document import Document
    from app.models.note import Note

    for i in _trash(env, limit=200)["items"]:
        assert env.delete(f"/api/trash/{i['type']}/{i['id']}").status_code == 204
    made = [("note", _note(env, world, f"page n{i}")) for i in range(3)]
    made += [("document", _document(env, world, f"page d{i}")) for i in range(2)]
    for item_type, item_id in made:  # browser deletes: no per-token rate limit
        assert env.delete(f"/api/{item_type}s/{item_id}").status_code in (200, 204)

    # Interleave the two tables: newest first is d1, n2, d0, n1, n0.
    order = [("document", made[4][1]), ("note", made[2][1]), ("document", made[3][1]), ("note", made[1][1]), ("note", made[0][1])]

    async def stamp(sm):
        now = utcnow()
        async with sm() as db:
            for age, (item_type, item_id) in enumerate(order):
                model = Note if item_type == "note" else Document
                await db.execute(update(model).where(model.id == item_id).values(deleted_at=now - timedelta(minutes=age)))
            await db.commit()

    _db(stamp)
    first = _trash(env, limit=2)
    assert [(i["type"], i["id"]) for i in first["items"]] == order[:2]
    assert first["total"] == 5 and first["next_offset"] == 2
    second = _trash(env, limit=2, offset=2)
    assert [(i["type"], i["id"]) for i in second["items"]] == order[2:4] and second["next_offset"] == 4
    last = _trash(env, limit=2, offset=4)
    assert [(i["type"], i["id"]) for i in last["items"]] == order[4:] and last["next_offset"] is None
    assert _trash(env)["next_offset"] is None  # default page (50) holds all five
    assert env.get("/api/trash", params={"limit": 0}).status_code == 422
    assert env.get("/api/trash", params={"limit": 201}).status_code == 422


def test_purge_runs_in_batches_and_stops_at_the_batch_cap(env, world):
    # Value: protects=the purge deletes in short batches (each its own write transaction) and one run
    # stops after max_batches, so a restore never waits behind one long purge; fails_when=batching
    # drops items between batches or ignores the cap; why_new=review note: a long purge could hold
    # the lock past the busy timeout; seam=none; no_claim=lock hold times (not measured)
    from app.models.base import utcnow
    from app.models.note import Note
    from app.services.trash import service as trash_service

    notes = [_note(env, world, f"batch {i}") for i in range(5)]
    for note in notes:
        assert env.delete(f"/api/notes/{note}").status_code in (200, 204)

    async def age_and_purge(sm):
        async with sm() as db:
            await db.execute(update(Note).where(Note.id.in_(notes)).values(deleted_at=utcnow() - timedelta(days=31)))
            await db.commit()
        async with sm() as db:
            capped = await trash_service.purge_expired(db, utcnow(), batch_size=2, max_batches=1)
        async with sm() as db:
            rest = await trash_service.purge_expired(db, utcnow(), batch_size=2)
        async with sm() as db:
            left = [n for n in notes if await db.get(Note, n) is not None]
        return capped, rest, left

    capped, rest, left = _db(age_and_purge)
    assert capped == 2 and rest >= 3 and left == []


def test_restore_while_the_write_lock_is_held_is_a_try_again_not_a_500(env, world):
    # Value: protects=restore and delete forever answer 503 trash_busy when another writer holds the
    # SQLite write lock past the busy timeout; fails_when=the OperationalError escapes as a 500;
    # why_new=review note; seam=a raw sqlite3 connection holding BEGIN IMMEDIATE stands in for a
    # long purge; no_claim=how long the busy timeout is (SQLite's default, about 5 s)
    import sqlite3

    from app.core.config import get_settings

    note = _note(env, world, "locked out")
    assert env.delete(f"/api/notes/{note}").status_code in (200, 204)
    holder = sqlite3.connect(get_settings().database_path, timeout=0)
    try:
        holder.execute("BEGIN IMMEDIATE")
        busy = env.post(f"/api/trash/note/{note}/restore")
        assert busy.status_code == 503, busy.text
        assert busy.json()["error"]["code"] == "trash_busy"
        gone = env.delete(f"/api/trash/note/{note}")
        assert gone.status_code == 503 and gone.json()["error"]["code"] == "trash_busy"
    finally:
        holder.rollback()
        holder.close()
    assert env.post(f"/api/trash/note/{note}/restore").status_code == 200


# ---------------------------------------------------------------- backup ---


async def test_backup_round_trip_keeps_trashed_notes_trashed():
    from app.models.base import utcnow
    from app.models.note import Note
    from app.services.settings import backup

    stamp = utcnow()

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return self

        def all(self):
            return self._rows

    note = Note(id="n1", title="t", content="c", deleted_at=stamp, deleted_by_token_id="tok")

    class _Session:
        async def execute(self, stmt):
            entity = stmt.column_descriptions[0]["entity"]
            return _Result([note] if entity is Note else [])

    bundle = await backup.export_backup(_Session())
    exported = bundle["notes"][0]
    assert exported["deleted_by_token_id"] == "tok"
    assert backup._parse_time(exported["deleted_at"]) == stamp
    assert backup._parse_time(None) is None and backup._parse_time("not a time") is None


# ------------------------------------------------------------- migration ---


def _alembic_config():
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return cfg


def test_migration_0014_downgrade_purges_trash_and_keeps_fts_then_upgrades_again():
    from alembic import command
    from app.core.config import get_settings

    previous = os.environ.get("FORGE_DATA_DIR")
    tmp_dir = tempfile.mkdtemp(prefix="forge-trash-migration-")
    os.environ["FORGE_DATA_DIR"] = tmp_dir
    get_settings.cache_clear()
    try:
        cfg = _alembic_config()
        command.upgrade(cfg, "head")
        engine = sa.create_engine(f"sqlite:///{Path(tmp_dir) / 'forge.db'}")

        def columns(table):
            return {c["name"] for c in sa.inspect(engine).get_columns(table)}

        assert {"deleted_at", "deleted_by_token_id"} <= columns("notes")
        assert {"deleted_at", "deleted_by_token_id"} <= columns("documents")
        assert "ref_title" in columns("agent_events")
        with engine.begin() as conn:
            for nid, deleted in (("live", None), ("gone", "2026-12-01 00:00:00")):
                conn.execute(
                    sa.text(
                        "INSERT INTO notes (id, title, content, color, pos_x, pos_y, width, height, z_index, "
                        "pinned, archived, created_at, updated_at, deleted_at) VALUES (:id, :id, 'wombat', "
                        "'#fff', 0, 0, 1, 1, 0, 0, 0, '2026-01-01', '2026-01-01', :deleted)"
                    ),
                    {"id": nid, "deleted": deleted},
                )
            conn.execute(sa.text(
                "INSERT INTO knowledge_links (id, source_type, source_id, target_type, target_id, created_at) "
                "VALUES ('l1', 'note', 'gone', 'note', 'live', '2026-01-01')"
            ))
        engine.dispose()

        command.downgrade(cfg, "0013")
        engine = sa.create_engine(f"sqlite:///{Path(tmp_dir) / 'forge.db'}")
        assert "deleted_at" not in columns("notes") and "deleted_by_token_id" not in columns("documents")
        assert "ref_title" not in columns("agent_events")
        with engine.begin() as conn:
            assert [r[0] for r in conn.execute(sa.text("SELECT id FROM notes"))] == ["live"]
            assert conn.execute(sa.text("SELECT count(*) FROM knowledge_links")).scalar_one() == 0
            # The FTS triggers survived (no table copy): a new note is searchable.
            conn.execute(sa.text(
                "INSERT INTO notes (id, title, content, color, pos_x, pos_y, width, height, z_index, pinned, "
                "archived, created_at, updated_at) VALUES ('new', 'n', 'platypus', '#fff', 0, 0, 1, 1, 0, 0, 0, "
                "'2026-01-01', '2026-01-01')"
            ))
            hits = conn.execute(sa.text(
                "SELECT notes.id FROM notes JOIN notes_fts ON notes.rowid = notes_fts.rowid "
                "WHERE notes_fts MATCH 'platypus OR wombat' ORDER BY notes.id"
            )).scalars().all()
            assert hits == ["live", "new"]
        engine.dispose()

        command.upgrade(cfg, "head")
        engine = sa.create_engine(f"sqlite:///{Path(tmp_dir) / 'forge.db'}")
        assert {"deleted_at", "deleted_by_token_id"} <= columns("notes")
        assert "ix_notes_deleted_at" in {i["name"] for i in sa.inspect(engine).get_indexes("notes")}
        assert "ix_documents_deleted_at" in {i["name"] for i in sa.inspect(engine).get_indexes("documents")}
        engine.dispose()
    finally:
        if previous is None:
            os.environ.pop("FORGE_DATA_DIR", None)
        else:
            os.environ["FORGE_DATA_DIR"] = previous
        get_settings.cache_clear()


# ------------------------------------------- timeline rows link to items ---


def test_timeline_rows_report_the_state_of_the_item_they_mention(env, world):
    """TODOS "Timeline rows link to the item they mention": each note,
    document or link event says whether its item is live, in the trash or
    gone, so the row can open it (or its trash entry)."""
    live = _ok(env, world["bound"], "forge_create_note", {"title": "still here"})["id"]
    trashed = _ok(env, world["bound"], "forge_create_document", {"title": "binned", "content": "<p>x</p>"})["id"]
    gone = _ok(env, world["bound"], "forge_create_note", {"title": "really gone"})["id"]
    link = _ok(env, world["bound"], "forge_link_items", {
        "source_type": "note", "source_id": live, "target_type": "document", "target_id": trashed,
    })["id"]
    _ok(env, world["bound"], "forge_delete_document", {"document_id": trashed, "confirm": True})
    _ok(env, world["admin"], "forge_delete_note", {"note_id": gone, "confirm": True})
    assert env.delete(f"/api/trash/note/{gone}").status_code == 204  # gone for good
    other = _ok(env, world["bound"], "forge_create_note", {"title": "unlink me"})["id"]
    dropped = _ok(env, world["bound"], "forge_link_items", {
        "source_type": "note", "source_id": live, "target_type": "note", "target_id": other,
    })["id"]
    _ok(env, world["bound"], "forge_unlink_items", {"link_id": dropped})

    sessions = env.get("/api/agent-sessions").json()
    sid = next(s["id"] for s in sessions if s["token_id"] == world["bound"][2])
    rows = env.get(f"/api/agent-sessions/{sid}/events").json()

    def row(type_, ref_id):
        return next(r for r in rows if r["type"] == type_ and r["ref_id"] == ref_id)

    assert row("note_created", live)["ref_state"] == "live"
    assert row("document_created", trashed)["ref_state"] == "trashed"
    assert row("document_deleted", trashed)["ref_state"] == "trashed"
    assert row("note_created", gone)["ref_state"] == "deleted"
    linked = row("items_linked", link)
    assert linked["ref_state"] == "live"
    assert sorted((i["type"], i["id"], i["title"], i["state"]) for i in linked["link_items"]) == [
        ("document", trashed, "binned", "trashed"),
        ("note", live, "still here", "live"),
    ]
    unlinked = row("items_unlinked", dropped)
    assert unlinked["ref_state"] == "deleted" and unlinked["link_items"] is None
    # Rows that mention no item carry no state.
    bound_row = next(r for r in rows if r["type"] == "session_bound")
    assert bound_row["ref_state"] is None and bound_row["link_items"] is None

    # Restoring moves the item back to "live".
    assert env.post(f"/api/trash/document/{trashed}/restore").status_code == 200
    rows = env.get(f"/api/agent-sessions/{sid}/events").json()
    assert row("document_deleted", trashed)["ref_state"] == "live"


# ------------------------------------------------- delete rate limit ---
# TODOS "Per-token delete rate limit for agent deletes": a steered agent
# can't trash (or, unbound, permanently delete) a whole project in one burst.


@pytest.fixture
def clock(monkeypatch):
    """The limiter's clock, advanced by hand."""
    from app.mcp.tools import _common

    now = [1000.0]
    monkeypatch.setattr(_common, "_clock", lambda: now[0])
    monkeypatch.setattr(_common, "DELETE_LIMIT", 3)
    return now


def _live(env, kind, item_id):
    """The item exists and is not in the trash."""
    from app.models.document import Document
    from app.models.note import Note

    model = {"note": Note, "document": Document}[kind]

    async def read(sm):
        async with sm() as db:
            row = (await db.execute(select(model.deleted_at).where(model.id == item_id))).first()
            return row is not None and row[0] is None

    return _db(read)


def test_a_token_is_refused_deletes_past_the_per_minute_limit(env, world, clock):
    burst = _connect(env, ALL, project_id=world["a"], name="burst agent")
    _ok(env, burst, "forge_start_session")
    notes = [_note(env, world, f"burst {i}") for i in range(3)]
    doc = _document(env, world, "burst doc")
    for note in notes[:2]:
        _ok(env, burst, "forge_delete_note", {"note_id": note, "confirm": True})
    _ok(env, burst, "forge_delete_document", {"document_id": doc, "confirm": True})

    refused = _err(env, burst, "forge_delete_note", {"note_id": notes[2], "confirm": True})
    assert "[delete_rate_limited]" in refused and "3 notes or documents per minute" in refused
    assert _live(env, "note", notes[2]), "a refused delete must not delete"
    _err(env, burst, "forge_delete_note", {"note_id": notes[2], "confirm": True})
    # The timeline says so once per window, not once per retry.
    refusals = [e for e in _events(burst[2]) if e[0] == "delete_refused"]
    assert refusals == [("delete_refused", "note", notes[2], "burst 2")]

    clock[0] += 61  # the window slides
    _ok(env, burst, "forge_delete_note", {"note_id": notes[2], "confirm": True})
    assert not _live(env, "note", notes[2])


def test_the_limit_is_per_token_and_covers_unbound_tokens(env, world, clock):
    first = _connect(env, ALL, project_id=world["a"], name="first agent")
    second = _connect(env, ALL, project_id=world["a"], name="second agent")
    admin = _connect(env, ALL, name="second admin")
    for conn in (first, second):
        for i in range(3):
            _ok(env, conn, "forge_delete_note", {"note_id": _note(env, world, f"per token {i}"), "confirm": True})
    for i in range(3):
        _ok(env, admin, "forge_delete_note", {"note_id": _note(env, world, f"unbound {i}"), "confirm": True})
    permanent = _note(env, world, "unbound keep")
    assert "[delete_rate_limited]" in _err(env, admin, "forge_delete_note", {"note_id": permanent, "confirm": True})
    assert _live(env, "note", permanent)


def test_failed_deletes_use_no_slot(env, world, clock):
    conn = _connect(env, ALL, project_id=world["a"], name="clumsy agent")
    for _ in range(4):
        _err(env, conn, "forge_delete_note", {"note_id": "no-such-note", "confirm": True})
        _err(env, conn, "forge_delete_note", {"note_id": _note(env, world, "unconfirmed"), "confirm": False})
    for i in range(3):
        _ok(env, conn, "forge_delete_note", {"note_id": _note(env, world, f"after misses {i}"), "confirm": True})
