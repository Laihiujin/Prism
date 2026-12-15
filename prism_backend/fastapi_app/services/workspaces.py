"""多工作区（Workspace）：一套隔离的账号、素材、发布数据与浏览器档案。

设计要点
--------
- `default` 是历史布局本身（回退到 `settings.BASE_DIR` 作为数据根），
  不迁任何文件，保证老数据原地不动。
- 其它工作区的数据根是 `runtime-data/workspaces/<id>/`，内含
  `db/ cookiesFile/ videoFile/ imageFiles/ covers/ browser_profiles/
  fingerprints/ uploads/ logs/`，即一套与 default 同构的迷你数据目录。
- 工作区靠**进程级环境变量**生效：`config.py` 在 `Settings()` 初始化时读
  `PRISM_WORKSPACE`（优先）或注册表里的 `active`，把 `DATA_DIR` 指向对应根。
  因此切换工作区必须重启后端 / worker / celery，切换接口只负责写注册表 + 触发重启。
- 注册表 `runtime-data/workspaces.json`：
  `{"active": "<id>", "workspaces": [{"id","name","created_at","description"}]}`
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_ID = "default"

# 每个工作区数据目录下要预先建好的子目录（与 default 布局同构）
WORKSPACE_SUBDIRS = (
    "db",
    "cookiesFile",
    "videoFile",
    "imageFiles",
    "covers",
    "browser_profiles",
    "fingerprints",
    "uploads",
    "logs",
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")


def runtime_data_dir() -> Path:
    configured = os.getenv("PRISM_RUNTIME_DATA_DIR", "").strip()
    if configured:
        return Path(configured)
    from fastapi_app.core.config import settings

    return Path(settings.BASE_DIR).parent / "runtime-data"


def registry_path() -> Path:
    return runtime_data_dir() / "workspaces.json"


def workspaces_root() -> Path:
    return runtime_data_dir() / "workspaces"


def next_workspace_id(existing_ids: Optional[List[str]] = None) -> str:
    """按序号生成目录名：ws-01、ws-02……（不用语义词，改名不动路径）。

    同时检查磁盘目录与注册表已有 id，避免注册表有记录但目录尚未建出时死循环。
    """
    root = workspaces_root()
    used: set[int] = set()
    if root.exists():
        for item in root.iterdir():
            match = re.fullmatch(r"ws-(\d+)", item.name)
            if match:
                used.add(int(match.group(1)))
    for raw_id in existing_ids or ():
        match = re.fullmatch(r"ws-(\d+)", str(raw_id or "").strip())
        if match:
            used.add(int(match.group(1)))
    number = 1
    while number in used:
        number += 1
    return f"ws-{number:02d}"


def _write_manifest(workspace_id: str, entry: Dict[str, Any]) -> None:
    """在每个工作区目录里留一份可读的元信息，方便直接在资源管理器里辨认。"""
    folder = workspace_data_dir(workspace_id)
    payload = {
        "id": workspace_id,
        "name": entry.get("name", ""),
        "description": entry.get("description", ""),
        "created_at": entry.get("created_at", ""),
    }
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "workspace.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _read_payload() -> Dict[str, Any]:
    try:
        payload = json.loads(registry_path().read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            payload = {}
    except (OSError, ValueError):
        payload = {}
    items = payload.get("workspaces")
    if not isinstance(items, list):
        items = []
    return {"active": str(payload.get("active") or DEFAULT_ID).strip(), "workspaces": items}


def _write_payload(payload: Dict[str, Any]) -> None:
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(raw, encoding="utf-8")
        temporary.replace(path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        # 单文件 bind mount 时 replace 可能报 EBUSY/EXDEV，退回原地覆盖写。
        path.write_text(raw, encoding="utf-8")


def _default_entry() -> Dict[str, Any]:
    return {
        "id": DEFAULT_ID,
        "name": "默认",
        "description": "当前项目数据（历史布局，不隔离）",
        "created_at": "",
        "builtin": True,
    }


def load_registry() -> Dict[str, Any]:
    """读注册表；保证 `default` 永远存在且排第一。"""
    payload = _read_payload()
    items = [item for item in payload["workspaces"] if isinstance(item, dict) and item.get("id")]
    by_id = {str(item["id"]): item for item in items}
    default_entry = {**_default_entry(), **{k: v for k, v in by_id.get(DEFAULT_ID, {}).items() if k != "builtin"}}
    default_entry["builtin"] = True
    ordered = [default_entry] + [item for item in items if str(item.get("id")) != DEFAULT_ID]
    active = payload["active"] if payload["active"] in {str(i.get("id")) for i in ordered} else DEFAULT_ID
    return {"active": active, "workspaces": ordered}


def save_registry(payload: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = {
        "active": str(payload.get("active") or DEFAULT_ID),
        "workspaces": [i for i in payload.get("workspaces") or [] if isinstance(i, dict) and i.get("id")],
    }
    _write_payload(cleaned)
    return load_registry()


def active_workspace_id() -> str:
    """当前**进程**正在使用的工作区（settings.WORKSPACE_ID，启动时确定）。"""
    try:
        from fastapi_app.core.config import settings

        return str(getattr(settings, "WORKSPACE_ID", DEFAULT_ID) or DEFAULT_ID)
    except Exception:  # noqa: BLE001
        return _read_payload()["active"] or DEFAULT_ID


def workspace_data_dir(workspace_id: str) -> Path:
    """工作区的数据根目录（不创建）。

    `default` 返回历史数据根（`config.py` 里 DATA_DIR 的原始解析结果），
    其它返回 `runtime-data/workspaces/<ws-NN>/`（目录本身就是数据根，没有多余层级）。
    """
    if (workspace_id or DEFAULT_ID) == DEFAULT_ID:
        from fastapi_app.core.config import settings

        return Path(settings.BASE_DIR)
    return workspaces_root() / workspace_id


def ensure_workspace_dirs(workspace_id: str) -> Path:
    root = workspace_data_dir(workspace_id)
    for name in WORKSPACE_SUBDIRS:
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def create_workspace(
    name: str,
    *,
    description: str = "",
    copy_from: Optional[str] = None,
) -> Dict[str, Any]:
    """新建工作区。目录名按序号 ws-01 / ws-02，显示名存在注册表里。"""
    registry = load_registry()
    display = (name or "").strip()
    if not display:
        raise ValueError("工作区名称不能为空")
    if any((i.get("name") or "").strip() == display for i in registry["workspaces"]):
        raise ValueError(f"工作区「{display}」已存在")

    existing = {str(i.get("id")) for i in registry["workspaces"]}
    ws_id = next_workspace_id(list(existing))

    root = ensure_workspace_dirs(ws_id)

    source = (copy_from or "").strip()
    if source and source != ws_id and source in existing:
        _copy_workspace_data(source, ws_id)

    entry = {
        "id": ws_id,
        "name": display,
        "description": (description or "").strip(),
        "created_at": _now(),
        "builtin": False,
    }
    registry["workspaces"].append(entry)
    save_registry(registry)
    _write_manifest(ws_id, entry)
    return {**entry, "data_dir": str(root)}


# 数据目录里**不该出现**的东西：源码包、缓存。
#
# `prism_backend/db/` 既是 SQLite 数据库目录，又是一个 Python 包（有 `__init__.py`、
# createTable.py 等）。整目录复制会把源码搬进工作区，而工作区目录会被塞进
# sys.path（脚本、测试、PYTHONPATH 都可能带上它），于是 `import db` 命中的是
# 工作区里那份旧副本 —— 后端实际跑的是复制那一刻的代码，跟仓库里改的代码无关。
# 工作区只该有数据文件。
_COPY_EXCLUDED_SUFFIXES = (".py", ".pyc", ".pyo", ".md", ".txt")
_COPY_EXCLUDED_DIRS = ("__pycache__",)


def _is_data_file(item: Path) -> bool:
    """只复制真正的数据文件：跳过源码、缓存、隐藏文件和日志。"""
    name = item.name
    if name in _COPY_EXCLUDED_DIRS:
        return False
    if name.startswith("."):
        return False
    if name.lower().endswith(_COPY_EXCLUDED_SUFFIXES):
        return False
    # WAL/SHM 是活的写入缓冲，复制过去反而会让目标库处于半写状态。
    if name.endswith(("-wal", "-shm")):
        return False
    return True


def _copy_workspace_data(source_id: str, target_id: str) -> None:
    """把源工作区的数据（不含浏览器档案、不含任何源码）复制到目标；尽力而为。"""
    source = workspace_data_dir(source_id)
    target = ensure_workspace_dirs(target_id)
    for name in ("db", "cookiesFile", "videoFile", "imageFiles", "covers"):
        src = source / name
        if not src.exists():
            continue
        dst = target / name
        dst.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if not _is_data_file(item):
                continue
            try:
                if item.is_dir():
                    for child in item.rglob("*"):
                        relative = child.relative_to(item)
                        if not _is_data_file(child) and child.is_file():
                            continue
                        if "__pycache__" in relative.parts:
                            continue
                        if child.is_dir():
                            (dst / item.name / relative).mkdir(parents=True, exist_ok=True)
                        elif _is_data_file(child):
                            (dst / item.name / relative).parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(child, dst / item.name / relative)
                else:
                    shutil.copy2(item, dst / item.name)
            except OSError:
                continue


def rename_workspace(workspace_id: str, *, name: Optional[str] = None, description: Optional[str] = None) -> Dict[str, Any]:
    registry = load_registry()
    if workspace_id == DEFAULT_ID:
        raise ValueError("默认工作区不可重命名")
    for item in registry["workspaces"]:
        if str(item.get("id")) == workspace_id:
            if name is not None:
                display = name.strip()
                if not display:
                    raise ValueError("工作区名称不能为空")
                if any(str(o.get("id")) != workspace_id and (o.get("name") or "").strip() == display
                       for o in registry["workspaces"]):
                    raise ValueError(f"工作区「{display}」已存在")
                item["name"] = display
            if description is not None:
                item["description"] = description.strip()
            save_registry(registry)
            _write_manifest(workspace_id, item)  # 目录名不动，只更新 workspace.json
            return item
    raise ValueError(f"工作区不存在: {workspace_id}")


def delete_workspace(workspace_id: str, *, purge_files: bool = False) -> Dict[str, Any]:
    """删除工作区。

    默认只从注册表移除、**不动磁盘文件**：账号 cookie、浏览器档案一旦被删只能重新扫码，
    代价远高于留几十 MB 垃圾。要真正清盘必须显式传 `purge_files=True`。
    """
    registry = load_registry()
    if workspace_id == DEFAULT_ID:
        raise ValueError("默认工作区不可删除")
    if registry["active"] == workspace_id:
        raise ValueError("不能删除当前正在使用的工作区，请先切换到其它工作区")
    remaining = [i for i in registry["workspaces"] if str(i.get("id")) != workspace_id]
    if len(remaining) == len(registry["workspaces"]):
        raise ValueError(f"工作区不存在: {workspace_id}")
    registry["workspaces"] = remaining
    save_registry(registry)

    removed = False
    if purge_files:
        folder = workspaces_root() / workspace_id
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
            removed = not folder.exists()
    return {"id": workspace_id, "files_removed": removed, "registry_removed": True}


def _code_scan_roots(root: Path) -> List[Path]:
    """扫源码只看数据目录，跳过 browser_profiles（动辄上 GB、上万个文件）。

    污染只可能发生在从 `default` 复制数据的那几个子目录里；浏览器档案是 Chrome
    自己生成的二进制文件树，既不会混进 .py，递归它只会让接口超时。
    """
    return [root / name for name in WORKSPACE_SUBDIRS if name != "browser_profiles"]


def purge_copied_code(workspace_id: str) -> Dict[str, Any]:
    """清掉工作区目录里被误复制进来的源码文件（不改任何数据）。

    历史版本的 `create_workspace(copy_from=...)` 会把 `db/` 整目录复制过去，
    连 `__init__.py`、`createTable.py` 这些源码一起搬进数据目录；工作区一旦进入
    `sys.path`（脚本、PYTHONPATH、测试），`import db` 就会命中那份旧副本，
    后端跑的是复制那一刻的代码。这里只删源码/缓存，数据库与 cookie 一律不动。
    """
    root = workspace_data_dir(workspace_id)
    if not root.exists():
        return {"id": workspace_id, "removed": [], "data_dir": str(root)}

    removed: List[str] = []
    for base in _code_scan_roots(root):
        if not base.is_dir():
            continue
        for item in base.rglob("*"):
            if item.name == "__pycache__" and item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
                removed.append(str(item.relative_to(root)))
                continue
            if not item.is_file():
                continue
            if item.suffix.lower() in {".py", ".pyc", ".pyo"}:
                try:
                    item.unlink()
                    removed.append(str(item.relative_to(root)))
                except OSError:
                    continue
    return {"id": workspace_id, "removed": removed, "data_dir": str(root)}


def set_active(workspace_id: str) -> Dict[str, Any]:
    registry = load_registry()
    if workspace_id not in {str(i.get("id")) for i in registry["workspaces"]}:
        raise ValueError(f"工作区不存在: {workspace_id}")
    registry["active"] = workspace_id
    save_registry(registry)
    ensure_workspace_dirs(workspace_id)
    return {"active": registry["active"]}


def workspace_stats(workspace_id: str) -> Dict[str, Any]:
    """离线统计某工作区的账号/素材数量（直接读它的 sqlite，不经过连接池）。"""
    import sqlite3

    root = workspace_data_dir(workspace_id)
    stats: Dict[str, Any] = {
        "id": workspace_id,
        "data_dir": str(root),
        "exists": root.exists(),
        "accounts": 0,
        "materials": 0,
        "video_files": 0,
        "stray_code_files": 0,
        "errors": [],
    }
    cookie_db = root / "db" / "cookie_store.db"
    if cookie_db.is_file():
        # 注意：`with sqlite3.connect(...)` 只提交事务、**不关连接**，句柄会一直占着文件
        # （Windows 上直接导致后续 move/delete 失败）。这里显式 close。
        conn = None
        try:
            conn = sqlite3.connect(f"{cookie_db.resolve().as_uri()}?mode=ro", uri=True)
            stats["accounts"] = conn.execute("SELECT COUNT(*) FROM cookie_accounts").fetchone()[0]
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"accounts: {exc}")
        finally:
            if conn is not None:
                conn.close()
    main_db = root / "db" / "database.db"
    if main_db.is_file():
        conn = None
        try:
            conn = sqlite3.connect(f"{main_db.resolve().as_uri()}?mode=ro", uri=True)
            stats["materials"] = conn.execute("SELECT COUNT(*) FROM file_records").fetchone()[0]
        except Exception as exc:  # noqa: BLE001
            stats["errors"].append(f"materials: {exc}")
        finally:
            if conn is not None:
                conn.close()
    video_dir = root / "videoFile"
    if video_dir.is_dir():
        try:
            stats["video_files"] = sum(1 for p in video_dir.iterdir() if p.is_file())
        except OSError as exc:
            stats["errors"].append(f"videos: {exc}")
    # 数据目录里出现源码 = 工作区被污染（可能覆盖真正要 import 的包），要在统计里看得见。
    # 与 purge_copied_code 用同样的扫描范围，避免为了统计一个数字去递归上 GB 的档案。
    try:
        stats["stray_code_files"] = sum(
            1 for base in _code_scan_roots(root) if base.is_dir()
            for p in base.rglob("*.py") if p.is_file()
        )
    except OSError as exc:
        stats["errors"].append(f"stray_code: {exc}")
    return stats


def describe(workspace_id: str) -> Dict[str, Any]:
    registry = load_registry()
    for item in registry["workspaces"]:
        if str(item.get("id")) == workspace_id:
            return {**item, "active": registry["active"] == workspace_id,
                    "data_dir": str(workspace_data_dir(workspace_id))}
    raise ValueError(f"工作区不存在: {workspace_id}")


def list_with_stats(*, include_default: bool = False) -> Dict[str, Any]:
    """列出工作区。

    `default` 是历史布局的兜底项：一旦用户新建了任何分区，它就不再出现在列表里
    （自动隐藏），避免「默认」和真实分区混在一起。需要它时传 `include_default=True`
    （例如迁移脚本或排障）。
    """
    registry = load_registry()
    custom = [i for i in registry["workspaces"] if str(i.get("id")) != DEFAULT_ID]
    visible = registry["workspaces"] if (include_default or not custom) else custom
    items: List[Dict[str, Any]] = []
    for item in visible:
        ws_id = str(item["id"])
        items.append({
            **item,
            "active": registry["active"] == ws_id,
            "in_use": active_workspace_id() == ws_id,
            "data_dir": str(workspace_data_dir(ws_id)),
            **{k: v for k, v in workspace_stats(ws_id).items() if k in ("accounts", "materials", "video_files", "exists")},
        })
    return {
        "active": registry["active"],
        "running": active_workspace_id(),
        "default_hidden": bool(custom) and not include_default,
        "workspaces": items,
    }


__all__ = [
    "DEFAULT_ID",
    "WORKSPACE_SUBDIRS",
    "runtime_data_dir",
    "registry_path",
    "workspaces_root",
    "load_registry",
    "save_registry",
    "active_workspace_id",
    "workspace_data_dir",
    "ensure_workspace_dirs",
    "create_workspace",
    "rename_workspace",
    "delete_workspace",
    "set_active",
    "workspace_stats",
    "describe",
    "list_with_stats",
]
