# -*- coding: utf-8 -*-
from datetime import datetime

from utils.automation_provider import Playwright, async_playwright, Page
import os
import asyncio

from config.conf import LOCAL_CHROME_PATH
from utils.base_social_media import set_init_script, HEADLESS_FLAG
from myUtils.browser_context import build_context_options, launch_optional_browser
from myUtils.close_guide import try_close_guide
from utils.log import xiaohongshu_logger
import time
# 与 main_refactored 共用同一套上限/校验/精确按钮文案，避免两份实现再次分叉
from uploader.xiaohongshu_uploader.main_refactored import (
    XHS_PUBLISH_BUTTON_TEXT_RE,
    XHS_PUBLISH_MAX_SECONDS,
    XHS_SCHEDULED_BUTTON_TEXT_RE,
    XHS_UPLOAD_MAX_SECONDS,
    XiaohongshuPublishTimeout,
    validate_xhs_meta,
    wait_xhs_video_upload_complete,
)

XHS_TOUR_CONTAINERS = [
    ".semi-modal",
    ".guide-modal",
    "[role='dialog']",
    ".semi-modal-content",
    ".semi-modal-body",
]

XHS_TOUR_BTNS = [
    'button:has-text("我知道了")',
    'button:has-text("知道了")',
    'button:has-text("关闭")',
    '[aria-label="关闭"]',
    '[aria-label="close"]',
]


async def dismiss_xhs_tour(page, max_attempts: int = 6):
    """尝试关闭小红书发布页/创作中心的新手引导弹窗。"""
    for _ in range(max_attempts):
        has_popup = False
        for sel in XHS_TOUR_CONTAINERS:
            loc = page.locator(sel)
            if await loc.count() > 0 and await loc.first.is_visible():
                has_popup = True
                break
        if not has_popup:
            return

        clicked = False
        for btn_sel in XHS_TOUR_BTNS:
            btn = page.locator(btn_sel)
            if await btn.count() > 0 and await btn.first.is_visible():
                try:
                    await btn.first.click()
                    clicked = True
                    await page.wait_for_timeout(300)
                    break
                except Exception:
                    continue
        if not clicked:
            break


XHS_TOUR_CONTAINERS = [
    '[role="dialog"]',
    '[aria-modal="true"]',
    '.modal-wrap',
    '.guide-dialog',
    '.tour-modal',
    '.xh-dialog',
    '.xh-guide',
    '.guide-container',
]

XHS_TOUR_BTNS = [
    'button:has-text("下一步")',
    'button:has-text("知道了")',
    'button:has-text("我知道了")',
    'button:has-text("跳过")',
    'button:has-text("完成")',
    '[aria-label="关闭"]',
]


async def dismiss_xhs_tour(page, max_attempts: int = 6):
    """尝试关闭小红书发布页的新手引导弹窗。"""
    for _ in range(max_attempts):
        has_popup = False
        for sel in XHS_TOUR_CONTAINERS:
            loc = page.locator(sel)
            if await loc.count() > 0 and await loc.first.is_visible():
                has_popup = True
                break
        if not has_popup:
            return

        clicked = False
        for btn_sel in XHS_TOUR_BTNS:
            btn = page.locator(btn_sel)
            if await btn.count() > 0 and await btn.first.is_visible():
                try:
                    await btn.first.click()
                    clicked = True
                    await page.wait_for_timeout(300)
                    break
                except Exception:
                    continue
        if not clicked:
            break


async def cookie_auth(account_file):
    async with async_playwright() as playwright:
        browser = await launch_optional_browser(playwright, platform="xiaohongshu", headless=HEADLESS_FLAG)
        context = await browser.new_context(**build_context_options(storage_state=account_file))
        context = await set_init_script(context)
        # 创建一个新的页面
        page = await context.new_page()
        # 访问指定的 URL
        await page.goto("https://creator.xiaohongshu.com/creator-micro/content/upload")
        try:
            await try_close_guide(page, "xiaohongshu")
        except Exception:
            pass
        try:
            await page.wait_for_url("https://creator.xiaohongshu.com/creator-micro/content/upload", timeout=5000)
        except:
            print("[+] 等待5秒 cookie 失效")
            await context.close()
            await browser.close()
            return False
        # 2024.06.17 抖音创作者中心改版
        if await page.get_by_text('手机号登录').count() or await page.get_by_text('扫码登录').count():
            print("[+] 等待5秒 cookie 失效")
            return False
        else:
            print("[+] cookie 有效")
            return True


