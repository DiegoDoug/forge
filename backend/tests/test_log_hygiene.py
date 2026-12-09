"""Pasted input never reaches a server log (docs/designs/forge-front-door.md, M1).

Search fields send what the user typed or pasted as `?q=`, and that can be a
token or a connection string. These tests check every place the value could
be written: uvicorn's access log, nginx's access and error logs, a 422 body,
and the log line and body of a 500 raised by a failing SQL query.
"""

from __future__ import annotations

import json
import logging
import logging.config
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from starlette.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import _without_query_input
from app.core.log_filters import StripQueryFilter, strip_query
from app.database.session import get_engine, get_sessionmaker

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
MARKER = "forgeMarker7f3c9d"


# --- uvicorn access-log filter -------------------------------------------------


def test_strip_query_keeps_the_path_only():
    assert strip_query(f"/api/search?q={MARKER}") == "/api/search"
    assert strip_query("/api/notes") == "/api/notes"


def test_filter_rewrites_the_uvicorn_access_record():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"/api/search?q={MARKER}", "1.1", 200),
        None,
    )
    assert StripQueryFilter().filter(record) is True
    assert MARKER not in record.getMessage()
    assert "/api/search" in record.getMessage()


def _dockerfile_cmd() -> list[str]:
    for line in (BACKEND / "Dockerfile").read_text().splitlines():
        if line.startswith("CMD ["):
            return json.loads(line[len("CMD ") :])
    raise AssertionError("no CMD in backend/Dockerfile")


def test_dockerfile_cmd_passes_the_log_config():
    argv = _dockerfile_cmd()
    assert "--log-config" in argv
    path = argv[argv.index("--log-config") + 1]
    config = json.loads((BACKEND / path).read_text())
    # Existing loggers (backup, sweepers, forge.errors) keep their output.
    assert config["disable_existing_loggers"] is False
    assert "strip_query" in config["loggers"]["uvicorn.access"]["filters"]
    logging.config.dictConfig(config)  # loads without error


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process handling")
def test_real_uvicorn_access_log_has_no_query_string():
    """Runs uvicorn with the Dockerfile's options and reads its real output."""
    argv = _dockerfile_cmd()
    options = argv[argv.index("app.main:app") + 1 :]
    kept: list[str] = []
    skip = False
    for item in options:
        if skip:
            skip = False
            continue
        if item in ("--host", "--port"):
            skip = True
            continue
        kept.append(item)

    port = _free_port()
    env = {
        **os.environ,
        "FORGE_DATA_DIR": tempfile.mkdtemp(prefix="forge-access-log-"),
        "FORGE_MASTER_KEY": "log-hygiene-synthetic-master-key-0123456789",
    }
    out_path = Path(env["FORGE_DATA_DIR"]) / "uvicorn.log"
    with out_path.open("wb") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port), *kept],
            cwd=BACKEND,
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:  # pragma: no cover
                raise AssertionError("uvicorn did not start")
            for path in ("/api/search", "/api/notes/search", "/api/documents/search"):
                httpx.get(f"{base}{path}", params={"q": MARKER}, timeout=5)
            time.sleep(0.3)
        finally:
            proc.terminate()
            proc.wait(timeout=15)
    log = out_path.read_text()
    assert "/api/notes/search" in log, log  # the access log did record the requests
    assert MARKER not in log


# --- nginx ---------------------------------------------------------------------


def test_nginx_logs_paths_only():
    conf = (REPO / "docker" / "nginx.conf").read_text()
    formats = re.findall(r"log_format\s+(\w+)\s+'([^;]*)';", conf)
    assert formats, "nginx.conf defines no log_format"
    for _, fmt in formats:
        for var in ("$request ", '$request"', "$request_uri", "$args", "$query_string", "$http_referer", "$arg_"):
            assert var not in fmt, f"log_format logs {var.strip()}"
        assert "$uri" in fmt
    access_logs = re.findall(r"access_log\s+([^;]+);", conf)
    assert access_logs, "nginx.conf sets no access_log"
    names = {name for name, _ in formats}
    for directive in access_logs:
        parts = directive.split()
        assert parts[0] == "off" or (len(parts) >= 2 and parts[1] in names), directive
    # The server-level access_log is set before the first location, so every
    # location inherits it.
    first_location = re.search(r"^\s*location\s", conf, re.MULTILINE)
    first_access_log = re.search(r"^\s*access_log\s", conf, re.MULTILINE)
    assert first_location and first_access_log and first_access_log.start() < first_location.start()
    assert re.search(r"error_log\s+\S+\s+crit;", conf)


