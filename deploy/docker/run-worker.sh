#!/bin/bash
set -euo pipefail
# shellcheck disable=SC1091
source /app/deploy/docker/seed-runtime.sh
cd /app/prism_backend
export PYTHONPATH="/app/prism_backend${PYTHONPATH:+:$PYTHONPATH}"
export AUTOMATION_WORKER_HOST="${AUTOMATION_WORKER_HOST:-0.0.0.0}"
export AUTOMATION_WORKER_PORT="${AUTOMATION_WORKER_PORT:-7001}"
exec python automation_worker/worker.py
