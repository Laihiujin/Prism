"""
Tencent (Weixin Channels) Platform Adapter - 视频号平台适配器

Playwright扫码实现。
✅ 这是视频号扫码登录的**生产实现**（worker.py 的 PLATFORM_ADAPTERS 指向本文件）。

历史来源: fastapi_app/api/v1/auth/services.py::TencentLoginService
  —— 那份旧实现已标注为死代码，不参与任何实际链路，请勿再去修改它。
"""
import asyncio
import uuid
from typing import Dict, Any

from loguru import logger
from utils.automation_provider import async_playwright, Page, TimeoutError as BrowserTimeoutError
from myUtils.automation_context_factory import create_context_with_policy

from .base import PlatformAdapter, QRCodeData, UserInfo, LoginResult, LoginStatus, risk_control_detected, scan_confirmation_visible
from ..session_manager import tencent_session_manager


async def _capture_qr_png(page, img) -> bytes:
    """Capture the located QR code without waiting on the iframe reveal animation."""
    try:
        return await img.screenshot(type="png", animations="disabled", timeout=5000)
    except BrowserTimeoutError:
        box = await img.bounding_box(timeout=5000)
        if not box or box["width"] <= 0 or box["height"] <= 0 or box["x"] < 0 or box["y"] < 0:
            raise
        return await page.screenshot(type="png", clip=box, animations="disabled", timeout=5000)


