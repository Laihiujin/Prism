#!/bin/bash
# 把 docs/hermes-skills 按字节同步进项目 Hermes home。失败就停，不假装同步完成。
set -euo pipefail
# shellcheck disable=SC1091
source /app/deploy/docker/seed-runtime.sh
export PYTHONPATH="/app/prism_backend${PYTHONPATH:+:$PYTHONPATH}"
python - <<'PY'
import os, sys
sys.path.insert(0, "/app/prism_backend")
os.environ.setdefault("PRISM_HERMES_HOME", os.environ["PRISM_RUNTIME_DATA_DIR"] + "/hermes-home")
os.environ.setdefault("HERMES_HOME", os.environ["PRISM_HERMES_HOME"])
from fastapi_app.agent.hermes_config import sync_prism_project_skill
print(sync_prism_project_skill())
PY
