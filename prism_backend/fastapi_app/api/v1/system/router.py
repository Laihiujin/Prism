"""
系统维护与工具 API 路由
将原本的脚本功能通过 FastAPI 接口暴露
"""

from utils.subprocesses import hidden_process_kwargs
from fastapi import APIRouter, HTTPException, BackgroundTasks, Body, Request
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
import asyncio
import logging
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from datetime import datetime, timedelta

# 导入子路由
from .browser_profiles import router as browser_profiles_router

# 浏览器引擎「工具组件」（tools/）跨平台下载/安装/校验/卸载
from tools import browser_components

router = APIRouter(prefix="/system", tags=["系统维护"])

# 注册子路由
router.include_router(browser_profiles_router)

# 脚本路径配置
SCRIPTS_DIR = Path(__file__).parent.parent.parent.parent / "scripts"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


def _automation_worker_url(path: str) -> str:
    """Worker HTTP 基址。默认回环，容器用 AUTOMATION_WORKER_URL 指到 worker 服务。"""
    base = os.environ.get("AUTOMATION_WORKER_URL", "http://127.0.0.1:7001").rstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    return base + path


# ========== 本地 PM2 控制 ==========
# 打包版通过外部 PM2 HTTP API（PM2_API_URL，默认 127.0.0.1:7002）管进程；源码部署
# 没有这个服务，网页版设置里的「重启后端 / 重启全部」因此一直报 503。这里在外部
# API 不可达时改为直接驱动仓库自带的 pm2 CLI。

logger = logging.getLogger(__name__)

_PM2_SERVICE_ALIASES = {
    "backend": "prism-backend",
    "frontend": "prism-frontend",
    "worker": "prism-worker",
    "automation-worker": "prism-worker",
    "celery": "prism-celery",
    "celery-worker": "prism-celery",
}


def _active_pm2_home(root: Path) -> str:
    """找到真正活着的 PM2_HOME。

    源码部署下守护进程通常在 `~/.pm2`（`pm2.pid` / `dump.pm2` 最新），而仓库里
    `runtime-data/pm2` 可能是很早的旧副本。写死旧副本会让 `pm2 restart` 打到
    不存在的 daemon（返回 500、服务其实没重启）。这里按「dump 时间戳最新」挑。
    """
    configured = os.getenv("PM2_HOME", "").strip()
    if configured:
        return configured
    candidates = [Path.home() / ".pm2", root / "runtime-data" / "pm2"]
    alive: list[tuple[float, Path]] = []
    for candidate in candidates:
        try:
            stamps = [
                (candidate / name).stat().st_mtime
                for name in ("dump.pm2", "pm2.pid")
                if (candidate / name).is_file()
            ]
        except OSError:
            continue
        if stamps:
            alive.append((max(stamps), candidate))
    if alive:
        alive.sort(reverse=True)
        return str(alive[0][1])
    return str(root / "runtime-data" / "pm2")


def _local_pm2_command() -> Optional[tuple[list[str], Dict[str, str]]]:
    """仓库自带的 pm2 CLI 调用方式；拿不到（缺少 node 或 pm2）时返回 None。"""
    root = _repo_root()
    cli = root / "node_modules" / "pm2" / "bin" / "pm2"
    if not cli.is_file():
        return None
    node = os.getenv("PRISM_NODE") or shutil.which("node")
    if not node:
        return None
    env = dict(os.environ)
    env["PM2_HOME"] = _active_pm2_home(root)
    return [node, str(cli)], env


def _run_local_pm2(args: list[str], timeout: int = 180) -> str:
    command = _local_pm2_command()
    if command is None:
        raise HTTPException(status_code=503, detail="未找到本地 pm2（node_modules/pm2 或 node）")
    exe, env = command
    try:
        result = subprocess.run(
            [*exe, *args], env=env, cwd=str(_repo_root()),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, **hidden_process_kwargs(),
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail=f"pm2 {' '.join(args)} 超时")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "pm2 执行失败").strip()
        raise HTTPException(status_code=500, detail=detail[-400:])
    return result.stdout or ""


def _local_pm2_names() -> list[str]:
    import json as _json

    try:
        rows = _json.loads(_run_local_pm2(["jlist"]) or "[]")
    except (ValueError, HTTPException):
        return []
    return [row["name"] for row in rows if isinstance(row, dict) and row.get("name")]


def _restart_via_local_pm2(target: str) -> Dict[str, Any]:
    """用本地 CLI 重启 target（"all" / 别名 / pm2 应用名）。

    `pm2 restart all` 会把当前正在响应这个请求的后端进程一起重启，所以碰到
    prism-backend 时延迟一秒在后台执行，先把响应发回去。
    """
    raw = (target or "").strip().lower()
    if raw in ("", "all"):
        names = _local_pm2_names()
    else:
        names = [_PM2_SERVICE_ALIASES.get(raw, (target or "").strip())]
    kills_backend = "prism-backend" in names

    def _run() -> None:
        try:
            for name in names:
                _run_local_pm2(["restart", name])
        except Exception as exc:  # pragma: no cover - 后台尽力而为
            logger.warning(f"[pm2] 本地重启 {names} 失败: {exc}")

    if kills_backend:
        threading.Timer(1.0, _run).start()
        return {"success": True, "scheduled": True, "services": names, "source": "local-pm2"}
    _run()
    return {"success": True, "scheduled": False, "services": names, "source": "local-pm2"}


def _local_pm2_fallback(endpoint: str, method: str) -> Optional[Dict[str, Any]]:
    """外部 PM2 HTTP API 不可用时的本地实现；不适用则返回 None。"""
    if _local_pm2_command() is None:
        return None
    import json as _json

    if endpoint == "/health":
        return {"status": "ok", "source": "local-pm2"}
    if endpoint == "/status":
        try:
            rows = _json.loads(_run_local_pm2(["jlist"]) or "[]")
        except HTTPException:
            return None
        return {
            "status": "success",
            "source": "local-pm2",
            "processes": [
                {
                    "name": row.get("name"),
                    "pm_id": row.get("pm_id"),
                    "pid": row.get("pid"),
                    "status": (row.get("pm2_env") or {}).get("status"),
                    "restarts": (row.get("pm2_env") or {}).get("restart_time"),
                }
                for row in rows
                if isinstance(row, dict)
            ],
        }
    if endpoint.startswith("/restart"):
        return _restart_via_local_pm2(endpoint[len("/restart/"):] if "/restart/" in endpoint else "all")
    if endpoint == "/stop":
        names = _local_pm2_names()
        threading.Timer(1.0, lambda: _run_local_pm2(["stop", "all"])).start()
        return {"success": True, "scheduled": True, "services": names, "source": "local-pm2"}
    if endpoint == "/start":
        threading.Timer(1.0, lambda: _run_local_pm2(
            ["start", str(_repo_root() / "ecosystem.config.js"), "--update-env"])).start()
        return {"success": True, "scheduled": True, "source": "local-pm2"}
    return None


def _browsers_root() -> Path:
    return browser_components.component_root()


def _sorted_subdirs(root: Path, prefix: str) -> list[Path]:
    try:
        return sorted(
            [item for item in root.iterdir() if item.is_dir() and item.name.startswith(prefix)],
            key=lambda item: item.name,
            reverse=True,
        )
    except Exception:
        return []


def _first_existing_path(candidates: list[Path]) -> Optional[Path]:
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _extract_browser_asset_version(executable_path: Optional[Path]) -> Optional[str]:
    if not executable_path:
        return None

    prefixes = ("hibbiki-", "chromium-", "chrome-", "firefox-")
    for parent in executable_path.parents:
        if parent.name.startswith(prefixes):
            return parent.name
    return None


def _resolve_chromium_path(browsers_root: Path) -> Optional[Path]:
    chromium_root = browsers_root / "chromium"
    candidates: list[Path] = []

    for directory in _sorted_subdirs(chromium_root, "hibbiki-"):
        candidates.append(directory / "Chrome-bin" / "chrome.exe")
    for directory in _sorted_subdirs(browsers_root, "chromium-"):
        candidates.append(directory / "chrome-win64" / "chrome.exe")
        candidates.append(directory / "chrome-win" / "chrome.exe")
    for directory in _sorted_subdirs(chromium_root, "chromium-"):
        candidates.append(directory / "chrome-win64" / "chrome.exe")
        candidates.append(directory / "chrome-win" / "chrome.exe")
    # chrome-for-testing 已按项目要求禁用，不再作为候选
    return _first_existing_path(candidates)