async def xiaohongshu_setup(account_file, handle=False):
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            # Todo alert message
            return False
        xiaohongshu_logger.info('[+] cookie文件不存在或已失效，即将自动打开浏览器，请扫码登录，登陆后会自动生成cookie文件')
        await xiaohongshu_cookie_gen(account_file)
    return True


async def xiaohongshu_cookie_gen(account_file):
    async with async_playwright() as playwright:
        options = {
            'headless': HEADLESS_FLAG
        }
        # Make sure to run headed.
        browser = await launch_optional_browser(playwright, platform="xiaohongshu", **options)
        # Setup context however you like.
        context = await browser.new_context(**build_context_options())  # Pass any options
        context = await set_init_script(context)
        # Pause the page, and start recording manually.
        page = await context.new_page()
        await page.goto("https://creator.xiaohongshu.com/")
        await page.pause()
        # 点击调试器的继续，保存cookie
        await context.storage_state(path=account_file)


# ---------------------------------------------------------------------------
# 小红书发布可靠化：绕过本机 fake-IP(TUN) DNS + 只应用账号指纹 UA（不注入指纹 init script）
# 实测（2026-09）：
#   - creator.xiaohongshu.com 若被 TUN(utun6) 用 fake-IP(198.18.x.x) 劫持 DNS，Chromium 直连会被
#     ERR_CONNECTION_REFUSED（curl 通、Chromium 不通）。用 --host-resolver-rules 把域映射到真实
#     公网 IP（DoH 解析）即可直连。
#   - get_init_script(指纹) 注入 canvas/webgl/navigator 伪装会让该域连接被拒，因此只应用指纹 UA。
# ---------------------------------------------------------------------------
def _ip_is_fake(ip: str) -> bool:
    """198.18.0.0/15 是代理 TUN/假地址保留段（RFC 2544 测试网段）。"""
    try:
        import ipaddress
        n = int(ipaddress.ip_address(ip))
        return 198 * 65536 <= n < 200 * 65536
    except Exception:
        return False


def _resolve_public_ip(host: str, timeout: float = 8.0) -> str:
    """用 DoH 解析真实公网 IP，绕过本机被污染的 DNS。"""
    import json as _json
    import urllib.request
    for template in (
        "https://dns.google/resolve?name={}&type=A",
        "https://cloudflare-dns.com/dns-query?name={}&type=A",
    ):
        url = template.format(host)
        req = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = _json.loads(resp.read().decode("utf-8"))
            for ans in data.get("Answer", []):
                ip = ans.get("data", "")
                if ip and ip.count(".") == 3:
                    return ip
        except Exception:
            continue
    return ""


def _build_xhs_browser_args() -> list[str]:
    """返回直连的浏览器 args：无代理 + 禁 QUIC + （检测到 fake-IP 时）host-resolver 直连真实 IP。"""
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-proxy-server", "--proxy-bypass-list=*",
        "--disable-quic",
    ]
    host = "creator.xiaohongshu.com"
    try:
        import socket
        infos = socket.getaddrinfo(host, 443)
        ips = {str(info[4][0]) for info in infos}
        if any(_ip_is_fake(ip) for ip in ips):
            real = _resolve_public_ip(host)
            if real:
                args.append(f"--host-resolver-rules=MAP {host} {real}")
                print(f"[xhs] 检测到 fake-IP DNS，直连真实 IP: {host} -> {real}")
    except Exception as exc:
        print(f"[xhs] DNS 检测跳过: {exc}")
    return args


def _derive_xhs_user_id(account_file: str) -> str:
    """从账号 storage_state 的 user_info 提取 user_id（兜底用文件名）。"""
    try:
        import json as _json
        with open(account_file, encoding="utf-8") as f:
            data = _json.load(f)
        uid = (data.get("user_info") or {}).get("user_id", "")
        if uid:
            return uid
    except Exception:
        pass
    base = os.path.basename(account_file)
    head = base.split(".", 1)[0]
    return head.split("_", 1)[-1] if "_" in head else head


