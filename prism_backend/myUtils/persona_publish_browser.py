"""发布链路接入 Persona：账号走 persona 后端时，用它在 Persona 里的持久 profile 代替临时浏览器。

各平台上传器都是 launch_optional_browser() + browser.new_context(storage_state=...)。
这里返回一个同样用法的对象，让这些上传器不用改就跑在账号固定的 profile 里：
new_context() 返回 profile 自己的 context，并忽略 UA、viewport 等覆盖项，
指纹一律由 Persona 按 profile 决定。不同账号各开各的浏览器，并发只受全局浏览器容量限制。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from loguru import logger

_BROWSERS_KEY = "_persona_browsers"


def persona_account_for_publish() -> Optional[str]:
    """当前发布的账号走 persona 后端时返回账号 ID；不在发布中或走其他后端时返回 None。"""
    from platforms.publish_verification import publishing

    account = (publishing.get() or {}).get("account")
    if not account:
        return None
    from fastapi_app.services.browser_runtime import resolve_browser_backend
    from myUtils.cookie_manager import cookie_manager

    # CLI 传进来的是 cookie 文件路径，账号 ID 是文件名。
    for candidate in dict.fromkeys((str(account), Path(str(account)).stem)):
        binding = cookie_manager.get_account_binding(candidate)
        if binding:
            return candidate if resolve_browser_backend(binding) == "persona" else None
    return None


def _load_state(storage_state: Any) -> Dict[str, Any]:
    if isinstance(storage_state, dict):
        return storage_state
    return json.loads(Path(str(storage_state)).read_text(encoding="utf-8"))


async def _restore_local_storage(context, origin: str, items: Dict[str, str]) -> None:
    # 只在本地拦截这次导航，请求不会发到平台。不用 init script：它在这套运行时上会打断导航。
    page = await context.new_page()
    try:
        async def serve_blank(route):
            await route.fulfill(status=200, content_type="text/html", body="")

        await page.route("**/*", serve_blank)
        await page.goto(origin, wait_until="domcontentloaded")
        await page.evaluate(
            "items => { for (const [k, v] of Object.entries(items)) localStorage.setItem(k, v); }",
            items,
        )
    finally:
        await page.close()


async def restore_storage_state(context, storage_state: Any) -> None:
    """把账号文件里的登录态写进 profile。账号文件在关闭时会回写，所以它总是最新的。"""
    state = _load_state(storage_state)
    cookies = [c for c in state.get("cookies") or [] if isinstance(c, dict)]
    if cookies:
        await context.add_cookies(cookies)
    for entry in state.get("origins") or []:
        origin = entry.get("origin") if isinstance(entry, dict) else None
        items = {
            str(item["name"]): "" if item.get("value") is None else str(item["value"])
            for item in (entry or {}).get("localStorage") or []
            if isinstance(item, dict) and item.get("name")
        }
        if origin and items:
            try:
                await _restore_local_storage(context, origin, items)
            except Exception as e:
                logger.warning(f"[PersonaPublish] 恢复 localStorage 失败: {e}")


class PersonaPublishBrowser:
    """对上传器表现为 Browser；context 就是 profile 自己的那一个。"""

    def __init__(self, backend, session):
        self._backend = backend
        self._session = session
        self._state_path: Optional[str] = None
        self._closed = False
        self._close_patched = False

    async def new_context(self, **options: Any):
        context = self._session.context
        if not self._close_patched:
            self._close_patched = True
            initial_page = self._session.page

            # 首页不能关：Persona 的 attach 进程盯着它，首页一关整个浏览器就退出了。
            async def close_opened_pages(*_args, **_kwargs):
                for page in list(context.pages):
                    if page is not initial_page:
                        try:
                            await page.close()
                        except Exception as e:
                            logger.debug(f"[PersonaPublish] 关闭页面: {e}")

            context.close = close_opened_pages
        storage_state = options.get("storage_state")
        if storage_state:
            await restore_storage_state(context, storage_state)
            if not isinstance(storage_state, dict):
                self._state_path = str(storage_state)
        return context

    async def new_page(self, **options: Any):
        context = await self.new_context(**options)
        return await context.new_page()

    @property
    def contexts(self):
        return [self._session.context] if not self._closed else []

    def is_connected(self) -> bool:
        return not self._closed

    async def close(self, **_kwargs: Any) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._state_path:
                await self._session.context.storage_state(path=self._state_path, indexed_db=True)
        except Exception as e:
            logger.warning(f"[PersonaPublish] 回写登录态失败: {e}")
        await self._backend.stop(self._session)


async def open_persona_browser(
    account_id: str,
    *,
    platform: Optional[str],
    headless: bool,
    proxy: Optional[Dict[str, Any]] = None,
) -> PersonaPublishBrowser:
    from fastapi_app.services.browser_backend import get_browser_backend
    from platforms.publish_verification import publishing

    backend = get_browser_backend("persona")
    session = await backend.start(
        account_id, profile={"platform": platform}, proxy=proxy, headless=headless
    )
    browser = PersonaPublishBrowser(backend, session)
    metadata = publishing.get()
    if metadata is not None:
        metadata.setdefault(_BROWSERS_KEY, []).append(browser)
    return browser


async def close_publish_browsers(metadata: Optional[Dict[str, Any]]) -> None:
    """上传器中途抛错时不一定关浏览器，这里兜底，否则会一直占着 profile。"""
    for browser in (metadata or {}).pop(_BROWSERS_KEY, []):
        try:
            await browser.close()
        except Exception as e:
            logger.warning(f"[PersonaPublish] 关闭浏览器失败: {e}")
