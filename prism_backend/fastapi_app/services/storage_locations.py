"""素材存储位置：一个根目录 + 视频/图片/封面三个子目录。

配置保存在 `runtime-data/storage-locations.json`，后端、CMS、前端读写同一份，
避免两边不同步。未配置时回退到历史布局（`videoFile/` + `videoFile/covers/`），
已有素材的 `file_path` 是相对路径，按"先新目录、后旧目录"的顺序解析，
因此切换根目录不会让旧记录立刻失效。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi_app.core.logger import logger

DEFAULT_SUBDIRS = {"video": "videoFile", "image": "imageFiles", "cover": "covers"}

# 素材 kind 与存储子目录的对应关系；封面沿用旧的 covers/，保证现有记录可用
KIND_TO_SLOT = {"image": "image", "cover": "cover"}


def _runtime_data_dir() -> Path:
    configured = os.getenv("PRISM_RUNTIME_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    from fastapi_app.core.config import settings

    return Path(settings.BASE_DIR).parent / "runtime-data"


def config_path() -> Path:
    # 非默认工作区：存储位置配置跟着工作区走，避免一个工作区的素材根目录被另一个继承
    from fastapi_app.core.config import settings

    if str(getattr(settings, "WORKSPACE_ID", "default")) != "default":
        return Path(settings.DATA_DIR) / "storage-locations.json"
    return _runtime_data_dir() / "storage-locations.json"


def _default_video_root() -> Path:
    from fastapi_app.core.config import settings

    return Path(settings.VIDEO_FILES_DIR)


def read_config() -> Dict[str, Any]:
    try:
        payload = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    subdirs = payload.get("subdirs") if isinstance(payload.get("subdirs"), dict) else {}
    return {
        "root": str(payload.get("root") or "").strip(),
        "subdirs": {**DEFAULT_SUBDIRS, **{k: str(v).strip() for k, v in subdirs.items() if str(v).strip()}},
        "updated_at": payload.get("updated_at") or "",
    }


def write_config(root: Optional[str], subdirs: Optional[Dict[str, str]] = None, *, updated_at: str = "") -> Dict[str, Any]:
    current = read_config()
    payload = {
        "root": (root if root is not None else current["root"]).strip(),
        "subdirs": {**current["subdirs"], **{k: str(v).strip() for k, v in (subdirs or {}).items() if str(v).strip()}},
        "updated_at": updated_at or current["updated_at"],
    }
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    logger.info(f"[Storage] 素材存储位置已更新: root={payload['root'] or '(默认)'} subdirs={payload['subdirs']}")
    return payload


def resolve_roots() -> Dict[str, Path]:
    """返回 video/image/cover 三个绝对目录（不创建）。"""
    config = read_config()
    subdirs = config["subdirs"]
    if config["root"]:
        root = Path(config["root"])
        return {
            "video": root / subdirs["video"],
            "image": root / subdirs["image"],
            "cover": root / subdirs["cover"],
        }
    legacy = _default_video_root()  # 历史布局：videoFile/ 与 videoFile/covers/
    return {
        "video": legacy,
        "image": legacy / subdirs["image"],
        "cover": legacy / subdirs["cover"],
    }


def slot_for_kind(kind: Optional[str]) -> str:
    return KIND_TO_SLOT.get((kind or "").strip(), "video")


def directory_for_kind(kind: Optional[str]) -> Path:
    roots = resolve_roots()
    return roots[slot_for_kind(kind)]


def ensure_directories() -> Dict[str, Path]:
    """创建三个素材目录（缺少时自动新建，用于首次配置/迁移）。"""
    roots = resolve_roots()
    for path in roots.values():
        path.mkdir(parents=True, exist_ok=True)
    return roots


def _cover_library_dir() -> Path:
    """封面库 JSON（library_<id>.json）固定跟着封面目录走。"""
    return resolve_roots()["cover"]


def legacy_directory() -> Optional[Path]:
    """历史素材目录：切换根目录后仍可能残留旧文件，读取时作为回退。"""
    from fastapi_app.core.config import settings

    legacy = Path(settings.VIDEO_FILES_DIR)
    current = resolve_roots()["video"]
    try:
        if legacy.resolve() == current.resolve():
            return None
    except OSError:
        return None
    return legacy


def candidate_paths(relative: str) -> List[Path]:
    """把数据库里的相对路径解析为候选绝对路径（按优先级）。

    - 以 `covers/` 开头 → 封面目录（新根目录的封面子目录，再回退历史 covers/）
    - 其它 → 视频目录、图片目录、历史视频目录
    只返回候选，不判断存在性，由调用方按顺序取第一个存在的文件。
    """
    raw = str(relative or "").strip().replace("\\", "/")
    if not raw:
        return []
    roots = resolve_roots()
    relative_path = Path(raw)
    legacy = legacy_directory()
    if raw.startswith("covers/"):
        candidates = [roots["cover"] / relative_path.name, roots["cover"] / Path(*relative_path.parts[1:])]
        if legacy:
            candidates.append(legacy / relative_path)
        return candidates
    candidates = [roots["video"] / relative_path, roots["image"] / relative_path]
    if legacy:
        candidates.append(legacy / relative_path)
    return candidates


def resolve_relative(relative: str) -> Optional[Path]:
    """返回第一个真实存在的文件；都不存在时返回首选路径（供报错定位）。"""
    candidates = candidate_paths(relative)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0] if candidates else None


def probe_root(root: str) -> Dict[str, Any]:
    """检查目标根目录是否可写、剩余空间多少（支持 UNC 局域网路径）。"""
    target = Path(root)
    result: Dict[str, Any] = {"root": root, "exists": target.exists(), "writable": False, "free_bytes": None, "error": ""}
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".prism-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        result["writable"] = True
        result["exists"] = True
        usage = shutil.disk_usage(str(target))
        result["free_bytes"] = usage.free
        result["total_bytes"] = usage.total
    except OSError as exc:
        result["error"] = str(exc)
    return result


__all__ = [
    "DEFAULT_SUBDIRS",
    "config_path",
    "read_config",
    "write_config",
    "resolve_roots",
    "slot_for_kind",
    "directory_for_kind",
    "ensure_directories",
    "probe_root",
]
