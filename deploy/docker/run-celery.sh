#!/bin/bash
set -euo pipefail
# shellcheck disable=SC1091
source /app/deploy/docker/seed-runtime.sh
cd /app/prism_backend
export PYTHONPATH="/app/prism_backend${PYTHONPATH:+:$PYTHONPATH}"
exec python -m celery -A fastapi_app.tasks.celery_app worker -l info -P threads --concurrency="${PRISM_CELERY_CONCURRENCY:-2}"
