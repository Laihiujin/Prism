"""
Path utils for platform layer.

Platform uploaders accept either:
- absolute paths (recommended)
- legacy filenames (e.g. "account_xxx.json") that live under prism_backend/cookiesFile
"""

from __future__ import annotations

from pathlib import Path
from pathlib import PureWindowsPath
from typing import Optional
import os
import re


_PRISM_BACKEND_DIR = Path(__file__).resolve().parent.parent


def _is_dev_repo(base_dir: Path) -> bool:
    env = (os.getenv("PRISM_ENV") or os.getenv("NODE_ENV") or "").strip().lower()
    if env in ("dev", "development", "local"):
        return True
    try:
        return (base_dir.parent / ".git").exists()
    except Exception:
        return False


def _load_settings_dirs() -> tuple[Path, Path]:
    """
    Resolve cookie/video base dirs.
    Prefer configured settings; fall back to repo defaults for non-FastAPI contexts.
    """
    try:
        from fastapi_app.core.config import settings
        cookies_dir = Path(settings.COOKIE_FILES_DIR)
        videos_dir = Path(settings.VIDEO_FILES_DIR)
        return cookies_dir, videos_dir
    except Exception:
        pass
    env_dir = os.getenv("PRISM_DATA_DIR")
    if env_dir:
        return Path(env_dir) / "cookiesFile", _PRISM_BACKEND_DIR / "videoFile"
    if _is_dev_repo(_PRISM_BACKEND_DIR):
        return _PRISM_BACKEND_DIR / "cookiesFile", _PRISM_BACKEND_DIR / "videoFile"
    appdata = os.getenv("APPDATA")
    localappdata = os.getenv("LOCALAPPDATA")
    candidates = []
    if appdata:
        candidates.append(Path(appdata) / "Prism" / "data" / "cookiesFile")
    if localappdata and localappdata != appdata:
        candidates.append(Path(localappdata) / "Prism" / "data" / "cookiesFile")
    for candidate in candidates:
        if candidate.exists():
            return candidate, _PRISM_BACKEND_DIR / "videoFile"
    return _PRISM_BACKEND_DIR / "cookiesFile", _PRISM_BACKEND_DIR / "videoFile"


def _material_dirs() -> list[Path]:
    """素材可能所在的目录（可在系统设置里配置根目录，按优先级排列）。

    返回顺序：配置的视频/图片/封面目录 → 历史 videoFile 目录。
    每次都实时读取配置，切换根目录后无需重启即可生效。
    """
    dirs: list[Path] = []
    try:
        from fastapi_app.services import storage_locations

        roots = storage_locations.resolve_roots()
        dirs.extend([roots["video"], roots["image"], roots["cover"]])
        legacy = storage_locations.legacy_directory()
        if legacy:
            dirs.append(legacy)
    except Exception:
        pass
    if _VIDEOS_DIR not in dirs:
        dirs.append(_VIDEOS_DIR)
    return dirs


_COOKIES_DIR, _VIDEOS_DIR = _load_settings_dirs()

_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _is_windows_abs_path(value: str) -> bool:
    try:
        return bool(_WIN_ABS_RE.match(str(value)))
    except Exception:
        return False


def _maybe_map_windows_path_to_wsl(value: str) -> str:
    """
    Map "C:\\foo\\bar" -> "/mnt/c/foo/bar" when running on posix with /mnt/<drive>.
    Returns original value if mapping isn't applicable or target doesn't exist.
    """
    if not _is_windows_abs_path(value):
        return value
    if os.name != "posix":
        return value
    try:
        drive = value[0].lower()
        tail = str(value)[2:].replace("\\", "/").lstrip("/")
        candidate = Path("/mnt") / drive / tail
        if candidate.exists():
            return str(candidate)
    except Exception:
        return value
    return value


def _basename(value: str) -> str:
    """
    Cross-platform basename for both Posix and Windows-style paths.
    """
    try:
        if _is_windows_abs_path(value):
            return PureWindowsPath(str(value)).name
        return Path(str(value)).name
    except Exception:
        return str(value)


def _fallback_to_dir_by_name(value: str, base_dir: Path) -> str:
    """
    If `value` is an absolute path that no longer exists (e.g. repo moved from D:\\ to E:\\),
    fall back to `base_dir / basename`.
    """
    try:
        candidate = base_dir / _basename(value)
        if candidate.exists():
            return str(candidate)
    except Exception:
        pass
    return value


def _fallback_to_dir_by_segment(value: str, base_dir: Path, segment_name: str) -> str:
    """
    If `value` contains a known segment (e.g. "...\\prism_backend\\videoFile\\foo.mp4"),
    map everything after that segment into `base_dir`.
    """
    try:
        s = str(value).replace("\\", "/")
        marker = f"/{segment_name}/"
        if marker not in s:
            return value
        tail = s.split(marker, 1)[1].lstrip("/")
        candidate = (base_dir / Path(tail)).resolve()
        if candidate.exists() and str(candidate).startswith(str(base_dir.resolve())):
            return str(candidate)
    except Exception:
        return value
    return value


def resolve_cookie_file(value: str) -> str:
    if not value:
        return value
    value = _maybe_map_windows_path_to_wsl(str(value))
    p = Path(value)
    if p.is_absolute() or _is_windows_abs_path(value):
        if p.exists():
            return str(p)
        # Repo moved / path stale: fall back to current cookiesFile by basename or segment.
        value = _fallback_to_dir_by_segment(str(value), _COOKIES_DIR, "cookiesFile")
        value = _fallback_to_dir_by_name(value, _COOKIES_DIR)
        return str(value)
    # If already contains "cookiesFile/...", normalize to base dir.
    value = _fallback_to_dir_by_segment(str(value), _COOKIES_DIR, "cookiesFile")
    candidate = _COOKIES_DIR / value
    return str(candidate)


def resolve_video_file(value: str) -> str:
    if not value:
        return value
    value = _maybe_map_windows_path_to_wsl(str(value))
    p = Path(value)
    if p.is_absolute() or _is_windows_abs_path(value):
        if p.exists():
            return str(p)
        # Repo moved / path stale: fall back to current material dirs by segment then basename.
        for base in _material_dirs():
            mapped = _fallback_to_dir_by_segment(str(value), base, base.name)
            if Path(mapped).exists():
                return mapped
            by_name = base / _basename(value)
            if by_name.exists():
                return str(by_name)
        return _fallback_to_dir_by_name(value, _VIDEOS_DIR)
    # 相对路径：剥掉 "videoFile/"/"covers/" 前缀（若有），再按配置目录解析。
    # 兼容 "videoFile/foo.mp4"、"covers/x.png" 与 "foo.mp4" 三种写法。
    s = str(value).replace("\\", "/")
    for prefix in ("videoFile/", "imageFiles/", "covers/"):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    for base in _material_dirs():
        candidate = base / s
        if candidate.exists():
            return str(candidate)
    return str(_VIDEOS_DIR / s)


def resolve_image_file(value: str) -> str:
    """图片素材路径解析：与 resolve_video_file 同一套规则（素材库图片同样落在 videoFile 目录）。"""
    if not value:
        return value
    return resolve_video_file(value)


def is_existing_file(value: Optional[str]) -> bool:
    if not value:
        return False
    try:
        return Path(value).exists()
    except Exception:
        return False