class TencentAdapter(PlatformAdapter):
    """视频号登录适配器 (Playwright扫码)"""

    def __init__(self, config: Dict[str, Any] = None):
        super().__init__(config)
        self.platform_name = "tencent"  # channels
        self.headless = config.get("headless", True) if config else True
        self.account_id = config.get("account_id") if config else None

    async def get_qrcode(self) -> QRCodeData:
        """
        生成视频号登录二维码

        访问: https://channels.weixin.qq.com
        提取二维码图片 (在iframe中)
        """
        session_id = str(uuid.uuid4())

        try:
            # 创建浏览器会话
            playwright = await async_playwright().start()
            browser, context, _, _ = await create_context_with_policy(
                playwright,
                platform=self.platform_name,
                account_id=None,
                headless=self.headless,
                force_ephemeral=True,
                disable_proxy=True,
                base_context_opts={"viewport": {"width": 1280, "height": 800}},
                launch_kwargs={"args": ["--disable-blink-features=AutomationControlled"]},
                engine_override="chromium",  # 登录二维码固定 chromium 无头，且不复用账号 profile
            )
            page = await context.new_page()

            # ✅ 使用 SessionManager 存储会话（内存 + Redis）
            tencent_session_manager.create_session(session_id, {
                "playwright": playwright,
                "browser": browser,
                "context": context,
                "page": page
            })

            # 访问视频号平台
            login_url = "https://channels.weixin.qq.com/login.html"
            try:
                await page.goto(login_url, timeout=60000, wait_until="domcontentloaded")
            except Exception as _goto_err:
                # 页面加载中可能 ERR_ABORTED（重定向/iframe 资源中断）；页面本身仍可用，
                # 继续找二维码，不要整次生成直接 500。
                if "ERR_ABORTED" not in str(_goto_err):
                    raise
                logger.warning(f"[Tencent] goto aborted, continue: {_goto_err}")

            # 二维码在微信 OAuth iframe 中。goto 命中缓存时很快返回，iframe 常常先显示
            # 「加载失败，点击重试」，不点就永远没有二维码（实测 No QR）。所以轮询等待，
            # 找不到二维码时点一次重试，最多三轮。
            # 2026-08 实测当前页面为 img.js_qrcode_img.web_qrcode_img，实际可见二维码为 160×160。
            # 不使用整页截图，也不以不再成立的 180px 阈值判断。
            img = None
            for _attempt in range(3):
                deadline = asyncio.get_event_loop().time() + 12
                while asyncio.get_event_loop().time() < deadline:
                    for frame in page.frames:
                        try:
                            if "open.weixin.qq.com/connect/qrconnect" not in (frame.url or ""):
                                continue
                            candidates = frame.locator("img.js_qrcode_img.web_qrcode_img")
                            for index in range(await candidates.count()):
                                candidate = candidates.nth(index)
                                if await candidate.is_visible():
                                    img = candidate
                                    break
                            if img is not None:
                                break
                        except Exception:
                            continue
                    if img is not None:
                        break
                    await asyncio.sleep(1)
                if img is not None:
                    break
                clicked = False
                for retry_text in ("加载失败，点击重试", "点击重试"):
                    try:
                        retry_loc = page.get_by_text(retry_text, exact=False)
                        if await retry_loc.count():
                            await retry_loc.first.click(timeout=5000)
                            clicked = True
                            logger.info("[Tencent] QR iframe failed, clicked retry")
                            break
                    except Exception:
                        continue
                if not clicked:
                    await asyncio.sleep(2)

            if img is None:
                raise RuntimeError("No WeChat Channels QR code image found")

            # 将已精确定位的二维码元素转为 data URL。微信的 img src 是相对
            # /connect/qrcode/... 路径；元素截图可避免前端跨域/相对路径问题。
            png = await _capture_qr_png(page, img)
            import base64
            b64 = base64.b64encode(png).decode("utf-8")

            logger.info(f"[Tencent] QR code extracted: session={session_id[:8]}")
            return QRCodeData(
                session_id=session_id,
                qr_url=login_url,
                qr_image=f"data:image/png;base64,{b64}",
                expires_in=300
            )

        except Exception as e:
            await self.cleanup_session(session_id)
            logger.error(f"[Tencent] QR generation failed: {e}")
            raise

    async def poll_status(self, session_id: str) -> LoginResult:
        """
        轮询视频号登录状态

        判断标准:
        - 关键Cookie存在 (session_key, ticket, wxuin, uin, finder_username等)
        """
        # ✅ 使用 SessionManager 获取会话（内存优先，Redis 兜底）
        session = tencent_session_manager.get_session(session_id)
        if not session:
            return LoginResult(status=LoginStatus.EXPIRED, message="Session expired")

        page = session["page"]
        context = session["context"]

        try:
            from .tencent_selection import account_choices
            choices = await account_choices(page)
            if choices:
                session['login_scan_reported'] = True
                return LoginResult(status=LoginStatus.RISK_CONTROL, message="请选择要登录的视频号",
                                   verification={"stage": "account_selection", "accounts": choices})
            cookies_list = await context.cookies()

            # 检查关键Cookie
            if any(c["name"] in ["session_key", "ticket", "ticket_id", "wxuin", "uin", "finder_username"] for c in cookies_list):
                if not session.get("login_scan_reported"):
                    session["login_scan_reported"] = True
                    return LoginResult(status=LoginStatus.SCANNED, message="已扫码，正在同步账号")
                # Scan cookies identify the WeChat session, not the selected
                # Channels account. Keep the user's selection page intact.
                user_info = await self._extract_user_info(page, cookies_list)
                selected_id = str(user_info.user_id or "").strip()
                if not selected_id or selected_id.isdigit():
                    return LoginResult(status=LoginStatus.SCANNED, message="已扫码，正在读取视频号账号信息")

                # Selection may issue new cookies; persist the selected session.
                cookies_list = await context.cookies()
                cookies_dict = {c["name"]: c["value"] for c in cookies_list}

                try:
                    full_state = await context.storage_state()
                except Exception as e:
                    logger.error(f"[Tencent] storage_state failed: {e}")
                    full_state = None

                # The worker publishes the result before cleaning up the browser.

                logger.info(f"[Tencent] Login confirmed: finder_username={user_info.user_id}")

                return LoginResult(
                    status=LoginStatus.CONFIRMED,
                    message="Login successful",
                    cookies=cookies_dict,
                    user_info=user_info,
                    full_state=full_state
                )

            # 风控/人工验证码：会话保持，提示用户手动完成验证
            try:
                risk_msg = await risk_control_detected(page, "tencent")
            except Exception:
                risk_msg = None
            if risk_msg:
                logger.warning(f"[Tencent] Risk control detected: {risk_msg}")
                return LoginResult(status=LoginStatus.RISK_CONTROL, message=risk_msg)

            if session.get("login_scan_reported") or await scan_confirmation_visible(page):
                session["login_scan_reported"] = True
                return LoginResult(status=LoginStatus.SCANNED, message="已扫码，请在手机上确认登录")

            return LoginResult(status=LoginStatus.WAITING, message="Waiting for scan")

        except Exception as e:
            logger.error(f"[Tencent] Poll failed: {e}")
            return LoginResult(status=LoginStatus.FAILED, message=str(e))

    async def cleanup_session(self, session_id: str):
        """清理Playwright会话"""
        # ✅ 使用 SessionManager 移除会话（内存 + Redis）
        session = tencent_session_manager.remove_session(session_id)
        if not session:
            return

        try:
            # ✅ 安全关闭 browser（检查是否为 None）
            browser = session.get("browser")
            if browser:
                await browser.close()
                logger.debug(f"[Tencent] Browser closed for session {session_id}")

            # ✅ 安全停止 playwright（检查是否为 None）
            playwright = session.get("playwright")
            if playwright:
                await playwright.stop()
                logger.debug(f"[Tencent] Playwright stopped for session {session_id}")
        except Exception as e:
            logger.warning(f"[Tencent] Cleanup failed: {e}")

    async def sms_action(self, session_id, action, code=None, account_choice=None):
        if action != 'select_account':
            raise ValueError('请选择要登录的视频号')
        session = tencent_session_manager.get_session(session_id)
        if not session:
            raise ValueError('登录会话已过期，请重新扫码')
        from .tencent_selection import select_account
        await select_account(session['page'], account_choice)
        return {"success": True, "message": "已选择视频号，正在同步账号"}

    async def supports_api_login(self) -> bool:
        return False  # 需要Playwright

    # ========== Helper Methods ==========

    async def _extract_user_info(self, page: Page, cookies_list: list) -> UserInfo:
        """从页面提取用户信息（参考fetch_user_info_service的逻辑）"""
        try:
            # 等待页面完全加载
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=1000)
            except Exception:
                pass
            user_info = UserInfo()

            # The platform may hide the finder ID in its dashboard DOM. Read
            # the selected identity through the existing browser session.
            try:
                response = await page.context.request.get(
                    "https://channels.weixin.qq.com/cgi-bin/mmfinderassistant-bin/auth/auth_data",
                    headers={"Referer": "https://channels.weixin.qq.com/"},
                    timeout=2500,
                )
                payload = await response.json()
                if isinstance(payload, dict) and payload.get("ret") == 0:
                    selected = (payload.get("data") or {}).get("finderUser") or {}
                    selected_id = selected.get("username") or selected.get("finderUsername")
                    if isinstance(selected_id, str) and selected_id.strip() and not selected_id.isdigit():
                        return UserInfo(user_id=selected_id.strip(), name=selected.get("nickname") or selected_id.strip(),
                                        avatar=selected.get("headImgUrl") or "", extra={"finder_username": selected_id.strip()})
            except Exception:
                pass  # Pending selection and older platform versions use DOM fallback.

            # 调试：记录当前页面URL
            logger.info(f"[Tencent] Current page URL: {page.url}")

            # ⚠️ 方法1: 优先从DOM元素提取真正的finder_username（最可靠！）
            # selectors: ['xpath=//span[@id="finder-uid-copy"]', '.finder-uniq-id-wrap span', '#finder-uid-copy']
            try:
                for selector in ['xpath=//span[@id="finder-uid-copy"]', '.finder-uniq-id-wrap span', '#finder-uid-copy']:
                    try:
                        logger.debug(f"[Tencent] Trying selector: {selector}")
                        elem = await page.query_selector(selector)
                        if elem:
                            user_id_text = await elem.evaluate("el => (el.getAttribute('data-clipboard-text') || el.textContent || '').trim()")
                            logger.info(f"[Tencent] Found DOM element text: {user_id_text}")
                            if user_id_text and user_id_text.strip():
                                user_info.user_id = user_id_text.strip()
                                user_info.extra = {"finder_username": user_id_text.strip()}
                                logger.info(f"[Tencent] Extracted user_id from DOM: {user_info.user_id}")
                                break
                    except Exception as e:
                        logger.debug(f"[Tencent] Selector {selector} failed: {e}")
                        continue
            except Exception as e:
                logger.warning(f"[Tencent] DOM extraction failed: {e}")

            # 方法2: 从JS全局变量提取（补全 name/avatar；user_id 仅在缺失时使用，避免覆盖 DOM 提取的 finder-uid）
            try:
                js_info = await page.evaluate("""() => {
                    if (window.__INITIAL_STATE__?.userInfo) return window.__INITIAL_STATE__.userInfo;
                    if (window.userInfo) return window.userInfo;
                    if (window.__NEXT_DATA__?.props?.pageProps?.user) return window.__NEXT_DATA__.props.pageProps.user;
                    return null;
                }""")

                if js_info and isinstance(js_info, dict):
                    if not user_info.user_id:
                        finder_username = js_info.get("finderUsername", js_info.get("finderId", ""))
                        if finder_username:
                            user_info.user_id = finder_username
                            user_info.extra = {"finder_username": finder_username}
                            logger.info(f"[Tencent] Fallback to JS finderUsername: {user_info.user_id}")

                    if not user_info.name:
                        user_info.name = js_info.get("name", js_info.get("nickname", js_info.get("nickName", "")))
                    if not user_info.avatar:
                        user_info.avatar = js_info.get("headImgUrl", js_info.get("avatar", ""))
            except Exception as e:
                logger.warning(f"[Tencent] JS user info failed: {e}")

            # 方法2.5: 从DOM提取昵称/头像（JS 取不到时常见）
            if not user_info.name:
                for selector in [".finder-nickname", ".nickname", ".name", "span[class*='nickname']", "div[class*='nickname']"]:
                    try:
                        h = await page.query_selector(selector)
                        if h:
                            text = (await h.inner_text()) or ""
                            text = text.strip()
                            if text:
                                user_info.name = text.split("\n")[0].strip()
                                break
                    except Exception:
                        continue

            # 方法2.6: 再兜底一次（避免 .name 命中无关元素）
            if not user_info.name:
                try:
                    candidate = await page.evaluate(
                        """() => {
                          const sels = [
                            '.finder-nickname',
                            '.finder-username',
                            '[data-testid*=\"nickname\"]',
                            'header [class*=\"nickname\"]',
                            'header [class*=\"name\"]',
                          ];
                          for (const sel of sels) {
                            const el = document.querySelector(sel);
                            if (!el) continue;
                            const t = (el.textContent || '').trim();
                            if (t && t.length >= 2 && t.length <= 64) return t.split('\\n')[0].trim();
                          }
                          const title = (document.title || '').trim();
                          if (title && !title.includes('视频号') && title.length <= 64) return title;
                          return '';
                        }"""
                    )
                    if isinstance(candidate, str) and candidate.strip():
                        user_info.name = candidate.strip()
                except Exception:
                    pass

            if not user_info.avatar:
                for selector in [".finder-avatar img", ".avatar img", "img[src*='head']", "img[class*='avatar']"]:
                    try:
                        img = await page.query_selector(selector)
                        if img:
                            src = await img.get_attribute("src")
                            if src and src.strip():
                                user_info.avatar = src.strip()
                                break
                    except Exception:
                        continue

            if not user_info.avatar:
                try:
                    candidate = await page.evaluate(
                        """() => {
                          const imgs = Array.from(document.images || []);
                          for (const img of imgs) {
                            const src = (img.currentSrc || img.src || '').trim();
                            if (!src) continue;
                            if (src.startsWith('data:')) continue;
                            const alt = (img.alt || '').trim();
                            const cls = (img.className || '').toString();
                            if (/avatar|head|portrait|finder/i.test(src) || /头像|avatar|head/i.test(alt) || /avatar|head/i.test(cls)) {
                              return src;
                            }
                          }
                          return '';
                        }"""
                    )
                    if isinstance(candidate, str) and candidate.strip():
                        user_info.avatar = candidate.strip()
                except Exception:
                    pass

            # 方法3: 从Cookie提取（最后兜底，注意这些是数字ID不是真正的finder_username）
            if not user_info.user_id:
                for c in cookies_list:
                    if c["name"] == "finder_username":
                        user_info.user_id = c["value"]
                        user_info.extra = {"finder_username": c["value"]}
                        logger.warning(f"[Tencent] Fallback to cookie (may be numeric ID): {user_info.user_id}")
                        break

            # 兜底：若昵称仍为空且 user_id 可用，至少不要返回 None
            if not user_info.name and user_info.user_id:
                user_info.name = str(user_info.user_id)

            logger.info(f"[Tencent] Final extracted user_info: user_id={user_info.user_id}, name={user_info.name}")
            return user_info

        except Exception as e:
            logger.error(f"[Tencent] Extract user info failed: {e}")
            return UserInfo()
