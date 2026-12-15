#!/bin/bash
set -euo pipefail
# shellcheck disable=SC1091
source /app/deploy/docker/seed-runtime.sh
cd /app/prism_backend
export PYTHONPATH="/app/prism_backend${PYTHONPATH:+:$PYTHONPATH}"
export PRISM_PM2_MANAGES_HERMES_UI="${PRISM_PM2_MANAGES_HERMES_UI:-1}"
exec python fastapi_app/run.py
