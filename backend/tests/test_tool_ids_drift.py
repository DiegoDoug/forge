"""The backend's copy of the tool ID list must match the frontend's (M1).

The backend image is built from ./backend only, so it can't read
frontend/lib/tool-ids.json at run time; it keeps a copy instead. Edit both.
"""

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKEND_COPY = REPO / "backend" / "app" / "services" / "tool_ids.json"
FRONTEND_COPY = REPO / "frontend" / "lib" / "tool-ids.json"


def test_backend_tool_ids_match_frontend():
    if not FRONTEND_COPY.exists():
        pytest.skip("frontend checkout not present (backend-only image)")
    assert json.loads(BACKEND_COPY.read_text()) == json.loads(FRONTEND_COPY.read_text())


def test_tool_ids_are_unique_snake_case():
    ids = json.loads(BACKEND_COPY.read_text())
    assert len(ids) == len(set(ids))
    assert all(isinstance(i, str) and i.replace("_", "").isalnum() and i == i.lower() for i in ids)
