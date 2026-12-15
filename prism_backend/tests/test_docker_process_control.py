# -*- coding: utf-8 -*-
"""离线校验：Docker 栈的进程控制兜底与远程桌面设置。

不连接真实 Docker、不重启任何容器、不启动浏览器。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# system 路由在模块级导入 aiohttp；精简环境（只装了测试所需依赖）缺它时跳过，
# 而不是把「依赖没装」误报成回归失败。
pytest.importorskip("aiohttp", reason="system 路由模块级依赖 aiohttp")


# ---- 服务名解析 ----------------------------------------------------------------

def _entry(container: str, service_label: str = ""):
    return {
        "container": container,
        "labels": {"com.docker.compose.service": service_label} if service_label else {},
    }


def test_service_name_comes_from_container_name_not_label():
    """这个环境里 frontend 容器的 compose service 标签被错标成 backend，标签不可靠。"""
    from fastapi_app.services import docker_stack

    assert docker_stack.service_of(_entry("prism-docker-dev-frontend-1", "backend")) == "frontend"


def test_service_name_strips_replica_suffix():
    from fastapi_app.services import docker_stack

    assert docker_stack.service_of(_entry("prism-docker-dev-backend-1")) == "backend"
    assert docker_stack.service_of(_entry("prism-docker-dev-hermes-bot-1-1")) == "hermes-bot-1"
    # 服务名本身带连字符时只去掉末尾数字
    assert docker_stack.service_of(_entry("prism-docker-dev-cms-tunnel-1")) == "cms-tunnel"


def test_service_name_falls_back_to_label_for_foreign_container():
    from fastapi_app.services import docker_stack

    assert docker_stack.service_of(_entry("some-other-container", "thing")) == "thing"


def test_router_keeps_docker_helpers_as_aliases():
    """router 里的 _docker_* 名字是历史调用点与外部脚本的入口，重构后仍要可用。"""
    from fastapi_app.api.v1.system import router as system_router
    from fastapi_app.services import docker_stack

    assert system_router._docker_service_of is docker_stack.service_of
    assert system_router._docker_fallback is docker_stack.fallback
    assert system_router._DOCKER_RESTART_ORDER is docker_stack.RESTART_ORDER


# ---- 兜底分发 ----------------------------------------------------------------

def test_fallback_returns_none_without_docker_socket(monkeypatch):
    from fastapi_app.services import docker_stack

    monkeypatch.setattr(docker_stack, "docker_available", lambda: False)
    assert docker_stack.fallback("/status", "GET") is None


def test_stop_and_start_are_rejected_in_docker_stack(monkeypatch):
    """容器停掉后网页也没了，不能从网页再把它启回来。"""
    from fastapi import HTTPException

    from fastapi_app.services import docker_stack

    monkeypatch.setattr(docker_stack, "docker_available", lambda: True)
    for endpoint in ("/stop", "/start"):
        with pytest.raises(HTTPException) as excinfo:
            docker_stack.fallback(endpoint, "POST")
        assert excinfo.value.status_code == 501


def test_restart_backend_is_scheduled_not_run_inline(monkeypatch):
    """重启 backend 会打断当前响应，必须延后执行。"""
    from fastapi_app.services import docker_stack

    monkeypatch.setattr(docker_stack, "docker_available", lambda: True)
    monkeypatch.setattr(docker_stack, "container_for", lambda service: f"c-{service}")

    started = []

    class _ImmediateTimer:
        def __init__(self, _delay, func):
            started.append(func)

        def start(self):
            return None

    monkeypatch.setattr(docker_stack.threading, "Timer", _ImmediateTimer)
    called = []
    monkeypatch.setattr(docker_stack, "restart_service", lambda service: called.append(service))

    result = docker_stack.fallback("/restart/backend", "POST")

    assert result["scheduled"] is True
    # 定时器已登记但未执行：请求返回前不会真的重启
    assert called == []
    assert started, "应注册一个延后执行的重启任务"


def test_restart_frontend_is_also_scheduled(monkeypatch):
    """请求本身经 frontend 代理，同步重启会让调用方只看到 502。"""
    from fastapi_app.services import docker_stack

    monkeypatch.setattr(docker_stack, "docker_available", lambda: True)
    monkeypatch.setattr(docker_stack, "container_for", lambda service: f"c-{service}")

    class _NoopTimer:
        def __init__(self, _delay, func):
            self.func = func

        def start(self):
            return None

    monkeypatch.setattr(docker_stack.threading, "Timer", _NoopTimer)
    result = docker_stack.fallback("/restart/frontend", "POST")
    assert result["scheduled"] is True


def test_restart_worker_runs_inline(monkeypatch):
    from fastapi_app.services import docker_stack

    monkeypatch.setattr(docker_stack, "docker_available", lambda: True)
    monkeypatch.setattr(docker_stack, "container_for", lambda service: f"c-{service}")
    monkeypatch.setattr(
        docker_stack, "restart_service",
        lambda service: {"service": service, "container": f"c-{service}", "status": "restarted"},
    )

    result = docker_stack.fallback("/restart/worker", "POST")
    assert result["scheduled"] is False
    assert result["services"] == ["worker"]


def test_alias_maps_to_compose_service_name(monkeypatch):
    from fastapi_app.services import docker_stack

    monkeypatch.setattr(docker_stack, "docker_available", lambda: True)
    monkeypatch.setattr(docker_stack, "container_for", lambda service: f"c-{service}")
    seen = []
    monkeypatch.setattr(
        docker_stack, "restart_service",
        lambda service: seen.append(service) or {"service": service, "container": "x", "status": "restarted"},
    )

    docker_stack.fallback("/restart/automation-worker", "POST")
    assert seen == ["worker"]


# ---- 远程桌面安全边界 ---------------------------------------------------------

def test_lan_host_accepts_loopback_and_private_ranges():
    from fastapi_app.services.remote_desktop import is_lan_host

    for host in ("127.0.0.1", "localhost", "::1", "[::1]",
                 "172.16.10.231", "192.168.1.10", "10.0.0.5"):
        assert is_lan_host(host), host


def test_lan_host_rejects_public_and_empty():
    from fastapi_app.services.remote_desktop import is_lan_host

    for host in ("", "example.com", "8.8.8.8", "1.1.1.1"):
        assert not is_lan_host(host), host


def test_password_length_is_validated(monkeypatch, tmp_path):
    from fastapi_app.services import remote_desktop

    monkeypatch.setenv("PRISM_REMOTE_DESKTOP_ENABLED", "1")
    monkeypatch.setenv("PRISM_DESKTOP_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setenv(
        "PRISM_REMOTE_DESKTOP_PUBLIC_URL",
        "http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale",
    )

    with pytest.raises(ValueError):
        remote_desktop.save_desktop_password("short")   # 5 位
    with pytest.raises(ValueError):
        remote_desktop.save_desktop_password("123456789")  # 9 位
    # 6–8 位可以通过
    result = remote_desktop.save_desktop_password("abc123")
    assert result["auth_enabled"] is True


def test_empty_password_clears_auth(monkeypatch, tmp_path):
    from fastapi_app.services import remote_desktop

    monkeypatch.setenv("PRISM_REMOTE_DESKTOP_ENABLED", "1")
    monkeypatch.setenv("PRISM_DESKTOP_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setenv(
        "PRISM_REMOTE_DESKTOP_PUBLIC_URL",
        "http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale",
    )

    remote_desktop.save_desktop_password("abc123")
    assert remote_desktop.desktop_status()["auth_enabled"] is True

    remote_desktop.save_desktop_password("")
    assert remote_desktop.desktop_status()["auth_enabled"] is False


def test_password_rejects_non_ascii(monkeypatch, tmp_path):
    from fastapi_app.services import remote_desktop

    monkeypatch.setenv("PRISM_REMOTE_DESKTOP_ENABLED", "1")
    monkeypatch.setenv("PRISM_DESKTOP_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setenv(
        "PRISM_REMOTE_DESKTOP_PUBLIC_URL",
        "http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale",
    )

    with pytest.raises(ValueError):
        remote_desktop.save_desktop_password("密码12345")


def test_save_refuses_when_desktop_disabled(monkeypatch, tmp_path):
    from fastapi_app.services import remote_desktop

    monkeypatch.delenv("PRISM_REMOTE_DESKTOP_ENABLED", raising=False)
    with pytest.raises(ValueError):
        remote_desktop.save_desktop_password("abc123")