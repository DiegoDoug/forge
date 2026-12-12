from __future__ import annotations

import json
import os
import tempfile

# This is the first test module in the suite that boots the real FastAPI app
# (to exercise routes/workbench.py end-to-end) - Settings and the DB engine
# are both @lru_cache'd process-wide and read on first import/use. Give it
# its own throwaway data dir so repeated test runs don't collide with a
# previously-completed /api/setup from an earlier run, mirroring the pattern
# conftest.py already uses for FORGE_DATA_DIR/FORGE_MASTER_KEY.
os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-workbench-test-")

import pytest  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from app.core.errors import AppError  # noqa: E402
from app.main import app  # noqa: E402
from app.models import *  # noqa: E402,F401,F403 (register every table on SQLModel.metadata)
from app.models.activity import ActivityLog  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.note import Note  # noqa: E402
from app.services import workbench as workbench_service  # noqa: E402

# ---------------------------------------------------------------------------
# Unit tests - services/workbench.py, each against its own isolated in-memory DB
# ---------------------------------------------------------------------------


@pytest.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        yield session
    await engine.dispose()


async def test_get_layout_creates_default_row_on_first_access(db_session):
    layout = await workbench_service.get_layout(db_session)
    assert layout.id == 1
    assert json.loads(layout.panels) == workbench_service.DEFAULT_LAYOUT_PANELS
    assert json.loads(layout.pinned_tools) == workbench_service.DEFAULT_PINNED_TOOLS


async def test_get_layout_is_idempotent(db_session):
    first = await workbench_service.get_layout(db_session)
    second = await workbench_service.get_layout(db_session)
    assert first.id == second.id == 1


async def test_update_layout_accepts_unrecognized_panel_type(db_session):
    # Load-bearing: proves panel `type` is NOT enum-validated (ADR-0002 /
    # 06_API.md §2) - an unregistered type is structurally valid and simply
    # renders nothing until a matching frontend panel exists.
    layout = await workbench_service.update_layout(
        db_session, panels=[{"type": "recent_projects", "visible": False}], pinned_tools=[]
    )
    assert json.loads(layout.panels) == [{"type": "recent_projects", "visible": False}]


async def test_update_layout_rejects_duplicate_panel_type(db_session):
    with pytest.raises(AppError) as exc_info:
        await workbench_service.update_layout(
            db_session,
            panels=[{"type": "recent_notes", "visible": True}, {"type": "recent_notes", "visible": False}],
            pinned_tools=[],
        )
    assert exc_info.value.status_code == 422


async def test_update_layout_rejects_panel_missing_a_field(db_session):
    with pytest.raises(AppError) as exc_info:
        await workbench_service.update_layout(db_session, panels=[{"type": "recent_notes"}], pinned_tools=[])
    assert exc_info.value.status_code == 422


async def test_update_layout_rejects_unknown_pinned_tool(db_session):
    with pytest.raises(AppError) as exc_info:
        await workbench_service.update_layout(db_session, panels=[], pinned_tools=["not_a_real_tool"])
    assert exc_info.value.status_code == 422


async def test_update_layout_maps_legacy_pins_and_drops_retired_ones(db_session):
    # An older open tab still sends M1's retired keys: they are mapped
    # (Converter / Developer Toolkit -> the Tools page) or dropped (Search,
    # Prompt Studio, Model Playground), and duplicates collapse, in order.
    layout = await workbench_service.update_layout(
        db_session,
        panels=[],
        pinned_tools=["converters", "jwt", "prompt_studio", "developer_toolkit", "search", "secrets"],
    )
    assert json.loads(layout.pinned_tools) == ["tools", "jwt", "secrets"]


async def test_reset_layout_restores_the_default_layout(db_session):
    await workbench_service.update_layout(
        db_session, panels=[{"type": "recent_notes", "visible": False}], pinned_tools=["secrets"]
    )
    layout = await workbench_service.reset_layout(db_session)
    assert json.loads(layout.panels) == workbench_service.DEFAULT_LAYOUT_PANELS
    # 6, not 5: Phase 06 (Projects) added "recent_projects" to the default
    # panel set, per ADR-0005.
    assert len(json.loads(layout.panels)) == 6
    assert json.loads(layout.pinned_tools) == workbench_service.DEFAULT_PINNED_TOOLS
    assert json.loads(layout.pinned_tools) == ["secrets", "notes", "jwt", "json", "base64"]


