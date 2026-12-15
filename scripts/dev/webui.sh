#!/usr/bin/env bash
# Run the source WebUI stack with hot reload; no Electron or packaging.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

export PYTHONPATH="$ROOT/prism_backend${PYTHONPATH:+:$PYTHONPATH}"
export PRISM_BACKEND_HOST=127.0.0.1
export PRISM_BACKEND_PORT=9200
export PRISM_BACKEND_URL=http://127.0.0.1:9200
export NEXT_PUBLIC_BACKEND_URL="$PRISM_BACKEND_URL"
export PLAYWRIGHT_AUTO_INSTALL=0

# Verification codes are passed through Redis. Start one with no persistence so
# old queue data cannot come back, and stop only the one started here.
started_redis=0
if command -v redis-cli >/dev/null && ! redis-cli -p 6379 ping >/dev/null 2>&1; then
  if command -v redis-server >/dev/null; then
    redis-server --bind 127.0.0.1 --port 6379 --save "" --appendonly no --daemonize yes >/dev/null
    started_redis=1
  else
    echo "redis-server not found: publish verification codes will return 503" >&2
  fi
fi

cleanup() {
  if [ "$started_redis" = 1 ]; then redis-cli -p 6379 shutdown nosave >/dev/null 2>&1 || true; fi
  kill "$frontend_pid" "$backend_pid" "$worker_pid" 2>/dev/null || true
  wait "$frontend_pid" "$backend_pid" "$worker_pid" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

"$ROOT/prismenv/bin/python" -m uvicorn fastapi_app.main:app \
  --host 127.0.0.1 --port 9200 --reload \
  --reload-dir prism_backend &
backend_pid=$!

"$ROOT/prismenv/bin/python" -m uvicorn automation_worker.worker:app \
  --host 127.0.0.1 --port 7001 --reload \
  --reload-dir prism_backend &
worker_pid=$!

npm run dev --prefix prism_frontend -- --webpack &
frontend_pid=$!
wait "$frontend_pid"
