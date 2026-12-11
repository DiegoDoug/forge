#!/usr/bin/env bash
# Browser E2E for Agent Sessions (T10): starts a fresh backend on an empty
# data dir and the built frontend, runs e2e/agent-sessions.e2e.mjs, stops both.
#
#   cd frontend && npm run build && e2e/run.sh
#
# Needs: the backend's Python environment active (uvicorn importable), the
# frontend built (`npm run build`), and Playwright with Chromium available to
# Node (`require('playwright')`). Ports 8000 and 3000 must be free: the
# frontend's rewrites point at http://localhost:8000.
set -euo pipefail

FRONTEND_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND_DIR="$FRONTEND_DIR/../backend"
DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/forge-e2e-XXXX")"
LOGS="$DATA_DIR/logs"
mkdir -p "$LOGS"

MASTER_KEY="e2e-$(date +%s)-master-key-0123456789"

cleanup() {
  [ -f "$DATA_DIR/backend.pid" ] && kill "$(cat "$DATA_DIR/backend.pid")" 2>/dev/null || true
  # The whole process group: `npx next start` leaves a next-server child.
  [ -n "${FRONTEND_PID:-}" ] && kill -- "-$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup EXIT

wait_for() {
  for _ in $(seq 1 60); do
    curl -fsS -o /dev/null "$1" 2>/dev/null && return 0
    sleep 0.5
  done
  echo "timed out waiting for $1" >&2
  return 1
}

for port in 8000 3000; do
  if curl -s -o /dev/null "http://127.0.0.1:$port/" 2>/dev/null; then
    echo "port $port is already in use; stop whatever is serving it first" >&2
    exit 1
  fi
done

# The test that drops the live connection stops and restarts the backend
# (same data dir and key) with this script: `restart-backend.sh stop|start`.
RESTART="$DATA_DIR/restart-backend.sh"
cat >"$RESTART" <<SCRIPT
#!/usr/bin/env bash
set -e
if [ "\$1" = stop ]; then
  # SIGKILL: the test drops the connection the way a crash does.
  kill -9 "\$(cat "$DATA_DIR/backend.pid")" 2>/dev/null || true
  for _ in \$(seq 1 40); do curl -fsS -o /dev/null http://127.0.0.1:8000/health 2>/dev/null || exit 0; sleep 0.25; done
  exit 1
fi
cd "$BACKEND_DIR"
FORGE_DATA_DIR="$DATA_DIR" FORGE_MCP_ENABLED=true FORGE_MASTER_KEY="$MASTER_KEY" \
  nohup uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --timeout-graceful-shutdown 5 --log-config app/core/logging.json >>"$LOGS/backend.log" 2>&1 &
echo \$! >"$DATA_DIR/backend.pid"
for _ in \$(seq 1 60); do curl -fsS -o /dev/null http://127.0.0.1:8000/health 2>/dev/null && exit 0; sleep 0.5; done
exit 1
SCRIPT
chmod +x "$RESTART"
export FORGE_E2E_RESTART_BACKEND="$RESTART"
"$RESTART" start
(cd "$FRONTEND_DIR" && exec setsid npx next start -p 3000) >"$LOGS/frontend.log" 2>&1 &
FRONTEND_PID=$!

wait_for http://127.0.0.1:8000/health
wait_for http://localhost:3000/unlock

# A non-loopback address exercises the plain-HTTP lease path (no Web Locks).
LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [ -n "$LAN_IP" ] && [ -z "${FORGE_E2E_LAN_BASE:-}" ]; then
  export FORGE_E2E_LAN_BASE="http://$LAN_IP:3000"
fi

cd "$FRONTEND_DIR"
# One script against this fresh instance instead of the suites, e.g. the
# README GIF recorder: E2E_SCRIPT=e2e/record-paste-gif.mjs e2e/run.sh
if [ -n "${E2E_SCRIPT:-}" ]; then
  node "$E2E_SCRIPT" || { echo "logs: $LOGS" >&2; exit 1; }
  exit 0
fi
node e2e/agent-sessions.e2e.mjs || { echo "logs: $LOGS" >&2; exit 1; }
node e2e/front-door.e2e.mjs || { echo "logs: $LOGS" >&2; exit 1; }