def _resolve_firefox_path(browsers_root: Path) -> Optional[Path]:
    candidates: list[Path] = []

    for directory in _sorted_subdirs(browsers_root, "firefox-"):
        candidates.append(directory / "firefox" / "firefox.exe")
    for directory in _sorted_subdirs(browsers_root / "firefox", "firefox-"):
        candidates.append(directory / "firefox" / "firefox.exe")

    return _first_existing_path(candidates)


def _get_python_package_info(package_name: str) -> Dict[str, Any]:
    import importlib.metadata
    import importlib.util

    spec = importlib.util.find_spec(package_name)
    payload: Dict[str, Any] = {
        "installed": spec is not None,
        "version": None,
        "error": None,
    }

    if spec is None:
        return payload

    try:
        payload["version"] = importlib.metadata.version(package_name)
    except Exception as exc:
        payload["error"] = str(exc)

    return payload


def _get_browser_runtime_info() -> Dict[str, Any]:
    # 统一走 tools/ 浏览器组件模块（组件安装状态、路径、版本、运行时）
    return browser_components.browser_runtime_info()


def _run_runtime_command(args: list[str]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(_browsers_root())
    env["PRISM_AUTOMATION_RUNTIME"] = _get_browser_runtime_info()["preferredRuntime"]
    _browsers_root().mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(_repo_root()),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **hidden_process_kwargs(),
    )


def _run_hibbiki_chromium_install() -> subprocess.CompletedProcess:
    script_path = _repo_root() / "scripts" / "packaging" / "install_hibbiki_chromium.ps1"
    if not script_path.exists():
        raise FileNotFoundError(f"Hibbiki installer not found: {script_path}")

    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(_browsers_root())
    env["PRISM_AUTOMATION_RUNTIME"] = _get_browser_runtime_info()["preferredRuntime"]
    _browsers_root().mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-ProjectRoot",
            str(_repo_root()),
            "-Clean",
        ],
        cwd=str(_repo_root()),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **hidden_process_kwargs(),
    )


def _remove_path_if_exists(target: Path) -> bool:
    if not target.exists():
        return False
    if target.is_dir():
        import shutil

        shutil.rmtree(target, ignore_errors=False)
    else:
        target.unlink()
    return True


def _uninstall_browser_asset(target: str) -> list[str]:
    browsers_root = _browsers_root()
    removed_paths: list[str] = []

    if target == "chromium":
        candidates = [
            browsers_root / "chromium",
            *_sorted_subdirs(browsers_root, "chromium-"),
            *_sorted_subdirs(browsers_root, "chromium_headless_shell-"),
            browsers_root / "chrome-for-testing",
        ]
    elif target == "firefox":
        candidates = [
            browsers_root / "firefox",
            *_sorted_subdirs(browsers_root, "firefox-"),
        ]
    else:
        raise ValueError(f"unsupported_uninstall_target:{target}")

    for candidate in candidates:
        if _remove_path_if_exists(candidate):
            removed_paths.append(str(candidate))

    return removed_paths


class SyncDatabaseRequest(BaseModel):
    """数据库同步请求"""
    force: bool = False


class ConfigCheckResponse(BaseModel):
    """??????"""
    status: str
    issues: list[str]
    recommendations: list[str]


@router.post("/sync-database", summary="?????")
async def sync_database(request: SyncDatabaseRequest, background_tasks: BackgroundTasks):
    """
    ?????????
    ???: prism_backend/sync_db_files.py
    """
    try:
        from myUtils.db_sync import sync_databases

        background_tasks.add_task(sync_databases, force=request.force)
        return {
            "status": "success",
            "message": "??????????",
            "task_id": "sync_db_" + str(asyncio.current_task().get_name()),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"????: {str(e)}")


@router.get("/check-config", response_model=ConfigCheckResponse, summary="??????")
async def check_config():
    """
    ?????????
    ???: prism_backend/check_config.py
    """
    try:
        issues = []
        recommendations = []

        from fastapi_app.core.config import settings

        db_files = [
            settings.DATABASE_PATH,
            settings.COOKIE_DB_PATH,
            settings.AI_LOGS_DB_PATH,
        ]
        for db_file in db_files:
            if not Path(db_file).exists():
                issues.append(f"????????: {db_file}")

        required_dirs = [
            settings.COOKIE_FILES_DIR,
            settings.VIDEO_FILES_DIR,
            settings.UPLOAD_DIR,
        ]
        for dir_path in required_dirs:
            if not Path(dir_path).exists():
                issues.append(f"?????: {dir_path}")
                recommendations.append(f"????: mkdir -p {dir_path}")

        try:
            import httpx

            resp = httpx.get(_automation_worker_url("/health"), timeout=3.0)
            resp.raise_for_status()
            browser_ok = resp.json().get("status") == "ok"
        except Exception:
            browser_ok = False

        if not browser_ok:
            issues.append("Automation Worker ???????")
            recommendations.append(
                "??: scripts/launchers/start_worker.bat (Windows) ? python prism_backend/automation_worker/worker.py"
            )

        status = "healthy" if not issues else "warning"
        return ConfigCheckResponse(
            status=status,
            issues=issues,
            recommendations=recommendations,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"??????: {str(e)}")


@router.get("/browser-runtime/status", summary="??????????")
async def browser_runtime_status():
    try:
        return {
            "success": True,
            "browserRuntimeInfo": _get_browser_runtime_info(),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"????????????: {str(e)}")


@router.get("/browser-runtime/platform-preferences")
def browser_platform_preferences():
    import json
    from tools import project_browsers
    from tools.browser_provider_registry import runtime_data_root
    path = runtime_data_root() / "platform-browser-preferences.json"
    preferences = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    # effective：每个平台真正会启动的组件，供设置页显示"当前生效"，避免与"已设置"重复
    return {
        "success": True,
        "preferences": preferences,
        "effective": project_browsers.effective_browsers_by_platform(),
    }


@router.get("/browser-runtime/available-browsers", summary="已安装的项目内嵌浏览器")
def browser_available_list():
    """设置页按平台选择浏览器时只允许这里列出的项目内组件。"""
    from tools import project_browsers

    return {"success": True, **project_browsers.available_browsers()}


def _creator_browser_id() -> str:
    from tools import project_browsers

    try:
        return str(project_browsers.resolve_for_creator_center().get("id") or "")
    except Exception:
        return ""


def _close_creator_center_sessions() -> Dict[str, Any]:
    """创作者中心浏览器变了就立刻关掉已打开的会话。Worker 不在线时不让保存失败。"""
    import httpx

    url = _automation_worker_url("/creator/close-all")
    try:
        resp = httpx.post(url, timeout=3.0)
        data = resp.json() if resp.content else {}
        if not isinstance(data, dict):
            data = {}
        ok = resp.status_code < 400 and bool(data.get("success"))
        return {
            "success": ok,
            "closed": data.get("closed") if ok else 0,
            "error": None if ok else "close_failed",
        }
    except Exception:
        return {"success": False, "closed": 0, "error": "worker_unreachable"}


