"""发布策略配置（测试用开关）：已发布素材能否再次发布、发布成功后是否自动回到待发布。

配置保存在 `runtime-data/publish-settings.json`，系统设置与 CMS 读取同一份，
避免两处不同步。默认两项都关闭，保持原有"发布后素材变已发布、不再重复发布"的行为。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

from fastapi_app.core.logger import logger

DEFAULTS: Dict[str, Any] = {
    # 允许已发布素材再次进入发布任务（测试用）
    "allowRepublish": False,
    # 发布成功后把素材状态重置为待发布，便于再次勾选（测试用）
    "resetAfterPublish": False,
}


def _runtime_data_dir() -> Path:
    configured = os.getenv("PRISM_RUNTIME_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    from fastapi_app.core.config import settings

    return Path(settings.BASE_DIR).parent / "runtime-data"


def config_path() -> Path:
    return _runtime_data_dir() / "publish-settings.json"


def read_settings() -> Dict[str, Any]:
    try:
        payload = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return {key: bool(payload.get(key, default)) for key, default in DEFAULTS.items()}


def write_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    current = read_settings()
    for key, value in (updates or {}).items():
        if key in DEFAULTS:
            current[key] = bool(value)
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    logger.info(f"[Publish] 发布策略已更新: {current}")
    return current


def allow_republish() -> bool:
    return read_settings()["allowRepublish"]


def reset_after_publish() -> bool:
    return read_settings()["resetAfterPublish"]


__all__ = ["DEFAULTS", "config_path", "read_settings", "write_settings", "allow_republish", "reset_after_publish"]