async def test_get_workbench_matches_dashboard_shape_minus_recent_secrets(db_session):
    db_session.add(ActivityLog(action="created", entity_type="note", entity_id="abc", summary="Created a note"))
    db_session.add(Note(title="Hello", content="world", color="#fde68a"))
    # Extended by /gstack-ship test coverage audit (trashed notes stay off the Workbench).
    # Value: protects=Workbench recent_notes leaves out notes in the trash; fails_when=the
    # deleted_at filter is dropped from get_workbench's notes query; why_new=no workbench test had
    # a trashed note; seam=none; no_claim=the frontend panel rendering (service unit only)
    from app.models.base import utcnow

    db_session.add(Note(title="In the trash", content="x", color="#fde68a", deleted_at=utcnow()))
    await db_session.commit()

    data = (await workbench_service.get_workbench(db_session))["data"]

    assert "recent_secrets" not in data
    assert set(data.keys()) == {"version", "storage", "recent_activity", "recent_notes"}
    assert set(data["storage"].keys()) == {
        "database_bytes",
        "disk_total_bytes",
        "disk_used_bytes",
        "disk_free_bytes",
    }
    assert len(data["recent_activity"]) == 1
    assert data["recent_activity"][0]["action"] == "created"
    assert len(data["recent_notes"]) == 1
    assert data["recent_notes"][0]["title"] == "Hello"


# ---------------------------------------------------------------------------
# Integration tests - routes/workbench.py, against the real app over one
# shared TestClient (module-scoped, matching the single-instance nature of
# the underlying single-row workbench_layout table). Defined top-to-bottom in
# the order they must run: the first relies on no session existing yet, the
# rest run after /api/setup has established one.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_get_workbench_requires_a_session(client):
    response = client.get("/api/workbench")
    assert response.status_code == 401


def test_setup_then_get_workbench_returns_full_shape(client):
    setup_response = client.post("/api/setup", json={"master_password": "correct horse battery staple"})
    assert setup_response.status_code == 200

    response = client.get("/api/workbench")
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"layout", "data"}
    assert "recent_secrets" not in body["data"]
    assert len(body["layout"]["tool_catalog"]) == len(workbench_service.WORKBENCH_TOOL_KEYS)


def test_put_layout_valid_payload_is_reflected_on_get(client):
    put_response = client.put(
        "/api/workbench/layout",
        json={"panels": [{"type": "recent_notes", "visible": False}], "pinned_tools": ["secrets", "cron"]},
    )
    assert put_response.status_code == 200
    assert put_response.json()["panels"] == [{"type": "recent_notes", "visible": False}]

    get_response = client.get("/api/workbench")
    assert get_response.json()["layout"]["panels"] == [{"type": "recent_notes", "visible": False}]
    assert [p["key"] for p in get_response.json()["layout"]["pinned_tools"]] == ["secrets", "cron"]


def test_put_layout_rejects_unknown_pinned_tool(client):
    response = client.put("/api/workbench/layout", json={"panels": [], "pinned_tools": ["not_a_real_tool"]})
    assert response.status_code == 422


def test_put_layout_accepts_unrecognized_panel_type(client):
    # Confirms the §2 not-enum-validated behavior at the route level, not
    # just the service level (06_API.md §2).
    response = client.put(
        "/api/workbench/layout",
        json={"panels": [{"type": "recent_projects", "visible": False}], "pinned_tools": []},
    )
    assert response.status_code == 200
    assert response.json()["panels"] == [{"type": "recent_projects", "visible": False}]


def test_reset_layout_restores_defaults_confirmed_via_get(client):
    reset_response = client.post("/api/workbench/layout/reset")
    assert reset_response.status_code == 200
    assert reset_response.json()["panels"] == workbench_service.DEFAULT_LAYOUT_PANELS

    get_response = client.get("/api/workbench")
    assert get_response.json()["layout"]["panels"] == workbench_service.DEFAULT_LAYOUT_PANELS
    pinned_keys = [p["key"] for p in get_response.json()["layout"]["pinned_tools"]]
    assert pinned_keys == workbench_service.DEFAULT_PINNED_TOOLS