@router.put("/browser-runtime/platform-preferences")
def update_browser_platform_preferences(payload: Dict[str, str] = Body(...)):
    import json

    from tools import project_browsers
    from tools.browser_provider_registry import runtime_data_root

    # creator_center 是「统一访问创作者中心」的全局浏览器偏好（默认 firefox），与平台发布偏好分开存同一个文件
    allowed_platforms = {"douyin", "kuaishou", "xiaohongshu", "channels", "bilibili", "tiktok", "youtube", "creator_center"}

    def _valid(value: str) -> bool:
        text = str(value or "").strip()
        lowered = text.lower()
        if lowered == "auto":
            return True
        if lowered in {"chromium", "firefox"}:
            # 选了引擎却没有该引擎的组件，启动时只会报错：保存时就拒绝
            return bool(project_browsers.installed_browsers(lowered))
        if lowered.startswith("browser:"):
            identifier = text.split(":", 1)[1].strip()
            entries = project_browsers.installed_browsers()
            if any(item["id"] == identifier for item in entries):
                return True
            # 带版本号必须精确命中；只写 provider 时按 provider 匹配（与启动解析一致）
            return "@" not in identifier and any(item["provider"] == identifier for item in entries)
        return False

    # 视频号的历史别名 tencent 统一存成 channels，避免两个键各说各话
    normalized_payload: Dict[str, str] = {}
    for key, value in (payload or {}).items():
        platform_key = "channels" if str(key).strip().lower() == "tencent" else str(key).strip().lower()
        normalized_payload[platform_key] = str(value or "").strip()

    if any(k not in allowed_platforms or not _valid(v) for k, v in normalized_payload.items()):
        raise HTTPException(
            status_code=400,
            detail="无效的浏览器偏好（只允许 auto / chromium / firefox / browser:<已安装组件ID>，且所选组件/引擎必须已安装）",
        )
    creator_before = _creator_browser_id() if "creator_center" in normalized_payload else None
    path = runtime_data_root() / "platform-browser-preferences.json"
    current = browser_platform_preferences()["preferences"]
    if "channels" in normalized_payload:
        current.pop("tencent", None)
    current.update(normalized_payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(current), encoding="utf-8")
    temp.replace(path)
    creator_closed = None
    if creator_before is not None and creator_before != _creator_browser_id():
        creator_closed = _close_creator_center_sessions()
    return {
        "success": True,
        "preferences": current,
        "effective": project_browsers.effective_browsers_by_platform(),
        "creatorCentersClosed": creator_closed,
    }


@router.get("/publish-policy", summary="读取发布策略（测试用开关）")
def get_publish_policy():
    from fastapi_app.services import publish_settings

    return {"success": True, "settings": publish_settings.read_settings()}


@router.put("/publish-policy", summary="设置发布策略：允许二次发布 / 发布后重置为待发布")
def update_publish_policy(payload: Dict[str, Any] = Body(...)):
    from fastapi_app.services import publish_settings

    unknown = set(payload or {}) - set(publish_settings.DEFAULTS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"未知的发布策略字段：{sorted(unknown)}")
    if not payload:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    return {"success": True, "settings": publish_settings.write_settings(payload)}


# ── 素材存储位置（一个根目录 + 视频/图片/封面三个子目录，可指向局域网盘）──
_STORAGE_MIGRATION: Dict[str, Any] = {"running": False, "root": "", "stage": "", "done": 0, "total": 0, "result": None, "error": ""}


def _storage_summary() -> Dict[str, Any]:
    from fastapi_app.core.config import settings
    from fastapi_app.services import storage_locations

    config = storage_locations.read_config()
    roots = storage_locations.resolve_roots()
    directories = {}
    for slot, path in roots.items():
        try:
            directories[slot] = {
                "path": str(path),
                "exists": path.exists(),
                "freeBytes": shutil.disk_usage(str(path)).free if path.exists() else None,
            }
        except OSError:
            directories[slot] = {"path": str(path), "exists": False, "freeBytes": None}
    return {
        "success": True,
        "root": config["root"],
        "subdirs": config["subdirs"],
        "directories": directories,
        "configured": bool(config["root"]),
        "updatedAt": config["updated_at"],
        "legacyRoot": str(settings.VIDEO_FILES_DIR),
        "migration": dict(_STORAGE_MIGRATION),
    }


@router.get("/storage-locations", summary="读取素材存储位置")
def get_storage_locations():
    return _storage_summary()


@router.post("/storage-locations/probe", summary="检查目标根目录是否可写")
def probe_storage_location(payload: Dict[str, str] = Body(...)):
    from fastapi_app.services import storage_locations

    root = str(payload.get("root") or "").strip()
    if not root:
        raise HTTPException(status_code=400, detail="请填写目标根目录")
    return {"success": True, "probe": storage_locations.probe_root(root)}


@router.put("/storage-locations", summary="更换素材根目录并迁移已有文件")
def update_storage_locations(payload: Dict[str, Any] = Body(...), background_tasks: BackgroundTasks = None):
    """更换素材根目录：先校验可写，再在后台把已有素材搬过去并回写数据库。

    迁移期间接口立刻返回，进度用 GET /system/storage-locations 的 migration 字段查看。
    """
    from fastapi_app.services import storage_locations, storage_migration

    root = str(payload.get("root") or "").strip()
    if not root:
        raise HTTPException(status_code=400, detail="请填写目标根目录")
    if _STORAGE_MIGRATION["running"]:
        raise HTTPException(status_code=409, detail="已有迁移正在进行，请等待完成")
    subdirs = payload.get("subdirs") if isinstance(payload.get("subdirs"), dict) else None
    probe = storage_locations.probe_root(root)
    if not probe["writable"]:
        raise HTTPException(status_code=400, detail=f"目标目录不可写：{probe.get('error') or root}")

    _STORAGE_MIGRATION.update({"running": True, "root": root, "stage": "准备中", "done": 0, "total": 0, "result": None, "error": ""})

    def _run() -> None:
        from fastapi_app.db.session import main_db_pool

        try:
            def progress(message: str) -> None:
                _STORAGE_MIGRATION["stage"] = message

            with main_db_pool.get_connection() as db:
                result = storage_migration.migrate_to_root(db, root, subdirs=subdirs, progress=progress)
            _STORAGE_MIGRATION.update({"running": False, "stage": "完成", "result": result})
        except Exception as exc:  # noqa: BLE001 - 迁移失败要落到状态里给前端看
            logger.error(f"[Storage] 迁移失败: {exc}", exc_info=True)
            _STORAGE_MIGRATION.update({"running": False, "stage": "失败", "error": str(exc)})

    if background_tasks is not None:
        background_tasks.add_task(_run)
    else:  # pragma: no cover - 兜底：没有注入 BackgroundTasks 时同步执行
        _run()
    return {"success": True, "started": True, "root": root, "probe": probe, "migration": dict(_STORAGE_MIGRATION)}


@router.put("/browser-runtime/backend-default", summary="设置默认浏览器后端")
def update_browser_backend_default(backend: str = Body(..., embed=True)):
    """切换全局默认浏览器后端（patchright / persona）。

    落盘到 runtime-data/browser-backend-default.json，优先级高于进程环境里的
    PRISM_BROWSER_BACKEND_DEFAULT，所以网页端切换后立刻生效，无需重启服务。
    """
    from fastapi_app.services.browser_runtime import set_browser_backend_override

    try:
        value = set_browser_backend_override(backend)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "success": True,
        "backend": value,
        "browserRuntimeInfo": _get_browser_runtime_info(),
    }


@router.post("/browser-runtime/install/{target}", summary="下载并安装浏览器组件")
async def browser_runtime_install(target: str):
    target = (target or "").strip().lower()
    allowed_targets = {"chromium", "firefox", "patchright"}
    provider = browser_components.get_provider(target)
    if target not in allowed_targets and not (provider and provider.get("repository") and provider.get("userSelectable")):
        raise HTTPException(status_code=400, detail=f"不支持的安装目标: {target}")
    try:
        return await asyncio.to_thread(browser_components.install_component, target)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"安装失败: {str(e)}")


@router.post("/browser-runtime/apply/{provider_id}", summary="应用已安装的浏览器 Provider")
async def browser_runtime_apply(provider_id: str):
    try:
        return browser_components.apply_provider(provider_id.strip().lower())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"应用失败: {str(e)}")


@router.post("/browser-runtime/apply-local", summary="应用已检测到的本机浏览器")
async def browser_runtime_apply_local(payload: Dict[str, str] = Body(...)):
    try:
        return browser_components.apply_local_browser(payload.get("executablePath", ""))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"应用本机浏览器失败: {str(e)}")


@router.post("/browser-runtime/provider/{provider_id}/uninstall", summary="卸载浏览器 Provider")
async def browser_provider_uninstall(provider_id: str):
    try:
        return browser_components.uninstall_provider(provider_id.strip().lower())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"卸载失败: {str(e)}")


