"""WeChat Official Account: official page login, isolated contexts, existing CookieManager.

No private login API; QR bytes come from the rendered official page. CONFIRMED means
backend UI + stable gh_ original account ID + successful persistence, not just a scan.
Cookie values never leave this adapter in LoginResult or diagnostics.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import re
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

from .base import (PlatformAdapter, QRCodeData, LoginResult, LoginStatus, UserInfo,
                   scan_confirmation_visible, risk_control_detected)

LOGIN_URL = "https://mp.weixin.qq.com/"
COOKIE_DOMAINS = frozenset({"weixin.qq.com", "mp.weixin.qq.com"})
IDENTITY = re.compile(r"gh_[A-Za-z0-9_]{3,80}\Z")

# Read only the current official page's own bootstrap identity and visible UI.
# Never use token/uin, nickname or a QR ID as a stable account identity.
IDENTITY_SCRIPT = r"""() => {
  const wxObj = window.wx || {};
  const d = wxObj.data || (wxObj.commonData && wxObj.commonData.data) || {};
  const nick = document.querySelector(
    '.weui-desktop-account__nickname, .weui-desktop-account__name, .account_nickname, .acount_box-nickname'
  );
  const avatarEl = document.querySelector(
    '.weui-desktop-account__thumb img, img.weui-desktop-account__thumb, ' +
    '.weui-desktop-account__img, .account_avatar img, img.avatar'
  );
  const typeEl = document.querySelector(
    '.weui-desktop-account__type, .weui-desktop-account__info, .account_type, .account_tag'
  );
  const html = (document.documentElement && document.documentElement.innerHTML) || '';
  const bodyText = (document.body && document.body.innerText) || '';
  const logout = Array.from(document.querySelectorAll('a,button,li,span')).some(
    e => /^(退出|退出登录)$/.test((e.textContent || '').trim()));
  let originalId = String(d.user_name || d.original_id || '').trim();
  if (!/^gh_[A-Za-z0-9_]{3,80}$/.test(originalId)) {
    const m = html.match(/["']?(?:user_name|original_id|username)["']?\s*[:=]\s*["'](gh_[A-Za-z0-9_]{3,80})["']/i)
           || html.match(/\b(gh_[A-Za-z0-9_]{6,80})\b/);
    if (m) originalId = m[1];
  }
  const rawType = d.service_type !== undefined && d.service_type !== null ? String(d.service_type) : '';
  const typeText = ((typeEl ? typeEl.textContent : '') || '') + ' ' + bodyText.slice(0, 600);
  let accountType = 'unknown';
  if (rawType === '2' || typeText.includes('服务号')) {
    accountType = 'service_account';
  } else if (rawType === '0' || rawType === '1' || typeText.includes('订阅号')) {
    accountType = 'subscription_account';
  }
  const avatar = String(
    d.head_img || d.head_img_url || (avatarEl && (avatarEl.currentSrc || avatarEl.src)) || ''
  ).trim();
  const name = (nick ? nick.textContent.trim() : '') || String(d.nick_name || d.nickname || '').trim();
  return {
    original_id: originalId,
    name,
    avatar,
    account_type: accountType,
    backend: Boolean(originalId || nick || logout),
  };
}"""

SELECT_ACCOUNT_SCRIPT = """() => {
  const text = (document.body && document.body.innerText) || '';
  if (/选择(?:你要)?登录的(?:账号|公众号|服务号|订阅号)|请选择(?:要登录的)?(?:账号|公众号|服务号|订阅号)|选择账号登录|点击选择/.test(text)) {
    return true;
  }
  const list = document.querySelector(
    '.account_list, .biz_list, .login_account_list, [class*="account-select"], [class*="account_select"]'
  );
  return !!(list && list.offsetParent !== null);
}"""

ACCOUNT_TYPE_LABELS = {
    "service_account": "微信服务号",
    "subscription_account": "微信订阅号",
    "unknown": "微信公众号",
}


def account_type_label(account_type: str) -> str:
    return ACCOUNT_TYPE_LABELS.get(str(account_type or "").strip(), "微信公众号")


@dataclass
class _Session:
    deadline: float
    resources: dict = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    expiry: asyncio.Task | None = None


class WechatMPAdapter(PlatformAdapter):
    def __init__(self, config=None, *, cookie_store=None, browser_factory=None, clock=time.monotonic):
        super().__init__(config)
        self.platform_name = "wechat_mp"
        self._store = cookie_store
        self._browser_factory = browser_factory or self._open_browser
        self._clock = clock
        self._ttl = min(600, max(1, int(self.config.get("expires_in", 300))))
        self._sessions: dict[str, _Session] = {}
        self._save_lock = asyncio.Lock()

    async def _open_browser(self, resources):
        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import create_context_with_policy
        resources["playwright"] = await async_playwright().start()
        browser, context, _, _ = await create_context_with_policy(
            resources["playwright"], platform=self.platform_name, account_id=None,
            headless=self.config.get("headless", True), force_ephemeral=True,
            disable_proxy=True, engine_override="chromium",
            base_context_opts={"viewport": {"width": 1280, "height": 800}})
        resources.update(browser=browser, context=context)
        resources["page"] = await context.new_page()

    async def get_qrcode(self):
        sid = str(uuid.uuid4())
        session = _Session(self._clock() + self._ttl)
        self._sessions[sid] = session
        try:
            await asyncio.wait_for(self._browser_factory(session.resources), timeout=60)
            page = session.resources["page"]
            context = session.resources["context"]
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            if urlparse(page.url).hostname != "mp.weixin.qq.com":
                raise ValueError("Unexpected login origin")
            qr_selector = (
                'img.login__type__container__scan__qrcode, '
                '.login__type__container__scan__qrcode img, '
                '.login__qrcode img, '
                'img[src*="/cgi-bin/scanloginqrcode"]'
            )
            qr = page.locator(qr_selector).first
            await qr.wait_for(state="visible", timeout=20000)
            # 必须等二维码 <img> 真正下载并解码出像素，否则 domcontentloaded 刚结束时会截到纯白空块。
            qr_src = ""
            ready_deadline = self._clock() + 15.0
            while self._clock() < ready_deadline:
                meta = await qr.evaluate(
                    "el => ({complete: Boolean(el.complete), nw: el.naturalWidth || 0, "
                    "nh: el.naturalHeight || 0, src: el.currentSrc || el.src || ''})"
                )
                qr_src = str((meta or {}).get("src") or "")
                if (
                    meta
                    and meta.get("complete")
                    and int(meta.get("nw") or 0) >= 100
                    and int(meta.get("nh") or 0) >= 100
                    and "/cgi-bin/scanloginqrcode" in qr_src
                ):
                    break
                await asyncio.sleep(0.25)
            # 绝对不能再次 HTTP GET qr_src：微信 scanloginqrcode?action=getqrcode 是有状态发码接口，
            # 重复请求会覆盖 uuid，导致手机扫的新码与页面 JS 轮询的旧码错位！
            # 直接用同源 Canvas 导出页面中已渲染好的原像素 PNG（0 次额外请求，472x472 清晰原图）。
            data_url = await qr.evaluate(
                """(img) => {
                    if (!img || !img.complete || !img.naturalWidth || !img.naturalHeight) return '';
                    const c = document.createElement('canvas');
                    c.width = img.naturalWidth;
                    c.height = img.naturalHeight;
                    const g = c.getContext('2d');
                    if (!g) return '';
                    g.drawImage(img, 0, 0);
                    return c.toDataURL('image/png');
                }"""
            )
            if not (isinstance(data_url, str) and data_url.startswith("data:image/png;base64,") and len(data_url) > 500):
                qr_bytes = await qr.screenshot(type="png", animations="disabled", timeout=15000)
                data_url = "data:image/png;base64," + base64.b64encode(qr_bytes).decode("ascii")
            session.expiry = asyncio.create_task(self._expire(sid))
            return QRCodeData(sid, LOGIN_URL, data_url, self._ttl)
        except asyncio.CancelledError:
            await self.cleanup_session(sid)
            raise
        except Exception:
            await self.cleanup_session(sid)
            # Browser exceptions may contain URLs/tokens. Do not relay them.
            raise RuntimeError("公众号登录页或二维码暂不可用，请重新开始") from None

    async def _expire(self, sid):
        await asyncio.sleep(self._ttl)
        session = self._sessions.get(sid)
        if session:
            async with session.lock:
                await self.cleanup_session(sid)

    def _cookie_store(self):
        if self._store is None:
            from myUtils.cookie_manager import cookie_manager
            self._store = cookie_manager
        return self._store

    async def _persist(self, uid, name, cookies, *, avatar="", account_type="unknown"):
        async with self._save_lock:
            store = self._cookie_store()
            rows = store.list_flat_accounts()  # metadata only; do not read other sessions' cookies
            requested = self.config.get("account_id")
            existing = next((r for r in rows if r.get("account_id") == requested), None) if requested else None
            if existing and (existing.get("platform") != self.platform_name or existing.get("user_id") != uid):
                raise ValueError("Account identity mismatch")
            same = next((r for r in rows if r.get("platform") == self.platform_name and r.get("user_id") == uid), None)
            account_id = (same or {}).get("account_id") or requested or ("wechat_mp_" + uid)
            collision = next((r for r in rows if r.get("account_id") == account_id), None)
            if collision and (collision.get("platform") != self.platform_name or collision.get("user_id") != uid):
                raise ValueError("Account identity mismatch")
            type_label = account_type_label(account_type)
            existing_note = str((same or existing or {}).get("note") or "").strip()
            note = existing_note or (type_label if account_type != "unknown" else "")
            payload = {
                "id": account_id,
                "user_id": uid,
                "name": name or uid,
                "original_name": name or uid,
                "cookie": {"cookies": cookies, "origins": []},
                "status": "valid",
            }
            if avatar:
                payload["avatar"] = avatar
            if note:
                payload["note"] = note
            store.add_account(self.platform_name, payload)
            saved = next((r for r in store.list_flat_accounts()
                          if r.get("platform") == self.platform_name and r.get("user_id") == uid
                          and r.get("status") == "valid"), None)
            if not saved:
                raise RuntimeError("Account persistence not confirmed")
            return saved["account_id"]

    async def poll_status(self, session_id):
        session = self._sessions.get(session_id)
        if not session:
            return LoginResult(LoginStatus.EXPIRED, "登录会话已结束，请重新开始")
        async with session.lock:
            if self._sessions.get(session_id) is not session:
                return LoginResult(LoginStatus.EXPIRED, "登录会话已结束")
            if self._clock() >= session.deadline:
                await self.cleanup_session(session_id)
                return LoginResult(LoginStatus.EXPIRED, "登录二维码已过期")
            try:
                return await asyncio.wait_for(self._poll(session_id, session), timeout=20)
            except asyncio.CancelledError:
                await self.cleanup_session(session_id)
                raise
            except Exception as exc:
                from loguru import logger
                logger.warning(f"[WechatMP] poll_status failed: {type(exc).__name__}")
                await self.cleanup_session(session_id)
                return LoginResult(LoginStatus.FAILED, "公众号登录验证或保存失败，请重新开始")

    async def _poll(self, sid, session):
        page, context = session.resources["page"], session.resources["context"]
        parsed = urlparse(page.url)
        if parsed.hostname not in {"mp.weixin.qq.com", "weixin.qq.com", "open.weixin.qq.com"}:
            raise ValueError("Unexpected origin")
        risk = await risk_control_detected(page, self.platform_name)
        if risk:
            return LoginResult(
                LoginStatus.RISK_CONTROL,
                "请在公众号页面手动完成安全验证",
                verification={"needs_interaction": True, "reason": "risk_control"},
            )
        # A scan callback or a login URL containing a token is not backend access.
        token_vals = parse_qs(parsed.query).get("token")
        if parsed.path == "/cgi-bin/home" and token_vals:
            token = str(token_vals[0] or "").strip()
            data = await page.evaluate(IDENTITY_SCRIPT)
            uid = str(data.get("original_id") or "").strip()
            acct_name = str(data.get("name") or "").strip()
            acct_avatar = str(data.get("avatar") or "").strip()
            acct_type = str(data.get("account_type") or "unknown").strip()
            # 若首页未暴露 gh_* 原始 ID 或未标明订阅号/服务号，请求同会话官方「账号详情」页补全。
            if token and (not IDENTITY.fullmatch(uid) or acct_type == "unknown" or not acct_name):
                with contextlib.suppress(Exception):
                    sp = await context.request.get(
                        f"https://mp.weixin.qq.com/cgi-bin/settingpage?t=setting/index&action=index&token={token}&lang=zh_CN",
                        headers={"Referer": page.url},
                        timeout=10000,
                    )
                    if sp.ok:
                        sp_html = await sp.text()
                        if not IDENTITY.fullmatch(uid):
                            m_uid = re.search(r"\b(gh_[A-Za-z0-9_]{6,80})\b", sp_html)
                            if m_uid:
                                uid = m_uid.group(1)
                        if acct_type == "unknown":
                            if "服务号" in sp_html and "订阅号" not in sp_html:
                                acct_type = "service_account"
                            elif "订阅号" in sp_html and "服务号" not in sp_html:
                                acct_type = "subscription_account"
                            elif re.search(r"service_type[\"']?\s*[:=]\s*[\"']?2\b", sp_html):
                                acct_type = "service_account"
                            elif re.search(r"service_type[\"']?\s*[:=]\s*[\"']?[01]\b", sp_html):
                                acct_type = "subscription_account"
                        if not acct_name:
                            m_nick = re.search(r"nick_name[\"']?\s*[:=]\s*[\"']([^\"']{1,60})[\"']", sp_html)
                            if m_nick:
                                acct_name = m_nick.group(1).strip()
            if data.get("backend") is True and IDENTITY.fullmatch(uid):
                cookies = [c for c in await context.cookies()
                           if str(c.get("domain", "")).lower().lstrip(".") in COOKIE_DOMAINS]
                if not any(c.get("value") for c in cookies):
                    raise ValueError("No platform cookies")
                acct_name = acct_name or uid
                if acct_avatar.startswith(("http://", "https://")):
                    with contextlib.suppress(Exception):
                        av_resp = await context.request.get(
                            acct_avatar,
                            headers={"Referer": LOGIN_URL},
                            timeout=10000,
                        )
                        if av_resp.ok:
                            av_bytes = await av_resp.body()
                            if 100 <= len(av_bytes) <= 256 * 1024:
                                av_mime = "image/jpeg" if av_bytes[:3] == b"\xff\xd8\xff" else "image/png"
                                acct_avatar = f"data:{av_mime};base64," + base64.b64encode(av_bytes).decode("ascii")
                account_id = await self._persist(
                    uid, acct_name, cookies, avatar=acct_avatar, account_type=acct_type
                )
                await self.cleanup_session(sid)
                type_label = account_type_label(acct_type)
                return LoginResult(
                    LoginStatus.CONFIRMED,
                    f"{type_label}登录已验证并保存",
                    user_info=UserInfo(
                        user_id=uid,
                        name=acct_name,
                        avatar=acct_avatar or None,
                        extra={
                            "account_id": account_id,
                            "account_type": acct_type,
                            "account_type_label": type_label,
                        },
                    ),
                )
            return LoginResult(LoginStatus.WAITING, "等待后台页面及稳定的公众号原始ID，不会保存未确认账号")
        selecting = False
        with contextlib.suppress(Exception):
            selecting = bool(await page.evaluate(SELECT_ACCOUNT_SCRIPT))
        if selecting:
            return LoginResult(
                LoginStatus.SCANNED,
                "检测到多个公众号/服务号，请在下方远程画面中点击选择要绑定的账号",
                verification={"needs_interaction": True, "reason": "select_account"},
            )
        scanned = await scan_confirmation_visible(page)
        return LoginResult(LoginStatus.SCANNED if scanned else LoginStatus.WAITING,
                           "已扫码，请在手机及网页完成确认" if scanned else "等待扫描公众号官方二维码")

    async def capture_viewport(self, session_id: str) -> dict:
        session = self._sessions.get(session_id)
        if not session or self._clock() >= session.deadline:
            raise LookupError("登录会话已结束或已过期")
        async with session.lock:
            page = session.resources.get("page")
            context = session.resources.get("context")
            if page is None or page.is_closed():
                raise LookupError("登录浏览器窗口已关闭")
            encoded = None
            if context is not None and callable(getattr(context, "new_cdp_session", None)):
                cdp = None
                try:
                    async with asyncio.timeout(3.0):
                        cdp = await context.new_cdp_session(page)
                        captured = await cdp.send(
                            "Page.captureScreenshot",
                            {"format": "jpeg", "quality": 65, "captureBeyondViewport": False},
                        )
                        encoded = captured.get("data")
                except Exception:
                    encoded = None
                finally:
                    if cdp is not None:
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(cdp.detach(), timeout=0.5)
            if not encoded:
                raw = await page.screenshot(type="jpeg", quality=65, full_page=False, timeout=5000)
                encoded = base64.b64encode(raw).decode("ascii")
            size = await page.evaluate("({width: window.innerWidth || 1280, height: window.innerHeight || 800})")
            return {
                "width": int(size.get("width") or 1280),
                "height": int(size.get("height") or 800),
                "image": "data:image/jpeg;base64," + encoded,
            }

    async def dispatch_pointer(self, session_id: str, action: str, x: float = 0.5, y: float = 0.5,
                               delta_x: float = 0.0, delta_y: float = 0.0, key: str = "") -> dict:
        session = self._sessions.get(session_id)
        if not session or self._clock() >= session.deadline:
            raise LookupError("登录会话已结束或已过期")
        async with session.lock:
            page = session.resources.get("page")
            if page is None or page.is_closed():
                raise LookupError("登录浏览器窗口已关闭")
            size = await page.evaluate("({width: window.innerWidth || 1280, height: window.innerHeight || 800})")
            px = max(0.0, min(float(size["width"]) - 1.0, float(x) * float(size["width"])))
            py = max(0.0, min(float(size["height"]) - 1.0, float(y) * float(size["height"])))
            if action == "click":
                await page.mouse.click(px, py)
            elif action == "wheel":
                await page.mouse.move(px, py)
                await page.mouse.wheel(float(delta_x), float(delta_y))
            elif action == "key" and key:
                await page.keyboard.press(key)
            else:
                raise ValueError("不支持的交互动作")
            return {"ok": True}

    async def cleanup_session(self, session_id):
        session = self._sessions.pop(session_id, None)
        if not session:
            return
        if session.expiry and session.expiry is not asyncio.current_task():
            session.expiry.cancel()
        for key, method in (("context", "close"), ("browser", "close"), ("playwright", "stop")):
            obj = session.resources.pop(key, None)
            if obj is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(getattr(obj, method)(), timeout=5)
        session.resources.clear()
