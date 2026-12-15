"""camoufox 引擎：Persona 管 profile（目录、系统、语言、时区、代理），Prism 在本进程里启动 camoufox。

Persona 只能通过 DevTools 接管 Chromium 系浏览器，camoufox 是 Firefox，所以由 Prism 直接拿
Persona 的 profile 目录启动它，profile 仍归 Persona 管。

camoufox 默认每次启动生成一套新指纹。第一次生成后存进 profile 目录，之后一直复用，
同一账号才会一直是同一台设备；不同账号各自生成，互不相同。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

IDENTITY_FILE = ".prism-camoufox.json"
_PROFILE_OS = {"macOS": "macos", "Windows": "windows", "Linux": "linux"}
_HOST_OS = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
_PROXY_SCHEMES = {"HTTP": "http", "HTTPS": "http", "SOCKS5": "socks5", "SOCKS4": "socks4"}


def persona_data_dir() -> Path:
    """Persona 的数据目录，与 ecosystem.config.js 里 `persona --data-dir` 一致。"""
    explicit = os.getenv("PERSONA_DATA_DIR")
    if explicit:
        return Path(explicit)
    source = os.getenv("PRISM_PERSONA_SOURCE")
    if source:
        return Path(source) / "data"
    return Path(__file__).resolve().parents[3] / "tools" / "persona-studio" / "data"


def profile_dir(persona_profile: Dict[str, Any]) -> Path:
    # 和 Chromium 引擎的目录分开：按账号切换引擎再切回来时，两边的 profile 都不会被对方写坏。
    return persona_data_dir() / "user-data" / str(persona_profile["id"]) / "camoufox"


def playwright_proxy(persona_profile: Dict[str, Any]) -> Optional[Dict[str, str]]:
    proxy = persona_profile.get("proxy") or {}
    if not proxy.get("host"):
        return None
    scheme = _PROXY_SCHEMES.get(str(proxy.get("type") or "HTTP").upper(), "http")
    out = {"server": f"{scheme}://{proxy['host']}:{proxy.get('port', '')}".rstrip(":")}
    if proxy.get("user"):
        out["username"] = proxy["user"]
    if proxy.get("pass"):
        out["password"] = proxy["pass"]
    return out


def load_or_create_identity(user_data_dir: Path, os_key: str) -> Dict[str, Any]:
    """读取 profile 固定的指纹；没有就生成一次并存下。"""
    path = user_data_dir / IDENTITY_FILE
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    from camoufox.fingerprints import generate_fingerprint

    identity = {
        "os": os_key,
        "fingerprint": generate_fingerprint(os=os_key),
        # 同机多账号时 canvas/WebGL 要各不相同，否则会被关联；关掉的话同系统的账号会共用本机的值。
        "canvas_noise": True,
    }
    user_data_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(identity, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return identity


async def launch(persona_profile: Dict[str, Any], *, headless: bool) -> Tuple[Any, Any]:
    """启动 profile 的 camoufox 持久环境，返回 (playwright, context)；调用方负责关闭。"""
    try:
        from camoufox.async_api import AsyncNewBrowser
        from playwright.async_api import async_playwright
    except ImportError as e:
        raise RuntimeError(
            "camoufox 引擎未安装：先运行 `prismenv/bin/python -m pip install camoufox` "
            "和 `prismenv/bin/python -m camoufox fetch`"
        ) from e

    user_data_dir = profile_dir(persona_profile)
    os_key = _PROFILE_OS.get(str(persona_profile.get("os") or ""), _HOST_OS)
    identity = await asyncio.to_thread(load_or_create_identity, user_data_dir, os_key)
    options: Dict[str, Any] = {
        "persistent_context": True,
        "user_data_dir": str(user_data_dir),
        "headless": headless,
        "fingerprint": identity["fingerprint"],
        "canvas_noise": identity.get("canvas_noise", True),
        "locale": persona_profile.get("locale") or "zh-CN",
        "config": {"timezone": persona_profile.get("timezone") or "Asia/Shanghai"},
    }
    proxy = playwright_proxy(persona_profile)
    if proxy:
        options["proxy"] = proxy
    pw = await async_playwright().start()
    try:
        context = await AsyncNewBrowser(pw, **options)
    except BaseException:
        await pw.stop()
        raise
    return pw, context