@router.post("/browser-runtime/uninstall/{target}", summary="卸载浏览器组件")
async def browser_runtime_uninstall(target: str):
    target = (target or "").strip().lower()
    allowed_targets = {"chromium", "firefox", "patchright"}
    if target not in allowed_targets:
        raise HTTPException(status_code=400, detail=f"不支持的卸载目标: {target}")

    if target == "patchright":
        result = _run_runtime_command(["-m", "pip", "uninstall", "-y", target])
        return {
            "success": result.returncode == 0,
            "output": result.stdout,
            "error": None if result.returncode == 0 else (result.stderr.strip() or result.stdout.strip()),
            "browserRuntimeInfo": _get_browser_runtime_info(),
        }

    try:
        return browser_components.uninstall_component(target)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"卸载失败: {str(e)}")


@router.get("/browser-headless", summary="获取浏览器无头模式设置")
async def get_browser_headless():
    """读取 .env 中的 PLAYWRIGHT_HEADLESS（web 版设置页使用）。"""
    value = True
    env_file = _repo_root() / ".env"
    try:
        from dotenv import dotenv_values
        raw = (dotenv_values(env_file) or {}).get("PLAYWRIGHT_HEADLESS")
        if raw is not None:
            value = str(raw).strip().lower() in {"1", "true", "yes", "y", "on"}
    except Exception:
        pass
    return {"success": True, "headless": bool(value)}


@router.put("/browser-headless", summary="设置浏览器无头模式")
async def set_browser_headless(headless: bool = Body(..., embed=True)):
    """写入 .env 的 PLAYWRIGHT_HEADLESS。下一次创建浏览器时生效。"""
    env_file = _repo_root() / ".env"
    try:
        from dotenv import set_key
        set_key(str(env_file), "PLAYWRIGHT_HEADLESS", "true" if headless else "false", quote_mode="never")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {str(e)}")
    return {"success": True, "headless": bool(headless), "restart_required": False}


CELERY_CONCURRENCY_KEY = "PRISM_CELERY_CONCURRENCY"
CELERY_CONCURRENCY_DEFAULT = 8
CELERY_CONCURRENCY_MAX = 512


def _read_celery_concurrency() -> int:
    try:
        from dotenv import dotenv_values
        raw = (dotenv_values(_repo_root() / ".env") or {}).get(CELERY_CONCURRENCY_KEY)
        return max(1, int(str(raw).strip())) if raw else CELERY_CONCURRENCY_DEFAULT
    except (ValueError, TypeError, OSError):
        return CELERY_CONCURRENCY_DEFAULT


def _restart_celery_with_new_config() -> str | None:
    """`pm2 restart` reuses the old command line, so recreate the app from the ecosystem file."""
    root = _repo_root()
    pm2 = root / "node_modules" / ".bin" / ("pm2.cmd" if os.name == "nt" else "pm2")
    if not pm2.exists():
        return "未找到 PM2，设置已保存，需手动重启 prism-celery"
    env = {**os.environ, "PM2_HOME": str(root / "runtime-data" / "pm2")}
    subprocess.run([str(pm2), "delete", "prism-celery"], cwd=str(root), env=env, capture_output=True, timeout=60, **hidden_process_kwargs())
    result = subprocess.run([str(pm2), "start", str(root / "ecosystem.config.js"), "--only", "prism-celery", "--update-env"],
                            cwd=str(root), env=env, capture_output=True, text=True, timeout=120, **hidden_process_kwargs())
    if result.returncode != 0:
        return (result.stderr or result.stdout or "PM2 启动失败").strip()[-500:]
    return None


@router.get("/celery-concurrency", summary="获取发布任务并发数")
async def get_celery_concurrency():
    """Celery worker 同时执行的任务数（线程数）。"""
    return {"success": True, "concurrency": _read_celery_concurrency(), "max": CELERY_CONCURRENCY_MAX}


@router.put("/celery-concurrency", summary="设置发布任务并发数")
async def set_celery_concurrency(concurrency: int = Body(..., embed=True)):
    """写入 .env 并按新并发数重建 prism-celery；正在执行的任务会被中断后由 broker 重新投递。"""
    if not 1 <= concurrency <= CELERY_CONCURRENCY_MAX:
        raise HTTPException(status_code=400, detail=f"并发数需在 1–{CELERY_CONCURRENCY_MAX} 之间")
    try:
        from dotenv import set_key
        set_key(str(_repo_root() / ".env"), CELERY_CONCURRENCY_KEY, str(concurrency), quote_mode="never")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {str(e)}")
    error = await asyncio.to_thread(_restart_celery_with_new_config)
    return {"success": error is None, "concurrency": concurrency, "restarted": error is None, "error": error}


@router.get("/douyin-login-mode", summary="获取抖音登录模式")
async def get_douyin_login_mode():
    """读取 .env 的 PRISM_DOUYIN_LOGIN_MODE（browser=正式/当前模拟，http=逆向HTTP测试）。"""
    env_file = _repo_root() / ".env"
    value = "browser"
    try:
        from dotenv import dotenv_values
        raw = (dotenv_values(env_file) or {}).get("PRISM_DOUYIN_LOGIN_MODE")
        if raw:
            value = str(raw).strip().lower()
    except Exception:
        pass
    return {"success": True, "mode": value}


@router.put("/douyin-login-mode", summary="设置抖音登录模式")
async def set_douyin_login_mode(mode: str = Body(..., embed=True)):
    """写入 .env 的 PRISM_DOUYIN_LOGIN_MODE。修改后需重启后端生效。"""
    mode = (mode or "browser").strip().lower()
    if mode not in {"browser", "http"}:
        raise HTTPException(status_code=400, detail="mode 必须是 browser 或 http")
    env_file = _repo_root() / ".env"
    try:
        from dotenv import set_key
        set_key(str(env_file), "PRISM_DOUYIN_LOGIN_MODE", mode, quote_mode="never")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"写入 .env 失败: {str(e)}")
    return {"success": True, "mode": mode, "restart_required": True}


# ---------------------------------------------------------------------------
# 平台渠道可见性（CMS「隐藏平台渠道」开关）
# ---------------------------------------------------------------------------

@router.get("/channels", summary="获取全部平台渠道与隐藏状态")
async def get_channels():
    """返回全部平台 + 当前是否被隐藏（CMS 渲染勾选开关）。"""
    try:
        from platforms.channels import all_platform_meta
        from platforms import registry as _reg
        items = all_platform_meta()
        return {"success": True, "platforms": items, "count": len(items)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"读取平台渠道失败: {str(e)}")


@router.put("/channels/visibility", summary="设置隐藏的平台渠道")
async def set_channels_visibility(hidden: list = Body(..., embed=True, description="要隐藏的平台别名/代码列表，如 ['kuaishou','baijiahao']")):
    """写入 .env 的 PRISM_HIDDEN_PLATFORMS。即时生效（账号列表/发布/统计过滤）。"""
    try:
        from platforms.channels import set_hidden_platforms, all_platform_meta
        hidden = hidden or []
        result = set_hidden_platforms(hidden)
        return {"success": True, "hidden": result["hidden"], "platforms": all_platform_meta()}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"保存渠道设置失败: {str(e)}")


@router.post("/manual-sync", summary="????????")
async def manual_sync(background_tasks: BackgroundTasks):
    """
    手动触发账号Cookie同步
    原脚本: prism_backend/manual_sync.py
    """
    try:
        from myUtils.cookie_manager import cookie_manager
        
        # 在后台执行同步
        async def sync_task():
            accounts = cookie_manager.list_flat_accounts()
            results = []
            
            for account in accounts:
                if account['status'] == 'valid':
                    try:
                        # 验证并更新Cookie
                        result = await cookie_manager.verify_account(account['account_id'])
                        results.append({
                            "account_id": account['account_id'],
                            "status": "success" if result else "failed"
                        })
                    except Exception as e:
                        results.append({
                            "account_id": account['account_id'],
                            "status": "error",
                            "error": str(e)
                        })
            
            return results
        
        background_tasks.add_task(sync_task)
        
        return {
            "status": "success",
            "message": "账号同步任务已启动"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"同步失败: {str(e)}")