XHS_LEGACY_VIEWPORT = {"width": 1280, "height": 720}


def _apply_fingerprint_ua(account_file: str, context_opts: dict) -> None:
    """给 context 应用账号指纹 UA（不注入指纹 init script——实测会触发该域连接被拒）。"""
    try:
        from myUtils.device_fingerprint import device_fingerprint_manager
        uid = _derive_xhs_user_id(account_file)
        fp = device_fingerprint_manager.get_or_create_fingerprint(
            account_id=uid, user_id=uid, platform="xiaohongshu", policy=None)
        ua = fp.get("user_agent")
        if ua:
            context_opts["user_agent"] = ua
            print(f"[xhs] 已应用账号指纹 UA: {uid}")
    except Exception as exc:
        print(f"[xhs] 指纹 UA 应用失败（回退默认）: {exc}")


class XiaoHongShuVideo(object):
    def __init__(self, title, file_path, tags, publish_date: datetime, account_file, thumbnail_path=None, proxy=None,
                 desc: str = "", preview_only: bool = False, declare_original: bool = False):
        self.title = title  # 视频标题
        self.file_path = file_path
        self.tags = tags
        self.publish_date = publish_date
        self.account_file = account_file
        self.date_format = '%Y年%m月%d日 %H:%M'
        self.local_executable_path = LOCAL_CHROME_PATH
        self.thumbnail_path = thumbnail_path
        self.proxy = proxy
        self.desc = desc or ""
        self.preview_only = bool(preview_only)
        self.declare_original = bool(declare_original)
        self.preview_result = None
        self._meta_helper = None

    def meta_helper(self):
        """复用 main_refactored 里已实测验证的填表/话题/封面/预览回读逻辑；浏览器启动（代理、直连、指纹）仍走本文件。"""
        if self._meta_helper is None:
            from uploader.xiaohongshu_uploader.main_refactored import XiaoHongShuVideo as _VerifiedVideo
            self._meta_helper = _VerifiedVideo(
                self.title, self.file_path, list(self.tags or []), 0, self.account_file,
                thumbnail_path=self.thumbnail_path, desc=self.desc,
                preview_only=self.preview_only, declare_original=self.declare_original,
            )
        return self._meta_helper

    async def set_schedule_time_xiaohongshu(self, page, publish_date):
        print("  [-] 正在设置定时发布时间...")
        print(f"publish_date: {publish_date}")

        # 使用文本内容定位元素
        # element = await page.wait_for_selector(
        #     'label:has-text("定时发布")',
        #     timeout=5000  # 5秒超时时间
        # )
        # await element.click()

        # # 选择包含特定文本内容的 label 元素
        label_element = page.locator("label:has-text('定时发布')")
        # # 在选中的 label 元素下点击 checkbox
        await label_element.click()
        await asyncio.sleep(1)
        publish_date_hour = publish_date.strftime("%Y-%m-%d %H:%M")
        print(f"publish_date_hour: {publish_date_hour}")

        await asyncio.sleep(1)
        await page.locator('.el-input__inner[placeholder="选择日期和时间"]').click()
        await page.keyboard.press("Control+KeyA")
        await page.keyboard.type(str(publish_date_hour))
        await page.keyboard.press("Enter")

        await asyncio.sleep(1)

    async def handle_upload_error(self, page):
        xiaohongshu_logger.info('视频出错了，重新上传中')
        await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(self.file_path)

    async def upload(self, playwright: Playwright) -> None:
        # 超限（标题>20 / 话题>10）在开浏览器前直接报错，不再静默截断
        validate_xhs_meta(self.title, self.tags or [], self.desc)
        # 使用 Chromium 浏览器启动一个浏览器实例
        launch_kwargs = {
            "headless": HEADLESS_FLAG
        }
        if self.local_executable_path:
            launch_kwargs["executable_path"] = self.local_executable_path

        if self.proxy:
            launch_kwargs["proxy"] = self.proxy
            xiaohongshu_logger.info(f"Using Proxy: {self.proxy.get('server')}")
        else:
            # 直连：绕开本机代理/TUN，若 DNS 被 fake-IP 污染则 host-resolver 直连真实 IP
            launch_kwargs["args"] = _build_xhs_browser_args()

        browser = await launch_optional_browser(playwright, platform="xiaohongshu", **launch_kwargs)
        # 创建一个浏览器上下文，使用指定的 cookie 文件
        # 窗口尺寸与 main_refactored（预览工具，new_context 不传 viewport → Playwright 默认 1280x720）保持一致；
        # UA 来自账号设备指纹（device_fingerprint_manager），属于账号指纹，保持不变
        ctx_opts = build_context_options(
            viewport=dict(XHS_LEGACY_VIEWPORT),
            storage_state=f"{self.account_file}"
        )
        # 应用账号指纹 UA（不注入指纹 init script，避免触发该域连接被拒）
        _apply_fingerprint_ua(self.account_file, ctx_opts)
        context = await browser.new_context(**ctx_opts)
        context = await set_init_script(context)

        # 创建一个新的页面
        page = await context.new_page()
        helper = self.meta_helper()
        blocked_requests = await helper.install_preview_publish_guard(page) if self.preview_only else []
        # 访问指定的 URL（用 domcontentloaded，避免 CDN 子域 fake-IP 导致 load 卡死）
        await page.goto("https://creator.xiaohongshu.com/publish/publish?from=homepage&target=video", wait_until="domcontentloaded")
        await dismiss_xhs_tour(page)
        xiaohongshu_logger.info(f'[+]正在上传-------{self.title}.mp4')
        # 等待页面跳转到指定的 URL，没进入，则自动等待到超时
        xiaohongshu_logger.info(f'[-] 正在打开主页...')
        await page.wait_for_url("https://creator.xiaohongshu.com/publish/publish?from=homepage&target=video")
        # 点击 "上传视频" 按钮
        await page.locator("div[class^='upload-content'] input[class='upload-input']").set_input_files(self.file_path)

        # 严格判定上传完成（检测为xx视频 / 上传成功 / 100%），有总时长上限；超时/失败时关闭浏览器再抛错
        helper.upload_status_log = []
        try:
            await wait_xhs_video_upload_complete(page, XHS_UPLOAD_MAX_SECONDS, helper.upload_status_log)
        except Exception:
            await context.close()
            await browser.close()
            raise

        # 标题 / 正文（逐字，含就地话题）/ 额外话题：复用 main_refactored 已验证的实现
        await asyncio.sleep(1)
        xiaohongshu_logger.info('  [-] 正在填充标题、正文和话题...')
        try:
            await helper.fill_meta(page)
        except Exception:
            await context.close()
            await browser.close()
            raise

        # while True:
        #     # 判断重新上传按钮是否存在，如果不存在，代表视频正在上传，则等待
        #     try:
        #         #  新版：定位重新上传
        #         number = await page.locator('[class^="long-card"] div:has-text("重新上传")').count()
        #         if number > 0:
        #             xiaohongshu_logger.success("  [-]视频上传完毕")
        #             break
        #         else:
        #             xiaohongshu_logger.info("  [-] 正在上传视频中...")
        #             await asyncio.sleep(2)

        #             if await page.locator('div.progress-div > div:has-text("上传失败")').count():
        #                 xiaohongshu_logger.error("  [-] 发现上传出错了... 准备重试")
        #                 await self.handle_upload_error(page)
        #     except:
        #         xiaohongshu_logger.info("  [-] 正在上传视频中...")
        #         await asyncio.sleep(2)
        
        # 上传视频封面（小红书结构：编辑封面 → 上传封面 → 确定，并核对已替换）
        try:
            await self.set_thumbnail(page, self.thumbnail_path)
        except Exception:
            await context.close()
            await browser.close()
            raise

        # 更换可见元素
        # await self.set_location(page, "青岛市")

        # # 頭條/西瓜
        # third_part_element = '[class^="info"] > [class^="first-part"] div div.semi-switch'
        # # 定位是否有第三方平台
        # if await page.locator(third_part_element).count():
        #     # 检测是否是已选中状态
        #     if 'semi-switch-checked' not in await page.eval_on_selector(third_part_element, 'div => div.className'):
        #         await page.locator(third_part_element).locator('input.semi-switch-native-control').click()

        original_status = await helper.check_original_declaration(page) if self.declare_original else None

        if self.preview_only:
            # 预览：截图 + 回读后直接退出，下面的发布按钮逻辑永远不会执行
            try:
                self.preview_result = await helper.collect_preview(
                    page,
                    expected={"title": self.title, "desc": self.desc, "tags": list(self.tags or []),
                              "thumbnail": self.thumbnail_path or "", "declare_original": self.declare_original,
                              "entry": "legacy uploader.xiaohongshu_uploader.main"},
                    blocked_requests=blocked_requests,
                    original_status=original_status,
                )
            finally:
                await context.close()
                await browser.close()
            return

        if self.publish_date != 0:
            await self.set_schedule_time_xiaohongshu(page, self.publish_date)

        # 判断视频是否发布成功
        xiaohongshu_logger.info("  [-] 准备点击发布按钮...")
        await asyncio.sleep(1)  # 减少延迟：2秒 → 1秒

        # 尝试多种发布按钮定位方式
        publish_clicked = False
        # 精确匹配按钮文案：has-text 是子串匹配，"发布" 会误命中 "定时发布" 等按钮
        button_text_re = XHS_SCHEDULED_BUTTON_TEXT_RE if self.publish_date != 0 else XHS_PUBLISH_BUTTON_TEXT_RE
        publish_button_selectors = [
            'button.publish-btn',
            '.publish-footer button',
            '.footer-btn button',
            'button[type="button"]',
            'button',
        ]

        for selector in publish_button_selectors:
            try:
                publish_btn = page.locator(selector).filter(has_text=button_text_re).first
                if await publish_btn.count() > 0 and await publish_btn.is_visible():
                    # 检查按钮是否可点击（未被禁用）
                    is_disabled = await publish_btn.is_disabled()
                    if not is_disabled:
                        xiaohongshu_logger.info(f'  [+] 找到发布按钮，选择器: {selector}')
                        await publish_btn.click()
                        publish_clicked = True
                        xiaohongshu_logger.info('  [+] 已点击发布按钮')
                        break
                    else:
                        xiaohongshu_logger.debug(f'  [-] 按钮存在但被禁用: {selector}')
            except Exception as e:
                xiaohongshu_logger.debug(f'  [-] 发布按钮选择器 {selector} 失败: {str(e)}')
                continue

        if not publish_clicked:
            xiaohongshu_logger.error('  [-] 所有发布按钮选择器失败，尝试截图保存当前页面状态')
            await page.screenshot(path='logs/xhs_publish_fail.png', full_page=True)
            await context.close()
            await browser.close()
            raise RuntimeError("小红书未找到可点击的「发布」按钮，已停止（截图 logs/xhs_publish_fail.png）")

        # 等待发布成功跳转（有总时长上限，不再无限等待）
        _publish_started = time.monotonic()
        while True:
            try:
                await page.wait_for_url(
                    "https://creator.xiaohongshu.com/publish/success?**",
                    timeout=3000
                )  # 如果自动跳转到作品页面，则代表发布成功
                xiaohongshu_logger.success("  [-]视频发布成功")
                break
            except Exception:
                if time.monotonic() - _publish_started > XHS_PUBLISH_MAX_SECONDS:
                    try:
                        await page.screenshot(path='logs/xhs_publish_timeout.png', full_page=True)
                    except Exception:
                        pass
                    await context.close()
                    await browser.close()
                    raise XiaohongshuPublishTimeout(
                        f"小红书点击「发布」后 {XHS_PUBLISH_MAX_SECONDS} 秒仍未进入发布成功页，已停止等待。"
                        "请先到创作中心确认是否已发出，避免重复发布（截图 logs/xhs_publish_timeout.png）"
                    )
                xiaohongshu_logger.info("  [-] 等待发布完成中...")
                await asyncio.sleep(0.5)

        await context.storage_state(path=self.account_file)  # 保存cookie
        xiaohongshu_logger.success('  [-]cookie更新完毕！')
        await asyncio.sleep(0.5)  # 减少延迟：2秒 → 0.5秒
        # 关闭浏览器上下文和浏览器实例
        await context.close()
        await browser.close()

    async def set_thumbnail(self, page: Page, thumbnail_path: str):
        """小红书封面：编辑封面 → 上传封面 → 确定，并核对封面区已替换（原实现是抖音的选择器，在小红书上必失败）。"""
        if thumbnail_path:
            await self.meta_helper().set_thumbnail(page, thumbnail_path)

    async def set_location(self, page: Page, location: str = "青岛市"):
        print(f"开始设置位置: {location}")
        
        # 点击地点输入框
        print("等待地点输入框加载...")
        loc_ele = await page.wait_for_selector('div.d-text.d-select-placeholder.d-text-ellipsis.d-text-nowrap')
        print(f"已定位到地点输入框: {loc_ele}")
        await loc_ele.click()
        print("点击地点输入框完成")
        
        # 输入位置名称
        print(f"等待1秒后输入位置名称: {location}")
        await page.wait_for_timeout(1000)
        await page.keyboard.type(location)
        print(f"位置名称输入完成: {location}")

        # 等待下拉列表加载
        print("等待下拉列表加载...")
        dropdown_selector = 'div.d-popover.d-popover-default.d-dropdown.--size-min-width-large'
        await page.wait_for_timeout(1000)  # 减少延迟：3秒 → 1秒
        try:
            await page.wait_for_selector(dropdown_selector, timeout=3000)
            print("下拉列表已加载")
        except:
            print("下拉列表未按预期显示，可能结构已变化")

        # 增加等待时间以确保内容加载完成
        print("额外等待0.5秒确保内容渲染完成...")
        await page.wait_for_timeout(500)  # 减少延迟：1秒 → 0.5秒

        # 尝试更灵活的XPath选择器
        print("尝试使用更灵活的XPath选择器...")
        flexible_xpath = (
            f'//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
            f'//div[contains(@class, "d-options-wrapper")]'
            f'//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
            f'//div[contains(@class, "name") and text()="{location}"]'
        )
        await page.wait_for_timeout(500)  # 减少延迟：3秒 → 0.5秒
        
        # 尝试定位元素
        print(f"尝试定位包含'{location}'的选项...")
        try:
            # 先尝试使用更灵活的选择器
            location_option = await page.wait_for_selector(
                flexible_xpath,
                timeout=3000
            )
            
            if location_option:
                print(f"使用灵活选择器定位成功: {location_option}")
            else:
                # 如果灵活选择器失败，再尝试原选择器
                print("灵活选择器未找到元素，尝试原始选择器...")
                location_option = await page.wait_for_selector(
                    f'//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
                    f'//div[contains(@class, "d-options-wrapper")]'
                    f'//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
                    f'/div[1]//div[contains(@class, "name") and text()="{location}"]',
                    timeout=2000
                )
            
            # 滚动到元素并点击
            print("滚动到目标选项...")
            await location_option.scroll_into_view_if_needed()
            print("元素已滚动到视图内")
            
            # 增加元素可见性检查
            is_visible = await location_option.is_visible()
            print(f"目标选项是否可见: {is_visible}")
            
            # 点击元素
            print("准备点击目标选项...")
            await location_option.click()
            print(f"成功选择位置: {location}")
            return True
            
        except Exception as e:
            print(f"定位位置失败: {e}")
            
            # 打印更多调试信息
            print("尝试获取下拉列表中的所有选项...")
            try:
                all_options = await page.query_selector_all(
                    '//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
                    '//div[contains(@class, "d-options-wrapper")]'
                    '//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
                    '/div'
                )
                print(f"找到 {len(all_options)} 个选项")
                
                # 打印前3个选项的文本内容
                for i, option in enumerate(all_options[:3]):
                    option_text = await option.inner_text()
                    print(f"选项 {i+1}: {option_text.strip()[:50]}...")
                    
            except Exception as e:
                print(f"获取选项列表失败: {e}")
                
            # 截图保存（取消注释使用）
            # await page.screenshot(path=f"location_error_{location}.png")
            return False

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)
