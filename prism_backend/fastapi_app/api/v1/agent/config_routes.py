"""Config endpoints for the project-local Hermes Agent runtime."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from ....agent.hermes_agent import (
    get_hermes_runtime_status,
    reset_hermes_agent,
    run_hermes_goal,
    start_hermes_dashboard,
    start_hermes_interfaces,
    stop_hermes_dashboard,
)
from ....agent.hermes_config import (
    delete_agent_config,
    get_hermes_runtime_config_path,
    list_mcp_servers,
    list_plugins,
    read_agent_config,
    set_mcp_server_enabled,
    set_plugin_enabled,
    write_agent_config,
)
from ....core.logger import logger
from ....schemas.common import Response
from ....agent.hermes_update import (
    apply_update,
    check_for_updates,
    get_update_status,
    save_update_settings,
)


router = APIRouter(prefix="/config", tags=["Agent Config"])


@router.get("/bot-model-status", response_model=Response[Dict[str, Any]])
async def read_bot_model_status():
    from ....agent.bot_model_status import bot_model_status
    config_path = get_hermes_runtime_config_path()
    root = Path(os.getenv("PRISM_RUNTIME_DATA_DIR", str(config_path.parent.parent)))
    return Response(success=True, data=await asyncio.to_thread(bot_model_status, root, config_path))


@router.on_event("shutdown")
async def close_desktop_peer_transport():
    from ....agent.hermes_desktop import close_desktop_handshake_client
    await close_desktop_handshake_client()


@router.get("/hermes/desktop/handshake", response_model=Response[Dict[str, Any]])
async def hermes_desktop_handshake():
    """Read-only peer identity exchange, independent of publishing/task pools."""
    from ....agent.hermes_desktop import handshake_desktop
    return Response(success=True, data=await handshake_desktop())


class AgentLLMConfig(BaseModel):
    provider: str = Field(default="custom", min_length=1)
    api_key: str = ""
    base_url: Optional[str] = None
    model: str = Field(..., min_length=1)


class AgentRuntimeConfig(BaseModel):
    max_turns: int = Field(default=12, ge=1, le=90)


class AgentFullConfig(BaseModel):
    llm: AgentLLMConfig
    runtime: AgentRuntimeConfig = Field(default_factory=AgentRuntimeConfig)


class AgentConfigResponse(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    has_api_key: bool = False
    max_turns: int = 12
    is_configured: bool = False
    runtime: Dict[str, Any] = Field(default_factory=dict)


class DashboardStartRequest(BaseModel):
    port: Optional[int] = Field(default=None, ge=1024, le=65535)
    webui_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    backend: Optional[str] = Field(default=None)


class HermesUpdateSettingsRequest(BaseModel):
    enabled: bool = True
    interval_hours: int = Field(default=24, ge=1, le=168)
    branch: str = Field(default="main", pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")


async def _build_response(config: Dict[str, Any]) -> AgentConfigResponse:
    llm = config.get("llm") or {}
    runtime = config.get("runtime") or {}
    return AgentConfigResponse(
        provider=llm.get("provider"),
        model=llm.get("model"),
        base_url=llm.get("base_url"),
        has_api_key=bool(llm.get("api_key")),
        max_turns=int(runtime.get("max_turns") or 12),
        is_configured=bool(llm),
        runtime=await get_hermes_runtime_status(),
    )


@router.get("/hermes", response_model=Response[AgentConfigResponse])
async def get_agent_config():
    config = read_agent_config()
    if not config.get("llm"):
        return Response(
            success=True,
            data=AgentConfigResponse(
                is_configured=False,
                runtime=await get_hermes_runtime_status(),
            ),
        )
    return Response(success=True, data=await _build_response(config))


@router.post("/hermes", response_model=Response[Dict[str, Any]])
async def set_agent_config(config: AgentFullConfig):
    previous = read_agent_config().get("llm") or {}
    key = config.llm.api_key.strip()
    endpoint = (config.llm.base_url or "").strip().rstrip("/")
    if not key and (config.llm.provider, endpoint) == (
        previous.get("provider"), str(previous.get("base_url") or "").rstrip("/")
    ):
        key = previous.get("api_key") or ""
    shared = (
        config.llm.provider == "custom"
        and config.llm.model == "deepseek-v4.1-flash"
        and endpoint == "https://www.pianyitoken.top"
    )
    if shared and config.llm.api_key.strip():
        if any(ch.isspace() for ch in key):
            raise HTTPException(status_code=422, detail="API 密钥不能包含空白字符")
        from dotenv import set_key

        root = Path(os.getenv("PRISM_RUNTIME_DATA_DIR", str(get_hermes_runtime_config_path().parent.parent)))
        shared_env = root / "hermes-home" / ".env"
        if not shared_env.parent.is_dir():
            raise HTTPException(status_code=409, detail="未找到 Hermes 共用配置目录，请检查 Docker 挂载")
        # A fresh deployment may have config.yaml but no .env until the first save.
        if not shared_env.exists():
            try:
                fd = os.open(shared_env, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        await asyncio.to_thread(set_key, str(shared_env), "HERMES_CUSTOM_PIANYITOKEN_API_KEY", key)
    payload: Dict[str, Any] = {
        "llm": {
            "provider": config.llm.provider,
            "model": config.llm.model,
            "api_key": key,
            "base_url": (config.llm.base_url or "").strip(),
        },
        "runtime": {
            "max_turns": config.runtime.max_turns,
        },
    }

    config_path = write_agent_config(payload)
    await reset_hermes_agent()
    logger.info(f"Saved Hermes Agent config: {config_path}")

    return Response(
        success=True,
        data={
            "message": "Hermes Agent 配置已保存。",
            "config_path": str(config_path),
            "runtime": await get_hermes_runtime_status(),
        },
    )


@router.delete("/hermes")
async def delete_config():
    deleted = delete_agent_config()
    await reset_hermes_agent()
    return Response(
        success=True,
        data={
            "message": "Hermes Agent 配置已删除。" if deleted else "Hermes Agent 配置不存在。",
            "config_path": str(get_hermes_runtime_config_path()),
            "runtime": await get_hermes_runtime_status(),
        },
    )


@router.post("/hermes/test")
async def test_agent_config(current: Optional[AgentFullConfig] = None):
    from ..ai.router import TestConnectionRequest, test_model_connection

    saved = read_agent_config().get("llm") or {}
    llm = current.llm.model_dump() if current else saved
    if not llm.get("model"):
        raise HTTPException(status_code=400, detail="请提供当前模型配置或先保存模型配置")
    defaults = {
        "openai": "https://api.openai.com/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "lmstudio": "http://127.0.0.1:1234/v1",
    }
    def endpoint(config):
        return (config.get("base_url") or defaults.get(config.get("provider")) or "").strip().rstrip("/")

    provider = llm.get("provider", "custom")
    base_url = endpoint(llm)
    key = (llm.get("api_key") or "").strip()
    if not key and base_url and (provider, base_url) == (saved.get("provider"), endpoint(saved)):
        key = (saved.get("api_key") or "").strip()
    if not key:
        raise HTTPException(status_code=422, detail="请填写 API 密钥，或使用同一提供商和地址的已保存密钥")
    if any(ch.isspace() for ch in key):
        raise HTTPException(status_code=422, detail="API 密钥不能包含空白字符")
    result = await test_model_connection(TestConnectionRequest(
        service_type="chat", provider=provider,
        model_name=llm.get("model"), api_key=key, base_url=base_url,
    ))
    return Response(success=True, data={
        "status": result["status"], "message": result.get("message"),
        "model": llm.get("model"), "test_result": result.get("response_preview", ""),
    })


@router.get("/openclaw", response_model=Response[AgentConfigResponse])
async def get_openclaw_config():
    return await get_agent_config()


@router.post("/openclaw", response_model=Response[Dict[str, Any]])
async def set_openclaw_config(config: AgentFullConfig):
    return await set_agent_config(config)


@router.delete("/openclaw")
async def delete_openclaw_config():
    return await delete_config()


@router.post("/openclaw/test")
async def test_openclaw_config():
    return await test_agent_config()


@router.get("/hermes/runtime")
async def get_hermes_runtime():
    return Response(success=True, data=await get_hermes_runtime_status())


@router.get("/hermes/update")
async def get_hermes_update():
    return Response(success=True, data=get_update_status())


@router.put("/hermes/update/settings")
async def set_hermes_update_settings(request: HermesUpdateSettingsRequest):
    settings = save_update_settings(**request.model_dump())
    return Response(success=True, data={"settings": settings, **get_update_status()})


@router.post("/hermes/update/check")
async def check_hermes_update():
    result = await asyncio.to_thread(check_for_updates)
    return Response(success=True, data=result)


@router.post("/hermes/update/apply")
async def update_hermes():
    # Stage/commit the isolated generation without killing active agent turns.
    # The updater reports restart_required for an explicit safe restart.
    try:
        result = await asyncio.to_thread(apply_update)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return Response(success=True, data=result)


@router.post("/hermes/dashboard/start")
async def start_dashboard(request: DashboardStartRequest):
    backend = str(request.backend or "").strip().lower() or None
    if backend in {"official", "webui"}:
        runtime = await start_hermes_dashboard(
            request.port,
            backend_override=backend,
        )
        label = "Hermes WebUI" if backend == "webui" else "Hermes Dashboard"
    else:
        runtime = await start_hermes_interfaces(
            dashboard_port=request.port,
            webui_port=request.webui_port,
        )
        label = "Hermes Dashboard and WebUI"
    return Response(
        success=True,
        data={
            "message": f"{label} 已启动。",
            "runtime": runtime,
        },
    )


@router.post("/hermes/dashboard/stop")
async def stop_dashboard():
    runtime = await stop_hermes_dashboard()
    return Response(
        success=True,
        data={
            "message": "Hermes 可视化界面已停止。",
            "runtime": runtime,
        },
    )


# ── Hermes dashboard 登录密码 ────────────────────────────────────────────
#
# Hermes 自身不允许「非回环 + 无认证」的公开面板（web_server.py 明确 fail-closed），
# 容器绑 0.0.0.0 时必须带 basic_auth。这里把密码从「每次启动随机生成」改成
# 「固定默认密码 + 可在设置页修改」，改完重写 config.yaml 的 password_hash。
#
# 密码明文只落 runtime-data/secrets/（不进镜像、不进日志、不进 git）。

DEFAULT_HERMES_DASHBOARD_PASSWORD = "prism"


def _dashboard_secret_path() -> "Path":
    import os
    from pathlib import Path

    root = os.getenv("PRISM_RUNTIME_DATA_DIR") or str(Path(__file__).resolve().parents[4] / "runtime-data")
    return Path(root) / "secrets" / "hermes_dashboard_password"


def _dashboard_config_path() -> "Path":
    from ....agent.hermes_config import get_hermes_home_path

    return get_hermes_home_path() / "config.yaml"


def _read_dashboard_username() -> str:
    """config.yaml 里当前的 dashboard.basic_auth 用户名（默认 prism）。"""
    import yaml

    path = _dashboard_config_path()
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        cfg = {}
    basic = ((cfg.get("dashboard") or {}).get("basic_auth") or {}) if isinstance(cfg, dict) else {}
    return str(basic.get("username") or "prism")


@router.get("/hermes/dashboard/auth", response_model=Response[Dict[str, Any]])
async def get_dashboard_auth():
    """读取 dashboard 登录状态：用户名、是否已设密码、当前密码（仅返回值供用户查看）。"""
    secret_path = _dashboard_secret_path()
    password = ""
    try:
        if secret_path.is_file():
            password = secret_path.read_text(encoding="utf-8").strip()
    except OSError:
        password = ""
    return Response(
        success=True,
        data={
            "username": _read_dashboard_username(),
            "password": password,
            "source": "secrets" if password else "unset",
            "default_password": DEFAULT_HERMES_DASHBOARD_PASSWORD,
        },
    )


class DashboardAuthUpdate(BaseModel):
    username: Optional[str] = Field(None, min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=200)


@router.put("/hermes/dashboard/auth", response_model=Response[Dict[str, Any]])
async def update_dashboard_auth(payload: DashboardAuthUpdate):
    """修改 dashboard 登录账号/密码，立即写回 config.yaml。

    改完需要重启 hermes-dashboard 容器才生效（它启动时读 config.yaml），
    但密码本身已落到持久卷，重启不会覆盖。
    """
    import os
    import yaml

    try:
        secret_path = _dashboard_secret_path()
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        secret_path.write_text(payload.password, encoding="utf-8")
        try:
            secret_path.chmod(0o600)
        except OSError:
            pass

        # 用 Hermes 自己的 hasher 生成 password_hash，保证与它的校验逻辑完全一致
        from ....agent.hermes_config import get_hermes_python_path, get_hermes_source_path

        import subprocess
        import sys

        hasher_code = (
            "import sys;"
            "sys.path.insert(0, sys.argv[1]);"
            "from plugins.dashboard_auth.basic import hash_password;"
            "print(hash_password(sys.argv[2]))"
        )
        try:
            result = subprocess.run(
                [str(get_hermes_python_path()), "-c", hasher_code,
                 str(get_hermes_source_path()), payload.password],
                capture_output=True, text=True, timeout=60, check=True,
            )
            password_hash = (result.stdout or "").strip()
            if not password_hash.startswith("scrypt$"):
                raise RuntimeError(f"hasher 返回异常: {password_hash[:40]}")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"生成密码哈希失败: {exc}") from exc

        path = _dashboard_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        cfg = {}
        if path.is_file():
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        dashboard = cfg.setdefault("dashboard", {})
        if not isinstance(dashboard, dict):
            dashboard = {}
            cfg["dashboard"] = dashboard
        basic = dashboard.setdefault("basic_auth", {})
        if not isinstance(basic, dict):
            basic = {}
            dashboard["basic_auth"] = basic
        if payload.username:
            basic["username"] = payload.username.strip()
        basic.setdefault("username", "prism")
        basic["password_hash"] = password_hash
        path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass

        logger.info("[Hermes] dashboard 登录凭据已更新（密码不回显）")
        return Response(
            success=True,
            data={
                "message": "已保存。重启 Hermes Dashboard 后生效。",
                "username": basic.get("username"),
                "restart_required": True,
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[Hermes] 更新 dashboard 凭据失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ── MCP servers (mirrors Hermes /api/mcp/*, reads the shared config.yaml) ────

@router.get("/hermes/mcp/servers", response_model=Response[Dict[str, Any]])
async def get_mcp_servers():
    """List MCP servers configured in the shared Hermes config.yaml."""
    return Response(success=True, data=list_mcp_servers())


@router.patch("/hermes/mcp/servers/{name}", response_model=Response[Dict[str, Any]])
async def toggle_mcp_server(name: str, payload: Dict[str, Any]):
    """Enable/disable a single MCP server (writes the shared config.yaml)."""
    try:
        result = set_mcp_server_enabled(name, bool(payload.get("enabled")))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return Response(success=True, data=result)


# ── Plugins (mirrors Hermes /api/plugins, reads the shared config.yaml) ──────

@router.get("/hermes/plugins", response_model=Response[Dict[str, Any]])
async def get_plugins():
    """List plugins mirrored from the shared Hermes config.yaml."""
    return Response(success=True, data=list_plugins())


@router.patch("/hermes/plugins/{name}", response_model=Response[Dict[str, Any]])
async def toggle_plugin(name: str, payload: Dict[str, Any]):
    """Enable/disable a plugin (writes the shared Hermes config.yaml)."""
    try:
        result = set_plugin_enabled(name, bool(payload.get("enabled")))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return Response(success=True, data=result)


# ── Hermes 会话记录删除与缓存清理 ──────────────────────────────────────────────

@router.get("/hermes/sessions", response_model=Response[Dict[str, Any]])
async def get_hermes_sessions(limit: int = 100):
    """列出 Hermes state.db 中的会话记录与缓存体积摘要。"""
    from fastapi_app.agent.hermes_maintenance import list_hermes_sessions

    data = await asyncio.to_thread(list_hermes_sessions, limit)
    return Response(success=True, data=data)


@router.delete("/hermes/sessions/{session_id}", response_model=Response[Dict[str, Any]])
async def remove_hermes_session(session_id: str):
    """删除单条 Hermes 会话及其消息记录。"""
    from fastapi_app.agent.hermes_maintenance import delete_hermes_session

    try:
        data = await asyncio.to_thread(delete_hermes_session, session_id)
        return Response(success=True, data=data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[Hermes] 删除会话失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/hermes/sessions/clear", response_model=Response[Dict[str, Any]])
async def clear_hermes_sessions():
    """清空全部 Hermes 会话与消息记录（保留配置、凭据、技能与记忆）。"""
    from fastapi_app.agent.hermes_maintenance import clear_all_hermes_sessions

    try:
        data = await asyncio.to_thread(clear_all_hermes_sessions)
        return Response(success=True, data=data)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[Hermes] 清空消息记录失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/hermes/cache/clear", response_model=Response[Dict[str, Any]])
async def clear_hermes_cache_endpoint():
    """清空 Hermes 缓存目录与模型列表缓存文件（保留配置、凭据、技能、记忆与会话）。"""
    from fastapi_app.agent.hermes_maintenance import clear_hermes_cache

    try:
        data = await asyncio.to_thread(clear_hermes_cache)
        return Response(success=True, data=data)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[Hermes] 清空缓存失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