def test_serialize_layout_skips_pins_for_retired_tool_keys():
    # Regression, Phase 08 BUGS/BUG-0001. Pinned tools are user data persisted
    # against whatever catalog existed when they were saved. A consolidation
    # phase that retires a tool key (Phase 04 merged "ingest" into
    # "converters"; Phase 08 merged "generators"/"crypto"/"utilities" into
    # "developer_toolkit") leaves those keys behind in any layout that pinned
    # them. serialize_layout used to index WORKBENCH_TOOL_KEYS directly, so
    # such a layout raised KeyError -> 500 on GET /api/workbench, breaking the
    # entire Workbench for precisely the users who had pinned the retired
    # tool. A stale pin must be dropped, not fatal.
    layout = WorkbenchLayout(
        id=1,
        panels=json.dumps([{"type": "pinned_tools", "visible": True}]),
        pinned_tools=json.dumps(["notes", "generators", "secrets", "utilities"]),
    )

    serialized = workbench_service.serialize_layout(layout)

    # Since M1 the old Developer Toolkit keys map to the Tools page (once).
    assert [p["key"] for p in serialized["pinned_tools"]] == ["notes", "tools", "secrets"]
    assert all(p["available"] for p in serialized["pinned_tools"])
    catalog_keys = {entry["key"] for entry in serialized["tool_catalog"]}
    assert catalog_keys.isdisjoint({"generators", "crypto", "utilities", "developer_toolkit", "converters"})


def test_serialize_layout_maps_a_pre_m1_default_layout():
    # The default every install had before M1, as stored.
    layout = WorkbenchLayout(
        id=1,
        panels="[]",
        pinned_tools=json.dumps(["converters", "notes", "prompt_studio", "secrets", "search", "not_a_real_tool"]),
    )
    serialized = workbench_service.serialize_layout(layout)
    assert [p["key"] for p in serialized["pinned_tools"]] == ["tools", "notes", "secrets"]


def test_catalog_is_the_section_pins_plus_every_tool():
    keys = [entry["key"] for entry in workbench_service.serialize_layout(
        WorkbenchLayout(id=1, panels="[]", pinned_tools="[]")
    )["tool_catalog"]]
    # M2: Documents is part of the Notes space, so it is no longer a section pin.
    assert keys[:3] == ["secrets", "notes", "tools"]
    assert "documents" not in keys
    assert len(keys) == 3 + 30
    assert set(workbench_service.DEFAULT_PINNED_TOOLS) <= set(keys)


def test_serialize_layout_maps_a_saved_documents_pin_to_notes_once():
    # M2: a layout saved before the Notes space pinned Documents beside Notes.
    layout = WorkbenchLayout(
        id=1,
        panels="[]",
        pinned_tools=json.dumps(["documents", "secrets", "notes", "jwt"]),
    )
    serialized = workbench_service.serialize_layout(layout)
    assert [p["key"] for p in serialized["pinned_tools"]] == ["notes", "secrets", "jwt"]


async def test_update_layout_maps_a_documents_pin_from_an_older_tab(db_session):
    layout = await workbench_service.update_layout(db_session, panels=[], pinned_tools=["documents", "notes"])
    assert json.loads(layout.pinned_tools) == ["notes"]


async def test_recent_notes_include_documents_newest_first(db_session):
    from datetime import timedelta

    from app.models.base import utcnow

    now = utcnow()
    db_session.add(Note(title="Old note", content="", color="#fde68a", updated_at=now - timedelta(hours=2)))
    db_session.add(Document(title="New doc", content="<p>x</p>", updated_at=now - timedelta(minutes=5)))
    db_session.add(Document(title="Trashed doc", content="", updated_at=now, deleted_at=now))
    db_session.add(Note(title="Archived", content="", color="#fde68a", archived=True, updated_at=now))
    await db_session.commit()

    recent = (await workbench_service.get_workbench(db_session))["data"]["recent_notes"]

    assert [(item["type"], item["title"]) for item in recent] == [("document", "New doc"), ("note", "Old note")]
    assert recent[0]["color"] is None


async def test_recent_notes_title_an_untitled_note_by_its_first_line(db_session):
    # Regression (ship review): Home said "Untitled" while the Notes list
    # showed the same note under its first line.
    db_session.add(Note(title="", content="\n  Rotate the staging keys\nmore", color="#fde68a"))
    db_session.add(Note(title="", content="   \n", color="#fde68a"))
    await db_session.commit()

    recent = (await workbench_service.get_workbench(db_session))["data"]["recent_notes"]

    assert sorted(item["title"] for item in recent) == ["Rotate the staging keys", "Untitled"]


async def test_recent_notes_keep_the_six_newest_across_both_types(db_session):
    from datetime import timedelta

    from app.models.base import utcnow

    now = utcnow()
    for i in range(6):
        db_session.add(Note(title=f"n{i}", content="", color="#fde68a", updated_at=now - timedelta(minutes=2 * i + 1)))
        db_session.add(Document(title=f"d{i}", content="", updated_at=now - timedelta(minutes=2 * i)))
    await db_session.commit()

    recent = (await workbench_service.get_workbench(db_session))["data"]["recent_notes"]

    assert [item["title"] for item in recent] == ["d0", "n0", "d1", "n1", "d2", "n2"]
