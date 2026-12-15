"""
Persona Studio 客户端（Browser Identity / Fingerprint / Profile 层）。

对接开源 Persona Studio（TechQaiser/persona-studio）的 HTTP API：
    persona serve  →  http://127.0.0.1:8787

职责边界（Prism 不自研指纹/Profile 持久化）：
- Persona 负责：指纹生成、Profile 存储、Cookie/LocalStorage 持久会话、
  引擎选择（cloak/camoufox/patchright/playwright）、代理注入。
- Prism 负责：account_id ↔ persona_profile_id 映射、固定代理绑定、
  CDP attach 后用 Patchright 驱动浏览器执行平台 Adapter。

关键集成点：POST /api/profiles/{id}/attach 返回 wsUrl，
Prism 用 patchright connect_over_cdp 连接，Platform Adapter 无感知。

错误语义（不允许静默 fallback / 静默换身份）：
- PersonaUnavailableError    Persona 服务不可达（连接失败/超时）
- PersonaProfileNotFound     Profile 在 Persona 侧丢失（需 repair/recreate 流程）
- PersonaClientError         其他 API 失败（HTTP >=400 等）
"""
import random
import sys
import httpx
import json
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlsplit
from loguru import logger

from fastapi_app.core.config import settings

_HOST_OS = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux")
_PROXY_TYPES = {"http": "HTTP", "https": "HTTPS", "socks5": "SOCKS5", "socks4": "SOCKS4"}


