"""按账号切换浏览器引擎：本机浏览器、Persona patchright（Chromium）、Persona camoufox（Firefox）。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi_app.services.browser_backend import PERSONA_ENGINES, default_persona_engine

ENGINES = ("local", *PERSONA_ENGINES)
_SWITCH_NOTE = (
    "换引擎后平台看到的是另一种浏览器，下一次发布大概率会被当成新设备（可能要求验证）。"
    "登录态会从账号 cookie 文件带过去；两个引擎的 profile 分开保存，切回去还是原来的环境。"
)


def _cookie_manager():
    from myUtils.cookie_manager import cookie_manager

    return cookie_manager


async def get_account_browser_engine(account_id: str) -> Dict[str, Any]:
    from fastapi_app.services.browser_runtime import resolve_browser_backend
    from fastapi_app.services.persona_client import get_persona_client

    binding = _cookie_manager().get_account_binding(account_id)
    if not binding:
        raise ValueError(f"账号不存在: {account_id}")
    backend = resolve_browser_backend(binding)
    result = {"account_id": account_id, "browser_backend": backend, "engine": "local",
              "persona_profile_id": binding.get("persona_profile_id")}
    if backend != "persona":
        return result
    profile = None
    if binding.get("persona_profile_id"):
        profile = await get_persona_client().get_profile(binding["persona_profile_id"])
    result["engine"] = (profile or {}).get("engine") or default_persona_engine(binding.get("platform"))
    return result


async def set_account_browser_engine(account_id: str, engine: str) -> Dict[str, Any]:
    from fastapi_app.services.persona_client import get_persona_client

    if engine not in ENGINES:
        raise ValueError(f"未知引擎: {engine}（可选 {', '.join(ENGINES)}）")
    cm = _cookie_manager()
    binding = cm.get_account_binding(account_id)
    if not binding:
        raise ValueError(f"账号不存在: {account_id}")
    before = (await get_account_browser_engine(account_id))["engine"]

    if engine == "local":
        cm.set_account_binding(account_id, browser_backend="patchright")
    else:
        client = get_persona_client()
        profile_id = binding.get("persona_profile_id")
        if profile_id and await client.get_profile(profile_id):
            await client.update_profile(profile_id, engine=engine)
        else:
            platform = binding.get("platform") or "account"
            profile_id = f"{platform}_{account_id}" if platform != account_id else account_id
            await client.ensure_profile(profile_id, engine=engine)
            cm.set_account_binding(account_id, persona_profile_id=profile_id)
        cm.set_account_binding(account_id, browser_backend="persona")

    result = await get_account_browser_engine(account_id)
    result["previous_engine"] = before
    if before != result["engine"]:
        result["note"] = _SWITCH_NOTE
    return result


async def account_browser_engine(account_id: str, engine: Optional[str] = None) -> Dict[str, Any]:
    """工具入口：不传 engine 时只查询。"""
    if engine:
        return await set_account_browser_engine(account_id, engine)
    return await get_account_browser_engine(account_id)
