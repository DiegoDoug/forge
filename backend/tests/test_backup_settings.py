"""App settings in the Settings backup (TODOS.md "App settings in backups").

Backup version 2 adds a ``settings`` object with the instance settings that
belong to the user's setup: ``theme`` and ``agent_event_retention_days``
(null = the FORGE_AGENT_EVENT_RETENTION_DAYS default). The master password
hash and setup/creation timestamps are never exported. A version 1 bundle
(no ``settings``) still imports and leaves the current settings alone; a key
missing from ``settings`` is left alone too.
"""

from __future__ import annotations

import os
import tempfile

import pytest

ENV = "FORGE_AGENT_EVENT_RETENTION_DAYS"
RETENTION = "/api/settings/agent-event-retention"


@pytest.fixture(scope="module")
def client():
    from starlette.testclient import TestClient

    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    keys = ("FORGE_DATA_DIR", ENV)
    previous = {k: os.environ.get(k) for k in keys}
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-backup-settings-test-")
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
    return response.json() if response.content else None


def _set(client, *, theme: str, days: int | None) -> None:
    _ok(client.put("/api/settings/theme", json={"theme": theme}))
    _ok(client.put(RETENTION, json={"days": days}))


def _stored_days(client):
    return _ok(client.get(RETENTION))["stored_days"]


def _export(client) -> dict:
    return _ok(client.get("/api/settings/backup"))


def test_export_carries_the_settings_and_never_the_password_hash(client):
    _set(client, theme="light", days=12)
    bundle = _export(client)
    assert bundle["version"] == 2
    assert bundle["settings"] == {"theme": "light", "agent_event_retention_days": 12}
    text = str(bundle)
    assert "master_password" not in text and "argon2" not in text.lower()


def test_round_trip_restores_the_settings(client):
    _set(client, theme="light", days=12)
    bundle = _export(client)
    _set(client, theme="dark", days=None)
    result = _ok(client.post("/api/settings/backup/import", json=bundle))
    assert result["settings"] == 2
    assert _stored_days(client) == 12
    assert _export(client)["settings"] == {"theme": "light", "agent_event_retention_days": 12}


def test_a_saved_default_round_trips_as_null(client):
    _set(client, theme="system", days=None)
    bundle = _export(client)
    assert bundle["settings"]["agent_event_retention_days"] is None
    _set(client, theme="dark", days=3)
    _ok(client.post("/api/settings/backup/import", json=bundle))
    assert _stored_days(client) is None
    assert _export(client)["settings"]["theme"] == "system"


def test_a_version_1_backup_still_imports_and_leaves_the_settings_alone(client):
    _set(client, theme="light", days=9)
    old = {
        "version": 1,
        "exported_at": "2026-06-01T00:00:00+00:00",
        "folders": [],
        "tags": [],
        "secrets": [],
        "notes": [
            {"id": "old-note", "title": "from v1", "content": "kept", "color": "#fde68a", "pos_x": 0, "pos_y": 0}
        ],
    }
    result = _ok(client.post("/api/settings/backup/import", json=old))
    assert result["notes"] == 1 and result["settings"] == 0
    assert [n["id"] for n in _ok(client.get("/api/notes"))] == ["old-note"]
    assert _stored_days(client) == 9
    assert _export(client)["settings"] == {"theme": "light", "agent_event_retention_days": 9}


def test_a_key_missing_from_settings_is_left_alone(client):
    _set(client, theme="light", days=9)
    bundle = {**_export(client), "settings": {"theme": "dark"}}
    result = _ok(client.post("/api/settings/backup/import", json=bundle))
    assert result["settings"] == 1
    assert _export(client)["settings"] == {"theme": "dark", "agent_event_retention_days": 9}


@pytest.mark.parametrize(
    "settings",
    [
        {"agent_event_retention_days": 36501},
        {"agent_event_retention_days": -1},
        {"agent_event_retention_days": True},
        {"agent_event_retention_days": 1.5},
        {"theme": "x" * 21},
        {"theme": 5},
    ],
)
def test_bad_settings_refuse_the_whole_import(client, settings):
    _ok(client.post("/api/notes", json={"title": "still here", "content": ""}), 201)
    before = _ok(client.get("/api/notes"))
    days_before = _stored_days(client)
    bundle = {**_export(client), "notes": [], "settings": settings}
    response = client.post("/api/settings/backup/import", json=bundle)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"
    assert _ok(client.get("/api/notes")) == before, "nothing was replaced"
    assert _stored_days(client) == days_before