def persona_proxy_payload(proxy: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """把 Playwright 风格的 {"server": ...} 转成 Persona 存储的 {type, host, port, ...}。"""
    if not proxy:
        return None
    if proxy.get("host"):
        return dict(proxy)
    server = str(proxy.get("server") or "")
    if not server:
        return None
    parts = urlsplit(server if "://" in server else f"http://{server}")
    return {
        "type": _PROXY_TYPES.get(parts.scheme.lower(), "HTTP"),
        "host": parts.hostname or "",
        "port": str(parts.port or ""),
        "user": proxy.get("username") or unquote(parts.username or ""),
        "pass": proxy.get("password") or unquote(parts.password or ""),
        "country": proxy.get("country") or "",
    }


def persona_proxy_changed(current: Optional[Dict[str, Any]], wanted: Optional[Dict[str, Any]]) -> bool:
    fields = ("type", "host", "port", "user", "pass")
    current, wanted = persona_proxy_payload(current) or {}, persona_proxy_payload(wanted) or {}
    return any(str(current.get(f) or "") != str(wanted.get(f) or "") for f in fields)


class PersonaUnavailableError(Exception):
    """Persona Studio 服务不可用（连接失败 / 超时 / 非 200）。"""


class PersonaProfileNotFound(Exception):
    """Persona Profile 在 Persona 侧不存在（丢失，需 repair/recreate）。"""


class PersonaClientError(Exception):
    """Persona Studio API 调用失败（HTTP >= 400 等）。"""


class PersonaClient:
    @staticmethod
    def dashboard_proxy(proxy: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """The Persona REST schema is host/port/type, not Playwright's server."""
        if not proxy:
            return None
        if proxy.get("host"):
            return dict(proxy)
        parsed = urlsplit(str(proxy.get("server") or ""))
        if parsed.scheme not in {"http", "https", "socks5", "socks5h"} or not parsed.hostname or not parsed.port:
            raise PersonaClientError("代理必须提供有效的HTTP/SOCKS5 server endpoint")
        return {"type": "SOCKS5" if parsed.scheme.startswith("socks") else "HTTP",
            "host": parsed.hostname, "port": str(parsed.port),
            "user": proxy.get("username") or unquote(parsed.username or ""),
            "pass": proxy.get("password") or unquote(parsed.password or ""),
            "country": proxy.get("country") or ""}

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        enabled: Optional[bool] = None,
    ):
        self.base_url = (base_url or settings.PERSONA_API_URL).rstrip("/")
        self.timeout = timeout if timeout is not None else settings.PERSONA_REQUEST_TIMEOUT
        self.enabled = enabled if enabled is not None else settings.PERSONA_ENABLED

    # ─── 基础 ────────────────────────────────────────────────

    async def health(self) -> bool:
        """Persona serve 是否在线。"""
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/health")
                return resp.status_code == 200
        except Exception:
            return False

    async def require_online(self):
        """Persona 不可用时抛 PersonaUnavailableError（不得静默 fallback）。"""
        if not self.enabled:
            raise PersonaUnavailableError(
                "Persona Studio 未启用（PERSONA_ENABLED=false）。"
                "账号 browser_backend=persona 时必须启用 Persona 才能启动。"
            )
        if not await self.health():
            raise PersonaUnavailableError(
                f"Persona Studio 服务不可达: {self.base_url}（请运行 persona serve）。"
            )

    async def list_profiles(self) -> list:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(f"{self.base_url}/api/profiles")
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPStatusError as e:
            raise PersonaClientError(f"获取 Profile 列表失败: {e.response.status_code} {e.response.text[:200]}")
        except httpx.HTTPError as e:
            raise PersonaUnavailableError(f"Persona 连接失败: {e}")

    # ─── Profile CRUD ────────────────────────────────────────

    async def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        """按 name 查找 Profile（Persona profile name = Prism persona_profile_id）。"""
        profiles = await self.list_profiles()
        for p in profiles:
            if p.get("name") == profile_id or p.get("id") == profile_id:
                return p
        return None

    async def get_profile_required(self, profile_id: str) -> Dict[str, Any]:
        """Profile 不存在则抛 PersonaProfileNotFound（repair/recreate 流程）。"""
        profile = await self.get_profile(profile_id)
        if not profile:
            raise PersonaProfileNotFound(
                f"Persona Profile '{profile_id}' 不存在（可能被删除或 Persona 存储丢失）。"
                "需要显式 repair/recreate，不得静默生成新身份。"
            )
        return profile

    async def create_profile(
        self,
        profile_id: str,
        *,
        proxy: Optional[Dict[str, Any]] = None,
        engine: Optional[str] = None,
        country: Optional[str] = None,
        locale: Optional[str] = None,
        timezone_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建 Persona Profile（name = profile_id）。

        profile_id 建议格式：<platform>_<account_id>，便于人工定位。
        不传 userAgent，留给 Persona 按引擎生成。seed 必须存下来，否则每次启动都会重新生成。
        """
        payload: Dict[str, Any] = {
            "name": profile_id,
            "engine": engine or settings.PERSONA_DEFAULT_ENGINE,
            "os": _HOST_OS,
            "locale": locale or "zh-CN",
            "timezone": timezone_id or "Asia/Shanghai",
            "seed": random.randint(1, 2**31 - 1),
        }
        proxy_payload = self.dashboard_proxy(proxy)
        if proxy_payload:
            if country:
                proxy_payload["country"] = country
            payload["proxy"] = proxy_payload
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                # The dashboard CRUD endpoint merely persists supplied fields;
                # name+engine alone creates an empty UA/incoherent identity.
                # Delegate missing fingerprint generation to Persona's own
                # tolerant importer, then set its launch engine explicitly.
                resp = await client.post(f"{self.base_url}/api/profiles/import", json={"text": json.dumps(payload)})
                if resp.status_code >= 400:
                    raise PersonaClientError(f"创建 Profile 失败: {resp.status_code} {resp.text[:200]}")
            created = await self.get_profile_required(profile_id)
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.put(f"{self.base_url}/api/profiles/{created['id']}",
                    json={**created, "engine": payload["engine"], "folder": "Prism"})
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError as e:
            raise PersonaUnavailableError(f"Persona 连接失败（创建 Profile）: {e}")

    async def update_profile(
        self,
        profile_id: str,
        *,
        proxy: Optional[Dict[str, Any]] = None,
        engine: Optional[str] = None,
        country: Optional[str] = None,
        locale: Optional[str] = None,
        timezone_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """更新 Persona Profile（如 rebind 后同步新 Proxy）。

        Persona 的 PUT 是整份覆盖，所以必须在现有 profile 上合并，否则指纹配置会被冲掉。
        """
        profile = await self.get_profile_required(profile_id)
        pid = profile.get("id") or profile.get("name")
        payload: Dict[str, Any] = {}
        if proxy is not None:
            proxy_payload = self.dashboard_proxy(proxy) or {}
            if proxy_payload and country is not None:
                proxy_payload["country"] = country
            payload["proxy"] = proxy_payload or None
        if engine:
            payload["engine"] = engine
        if locale is not None:
            payload["locale"] = locale
        if timezone_id is not None:
            payload["timezone"] = timezone_id
        if not payload:
            return profile
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.put(f"{self.base_url}/api/profiles/{pid}", json={**profile, **payload})
                if resp.status_code >= 400:
                    raise PersonaClientError(f"更新 Profile 失败: {resp.status_code} {resp.text[:200]}")
                return resp.json()
        except httpx.HTTPError as e:
            raise PersonaUnavailableError(f"Persona 连接失败（更新 Profile）: {e}")

    async def ensure_profile(
        self,
        profile_id: str,
        *,
        proxy: Optional[Dict[str, Any]] = None,
        engine: Optional[str] = None,
        country: Optional[str] = None,
        locale: Optional[str] = None,
        timezone_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """确保 Profile 存在；存在则幂等（必要时更新代理/时区）。"""
        existing = await self.get_profile(profile_id)
        if existing:
            # 存在：检查是否需要同步代理（rebind 场景由调用方比对后主动 update）
            return existing
        return await self.create_profile(
            profile_id,
            proxy=proxy,
            engine=engine,
            country=country,
            locale=locale,
            timezone_id=timezone_id,
        )

    async def delete_profile(self, profile_id: str) -> bool:
        existing = await self.get_profile(profile_id)
        if not existing:
            return True
        pid = existing.get("id") or existing.get("name")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.delete(f"{self.base_url}/api/profiles/{pid}")
                return resp.status_code < 400
        except httpx.HTTPError:
            return False

    # ─── 启动 / 停止 / Attach ────────────────────────────────

    async def launch(self, profile_id: str, headless: bool = True) -> Dict[str, Any]:
        """启动 Profile（真实浏览器窗口）。"""
        profile = await self.get_profile_required(profile_id)
        pid = profile.get("id") or profile.get("name")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/api/profiles/{pid}/launch",
                    json={"headless": headless},
                )
                if resp.status_code >= 400:
                    raise PersonaClientError(f"启动 Profile 失败: {resp.status_code} {resp.text[:200]}")
                return resp.json()
        except httpx.HTTPError as e:
            raise PersonaUnavailableError(f"Persona 连接失败（启动 Profile）: {e}")

    async def attach(
        self, profile_id: str, headless: bool = True
    ) -> Dict[str, Any]:
        """Attach：以 CDP 方式打开，返回 wsUrl / port / snippets。

        Prism 用 patchright connect_over_cdp(wsUrl) 驱动该浏览器。
        """
        profile = await self.get_profile_required(profile_id)
        pid = profile.get("id") or profile.get("name")
        try:
            # Persona 端最多等 20 秒 DevTools 就绪，这里要等得比它久才能拿到真实错误。
            async with httpx.AsyncClient(timeout=max(self.timeout, settings.PERSONA_LAUNCH_TIMEOUT)) as client:
                resp = await client.post(
                    f"{self.base_url}/api/profiles/{pid}/attach",
                    json={"headless": headless},
                )
                if resp.status_code >= 400:
                    raise PersonaClientError(f"Attach 失败: {resp.status_code} {resp.text[:200]}")
                return resp.json()
        except httpx.HTTPError as e:
            raise PersonaUnavailableError(f"Persona 连接失败（attach）: {e}")

    async def stop(self, profile_id: str) -> bool:
        existing = await self.get_profile(profile_id)
        if not existing:
            return True
        pid = existing.get("id") or existing.get("name")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/api/profiles/{pid}/stop")
                return resp.status_code < 400
        except httpx.HTTPError:
            return False

    # ─── Cookies（旧 storage_state 迁移 / 登录态备份）─────────

    async def import_cookies(
        self, profile_id: str, storage_state: Dict[str, Any], clear: bool = False
    ) -> bool:
        """把 Prism 现有 storage_state（Playwright 格式）导入 Persona Profile。

        用于 Step 6 迁移：第一次启动 persistent profile 时加载旧登录态。
        """
        existing = await self.get_profile(profile_id)
        if not existing:
            return False
        pid = existing.get("id") or existing.get("name")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{self.base_url}/api/profiles/{pid}/cookies",
                    json={"cookies": storage_state.get("cookies") or [], "clear": clear},
                )
                return resp.status_code < 400
        except httpx.HTTPError:
            return False

    async def export_cookies(self, profile_id: str) -> Optional[Dict[str, Any]]:
        """导出 Persona Profile 的登录态（Playwright storage state 备份）。"""
        existing = await self.get_profile(profile_id)
        if not existing:
            return None
        pid = existing.get("id") or existing.get("name")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(f"{self.base_url}/api/profiles/{pid}/cookies")
                if resp.status_code >= 400:
                    return None
                return resp.json()
        except httpx.HTTPError:
            return None

    # ─── 代理测试（复用 Persona 的探测能力）──────────────────

    async def proxy_test(self, profile_id: str) -> Optional[Dict[str, Any]]:
        """Persona 出口IP/国家/WebRTC 泄漏检测。"""
        existing = await self.get_profile(profile_id)
        if not existing:
            return None
        pid = existing.get("id") or existing.get("name")
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(f"{self.base_url}/api/profiles/{pid}/proxy-test")
                if resp.status_code >= 400:
                    return None
                return resp.json()
        except httpx.HTTPError:
            return None


# 全局单例
_persona_client: Optional[PersonaClient] = None


def get_persona_client() -> PersonaClient:
    global _persona_client
    if _persona_client is None:
        _persona_client = PersonaClient()
    return _persona_client
