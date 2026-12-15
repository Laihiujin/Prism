"""Docker 栈的容器控制兜底。

Docker 部署里没有 PM2：进程由 compose 托管，重启要走 Docker Engine API。
后端容器挂载 /var/run/docker.sock 后就能直接重启兄弟容器。

这里只负责「查」和「重启」，其余用例（停止/启动全部）留给调用方拒绝：
容器停掉后网页本身也没了，从网页再启回来不成立。
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import socket
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import HTTPException

logger = logging.getLogger(__name__)

DOCKER_SOCKET = "/var/run/docker.sock"

SERVICE_ALIASES = {
    "backend": "backend",
    "frontend": "frontend",
    "worker": "worker",
    "automation-worker": "worker",
    "celery": "celery",
    "celery-worker": "celery",
    "hermes-webui": "hermes-webui",
    "hermes-dashboard": "hermes-dashboard",
}

# 点「重启全部」时按依赖顺序重启，先起被依赖的。
RESTART_ORDER = [
    "redis", "backend", "worker", "celery", "frontend",
    "hermes-dashboard", "hermes-webui",
]

# 这两个服务本身在转发当前请求，同步重启会让调用方只看到 502。
SCHEDULED_SERVICES = ("backend", "frontend")


class _UnixHTTPConnection(http.client.HTTPConnection):
    """走 unix socket 的 HTTP 连接；不用 docker CLI 也能访问 Engine API。"""

    def __init__(self, socket_path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def docker_available() -> bool:
    return os.path.exists(DOCKER_SOCKET)


def _request(method: str, path: str, timeout: float = 30.0) -> tuple[int, bytes]:
    conn = _UnixHTTPConnection(DOCKER_SOCKET, timeout)
    try:
        conn.request(method, path, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def compose_project() -> str:
    return os.getenv("PRISM_DOCKER_PROJECT", "prism-docker-dev")


def _rows() -> list[Dict[str, Any]]:
    """本项目里实际存在的容器（跳过 *-old 残留与已退出副本）。"""
    project = compose_project()
    status, body = _request("GET", "/containers/json?all=1")
    if status != 200:
        raise HTTPException(status_code=502, detail="无法读取 Docker 容器列表")
    rows = []
    for row in json.loads(body or b"[]"):
        labels = row.get("Labels") or {}
        if labels.get("com.docker.compose.project") != project:
            continue
        names = [str(name).lstrip("/") for name in (row.get("Names") or [])]
        if not names or names[0].endswith("-old"):
            continue
        rows.append({"row": row, "labels": labels, "container": names[0]})
    return rows


def service_of(entry: Dict[str, Any]) -> str:
    """容器对应的服务名。

    以容器名 `项目-服务-序号` 为准：这个环境里出现过 frontend 容器的 compose
    service 标签被写成 backend 的情况，标签不可靠。
    """
    container = entry["container"]
    prefix = f"{compose_project()}-"
    if container.startswith(prefix):
        rest = container[len(prefix):]
        # 形如 backend-1 / cms-tunnel-1 / hermes-bot-1-1：去掉尾部序号
        parts = rest.rsplit("-", 1)
        if len(parts) == 2 and parts[1].isdigit():
            return parts[0]
        return rest
    return str(entry["labels"].get("com.docker.compose.service") or container)


def container_for(service: str) -> Optional[str]:
    """按服务名找到实际容器名（含副本序号）。"""
    for entry in _rows():
        if service_of(entry) == service:
            return entry["container"]
    return None


def restart_service(service: str) -> Dict[str, Any]:
    container = container_for(service)
    if not container:
        raise HTTPException(status_code=404, detail=f"Docker 栈中找不到服务 {service}")
    status, body = _request("POST", f"/containers/{container}/restart?t=10", timeout=120)
    if status not in (204, 304):
        raise HTTPException(status_code=502, detail=f"重启 {container} 失败: {body[:200]!r}")
    return {"service": service, "container": container, "status": "restarted"}


def status_payload() -> Dict[str, Any]:
    processes = [
        {
            "name": service_of(entry),
            "pm_id": None,
            "pid": None,
            "status": str(entry["row"].get("State") or "").lower(),
            "restarts": None,
            "container": entry["container"],
        }
        for entry in _rows()
    ]
    processes.sort(key=lambda item: (RESTART_ORDER.index(item["name"])
                                     if item["name"] in RESTART_ORDER else 99))
    return {"status": "success", "source": "docker", "processes": processes}


def _schedule(service: str) -> None:
    threading.Timer(1.0, lambda: restart_service(service)).start()


def _restart_all(targets: list[str]) -> None:
    for service in targets:
        try:
            restart_service(service)
        except Exception as exc:  # pragma: no cover - 后台尽力而为
            logger.warning(f"[docker] 重启 {service} 失败: {exc}")


def fallback(endpoint: str, method: str) -> Optional[Dict[str, Any]]:
    """外部 PM2 与本地 pm2 CLI 都不可用时的 Docker 兜底；不适用返回 None。"""
    if not docker_available():
        return None

    if endpoint == "/health":
        return {"status": "ok", "source": "docker"}
    if endpoint == "/status":
        return status_payload()
    if endpoint.startswith("/restart"):
        raw = endpoint[len("/restart/"):].strip().lower() if "/restart/" in endpoint else ""
        if raw in ("", "all"):
            targets = [s for s in RESTART_ORDER if container_for(s)]
            # 后台顺序重启；先回响应，否则重启到 backend 会把请求打断。
            threading.Timer(1.0, lambda: _restart_all(targets)).start()
            return {"success": True, "scheduled": True, "services": targets, "source": "docker"}
        service = SERVICE_ALIASES.get(raw, raw)
        if service in SCHEDULED_SERVICES:
            _schedule(service)
            return {"success": True, "scheduled": True, "services": [service], "source": "docker"}
        result = restart_service(service)
        return {"success": True, "scheduled": False, "services": [service],
                "source": "docker", "detail": result}
    if endpoint == "/stop":
        raise HTTPException(status_code=501,
                            detail="Docker 栈不支持从网页停止全部服务，请用 docker compose stop")
    if endpoint == "/start":
        raise HTTPException(status_code=501,
                            detail="Docker 栈不支持从网页启动全部服务，请用 docker compose up -d")
    return None