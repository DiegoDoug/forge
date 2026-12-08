"""The agent timeline retention setting in Settings (TODOS.md "Retention
setting in Settings UI").

Precedence: a value saved in Settings (``app_config.agent_event_retention_days``)
overrides the ``FORGE_AGENT_EVENT_RETENTION_DAYS`` default; clearing it
(``null``) goes back to the default. 0 keeps every event. The hourly prune
reads the value when it runs, so a change needs no restart.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.models import *  # noqa: F401,F403 (register every table)
from app.models.agent_session import AgentEvent
from app.models.app_config import AppConfig
from app.models.base import utcnow
from app.schemas.projects import ProjectCreateIn
from app.services.agent_sessions import service as broker
from app.services.mcp import tokens as tokens_service
from app.services.projects import service as projects_service
from app.services.settings import service as settings_service

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROUTE = "/api/settings/agent-event-retention"
ENV = "FORGE_AGENT_EVENT_RETENTION_DAYS"


# -------------------------------------------------------------------- API --


@pytest.fixture(scope="module")
def client():
    from starlette.testclient import TestClient

    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    keys = ("FORGE_DATA_DIR", "FORGE_MCP_ENABLED", ENV)
    previous = {k: os.environ.get(k) for k in keys}
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-retention-setting-test-")
    os.environ["FORGE_MCP_ENABLED"] = "true"
    os.environ[ENV] = "45"

    from app.main import create_app

    with TestClient(create_app(), headers={"X-Forge-Request": "1"}) as c:
        assert c.post("/api/setup", json={"master_password": "correct horse battery"}).status_code == 200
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
    return response.json()


def test_the_env_default_shows_until_a_value_is_saved_and_after_it_is_cleared(client):
    assert _ok(client.get(ROUTE)) == {"days": 45, "stored_days": None, "default_days": 45, "max_days": 36500}
    assert _ok(client.put(ROUTE, json={"days": 7})) == {
        "days": 7,
        "stored_days": 7,
        "default_days": 45,
        "max_days": 36500,
    }
    assert _ok(client.get(ROUTE))["days"] == 7
    assert _ok(client.put(ROUTE, json={"days": 0}))["days"] == 0, "0 keeps everything and overrides the default"
    assert _ok(client.put(ROUTE, json={"days": None})) == {
        "days": 45,
        "stored_days": None,
        "default_days": 45,
        "max_days": 36500,
    }


@pytest.mark.parametrize("days", [-1, 36501, 1.5, True, "30"])
def test_out_of_range_or_non_integer_values_are_refused(client, days):
    before = _ok(client.get(ROUTE))
    response = client.put(ROUTE, json={"days": days})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"
    assert _ok(client.get(ROUTE)) == before


def test_the_body_must_name_days(client):
    assert client.put(ROUTE, json={}).status_code == 422


def test_the_session_page_shows_the_saved_value(client):
    """GET /api/agent-sessions/{id} reports event_retention_days: the saved
    value, not the env default."""
    project = _ok(client.post("/api/projects", json={"name": "retention"}), 201)
    token = _ok(
        client.post(
            "/api/mcp/tokens",
            json={"name": "agent", "scopes": ["forge:read"], "project_id": project["id"]},
        ),
        201,
    )
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token['token']}",
    }
    init = client.post(
        "/mcp/",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        },
        headers=headers,
    )
    headers["mcp-session-id"] = init.headers["mcp-session-id"]
    client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "forge_start_session", "arguments": {}}},
        headers=headers,
    )
    session_id = next(s["id"] for s in _ok(client.get("/api/agent-sessions")) if s["token_id"] == token["id"])

    _ok(client.put(ROUTE, json={"days": 12}))
    assert _ok(client.get(f"/api/agent-sessions/{session_id}"))["event_retention_days"] == 12
    _ok(client.put(ROUTE, json={"days": None}))
    assert _ok(client.get(f"/api/agent-sessions/{session_id}"))["event_retention_days"] == 45


def test_reading_and_changing_need_the_browser_session(client):
    from starlette.testclient import TestClient

    anonymous = TestClient(client.app, headers={"X-Forge-Request": "1"})
    assert anonymous.get(ROUTE).status_code == 401
    assert anonymous.put(ROUTE, json={"days": 1}).status_code == 401
    # An MCP bearer token is not a browser session either.
    assert anonymous.get(ROUTE, headers={"Authorization": "Bearer anything"}).status_code == 401


@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_a_request_from_another_site_cannot_change_it(client, site):
    before = _ok(client.get(ROUTE))
    response = client.put(ROUTE, json={"days": 3}, headers={"Sec-Fetch-Site": site})
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "cross_site_request"
    assert _ok(client.get(ROUTE)) == before


# ---------------------------------------------------------------- service --


@pytest.fixture
async def sm():
    tmp = Path(tempfile.mkdtemp(prefix="forge-retention-setting-svc-"))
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


@pytest.fixture
def env_default(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv(ENV, "20")
    get_settings.cache_clear()
    yield 20
    monkeypatch.delenv(ENV)
    get_settings.cache_clear()


async def test_the_effective_value_is_the_saved_one_or_the_env_default(sm, env_default):
    async with sm() as db:
        assert await settings_service.agent_event_retention_days(db) == env_default, "no app_config row yet"
    async with sm() as db:
        await settings_service.set_agent_event_retention_days(db, 3)
    async with sm() as db:
        assert await settings_service.agent_event_retention_days(db) == 3
        assert (await db.execute(select(AppConfig.agent_event_retention_days))).scalar_one() == 3
    async with sm() as db:
        await settings_service.set_agent_event_retention_days(db, None)
    async with sm() as db:
        assert await settings_service.agent_event_retention_days(db) == env_default


async def test_the_sweeper_prunes_with_the_value_saved_at_run_time(sm, env_default, monkeypatch):
    """No restart: the value saved after the sweeper started is the one its
    next prune uses."""
    async with sm() as db:
        project, _ = await projects_service.create_project(db, ProjectCreateIn(name="forge"))
    async with sm() as db:
        token, _ = await tokens_service.issue(db, name="agent", scopes=["forge:read"], project_id=project.id)
    seqs = []
    for _ in range(3):
        async with sm() as db:
            seqs.append((await broker.record_tool_event(db, token.id, "search")).seq)
    async with sm() as db:
        # 10 days old: kept by the env default (20), pruned by a saved 5.
        await db.execute(
            update(AgentEvent).where(AgentEvent.seq.in_(seqs[:2])).values(created_at=utcnow() - timedelta(days=10))
        )
        await db.commit()
    async with sm() as db:
        await settings_service.set_agent_event_retention_days(db, 5)

    used: list[int] = []
    real_prune = broker.prune_agent_events

    async def recording_prune(db, at, *, retention_days):
        used.append(retention_days)
        return await real_prune(db, at, retention_days=retention_days)

    async def stop_after_prune(db):
        if used:
            raise asyncio.CancelledError

    monkeypatch.setattr(broker, "prune_agent_events", recording_prune)
    monkeypatch.setattr(broker, "expire_due", stop_after_prune)
    with pytest.raises(asyncio.CancelledError):
        await broker.run_expiry_sweeper(sm, interval_seconds=0, prune_initial_delay=0)
    assert used == [5]
    async with sm() as db:
        left = (await db.execute(select(AgentEvent.seq).where(AgentEvent.type == "search"))).scalars().all()
    assert left == [seqs[2]]


# -------------------------------------------------------------- migration --


def test_migration_0015_adds_and_drops_the_column():
    from alembic import command
    from alembic.config import Config

    from app.core.config import get_settings

    previous = os.environ.get("FORGE_DATA_DIR")
    tmp_dir = tempfile.mkdtemp(prefix="forge-retention-migration-")
    os.environ["FORGE_DATA_DIR"] = tmp_dir
    get_settings.cache_clear()
    try:
        cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))

        def columns():
            engine = sa.create_engine(f"sqlite:///{Path(tmp_dir) / 'forge.db'}")
            try:
                return {c["name"] for c in sa.inspect(engine).get_columns("app_config")}
            finally:
                engine.dispose()

        command.upgrade(cfg, "head")
        assert "agent_event_retention_days" in columns()
        command.downgrade(cfg, "0014")
        assert "agent_event_retention_days" not in columns()
        command.upgrade(cfg, "head")
        assert "agent_event_retention_days" in columns()
    finally:
        if previous is None:
            os.environ.pop("FORGE_DATA_DIR", None)
        else:
            os.environ["FORGE_DATA_DIR"] = previous
        get_settings.cache_clear()