# --- response bodies and the 500 log line ---------------------------------------


@pytest.fixture(scope="module")
def client():
    # Its own data dir and a fresh app, with the process-wide settings and
    # engine caches cleared before and after, so this module's /api/setup
    # never leaks into another module's database.
    from app.main import create_app

    previous = os.environ.get("FORGE_DATA_DIR")
    for cache in (get_settings, get_engine, get_sessionmaker):
        cache.cache_clear()
    os.environ["FORGE_DATA_DIR"] = tempfile.mkdtemp(prefix="forge-log-hygiene-test-")
    try:
        with TestClient(create_app(), raise_server_exceptions=False) as c:
            assert c.post("/api/setup", json={"master_password": "correct horse battery staple"}).status_code == 200
            yield c
    finally:
        if previous is None:
            os.environ.pop("FORGE_DATA_DIR", None)
        else:
            os.environ["FORGE_DATA_DIR"] = previous
        for cache in (get_settings, get_engine, get_sessionmaker):
            cache.cache_clear()


def _server_log(caplog) -> str:
    """What the server logged. The test client's own httpx logger records the
    URL it requested; that is the client side of a test, not a server log."""
    lines = []
    for record in caplog.records:
        if record.name.startswith("httpx"):
            continue
        lines.append(f"{record.getMessage()}\n{record.exc_text or ''}")
        if record.exc_info and not record.exc_text:
            lines.append(logging.Formatter().formatException(record.exc_info))
    return "\n".join(lines)


def test_query_validation_error_does_not_echo_the_value(client, caplog):
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/trash", params={"limit": MARKER})
    assert response.status_code == 422
    assert MARKER not in response.text
    assert MARKER not in _server_log(caplog)


def test_body_validation_errors_keep_their_input():
    error = {"loc": ("body", "name"), "msg": "bad", "input": "x"}
    assert _without_query_input(error) == error
    assert "input" not in _without_query_input({"loc": ("query", "q"), "msg": "bad", "input": "x"})


def test_failing_search_query_leaves_no_marker_in_logs_or_body(client, monkeypatch, caplog):
    from app.services.search import service as search_service

    async def broken_search(session, q):
        # A real driver error with the query bound as a parameter, the way a
        # LIKE search binds it.
        await session.execute(text("SELECT * FROM no_such_table WHERE title LIKE :q"), {"q": f"%{q}%"})
        return {}

    monkeypatch.setattr(search_service, "global_search", broken_search)
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/search", params={"q": MARKER})
    assert response.status_code == 500
    assert MARKER not in response.text
    server_lines = _server_log(caplog)
    assert "no_such_table" in server_lines  # the error was logged...
    assert MARKER not in server_lines  # ...without its parameters


@pytest.mark.parametrize("path", ["/api/notes/search", "/api/documents/search", "/api/search"])
def test_a_quote_in_a_search_query_is_searched_not_logged(client, caplog, path):
    """A `"` used to end the FTS5 phrase early: the rest of the query became
    FTS syntax, the driver error (with query words in it) was a 500, and the
    500 handler logged it."""
    word = "QUOTEMARKER7731"
    query = f'ab" {word}:VAL "cd sk-live.TOK'
    with caplog.at_level(logging.DEBUG):
        response = client.get(path, params={"q": query})
    assert response.status_code == 200, response.text
    assert word not in _server_log(caplog)


# Generated by /gstack-ship coverage audit.
# Value: protects=a query containing `"` still finds the note/document holding that phrase (prefix_phrase escaping);
#   fails_when=the quote fix becomes "swallow the FTS error and return []" or strips the query; why_new=the test
#   above asserts only 200 and no log marker, so an empty result passes it; seam=none;
#   no_claim=global /api/search ranking (notes and documents routes only; real SQLite FTS5)
@pytest.mark.parametrize("kind", ["notes", "documents"])
def test_a_quote_in_a_search_query_still_finds_the_phrase(client, kind):
    created = client.post(f"/api/{kind}", json={"title": f'{kind} quoteprobe', "content": 'she said "zebrafin" twice'})
    assert created.status_code == 201, created.text
    for query in ['said "zebrafin', '"zebrafin" twi', 'zebra"']:
        response = client.get(f"/api/{kind}/search", params={"q": query})
        assert response.status_code == 200, response.text
        assert created.json()["id"] in [item["id"] for item in response.json()], query
