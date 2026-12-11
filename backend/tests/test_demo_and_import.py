"""M3 (docs/designs/forge-front-door.md): demo data and the secret match
check that a paste moved to the vault or a `.env` import runs first."""

from __future__ import annotations

import os
import tempfile

import pytest

HEADERS = {"X-Forge-Request": "1"}


@pytest.fixture(scope="module")
def client():
    from app.core.config import get_settings
    from app.database.session import get_engine, get_sessionmaker

    previous_data_dir = os.environ.get("FORGE_DATA_DIR")
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-demo-test-")

    from app.main import create_app
    from starlette.testclient import TestClient

    with TestClient(create_app()) as c:
        assert c.post("/api/setup", json={"master_password": "correct horse battery staple"}).status_code == 200
        yield c

    if previous_data_dir is None:
        os.environ.pop("FORGE_DATA_DIR", None)
    else:
        os.environ["FORGE_DATA_DIR"] = previous_data_dir
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


def _status(client):
    response = client.get("/api/demo", headers=HEADERS)
    assert response.status_code == 200
    return response.json()


def test_demo_data_loads_once_into_an_empty_forge_and_removes_cleanly(client):
    assert _status(client) == {"can_load": True, "loaded": {"secrets": 0, "notes": 0, "documents": 0}}

    loaded = client.post("/api/demo/load", headers=HEADERS)
    assert loaded.status_code == 201
    assert loaded.json() == {"secrets": 3, "notes": 3, "documents": 1}
    status = _status(client)
    assert status["can_load"] is False
    assert status["loaded"] == {"secrets": 3, "notes": 3, "documents": 1}

    # Demo items carry the demo tag and show up in the Notes space.
    items = client.get("/api/knowledge").json()["items"]
    assert len(items) == 4
    assert all(any(t["name"] == "demo" for t in item["tags"]) for item in items)
    secrets = client.get("/api/secrets/secrets").json()
    assert {s["name"] for s in secrets} == {"demo-stripe-key", "demo-postgres-url", "demo-webhook-secret"}
    assert all([t["name"] for t in s["tags"]] == ["demo"] for s in secrets)

    # Loading again is refused: the instance is no longer empty.
    again = client.post("/api/demo/load", headers=HEADERS)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "demo_not_empty"

    # The user's own note survives removal.
    own = client.post("/api/notes", json={"title": "Mine", "content": "keep me"}).json()
    removed = client.delete("/api/demo", headers=HEADERS)
    assert removed.status_code == 200
    assert removed.json() == {"secrets": 3, "notes": 3, "documents": 1}
    assert client.get("/api/secrets/secrets").json() == []
    assert [i["id"] for i in client.get("/api/knowledge").json()["items"]] == [own["id"]]
    assert all(t["name"] != "demo" for t in client.get("/api/secrets/tags").json())
    assert _status(client)["loaded"] == {"secrets": 0, "notes": 0, "documents": 0}

    client.delete(f"/api/notes/{own['id']}")


def test_demo_endpoints_refuse_cross_site_posts(client):
    response = client.post("/api/demo/load", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403


def test_a_failed_load_leaves_forge_empty(client, monkeypatch):
    from app.services import demo

    # Fail after the tag, secrets and notes are staged: nothing may be committed.
    monkeypatch.setattr(demo, "_DEMO_DOCUMENTS", None)
    with pytest.raises(TypeError):
        client.post("/api/demo/load", headers=HEADERS)
    status = _status(client)
    assert status["can_load"] is True
    assert status["loaded"] == {"secrets": 0, "notes": 0, "documents": 0}
    assert client.get("/api/secrets/secrets").json() == []


def test_match_reports_existing_names_and_whether_the_value_matches(client):
    value = "sk" + "_live_" + "matchTestValue0000000"
    created = client.post("/api/secrets/secrets", json={"name": "stripe", "value": value}).json()
    response = client.post(
        "/api/secrets/secrets/match",
        json={"items": [{"name": "stripe", "value": value}, {"name": "stripe", "value": "other"}, {"name": "new", "value": "x"}]},
    )
    assert response.status_code == 200
    assert response.json() == [
        {"name": "stripe", "secret_id": created["id"], "value_matches": True},
        {"name": "stripe", "secret_id": created["id"], "value_matches": False},
        {"name": "new", "secret_id": None, "value_matches": False},
    ]
    # The stored value is never in the response.
    assert value not in response.text
    client.delete(f"/api/secrets/secrets/{created['id']}")
