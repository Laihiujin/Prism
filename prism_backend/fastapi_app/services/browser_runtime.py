"""Live browser-provider resolution shared by API and long-running workers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping
from fastapi_app.core.persona_runtime import read_persona_runtime

SUPPORTED_BROWSER_BACKENDS = frozenset({"patchright", "persona"})


def normalize_browser_backend(value: object, fallback: str = "patchright") -> str:
    candidate = str(value or "").strip().lower()
    aliases = {"persona-studio": "persona", "persona_studio": "persona", "camofox": "persona"}
    candidate = aliases.get(candidate, candidate)
    return candidate if candidate in SUPPORTED_BROWSER_BACKENDS else fallback


def _read_runtime_settings() -> Mapping[str, Any]:
    raw_path = os.getenv("PRISM_RUNTIME_SETTINGS_PATH", "").strip()
    if not raw_path:
        return {}
    try:
        value = json.loads(Path(raw_path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def browser_backend_override_path() -> Path:
    """Web UI 写入的全局默认后端。

    桌面端的设置文件（PRISM_RUNTIME_SETTINGS_PATH）只在 Electron 下存在，
    网页版没有地方落盘，所以单独存一份；它必须排在环境变量之前——pm2 启动时会把
    runtime.json 里的 PRISM_BROWSER_BACKEND_DEFAULT 注入进程环境，若让环境变量
    优先，网页端切换后永远不会生效。
    """
    data = Path(os.getenv("PRISM_RUNTIME_DATA_DIR", str(Path(__file__).resolve().parents[3] / "runtime-data")))
    return data / "browser-backend-default.json"


def read_browser_backend_override() -> str | None:
    try:
        payload = json.loads(browser_backend_override_path().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return None
    value = str(payload.get("backend") or "").strip().lower() if isinstance(payload, dict) else ""
    return value if value in SUPPORTED_BROWSER_BACKENDS else None


def set_browser_backend_override(backend: str) -> str:
    value = str(backend or "").strip().lower()
    if value not in SUPPORTED_BROWSER_BACKENDS:
        raise ValueError(f"不支持的后端: {backend}（可选 patchright, persona）")
    path = browser_backend_override_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"backend": value}, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)
    return value


def get_browser_runtime_snapshot() -> dict[str, Any]:
    """Return the live default plus its persisted desktop configuration generation."""
    settings = _read_runtime_settings()
    runtime_value = settings.get("browserBackendDefault")
    raw_generation = settings.get("browserBackendGeneration", 1)
    try:
        generation = max(1, int(raw_generation))
    except (TypeError, ValueError):
        generation = 1
    return {
        "backend": normalize_browser_backend(
            read_browser_backend_override() or runtime_value or
            os.getenv("PRISM_BROWSER_BACKEND_DEFAULT") or
            read_persona_runtime().get("PRISM_BROWSER_BACKEND_DEFAULT", "patchright")
        ),
        "generation": generation,
    }


def get_default_browser_backend() -> str:
    """Resolve on every session creation so a desktop setting change is live."""
    return str(get_browser_runtime_snapshot()["backend"])


def resolve_browser_backend(account_binding: Mapping[str, Any] | None = None) -> str:
    """Account sticky binding wins; otherwise use the live global default."""
    bound = (account_binding or {}).get("browser_backend")
    return normalize_browser_backend(bound, get_default_browser_backend()) if bound else get_default_browser_backend()