@pytest.mark.parametrize("version", [0, 3])
def test_an_unknown_backup_version_is_refused(client, version):
    bundle = {**_export(client), "version": version}
    response = client.post("/api/settings/backup/import", json=bundle)
    assert response.status_code == 422, response.text


async def test_the_service_checks_settings_before_replacing_anything():
    """import_backup called directly (not through the route's schema) still
    refuses bad settings before it deletes anything."""
    from app.services.settings import backup

    class _Untouchable:
        def __getattr__(self, name):
            raise AssertionError(f"the session was used ({name}) before the settings were checked")

    with pytest.raises(ValueError):
        await backup.import_backup(_Untouchable(), {"version": 2, "settings": {"agent_event_retention_days": -5}})
    with pytest.raises(ValueError):
        await backup.import_backup(_Untouchable(), {"version": 2, "settings": {"theme": None}})


@pytest.mark.parametrize("theme", ["", "x" * 21])
def test_a_theme_that_would_not_fit_a_backup_is_refused(client, theme):
    """PUT /api/settings/theme takes what a backup's settings take, so an
    export always restores."""
    assert client.put("/api/settings/theme", json={"theme": theme}).status_code == 422


def test_the_browser_can_read_the_saved_theme(client):
    """GET /api/settings/theme: the browser applies it after unlock (the
    server's copy wins over the browser's own)."""
    _ok(client.put("/api/settings/theme", json={"theme": "light"}))
    assert _ok(client.get("/api/settings/theme")) == {"theme": "light"}
    _ok(client.put("/api/settings/theme", json={"theme": "system"}))
    assert _ok(client.get("/api/settings/theme")) == {"theme": "system"}


def test_reading_the_theme_needs_the_browser_session(client):
    from starlette.testclient import TestClient

    anonymous = TestClient(client.app, headers={"X-Forge-Request": "1"})
    assert anonymous.get("/api/settings/theme").status_code == 401


def test_a_trashed_note_comes_back_from_a_backup_still_in_the_trash(client):
    # Generated by /gstack-ship test coverage audit.
    # Value: protects=import_backup restores a note's deleted_at, so a trashed note stays in the
    # Trash (not live) after a restore; fails_when=the import drops deleted_at/_parse_time and the
    # note comes back live; why_new=test_trash.py checks the export side only (fake session);
    # seam=none; no_claim=deleted_by_token_id for a token that no longer exists (browser delete only)
    live = _ok(client.post("/api/notes", json={"title": "kept live", "content": ""}), 201)["id"]
    binned = _ok(client.post("/api/notes", json={"title": "binned", "content": ""}), 201)["id"]
    _ok(client.delete(f"/api/notes/{binned}"), 204)
    trashed_at = next(i for i in _ok(client.get("/api/trash"))["items"] if i["id"] == binned)["deleted_at"]
    bundle = _export(client)
    # Restored after the export: the import must put it back in the trash.
    _ok(client.post(f"/api/trash/note/{binned}/restore"))

    _ok(client.post("/api/settings/backup/import", json=bundle))

    assert {n["id"] for n in _ok(client.get("/api/notes"))} >= {live}
    assert binned not in {n["id"] for n in _ok(client.get("/api/notes"))}
    assert client.patch(f"/api/notes/{binned}", json={"title": "x"}).status_code == 404
    items = {i["id"]: i for i in _ok(client.get("/api/trash"))["items"]}
    assert binned in items and live not in items
    assert items[binned]["deleted_at"] == trashed_at
    assert items[binned]["deleted_by_token_id"] is None


def test_an_overlong_stored_theme_is_left_out_so_the_backup_still_imports(client):
    # (warnings: a later review note asked that the drop not be silent.)
    # Value: protects=a theme longer than the import allows (storable before the length check) is
    # dropped from the export so the instance's own backup restores; fails_when=export writes it
    # back verbatim; why_new=review finding; seam=none; no_claim=none beyond protects
    import sqlite3

    from app.core.config import get_settings

    _set(client, theme="light", days=7)
    with sqlite3.connect(get_settings().database_path) as db:
        db.execute("UPDATE app_config SET theme = ?", ("y" * 30,))
    bundle = _export(client)
    assert "theme" not in bundle["settings"]
    assert bundle["settings"]["agent_event_retention_days"] == 7
    # Not silent: the export says what it left out (the Settings page shows it).
    assert len(bundle["warnings"]) == 1 and "theme was left out" in bundle["warnings"][0]
    _ok(client.post("/api/settings/backup/import", json=bundle))
    _set(client, theme="system", days=None)
