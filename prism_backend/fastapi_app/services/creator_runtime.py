"""Account-owned creator browsers: durable identity, transient process handles."""
from __future__ import annotations
from pathlib import Path
from typing import Any


async def _seed_local_storage(context: Any, origin: str, items: list) -> None:
    """把 localStorage 写进空白来源。不用 add_init_script：patchright+chromium 下它会打断后续 goto。"""
    page = await context.new_page()
    try:
        async def serve_blank(route):
            await route.fulfill(status=200, content_type="text/html", body="")

        await page.route("**/*", serve_blank)
        await page.goto(origin, wait_until="domcontentloaded")
        await page.evaluate(
            """(items) => {
              if (localStorage.length !== 0) return;
              for (const entry of items) {
                if (localStorage.getItem(entry.name) === null) localStorage.setItem(entry.name, entry.value);
              }
            }""",
            items,
        )
    finally:
        await page.close()


_WEIBO_AUTH_DOMAINS = ("weibo.com", "sina.com.cn", "weibo.cn")
_WEIBO_AUTH_COOKIE_NAMES = frozenset({"SUB", "SUBP", "WBPSESS", "ALF", "SRF", "SRT", "MLOGIN"})


def _is_weibo_cookie_domain(domain: Any) -> bool:
    host = str(domain or "").strip().lower().lstrip(".")
    return any(host == base or host.endswith("." + base) for base in _WEIBO_AUTH_DOMAINS)


def _is_weibo_visitor_sub(cookie: Any) -> bool:
    if not isinstance(cookie, dict):
        return False
    if str(cookie.get("name") or "") != "SUB":
        return False
    value = str(cookie.get("value") or "").strip()
    return value.startswith("_2Ak")


def _is_weibo_auth_sub(cookie: Any) -> bool:
    if not isinstance(cookie, dict):
        return False
    if str(cookie.get("name") or "") != "SUB":
        return False
    if not _is_weibo_cookie_domain(cookie.get("domain")):
        return False
    value = str(cookie.get("value") or "").strip()
    return bool(value) and not value.startswith("_2Ak")


async def seed_empty_profile(context: Any, state: dict | None) -> None:
    """Import legacy state only into an empty profile; never overwrite live cookies.

    Exception: a Weibo profile that only holds guest/visitor cookies (``SUB=_2Ak...``)
    must allow real logged-in cookies from ``state`` (non-visitor ``SUB``, e.g. ``_2A25...``)
    to replace those visitor auth cookies, otherwise opening Creator Center stays stuck on
    the guest landing page even after a fresh Weibo QR login.
    """
    if not state:
        return
    existing = await context.cookies()
    key = lambda cookie: (cookie.get('name'), cookie.get('domain', ''), cookie.get('path', '/'))
    occupied = {key(cookie) for cookie in existing}
    incoming = [c for c in (state.get('cookies') or []) if isinstance(c, dict)]

    existing_has_weibo_auth = any(_is_weibo_auth_sub(c) for c in existing)
    existing_has_weibo_visitor = any(
        _is_weibo_visitor_sub(c) and _is_weibo_cookie_domain(c.get("domain"))
        for c in existing
    )
    incoming_has_weibo_auth = any(_is_weibo_auth_sub(c) for c in incoming)
    replace_weibo_visitor = (not existing_has_weibo_auth) and existing_has_weibo_visitor and incoming_has_weibo_auth

    def _should_seed(cookie: dict) -> bool:
        if key(cookie) not in occupied:
            return True
        return (
            replace_weibo_visitor
            and str(cookie.get("name") or "") in _WEIBO_AUTH_COOKIE_NAMES
            and _is_weibo_cookie_domain(cookie.get("domain"))
        )

    # Add missing legacy cookies without overwriting newer browser-owned values
    # (except upgrading a Weibo guest-only profile with real auth cookies).
    cookies = [cookie for cookie in incoming if _should_seed(cookie)]
    if cookies:
        await context.add_cookies(cookies)
    for entry in state.get("origins") or []:
        if not isinstance(entry, dict) or not entry.get("origin"):
            continue
        items = [
            {"name": str(item["name"]), "value": "" if item.get("value") is None else str(item["value"])}
            for item in (entry.get("localStorage") or [])
            if isinstance(item, dict) and item.get("name")
        ]
        if items:
            await _seed_local_storage(context, str(entry["origin"]), items)


async def start_creator_browser(platform: str, account_id: str | None,
                                headless: bool, state: dict):
    from utils.automation_provider import async_playwright
    if not account_id:
        # 诊断/匿名调用也要统一走「创作者中心浏览器」偏好（默认 firefox），与有账号路径一致。
        from myUtils.automation_context_factory import create_context_with_policy
        pw = await async_playwright().start()
        try:
            browser, context, _, _ = await create_context_with_policy(pw, platform=platform,
                account_id=None, headless=headless, storage_state=state,
                force_ephemeral=True, disable_proxy=True,
                creator_center=True)
            return None, None, pw, browser, context
        except BaseException:
            await pw.stop()
            raise
    from fastapi_app.services.browser_backend import get_browser_backend, PatchrightBackend
    from fastapi_app.services.browser_runtime import resolve_browser_backend
    from fastapi_app.core.config import settings
    from myUtils.cookie_manager import cookie_manager
    binding = cookie_manager.get_account_binding(account_id) or {}
    backend_name = resolve_browser_backend(binding)
    backend = get_browser_backend(backend_name)
    if backend_name == 'patchright':
        # Permanent account identity, outside TEMP. Preserve existing legacy profile
        # names where available instead of silently starting a fresh identity.
        backend = PatchrightBackend(profile_root=str(Path(settings.BROWSER_PROFILES_DIR) / platform))
        account = cookie_manager.get_account_by_id(account_id) or {}
        user_id = account.get('user_id')
        if user_id:
            legacy = Path(settings.BROWSER_PROFILES_DIR) / f'{platform}_{user_id}'
            if legacy.is_dir():
                backend._user_data_dir = lambda _: str(legacy)
    if backend_name == 'patchright':
        # 创作者中心统一用「创作者中心浏览器」偏好（默认 firefox），不再按平台发布偏好或硬编码 chromium
        session = await backend.start(account_id, profile={'platform': platform}, headless=headless, creator_center=True)
    else:
        session = await backend.start(account_id, profile={'platform': platform}, headless=headless)
    try:
        await seed_empty_profile(session.context, state)
    except BaseException:
        await backend.stop(session)
        raise
    return backend, session, session.extra.get('pw'), session.browser, session.context
