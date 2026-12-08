"""Server side of the parser parity fixtures (docs/designs/forge-front-door.md, M1).

Home decodes JWTs and checks cron expressions in the browser
(frontend/lib/detect/parsers.ts). The same fixture file is run through those
parsers by frontend/lib/detect/parity.test.mjs and through the server
endpoints here, so the two cannot drift apart unnoticed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.services.converters import cron
from app.services.crypto import service as crypto

FIXTURES = Path(__file__).resolve().parents[2] / "frontend" / "lib" / "detect" / "parity-fixtures.json"
DATA = json.loads(FIXTURES.read_text()) if FIXTURES.exists() else {"jwt": [], "cron": []}

pytestmark = pytest.mark.skipif(not FIXTURES.exists(), reason="frontend checkout not present")


@pytest.mark.parametrize("case", DATA["jwt"], ids=lambda c: c["token"][:20])
def test_jwt_decode_matches_fixture(case):
    if not case["valid"]:
        with pytest.raises(AppError):
            crypto.jwt_decode_unverified(case["token"])
        return
    decoded = crypto.jwt_decode_unverified(case["token"])
    assert decoded["header"] == case["header"]
    assert decoded["payload"] == case["payload"]


@pytest.mark.parametrize("case", DATA["cron"], ids=lambda c: c["expression"])
def test_cron_validity_matches_fixture(case):
    try:
        cron.parse_cron(case["expression"], 1)
        valid = True
    except Exception:  # noqa: BLE001 - any refusal counts as invalid
        valid = False
    assert valid is case["valid"]
