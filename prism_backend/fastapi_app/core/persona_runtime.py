"""Non-secret project Persona configuration; explicit process env still wins."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def read_persona_runtime() -> dict[str, Any]:
    data = Path(os.getenv("PRISM_RUNTIME_DATA_DIR", str(Path(__file__).resolve().parents[3] / "runtime-data")))
    path = Path(os.getenv("PRISM_PERSONA_RUNTIME_CONFIG", str(data / "persona" / "runtime.json")))
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}
