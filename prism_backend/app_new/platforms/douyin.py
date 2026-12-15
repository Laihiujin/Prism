"""
Douyin Platform Adapter - 抖音平台适配器

Playwright扫码实现。
✅ 这是抖音扫码登录的**生产实现**（worker.py 的 PLATFORM_ADAPTERS 指向本文件）。

历史来源: fastapi_app/api/v1/auth/services.py::DouyinLoginService
  —— 那份旧实现已标注为死代码，不参与任何实际链路，请勿再去修改它。
"""
import asyncio
import os
import time
import uuid
from typing import Dict, Any

from loguru import logger
from utils.automation_provider import async_playwright, Page
from myUtils.automation_context_factory import create_context_with_policy

from .base import PlatformAdapter, QRCodeData, UserInfo, LoginResult, LoginStatus, risk_control_detected, scan_confirmation_visible
from ..session_manager import douyin_session_manager


class DouyinAdapter(PlatformAdapter):
    """抖音登录适配器 (Playwright扫码)"""

    def __init__(self, config: Dict[str, Any] = None):
        super().__init__(config)
        self.platform_name = "douyin"
        self.headless = config.get("headless", True) if config else True
        self.account_id = config.get("account_id") if config else None
        self.login_role = (config or {}).get("login_role", "creator")

    async def get_qrcode(self) -> QRCodeData:
        """
        生成抖音登录二维码

        访问: https://creator.douyin.com/creator-micro/login?enter_from=qr
        提取二维码图片
        """
        session_id = str(uuid.uuid4())

        try:
            # 创建浏览器会话
            playwright = await async_playwright().start()
            # QR login must start from a clean ephemeral browser state.
            # Reusing an existing account's fingerprint/profile can break page load
            # before the QR even renders (reproduced as ERR_NAME_NOT_RESOLVED).
            # 沿用 Patchright / create_context_with_policy 默认启动参数，不额外追加多余 flag。
            browser, context, _, _ = await create_context_with_policy(
                playwright,
                platform=self.platform_name,
                account_id=None,
                headless=self.headless,
                launch_kwargs={"args": ["--disable-translate"]},
                force_ephemeral=True,
                disable_proxy=True,
                base_context_opts={"viewport": {"width": 1280, "height": 800}},
                engine_override="chromium",  # 登录二维码固定 chromium（发布/创作者中心走平台偏好）
            )
            page = await context.new_page()

            # 诊断：二维码区域依赖页面 JS 拉取二维码图，网络/JS 失败时页面只剩「扫一扫」示意图。
            page.on(
                "requestfailed",
                lambda r: logger.warning(f"[Douyin] request failed: {r.url[:110]} {r.failure}"),
            )
            page.on(
                "console",
                lambda m: logger.warning(f"[Douyin] console {m.type}: {m.text[:160]}")
                if m.type == "error"
                else None,
            )

            # ✅ 使用 SessionManager 存储会话（内存 + Redis）
            douyin_session_manager.create_session(session_id, {
                "playwright": playwright,
                "browser": browser,
                "context": context,
                "page": page
            })

            # 访问登录页
            try:
                await page.goto(
                    "https://creator.douyin.com/creator-micro/login?enter_from=qr",
                    timeout=20000,
                    wait_until="domcontentloaded"
                )
            except Exception:
                # 降级: 访问主页
                await page.goto("https://creator.douyin.com/", timeout=20000, wait_until="domcontentloaded")

            if self.login_role == "mcn":
                entry = page.get_by_text("我是MCN机构", exact=True)
                await entry.wait_for(state="visible", timeout=15000)
                await entry.click()
                await page.wait_for_timeout(1000)

            # 等待二维码加载
            await asyncio.sleep(2)

            # 2026-11 实测（creator.douyin.com 无头 chromium）：真正的码是
            # img[alt="二维码"]（512x512, data:image/png），而
            # #animate_qrcode_container 里只有「扫一扫」示意图。
            # 旧实现只在该容器里轮询并死等 90 秒，必然失败
            # （日志表现：40~77 秒后 "No QR code found for Douyin"）。
            # 改为宽匹配 + 尺寸/属性判定，命中即返回，不再空等。
            t_wait = time.monotonic()
            extracted = None
            _tick = 0
            qr_eval_js = r'''() => {
              const ok = (src) => src && (src.startsWith('data:image') || src.startsWith('http'));
              // 1) 最可靠：alt/aria-label 明确写二维码
              for (const img of document.querySelectorAll('img')) {
                const alt = img.getAttribute('aria-label') || img.getAttribute('alt') || '';
                const src = img.getAttribute('src') || '';
                if (/二维码|qrcode|qr\s*code/i.test(alt) && ok(src)) return src;
              }
              // 2) 登录区内接近正方形的较大图（二维码通常 >=150px）
              const scope = document.querySelector(
                '#douyin_login_comp_scan_code, #douyin_login_comp_scan_code_container, ' +
                '#animate_qrcode_container, #douyin-login-new-id'
              ) || document.body;
              const cands = [];
              for (const img of scope.querySelectorAll('img')) {
                const src = img.getAttribute('src') || '';
                if (!ok(src)) continue;
                const w = img.naturalWidth || img.width || 0;
                const h = img.naturalHeight || img.height || 0;
                if (w >= 150 && h >= 150 && Math.abs(w - h) <= w * 0.25) {
                  cands.push({src, area: w * h});
                }
              }
              if (cands.length) {
                cands.sort((a, b) => b.area - a.area);
                return cands[0].src;
              }
              return '';
            }'''
            while time.monotonic() - t_wait < 15:
                _tick += 1
                for frame in page.frames:
                    try:
                        extracted = await frame.evaluate(qr_eval_js)
                    except Exception:
                        continue
                    if extracted:
                        break
                if extracted:
                    break
                if _tick % 5 == 0:
                    logger.info(
                        f"[Douyin] poll#{_tick} elapsed={time.monotonic() - t_wait:.1f}s "
                        f"url={page.url}"
                    )
                await asyncio.sleep(0.5)
            if extracted:
                logger.info(
                    f"[Douyin] QR code extracted: session={session_id[:8]} "
                    f"after {time.monotonic() - t_wait:.1f}s"
                )
                return QRCodeData(
                    session_id=session_id,
                    qr_url="https://creator.douyin.com/",
                    qr_image=extracted,
                    expires_in=300
                )

            # 兜底：旧版/其它入口的二维码标识
            selectors = [
                "#douyin_login_comp_scan_code_qrcode img",
                "#douyin_login_comp_scan_code_qrcode",
                'img[aria-label="二维码"]',
                "img.qrcode_img-NPVTJs",
                "div.qrcode-vz0gH7 img",
                "img[alt*='二维码']",
                "img[src*='qrcode']",
                ".qrcode img",
            ]
            for sel in selectors:
                try:
                    h = await page.query_selector(sel)
                    if h:
                        src_attr = await h.get_attribute("src")
                        if src_attr:
                            logger.info(f"[Douyin] QR code extracted(legacy): session={session_id[:8]}")
                            return QRCodeData(
                                session_id=session_id,
                                qr_url="https://creator.douyin.com/",
                                qr_image=src_attr,
                                expires_in=300
                            )
                except Exception:
                    continue

            # 若页面仍正常停留在抖音登录页（例如字节 RMC NoCaptcha 加载延迟/等待出码），
            # 保留浏览器会话不直接销毁报 500：后续前端定时复读 /qrcode/image 会自动取码，
            # 避免反复冷启动空白窗口加重频控，也保留远程查看能力。
            if not page.is_closed() and "creator.douyin.com" in (page.url or ""):
                diag = {}
                try:
                    diag = await page.evaluate(
                        """() => ({
                            has_loading_svg: !!document.querySelector('#douyin_login_comp_scan_code_qrcode svg'),
                            has_nocaptcha_frame: Array.from(document.querySelectorAll('iframe')).some(
                                f => (f.src || '').includes('rc-verifycenter')
                            ),
                        })"""
                    )
                except Exception:
                    pass
                logger.warning(
                    f"[Douyin] QR delayed after {time.monotonic() - t_wait:.1f}s; keeping session={session_id[:8]} "
                    f"alive for automatic QR polling (diag={diag})"
                )
                return QRCodeData(
                    session_id=session_id,
                    qr_url=page.url or "https://creator.douyin.com/",
                    qr_image="",
                    expires_in=300,
                )

            raise Exception("No QR code found for Douyin")

        except Exception as e:
            await self.cleanup_session(session_id)
            logger.error(f"[Douyin] QR generation failed: {e}")
            raise

    async def poll_status(self, session_id: str) -> LoginResult:
        """
        轮询抖音登录状态

        判断标准:
        - URL不包含 'login'
        - 关键Cookie存在 (sessionid, sid_guard等)
        - 可提取用户信息
        """
        # ✅ 使用 SessionManager 获取会话（内存优先，Redis 兜底）
        session = douyin_session_manager.get_session(session_id)
        if not session:
            return LoginResult(status=LoginStatus.EXPIRED, message="Session expired")

        page = session["page"]
        context = session["context"]

        try:
            from .douyin_sms import inspect_sms
            _, verification = await inspect_sms(page)
            if verification:
                return LoginResult(
                    status=LoginStatus.RISK_CONTROL,
                    message="抖音需要短信身份验证",
                    verification=verification,
                )
            cookies_list = await context.cookies()
            cookies_dict = {c["name"]: c["value"] for c in cookies_list}

            # 检查关键Cookie
            auth_cookies = {
                k: v for k, v in cookies_dict.items()
                if k in ["sessionid", "sessionid_ss", "sid_guard", "sid_tt", "passport_auth_id", "odin_tt"]
                and v
            }

            # 检查URL状态
            is_on_creator = "creator.douyin.com" in page.url
            on_login_page = "login" in page.url.lower()

            # Waiting polls must remain cheap. Previously every poll tried the
            # full user-info extraction (multiple selector timeouts), which
            # could block the worker for many seconds per account.
            creator_markers = False
            if is_on_creator and not on_login_page:
                for marker in ("作品发布", "内容管理", "数据中心"):
                    try:
                        if await page.get_by_text(marker, exact=True).count():
                            creator_markers = True
                            break
                    except Exception:
                        continue

            # Do not accept the SPA root alone: it can still render the login
            # component. Require auth cookies or authenticated creator UI.
            if is_on_creator and not on_login_page and (auth_cookies or creator_markers):
                if not session.get("login_scan_reported"):
                    session["login_scan_reported"] = True
                    return LoginResult(status=LoginStatus.SCANNED, message="已扫码，正在同步账号")
                from utils.douyin_login_identity import poll_douyin_web_identity_sync, has_douyin_web_identity
                if not await poll_douyin_web_identity_sync(session):
                    return LoginResult(status=LoginStatus.SCANNED, message="已登录，正在保存 HTTP 采集所需登录态")
                cookies_list = await context.cookies()
                cookies_dict = {c["name"]: c["value"] for c in cookies_list}
                user_info = await self._extract_user_info(page, cookies_list)
                try:
                    full_state = await context.storage_state(indexed_db=True)
                    full_state["douyin_http_identity"] = {"ready": has_douyin_web_identity(cookies_list)}
                except Exception as e:
                    logger.error(f"[Douyin] storage_state failed: {e}")
                    full_state = None

                logger.info(f"[Douyin] Login confirmed: uid={user_info.user_id}")

                return LoginResult(
                    status=LoginStatus.CONFIRMED,
                    message="Login successful",
                    cookies=cookies_dict,
                    user_info=user_info,
                    full_state=full_state
                )

            # 风控/人工验证码：会话保持，提示用户手动完成验证
            try:
                risk_msg = await risk_control_detected(page, "douyin")
            except Exception:
                risk_msg = None
            if risk_msg:
                logger.warning(f"[Douyin] Risk control detected: {risk_msg}")
                return LoginResult(status=LoginStatus.RISK_CONTROL, message=risk_msg)

            if session.get("login_scan_reported") or await scan_confirmation_visible(page):
                session["login_scan_reported"] = True
                return LoginResult(status=LoginStatus.SCANNED, message="已扫码，请在手机上确认登录")

            return LoginResult(status=LoginStatus.WAITING, message="Waiting for scan")

        except Exception as e:
            logger.error(f"[Douyin] Poll failed: {e}")
            return LoginResult(status=LoginStatus.FAILED, message=str(e))

    async def sms_action(self, session_id: str, action: str, code: str = None):
        from .douyin_sms import perform_sms_action
        session = douyin_session_manager.get_session(session_id)
        if not session:
            raise ValueError("登录会话已过期，请重新获取二维码")
        return await perform_sms_action(session["page"], action, code)

    async def cleanup_session(self, session_id: str):
        """清理Playwright会话"""
        # ✅ 使用 SessionManager 移除会话（内存 + Redis）
        session = douyin_session_manager.remove_session(session_id)
        if not session:
            return

        try:
            # ✅ 安全关闭 browser（检查是否为 None）
            browser = session.get("browser")
            if browser:
                await browser.close()
                logger.debug(f"[Douyin] Browser closed for session {session_id}")

            # ✅ 安全停止 playwright（检查是否为 None）
            playwright = session.get("playwright")
            if playwright:
                await playwright.stop()
                logger.debug(f"[Douyin] Playwright stopped for session {session_id}")
        except Exception as e:
            logger.warning(f"[Douyin] Cleanup failed: {e}")

    async def supports_api_login(self) -> bool:
        return False  # 需要Playwright

    # ========== Helper Methods ==========

    async def _extract_user_info(self, page: Page, cookies_list: list) -> UserInfo:
        """Extract user info from page (DOM + JS)."""
        try:
            user_info = UserInfo()

            # Method 1: DOM text
            try:
                import re
                # New UI sometimes exposes a unique_id-* node without label.
                try:
                    id_node = await page.query_selector(
                        "div[class^='unique_id-'], div[class*='unique_id-']"
                    )
                    if id_node:
                        raw_text = (await id_node.inner_text()) or ""
                        raw_text = raw_text.strip()
                        if raw_text:
                            match = re.search(r"(抖音号|抖音ID|抖音id)[:：]?\s*([A-Za-z0-9_.-]+)", raw_text)
                            if match:
                                user_info.user_id = match.group(2)
                            else:
                                raw_match = re.search(r"[A-Za-z0-9_.-]+", raw_text)
                                user_info.user_id = raw_match.group(0) if raw_match else raw_text
                except Exception:
                    pass

                if not user_info.user_id:
                    body_text = await page.inner_text("body")
                    match = re.search(r"(抖音号|抖音ID|抖音id)[:：]?\s*([A-Za-z0-9_.-]+)", body_text)
                    if match:
                        user_info.user_id = match.group(2)
                        logger.info(f"[Douyin] Extracted user_id from DOM text: {user_info.user_id}")
            except Exception as e:
                logger.warning(f"[Douyin] DOM text extraction failed: {e}")

            # Method 2: JS fallback
            if not user_info.user_id or not user_info.name or not user_info.avatar:
                try:
                    js_info = await page.evaluate("""() => {
                        if (window._ROUTER_DATA?.loaderData) {
                            for (let key in window._ROUTER_DATA.loaderData) {
                                const data = window._ROUTER_DATA.loaderData[key];
                                if (data?.user) return data.user;
                            }
                        }
                        if (window.userData) return window.userData;
                        return null;
                    }""")
                    if js_info and isinstance(js_info, dict):
                        user_info.name = js_info.get("nickname") or js_info.get("name") or user_info.name
                        avatar = js_info.get("avatar_thumb") or js_info.get("avatar_larger") or {}
                        if isinstance(avatar, dict) and avatar.get("url_list"):
                            user_info.avatar = avatar["url_list"][0]
                        user_info.user_id = user_info.user_id or (
                            js_info.get("uniqueId")
                            or js_info.get("unique_id")
                            or js_info.get("userId")
                            or ""
                        )
                        logger.info(f"[Douyin] Fallback to JS userId: {user_info.user_id}")
                except Exception as e:
                    logger.warning(f"[Douyin] JS user info failed: {e}")

            # name
            if not user_info.name:
                try:
                    name_selectors = ['div[class^="name-"]', 'span[class^="name-"]', 'div[class*="nickname"]', 'span[class*="nickname"]', 'div[class*="header-right-name"]', '.header-right-name']
                    for selector in name_selectors:
                        try:
                            elem = await page.query_selector(selector)
                            if elem:
                                text = await elem.inner_text()
                                if text:
                                    user_info.name = text.strip().split("\n")[0]
                                    break
                        except Exception:
                            continue
                except Exception as e:
                    logger.warning(f"[Douyin] name extraction failed: {e}")

            # avatar
            if not user_info.avatar:
                try:
                    for sel in ["div[class*='avatar-'] img", ".semi-avatar img", "img[src*='aweme-avatar']"]:
                        h = await page.query_selector(sel)
                        if h:
                            src = await h.get_attribute("src")
                            if src:
                                user_info.avatar = src
                                break
                except Exception:
                    pass

            logger.info(f"[Douyin] Final extracted user_info: user_id={user_info.user_id}, name={user_info.name}")
            return user_info

        except Exception as e:
            logger.error(f"[Douyin] Extract user info failed: {e}")
            return UserInfo()
