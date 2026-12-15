"""User-driven SMS login through official browser pages; no HTTP login emulation."""
import asyncio
import re
import uuid
from urllib.parse import urlsplit

from utils.automation_provider import async_playwright
from myUtils.automation_context_factory import create_context_with_policy
from .base import PlatformAdapter, QRCodeData, LoginResult, LoginStatus, UserInfo, risk_control_detected

PHONE_LOGIN_URLS = {
    "douyin": "https://creator.douyin.com/",
    "kuaishou": "https://cp.kuaishou.com/profile",
    "xiaohongshu": "https://creator.xiaohongshu.com/login",
    "bilibili": "https://passport.bilibili.com/login",
}
AUTH_COOKIES = {
    "douyin": {"sessionid", "sessionid_ss"},
    "kuaishou": {"kuaishou.server.web_st"},
    "xiaohongshu": {"web_session", "customer-sso-sid"},
    "bilibili": {"SESSDATA"},
}


async def visible_one(locator):
    found = []
    for index in range(await locator.count()):
        item = locator.nth(index)
        if await item.is_visible():
            found.append(item)
    if len(found) != 1:
        raise ValueError("未找到唯一的短信登录控件，请检查平台登录页")
    return found[0]


class PhoneLoginAdapter(PlatformAdapter):
    def __init__(self, platform, config=None):
        super().__init__(config)
        if platform not in PHONE_LOGIN_URLS:
            raise ValueError("当前平台没有可用的手机号短信登录入口")
        self.platform_name = platform
        self.session_id = None
        self.page = self.context = self.browser = self.playwright = None
        self.sent = False
        self.resend_at = 0
        self.masked_phone = ""
        self.last_sms_error = ""
        self.identity_refresh_at = 0
        self.selected_account = None

    async def get_qrcode(self):
        raise NotImplementedError("此会话使用短信登录")

    async def start(self, phone):
        if not re.fullmatch(r"1[0-9]{10}", phone):
            raise ValueError("请输入有效的中国大陆手机号")
        self.session_id = str(uuid.uuid4())
        self.masked_phone = phone[:3] + "****" + phone[-4:]
        try:
            self.playwright = await async_playwright().start()
            self.browser, self.context, _, _ = await create_context_with_policy(
                self.playwright, platform=self.platform_name,
                account_id=self.config.get("account_id"), headless=self.config.get("headless", True),
                # 短信登录走账号持久化 profile。降权启动已经覆盖这条路径
                # （launch_sandbox.prepare_chromium_launch 会先 chown profile、再用
                # setpriv 降到普通用户），沙箱可以保持开启；沙箱不可用的环境
                # 仍由该模块统一退回一份 --no-sandbox。
                base_context_opts={"viewport": {"width": 1280, "height": 800}},
            )
            self.page = await self.context.new_page()
            if not self.config.get("headless", True):
                await self.page.bring_to_front()
            self.page.on("response", self._observe_sms_response)
            await self.page.goto(PHONE_LOGIN_URLS[self.platform_name], wait_until="domcontentloaded", timeout=60000)
            if self.platform_name == "douyin" and self.config.get("login_role") == "mcn":
                await (await visible_one(self.page.get_by_text("我是MCN机构", exact=True))).click(timeout=10000)
            if self.platform_name == "kuaishou":
                await self.page.get_by_text("立即登录", exact=True).wait_for(state="visible", timeout=20000)
                await (await visible_one(self.page.get_by_text("立即登录", exact=True))).click(timeout=10000)
            # 切到「验证码登录」：必须点父容器（带高亮类的那层），
            # 点文字 SPAN 不会触发 React 切换，页面会停在扫码模式。
            await self._click_sms_tab()
            await self.page.wait_for_timeout(600)
            await self.page.locator('input[placeholder*="手机"]').first.wait_for(state="visible", timeout=20000)
            field = await visible_one(self.page.get_by_placeholder(re.compile(r"手机号|登录手机")))
            await field.fill(phone, timeout=5000)
            # Consent applies only to the single login agreement checkbox.
            agreements = self.page.locator('input[type="checkbox"]')
            if await agreements.count() == 1 and await agreements.is_visible() and not await agreements.is_checked():
                await agreements.check(timeout=3000)
            return QRCodeData(self.session_id, PHONE_LOGIN_URLS[self.platform_name], "", 600)
        except Exception:
            await self.cleanup_session(self.session_id)
            raise

    async def _identity_verification(self):
        if self.platform_name != "douyin":
            return False
        headings = self.page.get_by_text(re.compile(r"^(身份验证|使用原设备扫码|手机刷脸验证)$"))
        return any([await headings.nth(i).is_visible() for i in range(await headings.count())])

    async def _refresh_identity_qr(self):
        if not await self._identity_verification():
            raise ValueError("当前没有待完成的身份验证")
        heading = self.page.get_by_text("身份验证", exact=True)
        if await heading.count() and await heading.first.is_visible():
            entry = await visible_one(self.page.get_by_text("使用原设备扫码", exact=True))
            await entry.click(timeout=5000)
            return
        refreshers = self.page.get_by_text(re.compile(r"^(刷新二维码|点击刷新|点击刷新二维码|刷新|重新获取二维码)$"))
        for i in range(await refreshers.count()):
            button = refreshers.nth(i)
            if await button.is_visible():
                await self._click_element(button, timeout=5000)
                return
        # A valid QR does not need a new login session.

    async def _account_choices(self):
        if self.platform_name != "douyin" or await self._identity_verification():
            return []
        prompt = self.page.get_by_text(re.compile("所有关联账号.*请选择登录"))
        if not await prompt.count() or not await prompt.first.is_visible():
            return []
        choices = []
        labels = self.page.get_by_text(re.compile(r"^抖音号[：:]\s*[0-9]+$"))
        for i in range(await labels.count()):
            label = labels.nth(i)
            if not await label.is_visible():
                continue
            account_id = re.search(r"[0-9]+", await label.inner_text()).group()
            row = label.locator("xpath=ancestor::*[.//img][1]")
            lines = (await row.inner_text()).splitlines()
            name = next((line.strip() for line in lines if line.strip() and not re.match(r"抖音号[：:]", line.strip())), account_id)
            avatar = await row.locator("img").first.get_attribute("src")
            choices.append({"account_id": account_id, "name": name, "avatar": avatar or ""})
        return choices

    async def _secondary_verification(self):
        if self.platform_name != "kuaishou":
            return None
        for frame in getattr(self.page, "frames", [self.page]):
            headings = frame.get_by_text("手机号码验证", exact=True)
            for i in range(await headings.count()):
                heading = headings.nth(i)
                if await heading.is_visible():
                    return heading.locator("xpath=ancestor::*[.//input][1]")
        return None

    async def _click_element(self, locator, *, timeout: int = 5000) -> bool:
        """用完整鼠标事件序列点击元素，确保 React onClick 能收到。

        实测（2026-11-22）：抖音登录页的 tab/按钮对 element.click()（合成 click）
        不响应——点了之后 tab 样式不变、扫码轮询 check_qrconnect 不停，
        说明 React 的 onClick 没被触发。必须走真实指针序列。

        顺序：hover → mouse.down → mouse.up（Playwright 的 click 原理相同，
        但这里显式拆开，并在失败时用 JS 派发 PointerEvent 兜底）。
        """
        try:
            await locator.scroll_into_view_if_needed(timeout=timeout)
        except Exception:
            pass

        try:
            box = await locator.bounding_box()
        except Exception:
            box = None
        if not box or box["width"] <= 0 or box["height"] <= 0:
            # 拿不到可见框，退回普通 click
            try:
                await locator.click(timeout=timeout)
                return True
            except Exception:
                return False

        cx = box["x"] + box["width"] / 2
        cy = box["y"] + box["height"] / 2
        page = self.page

        try:
            await page.mouse.move(cx, cy)
            await asyncio.sleep(0.08)
            await page.mouse.down()
            await asyncio.sleep(0.06)
            await page.mouse.up()
            return True
        except Exception:
            pass

        # 兜底：JS 派发完整 PointerEvent 序列（React 17+ 监听 pointerdown/pointerup）
        try:
            handle = await locator.element_handle()
            await page.evaluate(
                """(el) => {
                    const r = el.getBoundingClientRect();
                    const opts = {bubbles: true, cancelable: true, composed: true,
                                  clientX: r.x + r.width/2, clientY: r.y + r.height/2,
                                  pointerId: 1, pointerType: 'mouse', isPrimary: true,
                                  button: 0, buttons: 1};
                    el.dispatchEvent(new PointerEvent('pointerdown', opts));
                    el.dispatchEvent(new MouseEvent('mousedown', opts));
                    el.dispatchEvent(new PointerEvent('pointerup', {...opts, buttons: 0}));
                    el.dispatchEvent(new MouseEvent('mouseup', {...opts, buttons: 0}));
                    el.dispatchEvent(new MouseEvent('click', {...opts, buttons: 0}));
                }""",
                handle,
            )
            return True
        except Exception:
            return False

    async def _sms_mode_active(self) -> bool:
        """判断页面是否真的处于「验证码登录」模式。

        依据：短信按钮存在且可交互；扫码轮询接口不是唯一活动。
        更实用的判据：短信 tab 有激活样式差异（下划线/加粗/高亮色），
        或页面出现「请输入验证码」输入框且可聚焦。
        """
        try:
            flags = await self.page.evaluate("""() => {
              const vis = e => !!(e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
              const tabs = [];
              for (const e of document.querySelectorAll('*')) {
                const t = (e.textContent||'').trim();
                if ((t === '扫码登录' || t === '验证码登录') && e.children.length === 0 && vis(e)) {
                  const s = getComputedStyle(e);
                  const parent = e.parentElement ? getComputedStyle(e.parentElement) : null;
                  tabs.push({text: t, color: s.color, weight: s.fontWeight,
                             parentColor: parent ? parent.color : null,
                             parentBorder: parent ? parent.borderBottomColor : null});
                }
              }
              return tabs;
            }""")
            if not isinstance(flags, list) or len(flags) < 2:
                return False
            scan = next((t for t in flags if t["text"] == "扫码登录"), None)
            sms = next((t for t in flags if t["text"] == "验证码登录"), None)
            if not scan or not sms:
                return False
            # 任一维度出现差异即视为切换成功
            return any(scan.get(k) != sms.get(k)
                       for k in ("color", "weight", "parentColor", "parentBorder"))
        except Exception:
            return False

    async def _click_sms_tab(self) -> bool:
        """点击「验证码登录」tab。

        实测（2026-11-22）三个 tab 的 SPAN 自身矩形不同，但父容器是同一个宽框：
            扫码登录   x=657  w=64  → 中心 689
            验证码登录 x=962  w=80  → 中心 1002
            密码登录   x=1074 w=64  → 中心 1106
        之前若用「父容器中心」，验证码/密码会算出同一坐标 (1050,314)，
        点击永远落在重叠区，tab 从不切换。
        这里一律用 SPAN 自身 bounding_box 的中心。
        """
        locator = self.page.get_by_text("验证码登录", exact=True)
        try:
            count = await locator.count()
        except Exception:
            return False

        for idx in range(min(count, 4)):
            el = locator.nth(idx)
            try:
                if not await el.is_visible():
                    continue
                box = await el.bounding_box()
            except Exception:
                continue
            if not box or box["width"] < 5:
                continue

            cx = box["x"] + box["width"] / 2
            cy = box["y"] + box["height"] / 2
            for _ in range(2):
                try:
                    await self.page.mouse.move(cx, cy)
                    await asyncio.sleep(0.12)
                    await self.page.mouse.down()
                    await asyncio.sleep(0.09)
                    await self.page.mouse.up()
                except Exception:
                    pass
                await asyncio.sleep(0.9)

                # 校验：验证码表单是否成为可见主表单
                try:
                    ok = await self.page.evaluate("""() => {
                      const vis = e => !!(e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
                      // 1) 验证码 tab 的父容器是否多出高亮类
                      let scanCls = '', smsCls = '';
                      for (const e of document.querySelectorAll('*')) {
                        const t = (e.textContent||'').trim();
                        if (e.children.length !== 0 || !vis(e)) continue;
                        if (t === '扫码登录') scanCls = e.parentElement ? (e.parentElement.className||'').toString().trim() : '';
                        if (t === '验证码登录') smsCls = e.parentElement ? (e.parentElement.className||'').toString().trim() : '';
                      }
                      if (scanCls && smsCls && smsCls.split(' ').length > scanCls.split(' ').length) return true;
                      // 2) 扫码区是否已隐藏（验证码模式下扫码说明会消失）
                      const body = document.body.innerText || '';
                      if (!body.includes('打开「抖音APP」') && !body.includes('如何扫码')) return true;
                      return false;
                    }""")
                    if ok:
                        return True
                except Exception:
                    pass
        return False


    async def _body_text(self) -> str:
        """安全读取页面正文（逐 frame 容错）。

        Prism-sms 版只给 _code_target 的遍历加了容错，但 verification_state /
        poll_status 里仍是 `await self.page.locator("body").inner_text()`：
        页面导航或 frame 重渲染时会抛 "Frame was detached"，接口 500，
        前端就永远拿不到短信验证状态（表现为「点了获取验证码没反应」）。
        """
        chunks = []
        for frame in getattr(self.page, "frames", [self.page]):
            try:
                chunks.append(await frame.locator("body").inner_text())
            except Exception:
                continue
        if not chunks:
            try:
                chunks.append(await self.page.locator("body").inner_text())
            except Exception:
                pass
        return "\n".join(chunks)

    async def _click_douyin_send(self, control):
        """Validate the actual button before sending; never retry an ambiguous click."""
        button = control.locator("xpath=ancestor-or-self::*[self::button or @role='button'][1]")
        if await button.count() == 1:
            control = button
        if not await control.is_enabled() or await control.get_attribute("aria-disabled") == "true":
            raise ValueError("抖音发送按钮尚不可用，请检查手机号和浏览器内的验证提示。")
        try:
            # Trial performs actionability checks without dispatching a click.
            await control.click(trial=True, timeout=3000)
        except Exception as exc:
            if type(exc).__name__ != "TimeoutError":
                raise
            if not await self._click_visible_douyin_target(control):
                raise ValueError("未点击发送：抖音按钮被遮挡或暂不可点击，请查看 Docker 桌面。") from None
            return
        try:
            await control.click(timeout=3000, no_wait_after=True)
        except Exception as exc:
            if type(exc).__name__ != "TimeoutError":
                raise
            # A click can race with renderer changes; never fire a second one.
            await self._refresh_send_state()
            if not self.sent:
                raise ValueError("抖音发送点击未返回确认，不会自动重试；请查看 Docker 桌面。") from None

    async def _click_visible_douyin_target(self, control):
        """Fallback after a no-click trial: require an unobstructed, stable top-frame hit."""
        hit_box = """e => {
            const w = e.ownerDocument.defaultView;
            if (!w || w !== w.top || e.closest('[inert], [aria-disabled="true"], :disabled')) return null;
            const r = e.getBoundingClientRect(), style = w.getComputedStyle(e);
            const x = r.x + r.width / 2, y = r.y + r.height / 2;
            if (r.width <= 0 || r.height <= 0 || style.visibility !== 'visible' ||
                style.pointerEvents === 'none' || x < 0 || y < 0 || x >= w.innerWidth || y >= w.innerHeight) return null;
            const hit = e.ownerDocument.elementFromPoint(x, y);
            return hit && e.contains(hit) ? [x, y] : null;
        }"""
        try:
            await control.evaluate(
                "e => e.scrollIntoView({block:'center',inline:'center',behavior:'instant'})", timeout=1500)
            first = await control.evaluate(hit_box, timeout=1500)
            if first is None:
                return False
            await asyncio.sleep(0.08)
            last = await control.evaluate(hit_box, timeout=1500)
            if last is None or any(abs(a - b) > 1 for a, b in zip(first, last)):
                return False
        except Exception:
            return False
        # CDP can accept the mouse command without delivering any event to the
        # renderer (for example, when browser chrome has captured the input).
        # Observe one trusted click on this exact control, not on the whole page.
        receipt = await control.evaluate_handle("""e => {
            let clicked = false;
            const observe = event => {
                if (event.isTrusted && e.contains(event.target)) clicked = true;
            };
            e.addEventListener('click', observe, true);
            return {seen: () => clicked,
                    clear: () => e.removeEventListener('click', observe, true)};
        }""", timeout=1500)
        try:
            await self.page.mouse.click(*last)
            if not await receipt.evaluate("r => r.seen()"):
                raise ValueError("抖音页面没有收到发送按钮的点击；未重试，请检查 Docker 浏览器是否有弹窗。")
        except ValueError:
            raise
        except Exception:
            raise ValueError("无法确认抖音页面收到点击，未自动重试。") from None
        finally:
            try:
                await receipt.evaluate("r => r.clear()")
            except Exception:
                pass
            finally:
                await receipt.dispose()
        return True

    async def _send_control(self):
        controls = []
        for frame in getattr(self.page, "frames", [self.page]):
            matches = frame.get_by_text(re.compile(r"^(获取验证码|发送验证码|重新发送|重新获取|重新发送验证码)$"))
            try:
                for i in range(await matches.count()):
                    control = matches.nth(i)
                    if await control.is_visible():
                        controls.append(control)
            except Exception:
                continue  # 子 iframe 在轮询/导航期间可能 detach，跳过不让短信发送 502
        if len(controls) != 1:
            raise ValueError("未找到唯一的短信发送控件，请检查平台登录页")
        return controls[0]

    async def _code_target(self):
        """Use the same visible field for stage detection and submission.

        Placeholder matching follows douyin_sms and test_phone_login_flow;
        one-time-code follows platforms/publish_verification.py. Never choose
        an arbitrary input (phone/password/captcha) or a hidden background form.
        """
        secondary = await self._secondary_verification()
        scopes = [secondary] if secondary is not None else getattr(self.page, "frames", [self.page])
        targets = []
        for scope in scopes:
            fields = scope.locator('input[placeholder*="验证码"], input[autocomplete="one-time-code"]')
            try:
                for i in range(await fields.count()):
                    field = fields.nth(i)
                    if await field.is_visible() and await field.is_enabled():
                        targets.append((scope, field, secondary is not None))
            except Exception:  # patchright or playwright, depending on runtime
                # A frame navigating away after submit (e.g. into the logged-in
                # page) has no code field; skip it instead of failing the poll.
                continue
        if len(targets) != 1:
            return None
        return targets[0]

    async def _observe_sms_response(self, response):
        if self.platform_name != "kuaishou" or urlsplit(response.url).path != "/pass/kuaishou/sms/requestMobileCode":
            return
        try:
            data = await response.json()
            if data.get("result") in (0, 1):
                self.sent = True
                self.resend_at = asyncio.get_running_loop().time() + 60
                self.last_sms_error = ""
            elif data.get("result") == 400002:
                self.sent = False
                self.resend_at = 0
                self.last_sms_error = "快手要求滑块验证，短信尚未发出。请在下方验证画面中完成验证。"
            elif data.get("result") is not None:
                self.sent = False
                self.resend_at = 0
                self.last_sms_error = "平台拒绝发送短信验证码，请检查手机号及平台提示。"
        except Exception:
            pass

    async def _refresh_send_state(self):
        chunks = []
        for frame in getattr(self.page, "frames", [self.page]):
            try:
                chunks.append(await frame.locator("body").inner_text(timeout=700))
            except Exception:
                continue  # frame 已 detach：跳过，不让接口 500
        text = "\n".join(chunks)
        countdown = re.search(r"(\d+)\s*(?:秒|s)\s*(?:后.*?(?:发送|获取|重发)|[)）]?$)", text, re.I | re.M)
        if self.platform_name == "douyin":
            countdown = re.search(r"(\d+)\s*(?:秒|s)\s*后\s*(?:重新发送|重新获取|重发)", text, re.I)
            sent_notice = bool(re.search(r"(?:短信|验证码)已发送(?:至|到)", text))
            if sent_notice and not self.last_sms_error:
                self.sent = True
        if countdown and not self.last_sms_error:
            self.sent = True
            self.resend_at = asyncio.get_running_loop().time() + int(countdown.group(1))
            self.last_sms_error = ""

    async def sms_action(self, session_id, action, code=None, account_choice=None):
        if session_id != self.session_id or not self.page:
            raise ValueError("短信登录会话已过期")
        if action == "identity_qr":
            await self._refresh_identity_qr()
            return {"success": True, "message": "已更新原设备扫码验证"}
        if action == "select_account":
            choices = await self._account_choices()
            if not account_choice or account_choice not in {item["account_id"] for item in choices}:
                raise ValueError("账号选择已失效，请重新获取当前账号列表")
            label = await visible_one(self.page.get_by_text(re.compile(r"^抖音号[：:]\s*" + re.escape(account_choice) + r"$")))
            await label.locator("xpath=ancestor::*[.//img][1]").click(timeout=5000)
            self.selected_account = next(item for item in choices if item["account_id"] == account_choice)
            return {"success": True, "message": "已选择账号，正在确认登录结果"}
        if action in ("request", "resend"):
            now = asyncio.get_running_loop().time()
            if self.sent and now < self.resend_at:
                raise ValueError("请等待倒计时结束后重新发送")
            control = await self._send_control()
            if not await control.is_enabled():
                raise ValueError("平台暂时不允许发送验证码，请检查手机号或验证提示")
            self.last_sms_error = ""
            self.sent = False
            self.resend_at = 0
            if self.platform_name == "kuaishou" and urlsplit(self.page.url).hostname not in (None, ""):
                try:
                    async with self.page.expect_response(lambda response: urlsplit(response.url).path == "/pass/kuaishou/sms/requestMobileCode", timeout=15000) as pending:
                        await self._click_element(control, timeout=5000)
                    await self._observe_sms_response(await pending.value)
                except ValueError:
                    raise
                except Exception:
                    await self._refresh_send_state()
            elif self.platform_name == "douyin":
                # A real browser click and one attempt only; do not report success
                # until the platform visibly starts its SMS resend timer.
                await self._click_douyin_send(control)
                for _ in range(16):
                    await self._refresh_send_state()
                    if self.sent or self.last_sms_error:
                        break
                    await asyncio.sleep(0.25)
            else:
                await self._click_element(control, timeout=5000)
                await self.page.wait_for_timeout(500)
                await self._refresh_send_state()
            if self.last_sms_error:
                raise ValueError(self.last_sms_error)
            if not self.sent:
                raise ValueError("短信尚未确认发送，请查看下方验证画面。")
            return {"success": True, "message": "平台已确认发送短信验证码，请查看手机短信"}
        if action != "submit" or not re.fullmatch(r"[0-9]{4,8}", code or ""):
            raise ValueError("请输入 4–8 位数字验证码")
        target = await self._code_target()
        if self.last_sms_error or (not self.sent and (target is None or (self.platform_name == "douyin" and not target[2]))):
            raise ValueError("请先获取验证码")
        if target is None:
            raise ValueError("未找到唯一的短信验证码输入框，请检查平台登录页")
        scope, field, secondary = target
        # The code's own wrapper can contain the SEND button. Ascend to the
        # submit label, rather than stopping at that smaller wrapper.
        labels = ("确定", "验证", "提交", "下一步") if secondary else ("登录",)
        predicate = " or ".join(f"translate(normalize-space(.), ' ', '')='{label}'" for label in labels)
        scope = field.locator(f"xpath=ancestor::*[.//*[{predicate}]][1]")
        await field.fill(code, timeout=3000)
        # Labels are often padded (Xiaohongshu renders " 登 录 "); anchor around the whitespace.
        label = re.compile(r"^\s*(?:" + "|".join(r"\s*".join(label) for label in labels) + r")\s*$")
        button = await visible_one(scope.get_by_text(label))
        if self.platform_name == "douyin":
            actionable = button.locator("xpath=ancestor-or-self::*[self::button or @role='button'][1]")
            if await actionable.count() == 1:
                button = actionable
            if await field.input_value(timeout=3000) != code:
                raise ValueError("验证码未填入原登录窗口，请检查输入框")
            try:
                # Trial waits for the framework to enable the button; no click is dispatched.
                await button.click(trial=True, timeout=5000)
            except Exception:
                raise ValueError("抖音验证按钮暂不可用，请检查原登录窗口") from None
            try:
                await button.click(timeout=5000, no_wait_after=True)
            except Exception:
                # Once attempted, a timeout is ambiguous. Never dispatch a second click.
                raise ValueError("抖音未返回提交确认，请查看原登录窗口；未自动重试") from None
        else:
            if not await button.is_enabled():
                raise ValueError("登录按钮不可用，请检查验证码和用户协议")
            if not await self._click_element(button, timeout=5000):
                raise ValueError("未能点到登录按钮，请检查原登录窗口")
        return {"success": True, "message": "验证码已提交，正在等待平台登录结果"}

    async def verification_state(self):
        if await self._identity_verification():
            return {"stage": "platform_verification", "phone": self.masked_phone, "resend_after": 0, "error": "", "message": "请使用原设备扫码或手机刷脸完成身份验证"}
        choices = await self._account_choices()
        if choices:
            return {"stage": "account_selection", "phone": self.masked_phone, "resend_after": 0, "error": "", "accounts": choices}
        await self._refresh_send_state()
        text = await self._body_text()
        error = self.last_sms_error or next((line.strip() for line in text.splitlines() if re.search(r"验证码.*(?:错误|不正确|过期|失效)|验证失败|操作频繁|手机号.*(?:错误|不正确)", line)), "")
        secondary = await self._secondary_verification()
        target = await self._code_target()
        code_ready = target is not None and not self.last_sms_error and (self.platform_name != "douyin" or self.sent)
        return {"stage": "secondary" if secondary is not None else "code" if code_ready else "choose", "phone": self.masked_phone,
                "resend_after": max(0, int(self.resend_at - asyncio.get_running_loop().time())), "error": error}

    async def poll_status(self, session_id):
        if session_id != self.session_id or not self.page:
            return LoginResult(LoginStatus.EXPIRED, "短信登录会话已过期")
        if await self._identity_verification():
            text = await self._body_text()
            expired = bool(re.search(r"二维码.*(?:失效|过期)|(?:失效|过期).*二维码", text))
            now = asyncio.get_running_loop().time()
            if expired and now - self.identity_refresh_at >= 5:
                self.identity_refresh_at = now
                try:
                    await self._refresh_identity_qr()
                except Exception:
                    return LoginResult(LoginStatus.RISK_CONTROL, "二维码刷新失败，请手动刷新", verification=await self.verification_state())
            return LoginResult(LoginStatus.RISK_CONTROL, "请使用原设备扫码完成身份验证", verification=await self.verification_state())
        choices = await self._account_choices()
        if choices:
            return LoginResult(LoginStatus.RISK_CONTROL, "请选择要登录的抖音账号", verification=await self.verification_state())
        cookies = await self.context.cookies()
        names = {c["name"] for c in cookies if c.get("value")}
        login_inputs = self.page.get_by_placeholder(re.compile(r"手机号|登录手机"))
        login_visible = any([await login_inputs.nth(i).is_visible() for i in range(await login_inputs.count())])
        if AUTH_COOKIES[self.platform_name] & names and not login_visible and "login" not in self.page.url.lower():
            state = await self.context.storage_state()
            if self.platform_name == "douyin":
                from .douyin import DouyinAdapter
                role = self.config.get("login_role", "creator")
                if role == "creator" and any(c["name"] == "oc_login_type" and c["value"] == "LOGIN_ORG" for c in cookies):
                    await self.context.clear_cookies(name="oc_login_type")
                    await self.page.goto("https://creator.douyin.com/creator-micro/home", wait_until="domcontentloaded", timeout=30000)
                    cookies = await self.context.cookies()
                # Passport completion can precede creator profile hydration.
                if "creator.douyin.com" not in self.page.url:
                    await self.page.goto("https://creator.douyin.com/creator-micro/home", wait_until="domcontentloaded", timeout=30000)
                try:
                    await self.page.locator("div[class*='unique_id-'], div[class*='nickname'], div[class*='name-']").first.wait_for(state="visible", timeout=8000)
                except Exception:
                    pass
                user = await DouyinAdapter()._extract_user_info(self.page, cookies)
                if self.selected_account:
                    user.user_id = user.user_id or self.selected_account["account_id"]
                    user.name = user.name or self.selected_account["name"]
                    user.avatar = user.avatar or self.selected_account["avatar"]
                if role == "mcn":
                    user.extra = {**(user.extra or {}), "account_type": "mcn", "profile_pending": not bool(user.name)}
                    user.name = user.name or "抖音MCN账号（资料待补全）"
                else:
                    user.extra = {**(user.extra or {}), "account_type": "creator"}
                state = await self.context.storage_state()
            elif self.platform_name == "kuaishou":
                from .kuaishou import KuaishouAdapter
                user = await KuaishouAdapter()._extract_user_info(self.page, cookies, state)
            elif self.platform_name == "xiaohongshu":
                from .xiaohongshu import XiaohongshuAdapter
                user = await XiaohongshuAdapter()._extract_user_info(self.page, cookies)
            else:
                uid = next((c["value"] for c in cookies if c["name"] == "DedeUserID"), None)
                user = UserInfo(user_id=uid, name=uid)
            return LoginResult(LoginStatus.CONFIRMED, "短信登录成功", {c["name"]: c["value"] for c in cookies}, user, state)
        if await self._secondary_verification() is not None:
            return LoginResult(LoginStatus.RISK_CONTROL,
                               "快手要求二次手机号验证，请在下方画面获取验证码，再在这里输入。",
                               verification=await self.verification_state())
        risk = await risk_control_detected(self.page, self.platform_name)
        return LoginResult(LoginStatus.RISK_CONTROL if risk else LoginStatus.WAITING,
                           risk or "等待短信验证码", verification=await self.verification_state())

    async def cleanup_session(self, session_id):
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
        self.page = self.context = self.browser = self.playwright = None