@router.get("/inspect-biliup", summary="检查 Biliup 配置")
async def inspect_biliup():
    """
    检查 Biliup 上传工具配置
    原脚本: prism_backend/inspect_biliup.py
    """
    try:
        import importlib.util
        
        # 检查 biliup 是否安装
        biliup_spec = importlib.util.find_spec("biliup")
        
        if biliup_spec is None:
            return {
                "status": "not_installed",
                "message": "Biliup 未安装",
                "recommendation": "pip install biliup"
            }
        
        # 检查配置文件
        config_path = Path.home() / ".biliup" / "config.json"
        
        return {
            "status": "installed",
            "version": "检测中",
            "config_exists": config_path.exists(),
            "config_path": str(config_path)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"检查失败: {str(e)}")


@router.post("/cleanup-old-files", summary="清理旧文件")
async def cleanup_old_files(days: int = 30):
    """
    清理指定天数前的临时文件和日志
    """
    try:
        from datetime import datetime, timedelta
        import os
        
        cutoff_date = datetime.now() - timedelta(days=days)
        cleaned_files = []
        
        # 清理临时上传文件
        from fastapi_app.core.config import settings
        upload_dir = Path(settings.UPLOAD_DIR)
        
        if upload_dir.exists():
            for file in upload_dir.rglob("*"):
                if file.is_file():
                    file_mtime = datetime.fromtimestamp(file.stat().st_mtime)
                    if file_mtime < cutoff_date:
                        try:
                            file.unlink()
                            cleaned_files.append(str(file))
                        except Exception:
                            pass
        
        return {
            "status": "success",
            "cleaned_count": len(cleaned_files),
            "files": cleaned_files[:10]  # 只返回前10个
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理失败: {str(e)}")


@router.get("/health-check", summary="系统健康检查")
async def system_health_check():
    """
    全面的系统健康检查
    """
    try:
        health_status = {
            "database": "unknown",
            "browser": "unknown",
            "ai_service": "unknown",
            "disk_space": "unknown"
        }
        
        # 检查数据库连接
        try:
            from fastapi_app.db.session import main_db_pool
            with main_db_pool.get_connection() as conn:
                conn.execute("SELECT 1")
            health_status["database"] = "healthy"
        except Exception:
            health_status["database"] = "unhealthy"
        
        # 检查浏览器（通过 Automation Worker）
        try:
            import httpx
            resp = httpx.get(_automation_worker_url("/health"), timeout=3.0)
            resp.raise_for_status()
            health_status["browser"] = "healthy" if resp.json().get("status") == "ok" else "unhealthy"
        except Exception:
            health_status["browser"] = "unhealthy"
        
        # 检查 AI 服务（统一走 model-configs 配置源）
        try:
            from fastapi_app.api.v1.ai.router import get_ai_config
            health_status["ai_service"] = "healthy" if get_ai_config("chat") else "not_available"
        except Exception:
            health_status["ai_service"] = "not_available"
        
        # 检查磁盘空间
        try:
            import shutil
            from fastapi_app.core.config import settings
            total, used, free = shutil.disk_usage(settings.BASE_DIR)
            free_gb = free // (2**30)
            health_status["disk_space"] = f"{free_gb}GB free"
        except Exception:
            health_status["disk_space"] = "unknown"
        
        overall_status = "healthy" if all(
            v in ["healthy", "not_available"] or "GB" in str(v)
            for v in health_status.values()
        ) else "degraded"
        
        return {
            "status": overall_status,
            "components": health_status,
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"健康检查失败: {str(e)}")


@router.get("/automation-worker/health", summary="Automation Worker 健康信息")
async def automation_worker_health():
    """代理 Worker 的 /health（便于在 API Docs 里一键检查）。"""
    try:
        import httpx

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(_automation_worker_url("/health"))
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Worker health failed: {str(e) or type(e).__name__}")


@router.get("/automation-worker/debug/playwright", summary="调试 Playwright 启动")
async def automation_worker_debug_playwright(headless: bool = True):
    """
    代理 Worker 的 /debug/playwright（用于定位 Playwright/浏览器环境问题）。

    说明：Worker 需要已启动在 7001 端口。
    """
    try:
        import httpx

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(_automation_worker_url("/debug/playwright"), params={"headless": headless})
            if resp.status_code >= 400:
                # 尽量透传 Worker 的报错
                try:
                    payload = resp.json()
                except Exception:
                    payload = {"success": False, "error": resp.text}
                raise HTTPException(status_code=502, detail=payload)
            return resp.json()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Worker debug failed: {str(e) or type(e).__name__}")


@router.get("/build", summary="构建/导入信息（调试）")
async def build_info():
    """用于确认实际运行的代码版本与模块导入来源（排查"改了代码但没生效"）。"""
    try:
        import importlib
        import sys
        import time
        from pathlib import Path

        def file_meta(path: str):
            try:
                p = Path(path)
                stat = p.stat()
                return {
                    "path": str(p),
                    "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
                    "size": stat.st_size,
                }
            except Exception:
                return {"path": path}

        auth_router = importlib.import_module("fastapi_app.api.v1.auth.router")
        worker_client = importlib.import_module("automation_worker.client")

        return {
            "python": sys.version.split(" ")[0],
            "sys_path_0": sys.path[0] if sys.path else None,
            "system_router": file_meta(__file__),
            "auth_router": file_meta(getattr(auth_router, "__file__", "unknown")),
            "automation_worker_client": file_meta(getattr(worker_client, "__file__", "unknown")),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"build info failed: {str(e) or type(e).__name__}")


# ========== Electron 设置页面专用端点 ==========

@router.post("/clear-materials", summary="清除素材数据")
async def clear_materials():
    """清除所有素材数据（文件与记录）"""
    try:
        from fastapi_app.core.config import settings
        import shutil

        # 清除素材文件
        materials_dir = Path(settings.VIDEO_FILES_DIR)
        if materials_dir.exists():
            shutil.rmtree(materials_dir)
            materials_dir.mkdir(parents=True, exist_ok=True)

        # 清除素材记录
        from fastapi_app.db.session import main_db_pool
        with main_db_pool.get_connection() as conn:
            conn.execute("DELETE FROM file_records")
            conn.commit()

        return {
            "status": "success",
            "message": "Materials cleared."
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清除失败: {str(e)}")


@router.post("/clear-accounts", summary="清除账号与 Cookies")
async def clear_accounts():
    """清除所有账号与 Cookies 数据"""
    try:
        from fastapi_app.core.config import settings
        import shutil

        # 清除 Cookie/指纹/浏览器配置目录
        cookie_dir = Path(settings.COOKIE_FILES_DIR)
        fingerprints_dir = Path(settings.FINGERPRINTS_DIR)
        profiles_dir = Path(settings.BROWSER_PROFILES_DIR)

        for target_dir in (cookie_dir, fingerprints_dir, profiles_dir):
            if target_dir.exists():
                shutil.rmtree(target_dir)
            target_dir.mkdir(parents=True, exist_ok=True)

        # 清空 Cookie 账号表
        from fastapi_app.db.session import cookie_db_pool
        with cookie_db_pool.get_connection() as cookie_conn:
            cookie_conn.execute("DELETE FROM cookie_accounts")
            cookie_conn.commit()

        return {
            "status": "success",
            "message": "Accounts and cookies cleared."
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清除失败: {str(e)}")


@router.post("/restart-frontend", summary="Restart frontend")
async def restart_frontend():
    """Restart the frontend service via launcher script."""
    try:
        script_path = SCRIPTS_DIR / "launchers" / "start_frontend.bat"
        if not script_path.exists():
            raise HTTPException(status_code=404, detail=f"Launcher not found: {script_path}")

        subprocess.Popen(
            ["cmd", "/d", "/c", str(script_path)],
            cwd=str(script_path.parent),
            **hidden_process_kwargs(),
        )

        return {
            "status": "success",
            "message": "Frontend restart triggered."
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"restart frontend failed: {str(e)}")


@router.post("/clear-browser", summary="清除浏览器数据")
async def clear_browser():
    """清除 Electron 浏览器的所有缓存、历史记录和临时数据"""
    try:
        # 这个接口返回成功，实际清理由 Electron 主进程完成
        # 因为浏览器数据存储在 Electron 的 userData 目录中

        return {
            "status": "success",
            "message": "浏览器数据清理请求已接收，需要重启应用生效"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理失败: {str(e)}")


@router.post("/clear-cache", summary="清除所有缓存")
async def clear_cache():
    """清除应用程序的所有缓存数据"""
    try:
        from fastapi_app.core.config import settings
        import shutil

        # 清理临时上传目录
        upload_dir = Path(settings.UPLOAD_DIR)
        if upload_dir.exists():
            for item in upload_dir.iterdir():
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item)

        # 清理其他缓存目录
        cache_dirs = [
            Path(settings.BASE_DIR) / "cache",
            Path(settings.BASE_DIR) / "temp",
            Path(settings.BASE_DIR) / ".cache"
        ]

        for cache_dir in cache_dirs:
            if cache_dir.exists():
                shutil.rmtree(cache_dir)
                cache_dir.mkdir(parents=True, exist_ok=True)

        return {
            "status": "success",
            "message": "所有缓存已清理"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理失败: {str(e)}")


@router.post("/self-check", summary="运行系统自检")
async def run_self_check():
    """运行系统自检，验证所有组件状态"""
    try:
        issues = []

        # 检查数据库
        try:
            from fastapi_app.db.session import main_db_pool
            with main_db_pool.get_connection() as conn:
                conn.execute("SELECT 1")
        except Exception as e:
            issues.append(f"数据库连接失败: {str(e)}")

        # 检查 Automation Worker
        try:
            import httpx
            resp = httpx.get(_automation_worker_url("/health"), timeout=3.0)
            if resp.status_code != 200:
                issues.append("Automation Worker 不可用")
        except Exception:
            issues.append("Automation Worker 未运行")

        # 检查必要目录
        from fastapi_app.core.config import settings
        required_dirs = [
            settings.COOKIE_FILES_DIR,
            settings.VIDEO_FILES_DIR,
            settings.UPLOAD_DIR
        ]

        for dir_path in required_dirs:
            if not Path(dir_path).exists():
                issues.append(f"目录不存在: {dir_path}")

        # 检查磁盘空间
        try:
            import shutil
            total, used, free = shutil.disk_usage(settings.BASE_DIR)
            free_gb = free // (2**30)
            if free_gb < 5:
                issues.append(f"磁盘空间不足: 仅剩 {free_gb}GB")
        except Exception as e:
            issues.append(f"无法检查磁盘空间: {str(e)}")

        if issues:
            return {
                "status": "warning",
                "message": "发现问题",
                "issues": issues
            }
        else:
            return {
                "status": "success",
                "message": "系统自检通过，一切正常",
                "issues": []
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"自检失败: {str(e)}")


@router.post("/export-logs", summary="导出日志")
async def export_logs():
    """导出系统日志为 ZIP 文件"""
    try:
        from fastapi_app.core.config import settings
        from fastapi.responses import FileResponse
        import zipfile
        from datetime import datetime
        import tempfile

        # 创建临时 ZIP 文件
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        zip_path = Path(tempfile.gettempdir()) / f"prism_logs_{timestamp}.zip"

        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            # 收集日志文件
            log_dirs = [
                Path(settings.BASE_DIR) / "logs",
                Path(settings.BASE_DIR) / "automation_worker" / "logs",
                Path(settings.BASE_DIR) / "prism_backend" / "logs"
            ]

            for log_dir in log_dirs:
                if log_dir.exists():
                    for log_file in log_dir.rglob("*.log"):
                        arcname = str(log_file.relative_to(settings.BASE_DIR))
                        zipf.write(log_file, arcname)

        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=f"prism_logs_{timestamp}.zip"
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导出失败: {str(e)}")


@router.get("/logs", summary="查看日志")
async def view_logs(lines: int = 100):
    """查看日志内容"""
    try:
        from fastapi_app.core.config import settings

        log_candidates = [
            Path(settings.LOG_FILE),
            Path(settings.BASE_DIR) / "logs" / "app.log",
            Path(settings.BASE_DIR) / "logs" / "backend.log",
            Path(settings.BASE_DIR) / "logs" / "fastapi_app.log",
            Path(settings.BASE_DIR).parent / "resources" / "pm2" / "backend.log",
            Path(settings.BASE_DIR).parent / "pm2" / "backend.log",
        ]
        log_file = next((p for p in log_candidates if p.exists()), None)

        if not log_file:
            return {
                "status": "not_found",
                "message": "No log file found.",
                "candidates": [str(p) for p in log_candidates],
            }

        # 读取最近 N 行
        with open(log_file, 'r', encoding='utf-8', errors='ignore') as f:
            all_lines = f.readlines()
            recent_lines = all_lines[-lines:] if len(all_lines) > lines else all_lines

        return {
            "status": "success",
            "lines": recent_lines,
            "total_lines": len(all_lines),
            "log_file": str(log_file)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取日志失败: {str(e)}")


# ========== Docker 容器控制 ==========
# 实现放在 services/docker_stack.py；这里只做兼容转发，历史调用点与测试
# 仍可用 _docker_* 这组名字。

from fastapi_app.services import docker_stack as _docker_stack

_DOCKER_SERVICE_ALIASES = _docker_stack.SERVICE_ALIASES
_DOCKER_RESTART_ORDER = _docker_stack.RESTART_ORDER
_docker_available = _docker_stack.docker_available
_docker_request = _docker_stack._request
_docker_compose_project = _docker_stack.compose_project
_docker_rows = _docker_stack._rows
_docker_service_of = _docker_stack.service_of
_docker_container_for = _docker_stack.container_for
_docker_restart_service = _docker_stack.restart_service
_docker_status_payload = _docker_stack.status_payload
_docker_fallback = _docker_stack.fallback


# ========== PM2 进程控制 ==========

import aiohttp
import os

PM2_API_URL = os.getenv("PM2_API_URL", "http://127.0.0.1:7002/api")


async def call_pm2_api(endpoint: str, method: str = "GET") -> Dict[str, Any]:
    """调用 PM2 API"""
    url = f"{PM2_API_URL}{endpoint}"

    try:
        async with aiohttp.ClientSession() as session:
            if method == "GET":
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if 200 <= resp.status < 300:
                        return await resp.json()
                    else:
                        text = await resp.text()
                        raise HTTPException(status_code=resp.status, detail=f"PM2 API error: {text}")
            elif method == "POST":
                async with session.post(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    if 200 <= resp.status < 300:
                        return await resp.json()
                    else:
                        text = await resp.text()
                        raise HTTPException(status_code=resp.status, detail=f"PM2 API error: {text}")
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        # 检查是否在 Electron 环境中
        is_electron = os.path.exists(os.path.join(os.path.dirname(__file__), "../../../../../app.asar"))

        if is_electron:
            # 在 Electron 环境中，返回提示信息而不是错误
            return {
                "status": "unavailable",
                "message": "在 Electron 环境中,请使用 Electron 提供的系统控制功能",
                "electron_mode": True,
                "detail": "PM2 HTTP API 在打包版本中不可用,进程由 Electron 主进程管理"
            }

        # 源码部署没有外部 PM2 HTTP API，改由仓库自带的 pm2 CLI 执行，
        # 让网页版设置里的启动/停止/重启按钮可用。
        local = _local_pm2_fallback(endpoint, method)
        if local is not None:
            return local
        # Docker 栈里没有 PM2，容器由 compose 托管：走 Docker Engine API。
        docker = _docker_fallback(endpoint, method)
        if docker is not None:
            return docker
        raise HTTPException(
            status_code=503,
            detail=f"无法连接到 PM2（{PM2_API_URL}）；本地 pm2 CLI 与 Docker Engine API 均不可用"
        )


@router.get("/pm2/status", summary="获取 PM2 服务状态")
async def get_pm2_status():
    """
    获取 PM2 管理的所有服务状态
    """
    result = await call_pm2_api("/status")
    return result


@router.get("/pm2/health", summary="PM2 健康检查")
async def pm2_health():
    """
    检查 PM2 是否在线
    """
    result = await call_pm2_api("/health")
    return result


@router.post("/pm2/start", summary="启动所有服务")
async def start_all_services():
    """
    通过 PM2 启动所有后端服务
    """
    result = await call_pm2_api("/start", method="POST")
    return result


@router.post("/pm2/stop", summary="停止所有服务")
async def stop_all_services():
    """
    通过 PM2 停止所有后端服务
    """
    result = await call_pm2_api("/stop", method="POST")
    return result


@router.post("/pm2/restart", summary="重启所有服务")
async def restart_all_services():
    """
    通过 PM2 重启所有后端服务
    """
    result = await call_pm2_api("/restart", method="POST")
    return result


@router.post("/pm2/restart/{service_name}", summary="重启单个服务")
async def restart_service(service_name: str):
    """
    重启指定的服务
    可用服务: backend, automation-worker, celery-worker, hermes-gateway
    """
    result = await call_pm2_api(f"/restart/{service_name}", method="POST")
    return result


@router.post("/clear-video-data", summary="清除所有视频数据")
async def clear_video_data():
    """清除所有视频文件和分析数据"""
    try:
        from fastapi_app.core.config import settings
        import shutil

        # 清理视频文件目录
        video_dir = Path(settings.VIDEO_FILES_DIR)
        if video_dir.exists():
            shutil.rmtree(video_dir)
            video_dir.mkdir(parents=True, exist_ok=True)

        # 清理数据库中的视频分析数据（如果表存在）
        # main_db_pool = 当前工作区 settings.DATABASE_PATH，与 /analytics 读写同一个库。
        try:
            from fastapi_app.db.session import main_db_pool
            with main_db_pool.get_connection() as conn:
                cursor = conn.cursor()
                # 检查表是否存在再删除
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='video_analytics'")
                if cursor.fetchone():
                    conn.execute("DELETE FROM video_analytics")

                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='analytics_history'")
                if cursor.fetchone():
                    conn.execute("DELETE FROM analytics_history")

                conn.commit()
        except Exception as db_error:
            # 不再吞掉：否则前端提示"已清理"而分析数据其实还在
            logger.error(f"数据库视频分析数据清理失败: {db_error}")
            raise HTTPException(status_code=500, detail=f"清理失败: 视频文件已清理，但数据库视频分析数据未清理: {db_error}")

        return {
            "status": "success",
            "message": "所有视频数据已清理"
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理失败: {str(e)}")


def _clear_tables_in_db(db_path: Path, tables: list[str]) -> dict[str, int]:
    """Delete all rows from existing tables in one transaction and return per-table counts."""
    import sqlite3

    deleted: dict[str, int] = {}
    if not db_path.exists():
        return deleted
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        for tbl in tables:
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (tbl,))
            if cur.fetchone():
                cur.execute(f"DELETE FROM {tbl}")
                deleted[tbl] = int(cur.rowcount or 0)
        conn.commit()
    finally:
        conn.close()
    return deleted


@router.post("/clear-analytics-data", summary="全量清空数据中心数据（视频+图文）")
async def clear_analytics_data():
    """清空当前工作区数据中心的全部视频分析、历史趋势与公众号图文数据（不动本地素材文件与账号）。"""
    from fastapi_app.core.config import settings

    tables = [
        "analytics_history",
        "video_analytics",
        "wechat_mp_sources",
    ]
    try:
        deleted = _clear_tables_in_db(Path(settings.DATABASE_PATH), tables)
        total = sum(deleted.values())
        return {
            "status": "success",
            "message": f"数据中心数据已全量清空（共删除 {total} 条记录）",
            "deleted": deleted,
            "total": total,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空数据中心数据失败: {str(e)}")


@router.post("/clear-official-data", summary="全量清空官方创作者中心数据")
async def clear_official_data():
    """清空当前工作区的官方创作者中心数据（作品明细、日趋势、账号汇总、采集日志与商业快照）。"""
    from fastapi_app.core.config import settings

    tables = [
        "official_media_works",
        "official_media_daily",
        "official_media_accounts",
        "official_media_runs",
        "official_data_snapshots",
    ]
    try:
        deleted = _clear_tables_in_db(Path(settings.DATABASE_PATH), tables)
        total = sum(deleted.values())
        return {
            "status": "success",
            "message": f"官方创作者中心数据已全量清空（共删除 {total} 条记录）",
            "deleted": deleted,
            "total": total,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空官方创作者中心数据失败: {str(e)}")


@router.post("/clear-sentiment-data", summary="全量清空舆情数据")
async def clear_sentiment_data():
    """清空当前工作区的舆情数据（舆情明细、评论区深挖、回收站、巡检计划与监控主题）。"""
    from fastapi_app.core.config import settings

    tables = [
        "sentiment_comments",
        "sentiment_item_trash",
        "sentiment_items",
        "sentiment_topic_watch",
        "sentiment_topics",
    ]
    try:
        deleted = _clear_tables_in_db(Path(settings.DATABASE_PATH), tables)
        total = sum(deleted.values())
        return {
            "status": "success",
            "message": f"舆情数据已全量清空（共删除 {total} 条记录）",
            "deleted": deleted,
            "total": total,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空舆情数据失败: {str(e)}")


# ========== 账号数据一致性清理 ==========

@router.post("/cleanup-account-data", summary="手动触发账号数据清理")
async def trigger_account_cleanup():
    """
    手动触发账号数据一致性清理
    清理 cookiesFile、fingerprints、browser_profiles 中与前端账号不一致的数据
    """
    try:
        from fastapi_app.core.account_cleanup_scheduler import get_scheduler

        scheduler = get_scheduler()
        result = await scheduler.trigger_manual_cleanup()

        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清理失败: {str(e)}")


@router.get("/cleanup-scheduler/status", summary="获取清理调度器状态")
async def get_cleanup_scheduler_status():
    """
    获取账号数据清理调度器的状态信息
    包括运行状态、上次清理时间、下次清理时间等
    """
    try:
        from fastapi_app.core.account_cleanup_scheduler import get_scheduler

        scheduler = get_scheduler()
        status = scheduler.get_status()

        return {
            "status": "success",
            "data": status
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取状态失败: {str(e)}")


# ========== 路径诊断 ==========

@router.get("/diagnostic/paths", summary="诊断数据路径")
async def diagnostic_paths():
    """
    诊断并显示所有关键数据路径
    帮助排查打包后路径找不到的问题
    """
    import os
    from fastapi_app.core.config import settings
    from myUtils.cookie_manager import cookie_manager
    from myUtils.profile_manager import _resolve_profiles_dir, _resolve_fingerprints_dir

    paths_info = {
        "environment": {
            "PRISM_DATA_DIR": os.getenv("PRISM_DATA_DIR"),
            "LOCALAPPDATA": os.getenv("LOCALAPPDATA"),
        },
        "settings_config": {
            "BASE_DIR": str(settings.BASE_DIR),
            "DATA_DIR": str(settings.DATA_DIR),
            "DATABASE_PATH": str(settings.DATABASE_PATH),
            "COOKIE_DB_PATH": str(settings.COOKIE_DB_PATH),
            "COOKIE_FILES_DIR": str(settings.COOKIE_FILES_DIR),
            "FINGERPRINTS_DIR": str(settings.FINGERPRINTS_DIR),
            "BROWSER_PROFILES_DIR": str(settings.BROWSER_PROFILES_DIR),
            "VIDEO_FILES_DIR": str(settings.VIDEO_FILES_DIR),
        },
        "cookie_manager_actual": {
            "db_path": str(cookie_manager.db_path),
            "cookies_dir": str(cookie_manager.cookies_dir),
            "db_exists": cookie_manager.db_path.exists(),
            "cookies_dir_exists": cookie_manager.cookies_dir.exists(),
        },
        "profile_manager_actual": {
            "profiles_dir": str(_resolve_profiles_dir()),
            "fingerprints_dir": str(_resolve_fingerprints_dir()),
            "profiles_dir_exists": _resolve_profiles_dir().exists(),
            "fingerprints_dir_exists": _resolve_fingerprints_dir().exists(),
        },
        "file_counts": {}
    }

    # 统计文件数量
    try:
        cookies_dir = Path(cookie_manager.cookies_dir)
        if cookies_dir.exists():
            paths_info["file_counts"]["cookies"] = len(list(cookies_dir.glob("*.json")))

        profiles_dir = _resolve_profiles_dir()
        if profiles_dir.exists():
            paths_info["file_counts"]["browser_profiles"] = len(list(profiles_dir.iterdir()))

        fingerprints_dir = _resolve_fingerprints_dir()
        if fingerprints_dir.exists():
            paths_info["file_counts"]["fingerprints"] = len(list(fingerprints_dir.glob("*.json")))
    except Exception as e:
        paths_info["file_counts"]["error"] = str(e)

    return {
        "status": "success",
        "data": paths_info
    }


class RemoteDesktopPasswordInput(BaseModel):
    password: str = Field(default="", max_length=8, repr=False)


class RemoteDesktopBotLanInput(BaseModel):
    enabled: bool = False


@router.get("/remote-desktop", summary="读取 Docker 远程桌面状态")
def get_remote_desktop(request: Request):
    """把入口地址换成调用方实际使用的主机，局域网访问才不会拿到 127.0.0.1。"""
    from urllib.parse import urlparse, urlunparse
    from fastapi_app.services.remote_desktop import desktop_status, is_lan_host

    data = desktop_status()
    try:
        url = urlparse(data["url"])
        # 反向代理会带上实际访问的主机名，优先用它
        forwarded = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        host = forwarded.split(":")[0] or (request.url.hostname or "")
        if is_lan_host(host) and host not in {"127.0.0.1", "localhost", "::1"} \
                and url.hostname in {"127.0.0.1", "localhost", "::1"}:
            data["url"] = urlunparse(url._replace(netloc=f"{host}:{url.port or 16080}"))
    except ValueError:
        pass
    return {"success": True, "data": data}


@router.put("/remote-desktop", summary="设置 Docker 远程桌面密码")
def put_remote_desktop(payload: RemoteDesktopPasswordInput, request: Request):
    """只允许本机或局域网控制台改密码；局域网入口同样需要能设置密码。"""
    from urllib.parse import urlparse
    from fastapi_app.services.remote_desktop import save_desktop_password, is_lan_host

    origin = request.headers.get("origin")
    if origin and not is_lan_host(urlparse(origin).hostname or ""):
        raise HTTPException(403, "仅允许从本机或局域网控制台修改桌面设置")
    try:
        data = save_desktop_password(payload.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"success": True, "data": data}


@router.put("/remote-desktop/bot-lan", summary="开关内置电脑的局域网访问")
def put_remote_desktop_bot_lan(payload: RemoteDesktopBotLanInput, request: Request):
    """只记录意愿，不改监听地址。

    Hermes bot 1-4 的宿主端口绑定在容器创建时固定（compose 的
    PRISM_BOT_DESKTOP_BIND），运行中改不了。这里写 settings.json 供设置页回显，
    并明确告诉调用方：改绑定要重建那四个容器。
    """
    from urllib.parse import urlparse
    from fastapi_app.services.remote_desktop import set_bot_lan, is_lan_host

    origin = request.headers.get("origin")
    if origin and not is_lan_host(urlparse(origin).hostname or ""):
        raise HTTPException(403, "仅允许从本机或局域网控制台修改桌面设置")
    try:
        data = set_bot_lan(payload.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {
        "success": True,
        "data": data,
        "requires_recreate": True,
        "detail": "端口绑定在容器创建时固定；要让改动生效需重建 hermes-bot-1..4。",
    }


class PublicAccessInput(BaseModel):
    enabled: bool = False


def _cms_runtime_dir() -> Path:
    root = Path(__file__).resolve().parents[4]
    return Path(os.environ.get("PRISM_RUNTIME_DATA_DIR") or (root / "runtime-data")) / "cms"


def _read_cms_public_state() -> Dict[str, Any]:
    import json  # noqa: PLC0415

    cms_dir = _cms_runtime_dir()
    cfg_file = cms_dir / "config.json"
    pub_file = cms_dir / "public.json"
    cfg: Dict[str, Any] = {}
    pub: Dict[str, Any] = {}
    try:
        if cfg_file.is_file():
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    try:
        if pub_file.is_file():
            pub = json.loads(pub_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pub = {}
    enabled = bool(cfg.get("publicEnabled"))
    url = pub.get("url") if enabled and isinstance(pub.get("url"), str) and pub.get("url").startswith("https://") else None
    return {
        "enabled": enabled,
        "connected": bool(url),
        "public_url": url,
        "updated_at": pub.get("updatedAt") if url else None,
        "temporary": bool(pub.get("temporary", True)) if url else True,
        "mode": pub.get("mode") or ("production" if os.environ.get("PRISM_RUNTIME_MODE") == "production" else "development"),
    }


@router.get("/public-access", summary="查询 CMS 公网访问开关与实时隧道地址")
def get_public_access():
    return {"success": True, "data": _read_cms_public_state()}


@router.put("/public-access", summary="开启或关闭 CMS 公网访问隧道")
def put_public_access(payload: PublicAccessInput):
    import json  # noqa: PLC0415

    cms_dir = _cms_runtime_dir()
    cms_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cms_dir / "config.json"
    cfg: Dict[str, Any] = {}
    try:
        if cfg_file.is_file():
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    cfg["securityReminder"] = cfg.get("securityReminder", True)
    cfg["publicEnabled"] = bool(payload.enabled)
    tmp = cfg_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_file)
    return {"success": True, "data": _read_cms_public_state()}


def _delete_tables_safe(tables: list[str]) -> dict[str, int]:
    import sqlite3
    from fastapi_app.core.config import settings

    deleted: dict[str, int] = {}
    conn = sqlite3.connect(str(settings.DATABASE_PATH))
    try:
        cur = conn.cursor()
        for tbl in tables:
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (tbl,))
            if cur.fetchone():
                cur.execute(f"DELETE FROM {tbl}")
                deleted[tbl] = int(cur.rowcount or 0)
        conn.commit()
    finally:
        conn.close()
    return deleted


@router.post("/clear-collect-history", summary="清空采集记录与同步日志")
async def clear_collect_history():
    """清空所有采集运行记录、同步日志与商业查询快照（保留已采集作品与账号登录态）。"""
    try:
        deleted = _delete_tables_safe(
            [
                "official_media_runs",
                "official_data_snapshots",
                "analytics_history",
                "sentiment_crawl_jobs",
            ]
        )
        total = sum(deleted.values())
        return {
            "status": "success",
            "message": f"已清空采集记录（共删除 {total} 条记录）",
            "deleted": deleted,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空采集记录失败: {str(e)}")


@router.post("/clear-all-collected-data", summary="一键清空全部已采集数据")
async def clear_all_collected_data():
    """一键清空官方数据中台、数据中心与舆情控制中台的全部已采集数据（保留登录态与本地素材文件）。"""
    try:
        deleted = _delete_tables_safe(
            [
                "official_media_works",
                "official_media_daily",
                "official_media_accounts",
                "official_media_runs",
                "official_data_snapshots",
                "video_analytics",
                "analytics_history",
                "wechat_mp_articles",
                "sentiment_comments",
                "sentiment_item_trash",
                "sentiment_items",
                "sentiment_topics",
            ]
        )
        total = sum(deleted.values())
        return {
            "status": "success",
            "message": f"已一键清空全部采集数据（共删除 {total} 条记录）",
            "deleted": deleted,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空全部采集数据失败: {str(e)}")


@router.post("/clear-account-data", summary="清空账号统计与商业登录数据")
async def clear_account_data():
    """清空账号统计、日趋势汇总及商业平台（蒲公英/星图/巨量/花火）登录态。"""
    from pathlib import Path
    from fastapi_app.core.config import settings

    try:
        deleted = _delete_tables_safe(
            [
                "official_media_accounts",
                "official_media_daily",
                "analytics_history",
            ]
        )
        cleared_files = 0
        cookie_dir = Path(settings.COOKIE_FILES_DIR)
        if cookie_dir.exists():
            for p in cookie_dir.glob("commercial_*.json"):
                try:
                    p.unlink()
                    cleared_files += 1
                except Exception:
                    pass
        total = sum(deleted.values())
        return {
            "status": "success",
            "message": f"已清空账号数据（删除 {total} 条统计记录，清理 {cleared_files} 份商业登录态）",
            "deleted": deleted,
            "cleared_commercial_sessions": cleared_files,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"清空账号数据失败: {str(e)}")
