"""各平台图文发布预设存储（供 Bot/MCP 与前端共享）。

与单素材 video 预设（save_material_preset，绑定单个 file_id）不同，图文/笔记天然是：
- 多图有序列表（images / image_file_ids）
- 跨平台（douyin / xiaohongshu / kuaishou / bilibili / wechat_mp / all）
- 完整保留标题、正文、话题、声明（declaration）、定时与平台专属 settings（BGM/位置/合集/可见性/原创声明等）
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi_app.core.config import settings

NOTE_PRESET_PLATFORMS = {"all", "douyin", "xiaohongshu", "kuaishou", "bilibili", "wechat_mp"}


def _store_path(base_dir: Optional[Path] = None) -> Path:
    root = Path(base_dir) if base_dir is not None else Path(settings.DATA_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root / "note_presets.json"


def _load_all(base_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    path = _store_path(base_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_all(data: Dict[str, Dict[str, Any]], base_dir: Optional[Path] = None) -> None:
    path = _store_path(base_dir)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def save_note_preset(
    *,
    preset_id: str,
    preset_name: str,
    platform: str = "all",
    title: str = "",
    note: str = "",
    tags: Optional[List[str]] = None,
    images: Optional[List[str]] = None,
    image_file_ids: Optional[List[int]] = None,
    declaration: str = "",
    settings_data: Optional[Dict[str, Any]] = None,
    base_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    pid = str(preset_id or "").strip()
    if not pid or len(pid) > 80:
        raise ValueError("preset_id 必填且长度不能超过 80 字符")
    plat = str(platform or "all").strip().lower()
    if plat not in NOTE_PRESET_PLATFORMS:
        raise ValueError(f"不支持的图文预设平台：{plat}；可选：{sorted(NOTE_PRESET_PLATFORMS)}")
    name = str(preset_name or "").strip() or pid

    now = datetime.now().isoformat(timespec="seconds")
    all_presets = _load_all(base_dir)
    prev = all_presets.get(pid) or {}
    record: Dict[str, Any] = {
        "preset_id": pid,
        "preset_name": name,
        "platform": plat,
        "title": str(title or ""),
        "note": str(note or ""),
        "tags": [str(t).strip().lstrip("#") for t in (tags or []) if str(t).strip()],
        "images": [str(p).strip() for p in (images or []) if str(p).strip()],
        "image_file_ids": [int(fid) for fid in (image_file_ids or [])],
        "declaration": str(declaration or "").strip(),
        "settings": dict(settings_data or {}),
        "created_at": prev.get("created_at") or now,
        "updated_at": now,
    }
    all_presets[pid] = record
    _save_all(all_presets, base_dir)
    return {"success": True, "preset": record}


def list_note_presets(
    *,
    platform: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    all_presets = _load_all(base_dir)
    plat = str(platform or "").strip().lower()
    if plat and plat not in NOTE_PRESET_PLATFORMS:
        raise ValueError(f"不支持的图文预设平台：{plat}；可选：{sorted(NOTE_PRESET_PLATFORMS)}")
    items: List[Dict[str, Any]] = []
    for rec in all_presets.values():
        if not isinstance(rec, dict):
            continue
        if plat and plat != "all" and rec.get("platform") not in ("all", plat):
            continue
        items.append(rec)
    items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return {"success": True, "count": len(items), "presets": items}


def get_note_preset(preset_id: str, *, base_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    pid = str(preset_id or "").strip()
    if not pid:
        return None
    rec = _load_all(base_dir).get(pid)
    return rec if isinstance(rec, dict) else None


def delete_note_preset(preset_id: str, *, base_dir: Optional[Path] = None) -> Dict[str, Any]:
    pid = str(preset_id or "").strip()
    all_presets = _load_all(base_dir)
    if pid not in all_presets:
        return {"success": False, "preset_id": pid, "message": "未找到该图文预设"}
    del all_presets[pid]
    _save_all(all_presets, base_dir)
    return {"success": True, "preset_id": pid, "message": "已删除图文预设"}
