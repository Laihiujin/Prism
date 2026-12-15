"""多工作区 API：列表 / 新建 / 重命名 / 删除 / 切换。

隔离粒度是**整个数据根目录**（账号、素材、发布记录、数据分析、浏览器档案、日志）。
切换工作区写注册表并把 `PRISM_WORKSPACE` 落到 `.env`，随后重启
`prism-backend / prism-worker / prism-celery`（三者都在启动时读该变量确定 DATA_DIR）。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from fastapi_app.core.config import settings
from loguru import logger
from fastapi_app.services import workspaces

router = APIRouter(prefix="/workspaces", tags=["工作区"])

RESTART_TARGETS = ("prism-backend",)


def _in_container() -> bool:
    """容器内没有 PM2、也没有 docker socket，重启方式必须换一种。"""
    return os.path.exists("/.dockerenv") or os.getenv("PRISM_CONTAINER") == "1"


def _reload_settings_in_place() -> None:
    """容器内切换工作区的最后一步：让本进程正常退出，交给 restart policy 重启。

    为什么不能就地改：
      importlib.reload 会生成**新的 settings 对象**，但进程里所有已经
      `from ...core.config import settings` 的模块仍持有旧对象（API 路由、
      cookie_manager、任务模块都是），所以运行中的代码不会真正切到新工作区
      （实测：reload 后 API 仍返回旧工作区的账号）。

    因此容器内必须重启进程。这里用非 0 退出码主动退出：docker 的
    restart: unless-stopped 只在**异常退出**时重启容器，正常退出（0）不会。
    响应已经先返回，不影响前端。
    """
    import time as _time

    logger.info("[Workspace] 容器内切换工作区，退出进程等待 restart policy 重启")
    for handler in logging.getLogger().handlers:
        try:
            handler.flush()
        except Exception:
            pass
    sys.stdout.flush()
    sys.stderr.flush()
    _time.sleep(0.2)
    os._exit(75)


def _notify_worker_reload() -> None:
    """通知 Automation Worker 按新工作区重启。

    worker 的 cookie_manager/settings 在 import 时固定，不重启就会继续读旧工作区，
    导致切换后扫码、采集、发布都落在错误的工作区。容器内 worker 用 os.execv 自重启。
    """
    url = (os.getenv("AUTOMATION_WORKER_URL") or "http://127.0.0.1:7001").rstrip("/")
    try:
        import urllib.request

        req = urllib.request.Request(
            f"{url}/admin/reload-workspace", data=b"{}", method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            logger.info(f"[Workspace] 已通知 worker 重载: HTTP {resp.status}")
    except Exception as exc:  # pragma: no cover - 尽力而为
        logger.warning(f"[Workspace] 通知 worker 重载失败(不影响后端切换): {exc}")


def _restart_services_later() -> None:
    """延迟重启后端（当前请求要先返回）。

    worker / celery 不强求重启：它们按需读 settings，重启它们会拖慢切换，
    也让前端等待时间从 10 秒级涨到 1 分钟级。

    两种运行环境：
    - PM2 托管（本机 / 桌面端）：调 pm2 restart prism-backend。
    - 容器内：没有 PM2 也没有 docker socket，用 os.execv 原地重启本进程
      （PID 不变，tini 仍是父进程，不依赖 restart policy）。
    """
    def _run() -> None:
        _notify_worker_reload()
        if _in_container():
            _reload_settings_in_place()
            return
        try:
            from fastapi_app.api.v1.system.router import _run_local_pm2

            for name in RESTART_TARGETS:
                _run_local_pm2(["restart", name])
            logger.info(f"[Workspace] 已重启服务: {RESTART_TARGETS}")
        except Exception as exc:  # pragma: no cover
            logger.warning(f"[Workspace] PM2 重启失败，改成就地重载: {exc}")
            _reload_settings_in_place()

    threading.Timer(1.0, _run).start()


class WorkspaceCreate(BaseModel):
    name: str = Field(..., description="工作区名称，例如「测试」「Prism 官号」")
    description: str = Field("", description="用途说明")
    copy_from: Optional[str] = Field(None, description="从哪个工作区复制账号/素材（可选）")


class WorkspaceUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class WorkspaceActivate(BaseModel):
    id: str = Field(..., description="目标工作区 id")


@router.get("", summary="列出全部工作区")
def list_workspaces():
    data = workspaces.list_with_stats()
    return {"success": True, **data, "current_process": settings.WORKSPACE_ID}


@router.get("/current", summary="当前工作区")
def current_workspace():
    ws_id = settings.WORKSPACE_ID
    try:
        info = workspaces.describe(ws_id)
    except ValueError:
        info = {"id": ws_id, "name": ws_id}
    return {
        "success": True,
        "id": ws_id,
        "name": info.get("name") or ws_id,
        "data_dir": settings.DATA_DIR,
        "registry_active": workspaces.load_registry()["active"],
        "restart_required": workspaces.load_registry()["active"] != ws_id,
    }


@router.post("", summary="新建工作区")
def create_workspace(payload: WorkspaceCreate):
    try:
        created = workspaces.create_workspace(
            payload.name,
            description=payload.description,
            copy_from=(payload.copy_from or None),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "workspace": created}


@router.patch("/{workspace_id}", summary="重命名 / 改说明")
def update_workspace(workspace_id: str, payload: WorkspaceUpdate):
    try:
        item = workspaces.rename_workspace(workspace_id, name=payload.name, description=payload.description)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "workspace": item}


@router.delete("/{workspace_id}", summary="删除工作区")
def delete_workspace(workspace_id: str, purge_files: bool = False):
    """默认只从列表移除，**不删磁盘文件**（cookie/浏览器档案删了只能重新扫码）。"""
    try:
        result = workspaces.delete_workspace(workspace_id, purge_files=purge_files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, **result}


@router.post("/activate", summary="切换工作区并重启服务")
def activate_workspace(payload: WorkspaceActivate):
    ws_id = (payload.id or "").strip()
    try:
        result = workspaces.set_active(ws_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _restart_services_later()
    container = _in_container()
    return {
        "success": True,
        "active": result["active"],
        "restart_scheduled": True,
        "restart_method": "in_place_reload" if container else "pm2",
        "restart_targets": list(RESTART_TARGETS),
        "note": "工作区已切换，服务约 2 秒内指向新工作区，请稍后刷新页面",
    }


@router.post("/{workspace_id}/purge-copied-code", summary="清掉工作区里被误复制的源码")
def purge_copied_code(workspace_id: str):
    """工作区目录只应存数据。历史复制曾把 prism_backend/db 的 .py 源码一起搬进去，
    而工作区一旦进 sys.path，`import db` 就会命中那份旧副本（后端跑的不是仓库代码）。
    这里只删源码与 __pycache__，数据库、cookie、浏览器档案一律不动。"""
    try:
        workspaces.describe(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"success": True, **workspaces.purge_copied_code(workspace_id)}


@router.get("/{workspace_id}/stats", summary="单个工作区的数据统计")
def workspace_stats(workspace_id: str):
    try:
        info = workspaces.describe(workspace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"success": True, "workspace": {**info, **workspaces.workspace_stats(workspace_id)}}
