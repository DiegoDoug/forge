"""A browser's open live stream must not stop Forge from shutting down.

uvicorn waits for in-flight responses before it runs the lifespan shutdown,
and never tells a streaming response the server is going away: with one
Forge tab open, `docker stop` waited for its timeout and SIGKILLed the
backend, skipping the lifespan teardown (found by the pre-landing review).
The Dockerfile's uvicorn options bound that wait. This test runs uvicorn
with exactly those options, holds a stream open and sends SIGTERM.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]


def _dockerfile_uvicorn_options() -> list[str]:
    """The options after ``app.main:app`` in the Dockerfile's CMD, minus host
    and port (the test picks its own)."""
    for line in (BACKEND / "Dockerfile").read_text().splitlines():
        if line.startswith("CMD ["):
            argv = json.loads(line[len("CMD ") :])
            break
    else:  # pragma: no cover
        raise AssertionError("no CMD in backend/Dockerfile")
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
    return kept


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_shutdown_completes_while_a_browser_holds_the_live_stream():
    options = _dockerfile_uvicorn_options()
    assert "--timeout-graceful-shutdown" in options
    grace = float(options[options.index("--timeout-graceful-shutdown") + 1])

    port = _free_port()
    data_dir = tempfile.mkdtemp(prefix="forge-shutdown-")
    env = {
        **os.environ,
        "FORGE_DATA_DIR": data_dir,
        "FORGE_MASTER_KEY": "shutdown-test-synthetic-master-key-0123456789",
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            *options,
        ],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(base_url=base, timeout=5.0) as client:
            for _ in range(100):
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            setup = client.post("/api/setup", json={"master_password": "correct horse battery"})
            assert setup.status_code == 200, setup.text

            with client.stream("GET", "/api/agent-sessions/stream") as stream:
                assert stream.status_code == 200
                for line in stream.iter_lines():
                    if line.startswith("event:") and "ready" in line:
                        break
                started = time.monotonic()
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=grace + 10)
                except subprocess.TimeoutExpired:
                    pytest.fail("uvicorn did not exit with a live stream open")
                elapsed = time.monotonic() - started
        assert elapsed < grace + 10
        stderr = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        # The lifespan teardown ran: uvicorn logs it after the app's shutdown.
        assert "Application shutdown complete" in stderr, stderr[-2000:]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
