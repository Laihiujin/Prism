# -*- coding: utf-8 -*-
"""
LEGACY IMPLEMENTATION:
该模块为历史 uploader 栈实现；当前业务发布已统一走 `prism_backend/platforms/*/upload.py`。
平台层可能仍会复用本实现，建议不要在业务层直接 import/调用。
"""
from datetime import datetime
from urllib.parse import urlparse

from utils.automation_provider import Playwright, async_playwright
import os
import json
import asyncio
from pathlib import Path

from config.conf import LOCAL_CHROME_PATH
from utils.base_social_media import set_init_script, HEADLESS_FLAG
from myUtils.browser_context import build_context_options, build_browser_args, build_firefox_args, launch_optional_browser
from myUtils.close_guide import try_close_guide
from utils.files_times import get_absolute_path
from utils.log import tencent_logger


def format_str_for_short_title(origin_title: str) -> str:
    # 定义允许的特殊字符
    allowed_special_chars = "《》“”:+?%°"

    # 移除不允许的特殊字符
    filtered_chars = [char if char.isalnum() or char in allowed_special_chars else ' ' if char == ',' else '' for
                      char in origin_title]
    formatted_string = ''.join(filtered_chars)

    # 调整字符串长度
    if len(formatted_string) > 16:
        # 截断字符串
        formatted_string = formatted_string[:16]
    elif len(formatted_string) < 6:
        # 使用空格来填充字符串
        formatted_string += ' ' * (6 - len(formatted_string))

    return formatted_string


def derive_short_title(title: str) -> str:
    """从标题推导视频号短标题（6-16 字）；不够 6 个有效字符时返回空串，不再用空格凑数。"""
    short = format_str_for_short_title(title or "").strip()
    return short if 6 <= len(short) <= 16 else ""


def _previews_dir() -> Path:
    """调试/核对截图目录：与项目其他模块一致，PRISM_RUNTIME_DATA_DIR 优先，否则仓库 runtime-data。"""
    root = Path(__file__).resolve().parents[3]
    folder = Path(os.getenv("PRISM_RUNTIME_DATA_DIR") or root / "runtime-data") / "previews"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# 视频号封面槽位比例与核验阈值
COVER_SLOT_RATIOS = {"cover_3x4": 3 / 4, "cover_4x3": 4 / 3}
COVER_MIN_SHORT_SIDE = 600
COVER_MAE_PASS = 8.0      # 卡片截图 vs 源图（缩到卡片尺寸）平均像素差上限
COVER_MAE_CHANGED = 20.0  # 卡片截图 vs 上传前截帧，至少要差这么多才算“换过”


def check_cover_source(path: str, attr: str) -> None:
    """封面源图预检：文件存在、比例与槽位一致（±1%）、短边 >= 600px。不合格直接报错。"""
    if not Path(path).is_file():
        raise ValueError(f"视频号封面文件不存在: {path}")
    try:
        from PIL import Image
    except ImportError:
        tencent_logger.warning("[cover] 未安装 PIL，跳过封面尺寸预检")
        return
    with Image.open(path) as img:
        w, h = img.size
    want = COVER_SLOT_RATIOS[attr]
    if abs((w / h) / want - 1) > 0.01:
        raise ValueError(f"视频号封面比例不符: {Path(path).name} 为 {w}x{h}，{attr} 需要 {'3:4' if attr == 'cover_3x4' else '4:3'}（±1%）")
    if min(w, h) < COVER_MIN_SHORT_SIDE:
        raise ValueError(f"视频号封面分辨率过低: {Path(path).name} 为 {w}x{h}，短边需 >= {COVER_MIN_SHORT_SIDE}px")


def cover_mae(card_png: str, other: str, fit: bool = True):
    """卡片截图与另一张图的平均像素差（0-255）。只比上 72%、去掉 3px 圆角边，避开“编辑”字样。"""
    from PIL import Image, ImageChops, ImageOps, ImageStat
    with Image.open(card_png) as c, Image.open(other) as o:
        card = c.convert("RGB")
        ref = ImageOps.fit(o.convert("RGB"), card.size, Image.LANCZOS) if fit else o.convert("RGB").resize(card.size)
    w, h = card.size
    box = (3, 3, w - 3, max(4, int(h * 0.72)))
    diff = ImageChops.difference(card.crop(box), ref.crop(box))
    return round(sum(ImageStat.Stat(diff).mean) / 3, 2)


CHANNELS_DRAFT_URL = "https://channels.weixin.qq.com/platform/post/draftListManager"


def is_publish_request(method: str, url: str) -> bool:
    """True for a request that would publish a Channels post."""
    return method.upper() != "GET" and "post_create" in urlparse(url).path


async def cookie_auth(account_file):
    async with async_playwright() as playwright:
        # 自适应浏览器：优先本机可用引擎（此机为本地 Chrome）
        browser = await launch_optional_browser(playwright, platform="channels", headless=HEADLESS_FLAG)
        context = await browser.new_context(**build_context_options(storage_state=account_file))
        context = await set_init_script(context)
        # 创建一个新的页面
        page = await context.new_page()

        try:
            # 访问指定的 URL
            page.set_default_timeout(20000)
            page.set_default_navigation_timeout(30000)
            await page.goto("https://channels.weixin.qq.com/platform/post/create", timeout=30000, wait_until="domcontentloaded")
            
            # 2025 Fix: 使用与 upload() 中一致的逻辑
            # 优先看是否有上传入口（attached 即可）
            try:
                # 给一点点时间等待 DOM 渲染
                await page.wait_for_selector("input[type='file'], span.ant-upload", state="attached", timeout=5000)
            except:
                pass

            # 检查是否有发布页面的关键元素（只要有上传入口，就说明登录成功）
            # input[type="file"] 即使隐藏也算有效
            if await page.locator('input[type="file"]').count() > 0 or await page.locator('.input-editor').count() > 0:
                tencent_logger.success("[+] 检测到上传入口/编辑框，Cookie有效")
                await context.close()
                await browser.close()
                return True

            # 检查是否有登录相关的特有元素（说明确实在登录页）
            login_indicators = [
                'div.login-container',
                '.login-qrcode',
                'div:has-text("请扫码登录")',
                'canvas',  # 登录二维码通常是 canvas
            ]

            for indicator in login_indicators:
                if await page.locator(indicator).count() > 0:
                    tencent_logger.error("[+] 检测到登录页面特有元素，cookie已失效")
                    await context.close()
                    await browser.close()
                    return False

            # 如果检测到 "登录" 文本，但也可能在首页顶部，所以我们要更谨慎
            # 只有在没有发现任何发布页元素的情况下，看到这类文本才认为失效
            if await page.locator('button:has-text("登录"), text=请先登录').count() > 0:
                 tencent_logger.warning("[+] 检测到登录引导文本且无发布元素，cookie可能失效")
                 await context.close()
                 await browser.close()
                 return False

            # 兜底：如果啥都没看到
            tencent_logger.warning("[+] 未检测到预期页面元素，保守判断为失效")
            await context.close()
            await browser.close()
            return False

        except Exception as e:
            tencent_logger.error(f"[+] Cookie验证出错: {e}")
            await context.close()
            await browser.close()
            return False


async def get_tencent_cookie(account_file):
    async with async_playwright() as playwright:
        # Make sure to run headed.
        browser = await launch_optional_browser(playwright, platform="channels", headless=HEADLESS_FLAG)
        # Setup context however you like.
        context = await browser.new_context(**build_context_options())  # Pass any options
        # Pause the page, and start recording manually.
        context = await set_init_script(context)
        page = await context.new_page()
        await page.goto("https://channels.weixin.qq.com")
        await page.pause()
        # 点击调试器的继续，保存cookie
        await context.storage_state(path=account_file)


async def weixin_setup(account_file, handle=False):
    account_file = get_absolute_path(account_file, "tencent_uploader")
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            # Todo alert message
            return False
        tencent_logger.info('[+] cookie文件不存在或已失效，即将自动打开浏览器，请扫码登录，登陆后会自动生成cookie文件')
        await get_tencent_cookie(account_file)
    return True


def dedupe_tags_against_text(tags, *texts):
    """去掉已经以 #标签 形式出现在标题/描述里的标签，并对标签自身去重（保持顺序）。

    视频号只有一个描述框：描述里已写了 #xxx，再按 tags 追加就会重复。
    """
    import re as _re
    haystack = "\n".join(str(t or "") for t in texts)
    seen, out = set(), []
    for tag in tags or []:
        t = str(tag or "").strip().lstrip("#").strip()
        if not t or t in seen:
            continue
        seen.add(t)
        if _re.search("#" + _re.escape(t) + r"(?=$|[\s#,，、。!！?？])", haystack):
            continue
        out.append(t)
    return out


class TencentVideo(object):
    def __init__(self, title, file_path, tags, publish_date: datetime, account_file, category=None, thumbnail_path=None, proxy=None, article_url="", mini_program="", save_draft=False, description="", cover_3x4="", cover_4x3="", marketing_mark=False, video_mark="", declare_original=False, preview_only=False, headless=None, debug=False, short_title=""):
        # save_draft: 只点「保存草稿」，并拦截发表接口；绝不点「发表」。
        self.save_draft = save_draft
        self.preview_only = preview_only
        self.headless = HEADLESS_FLAG if headless is None else bool(headless)
        self.debug = bool(debug)
        self.description = description or ""
        self.cover_3x4 = cover_3x4 or ""
        self.cover_4x3 = cover_4x3 or ""
        self.video_mark = video_mark or ("内容包含营销广告" if marketing_mark else "")
        self.declare_original = declare_original
        self.draft_result = None
        self.publish_result = None  # click_publish 的结果；None 表示没有走到发表
        self.short_title = (short_title or "").strip()
        self.cover_check = {}  # 每个封面槽位的核验结果，写进 draft_result
        self.extras_result = {}
        self.title = title  # 视频标题
        self.file_path = file_path
        # 描述里已有的 #标签 不再追加，避免重复
        self.tags = dedupe_tags_against_text(tags, title, self.description)
        self.publish_date = publish_date
        self.account_file = account_file
        self.category = category
        self.thumbnail_path = thumbnail_path
        self.local_executable_path = LOCAL_CHROME_PATH
        self.proxy = proxy
        self.article_url = (article_url or "").strip()  # 公众号文章挂载链接
        self.mini_program = (mini_program or "").strip()  # 小程序（短剧）挂载搜索词

    async def add_article_link(self, page):
        """视频号「关联 → 公众号文章」：打开链接下拉 → 选公众号文章 → 粘贴文章 URL。

        移植自 social-auto-upload-web-ui channels `_link_url(page,'article',url)`：
        发布表单里「关联」区结构为 `.post-link-wrap > .link-display-wrap`（点击打开下拉），
        下拉项 `.link-list-options .link-option-item:has-text("公众号文章")`，选中后子区出现
        ``<input placeholder="粘贴公众号文章链接" class="weui-desktop-form__input">`` 直贴链接、无确认按钮。
        best-effort：失败仅告警不阻断发布；下拉项不可见说明账号无该关联权限。
        """
        url = (self.article_url or "").strip()
        if not url:
            return True
        try:
            wrap = page.locator(".post-link-wrap").first
            deadline = 30
            while deadline > 0:
                try:
                    if await wrap.count() > 0 and await wrap.is_visible():
                        break
                except Exception:
                    pass
                await page.wait_for_timeout(500)
                deadline -= 1
            if not await wrap.count() or not await wrap.is_visible():
                tencent_logger.warning('[公众号文章挂载] 找不到 .post-link-wrap 关联区，跳过')
                return False

            # 点 .link-display-wrap 打开下拉
            display = page.locator(".post-link-wrap .link-display-wrap").first
            await display.wait_for(state="visible", timeout=20000)
            await display.click()
            options = page.locator(".post-link-wrap .link-list-options .link-option-item")
            found = False
            for _ in range(30):
                try:
                    if await options.count() > 0 and await options.first.is_visible():
                        found = True
                        break
                except Exception:
                    pass
                await page.wait_for_timeout(300)
            if not found:
                tencent_logger.warning('[公众号文章挂载] 链接下拉未展开（或账号无关联区），跳过')
                await page.keyboard.press("Escape")
                return False

            # 选「公众号文章」项（菜单可能被遮挡：滚动可见后点）
            article_opt = page.locator(
                '.post-link-wrap .link-list-options .link-option-item:has-text("公众号文章")'
            ).first
            try:
                await article_opt.wait_for(state="visible", timeout=15000)
            except Exception:
                tencent_logger.warning('[公众号文章挂载] 下拉里没有「公众号文章」项（账号无该关联权限），跳过')
                await page.keyboard.press("Escape")
                return False
            await article_opt.scroll_into_view_if_needed()
            await page.wait_for_timeout(200)
            await article_opt.click()
            await page.wait_for_timeout(600)

            # 子区「粘贴公众号文章链接」输入框（无确认按钮，直接填）
            inp = page.locator('input[placeholder*="公众号文章链接"]').first
            await inp.wait_for(state="visible", timeout=15000)
            await inp.click()
            await inp.fill("")
            await inp.fill(url)
            await page.wait_for_timeout(400)
            tencent_logger.success(f'[+]公众号文章链接已填入: {url[:80]}')
            return True
        except Exception as exc:
            tencent_logger.warning(f'[公众号文章挂载] 设置失败（不阻断发布）: {exc}')
            return False

    async def add_mini_program_link(self, page):
        """视频号「关联 → 小程序短剧」：打开链接下拉 → 选「小程序短剧」→ 弹窗搜索 → 点选。

        移植自 social-auto-upload-web-ui channels `_drama_link_ops.open_drama_panel(page,
        'mini_drama')` + search/select 流程：
        - 「关联」区 `.post-link-wrap`（发布表单在 iframe，locator 可穿透）；
        - 点 `.link-display-wrap` 展开下拉，项 `.link-list-options .link-option-item:has-text("小程序短剧")`；
        - 选中后子区出现含 placeholder「选择需要添加的短剧」的 `.content-wrap`（可点，点开弹窗）；
        - 弹窗内容 wrap：`.dialog-wrap:has(.drama-table-wrap)`，行 `tr.drama-row`；搜索框在可见 wrap 内
          （`.search-wrap input` / `.filter-wrap input`）；点行即选中（无 footer 添加按钮）；
        - 关闭弹窗：点 `.weui-desktop-dialog__close-btn`，兜底 Esc。
        best-effort：任一步失败仅告警不阻断发布；下拉无「小程序短剧」项=账号无该关联权限。
        """
        kw = (self.mini_program or "").strip()
        if not kw:
            return True
        try:
            # 1) 等「关联」区
            wrap = page.locator(".post-link-wrap").first
            for _ in range(30):
                try:
                    if await wrap.count() > 0 and await wrap.is_visible():
                        break
                except Exception:
                    pass
                await page.wait_for_timeout(500)
            if not await wrap.count() or not await wrap.is_visible():
                tencent_logger.warning('[小程序短剧挂载] 找不到 .post-link-wrap 关联区，跳过')
                return False

            # 2) 展开链接下拉并选「小程序短剧」
            display = page.locator(".post-link-wrap .link-display-wrap").first
            await display.wait_for(state="visible", timeout=20000)
            await display.click()
            option = page.locator(
                '.post-link-wrap .link-list-options .link-option-item:has-text("小程序短剧")'
            ).first
            try:
                await option.wait_for(state="visible", timeout=15000)
            except Exception:
                tencent_logger.warning('[小程序短剧挂载] 下拉里没有「小程序短剧」项（账号无该关联权限），跳过')
                await page.keyboard.press("Escape")
                return False
            await option.scroll_into_view_if_needed()
            await page.wait_for_timeout(200)
            await option.click()
            await page.wait_for_timeout(600)

            # 3) 点子区入口（含「选择需要添加的短剧」文本的 .content-wrap）
            entry = page.locator('.content-wrap:has-text("选择需要添加的短剧")').first
            try:
                await entry.wait_for(state="visible", timeout=20000)
            except Exception:
                tencent_logger.warning('[小程序短剧挂载] 选「小程序短剧」后未出现子区入口（页面改版或无权），跳过')
                return False
            await entry.click()
            await page.wait_for_timeout(1200)

            # 4) 等弹窗内容表（可见 wrap；发布页预渲染多个隐藏弹窗，按「可见+含 .drama-table-wrap」定位）
            async def _active_mini_dialog():
                dlgs = page.locator(".weui-desktop-dialog")
                n = await dlgs.count()
                for i in range(n):
                    d = dlgs.nth(i)
                    try:
                        if await d.is_visible() and await d.locator(
                            ".dialog-wrap:has(.drama-table-wrap)"
                        ).count() > 0:
                            return d
                    except Exception:
                        continue
                return None

            async def _visible_drama_wrap():
                d = await _active_mini_dialog()
                if d is None:
                    return None
                wraps = d.locator(".dialog-wrap:has(.drama-table-wrap)")
                wn = await wraps.count()
                for i in range(wn):
                    w = wraps.nth(i)
                    try:
                        if await w.is_visible():
                            return w
                    except Exception:
                        continue
                return None

            ready = False
            for _ in range(30):
                w = await _visible_drama_wrap()
                if w is not None:
                    rows = w.locator("tr.drama-row")
                    if await rows.count() > 0:
                        ready = True
                        break
                await page.wait_for_timeout(400)
            if not ready:
                tencent_logger.warning('[小程序短剧挂载] 短剧表格弹窗未出现数据行，跳过')
                await self._close_mini_dialog(page)
                return False

            # 5) 搜索关键词（可见 wrap 内搜索框，回车触发联想）
            w = await _visible_drama_wrap()
            inp = None
            for sel in (".search-wrap input", ".filter-wrap input", "input.weui-desktop-form__input"):
                try:
                    cand = w.locator(sel).first
                    if await cand.count() > 0 and await cand.is_visible():
                        inp = cand
                        break
                except Exception:
                    continue
            if inp is not None:
                await inp.click()
                await inp.fill("")
                await inp.fill(kw)
                await page.wait_for_timeout(300)
                await inp.press("Enter")
                await page.wait_for_timeout(1200)

            # 6) 点第一个匹配行（标题/文本含关键词优先）
            w = await _visible_drama_wrap()
            picked = False
            if w is not None:
                rows = w.locator("tr.drama-row")
                n = await rows.count()
                for i in range(n):
                    row = rows.nth(i)
                    try:
                        txt = ((await row.inner_text()) or "").strip()
                    except Exception:
                        continue
                    if kw in txt:
                        await row.click()
                        await page.wait_for_timeout(600)
                        picked = True
                        tencent_logger.success(f'[+]已关联小程序短剧（搜索词「{kw}」命中「{(txt[:40].replace(chr(10), " "))}」）')
                        break
                if not picked and n > 0:
                    # 无精确命中：点首行兜底（表格当前为搜索/全量列表）
                    try:
                        await rows.first.click()
                        await page.wait_for_timeout(600)
                        picked = True
                        tencent_logger.info('[小程序短剧挂载] 无文本命中，点选表格首行兜底')
                    except Exception:
                        pass
            if not picked:
                tencent_logger.warning('[小程序短剧挂载] 表格无行可点，跳过')
            await self._close_mini_dialog(page)
            return picked
        except Exception as exc:
            tencent_logger.warning(f'[小程序短剧挂载] 设置失败（不阻断发布）: {exc}')
            return False

    async def _close_mini_dialog(self, page):
        """关短剧弹窗：优先关可见 dialog 的关闭钮，兜底 Esc。"""
        try:
            dlgs = page.locator(".weui-desktop-dialog")
            n = await dlgs.count()
            for i in range(n):
                d = dlgs.nth(i)
                try:
                    if await d.is_visible() and await d.locator(".dialog-wrap:has(.drama-table-wrap)").count() > 0:
                        btn = d.locator(".weui-desktop-dialog__close-btn").first
                        if await btn.count() > 0 and await btn.is_visible():
                            await btn.click()
                            await page.wait_for_timeout(400)
                            return
                except Exception:
                    continue
        except Exception:
            pass
        try:
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(300)
        except Exception:
            pass

    async def set_schedule_time_tencent(self, page, publish_date):
        label_element = page.locator("label").filter(has_text="定时").nth(1)
        await label_element.click()

        await page.click('input[placeholder="请选择发表时间"]')

        str_month = str(publish_date.month) if publish_date.month > 9 else "0" + str(publish_date.month)
        current_month = str_month + "月"
        # 获取当前的月份
        page_month = await page.inner_text('span.weui-desktop-picker__panel__label:has-text("月")')

        # 检查当前月份是否与目标月份相同
        if page_month != current_month:
            await page.click('button.weui-desktop-btn__icon__right')

        # 获取页面元素
        elements = await page.query_selector_all('table.weui-desktop-picker__table a')

        # 遍历元素并点击匹配的元素
        for element in elements:
            if 'weui-desktop-picker__disabled' in await element.evaluate('el => el.className'):
                continue
            text = await element.inner_text()
            if text.strip() == str(publish_date.day):
                await element.click()
                break

        # 输入小时部分（假设选择11小时）
        await page.click('input[placeholder="请选择时间"]')
        await page.keyboard.press("Control+KeyA")
        await page.keyboard.type(str(publish_date.hour))

        # 选择标题栏（令定时时间生效）
        await page.locator("div.input-editor").click()

    async def handle_upload_error(self, page):
        tencent_logger.info("视频出错了，重新上传中")
        await page.locator('div.media-status-content div.tag-inner:has-text("删除")').click()
        await page.get_by_role('button', name="删除", exact=True).click()
        file_input = page.locator('input[type="file"]')
        await file_input.set_input_files(self.file_path)

    async def upload(self, playwright: Playwright) -> None:
        for _sel, attr, _label in self.COVER_TARGETS:
            if getattr(self, attr, ""):
                check_cover_source(getattr(self, attr), attr)
        try:
            tencent_logger.info(f"[视频号] Uploader实现: tencent_uploader/main.py (file={__file__})")
        except Exception:
            pass
        # 视频号必须使用 Chrome for Testing（支持 H.265）
        # Playwright Chromium 不支持 H.265 会导致"浏览器不支持此视频格式"错误
        browser_args = build_browser_args()
        browser_args['headless'] = HEADLESS_FLAG

        # Inject Proxy if available
        if self.proxy:
             browser_args['proxy'] = self.proxy
             tencent_logger.info(f"Using Proxy: {self.proxy.get('server')}")

        # 视频号专用：强制使用 Chrome for Testing
        # 策略：使用相对路径定位（项目可移动）
        # 注意：视频号必须使用 Chrome for Testing，不使用全局 LOCAL_CHROME_PATH
        chrome_for_testing_path = None

        # 优先级1: 实例化时传入的路径（可以是相对或绝对）
        if self.local_executable_path:
            candidate = Path(str(self.local_executable_path))
            if not candidate.is_absolute():
                # 如果是相对路径，从项目根目录开始解析
                project_root = Path(__file__).parent.parent.parent.parent
                candidate = project_root / candidate

            if candidate.is_file():
                chrome_for_testing_path = candidate
                tencent_logger.info(f"[+] 使用传入的浏览器（相对项目）")

        # 优先级2: 从配置读取 Chrome for Testing 路径（支持相对路径）
        if not chrome_for_testing_path:
            try:
                from config.conf import LOCAL_CHROME_PATH
                if LOCAL_CHROME_PATH:
                    candidate = Path(str(LOCAL_CHROME_PATH))

                    # 如果配置的是相对路径，从项目根目录解析
                    if not candidate.is_absolute():
                        project_root = Path(__file__).parent.parent.parent.parent
                        candidate = project_root / candidate

                    if candidate.is_file():
                        chrome_for_testing_path = candidate
                        tencent_logger.info(f"[+] 从配置读取 Chrome for Testing")
                    else:
                        tencent_logger.warning(f"[+] 配置的路径无效: {LOCAL_CHROME_PATH}")
            except Exception as e:
                tencent_logger.warning(f"[+] 读取配置失败: {e}")

        # 优先级3: 自动查找项目内的 Chrome for Testing（使用相对路径）
        if not chrome_for_testing_path:
            project_root = Path(__file__).parent.parent.parent.parent
            auto_chrome_path = project_root / '.chrome-for-testing'

            # 查找最新版本
            if auto_chrome_path.exists():
                chrome_dirs = sorted(auto_chrome_path.glob('chrome-*'), reverse=True)
                for chrome_dir in chrome_dirs:
                    chrome_exe = chrome_dir / 'chrome-win64' / 'chrome.exe'
                    if chrome_exe.exists():
                        chrome_for_testing_path = chrome_exe
                        # 计算相对路径用于日志显示
                        try:
                            rel_path = chrome_exe.relative_to(project_root)
                            tencent_logger.info(f"[+] 自动找到 Chrome for Testing: {rel_path}")
                        except:
                            tencent_logger.info(f"[+] 自动找到 Chrome for Testing")
                        break

        # 自适应浏览器：默认按本机可用引擎（此机为本地 Chrome）。若需强制某引擎，
        # 可用环境变量 PRISM_PLATFORM_BROWSER_CHANNELS=chromium|firefox。
        tencent_logger.info(f"[+] 使用已配置的平台浏览器，headless={self.headless}")

        browser = await launch_optional_browser(playwright, platform="channels", headless=self.headless)
        # 创建一个浏览器上下文，使用指定的 cookie 文件
        context = await browser.new_context(**build_context_options(storage_state=f"{self.account_file}"))
        context = await set_init_script(context)
        if self.save_draft or self.preview_only:
            async def block_publish(route):
                if is_publish_request(route.request.method, route.request.url):
                    await route.abort()
                else:
                    await route.continue_()
            await context.route("**/*", block_publish)

        # 创建一个新的页面
        page = await context.new_page()
        # 访问指定的 URL
        tencent_logger.info(f'[+]正在访问发布页面...')
        page.set_default_timeout(10000)
        page.set_default_navigation_timeout(10000)
        
        # 优化1: 只要 commit 了就开始检查元素，不一定要等 domcontentloaded
        await page.goto("https://channels.weixin.qq.com/platform/post/create", wait_until="commit")

        # 等待页面加载
        try:
            tencent_logger.info('[+]快速探测核心元素...')
            # 优化2: 使用 race 方式等待多个可能的元素，谁先到用谁
            await page.wait_for_selector("input[type='file'], span.ant-upload, div.upload-content", timeout=15000)
            tencent_logger.success('[+]页面核心元素已就绪')
        except Exception as e:
            tencent_logger.warning(f'[-]快速探测超时，尝试兜底检查: {e}')
            
        # 调试：打印当前页面标题和URL
        title = await page.title()
        tencent_logger.info(f'[+]页面标题: {title}, URL: {page.url}')
        try:
            # 优化3: 移除指南弹窗的等待，改为非阻塞异步
            asyncio.create_task(try_close_guide(page, "channels"))
        except Exception:
            pass

        # 检查是否需要登录（cookie可能已过期）
        # 2025 Fix: "登录" text might appear in header even when logged in.
        should_check_login = True
        
        # Determine if we strongly believe we are logged in (upload input found)
        upload_input_found = await page.locator("input[type='file']").count() > 0
        
        if upload_input_found:
             tencent_logger.success("[+] 检测到上传入口，Cookie有效 (Skipping strict login check)")
             should_check_login = False
        
        if should_check_login:
             is_login_url = "login" in page.url.lower()
             login_text_exists = await page.locator('.login-container, .login-qrcode, div:has-text("请扫码登录")').count() > 0
             
             if is_login_url or login_text_exists:
                 tencent_logger.error("[+] 检测到需要登录，cookie可能已过期")
                 await page.screenshot(path='logs/channels_need_login.png', full_page=True)
                 raise Exception("Cookie已过期，需要重新登录")

        tencent_logger.info(f'[+]正在上传-------{self.title}.mp4')

        # 尝试多个文件上传选择器（更新为2025年最新选择器）
        file_input_selectors = [
            'input[type="file"]',  # universal file input (most reliable)
            'div.ant-upload input[type="file"]',
            'span.ant-upload input[type="file"]',
            'input[accept*="video"]',
            'input[name="file"]',
        ]

        scopes = [("page", page)]
        try:
            for idx, frame in enumerate(page.frames):
                if frame == page.main_frame:
                    continue
                scopes.append((f"frame[{idx}]", frame))
        except Exception:
            pass

        async def _find_file_input():
            for selector in file_input_selectors:
                for scope_name, scope in scopes:
                    try:
                        locator = scope.locator(selector)
                        count = await locator.count()
                        if count > 0:
                            return locator.first, scope_name, selector, count
                    except Exception as e:
                        tencent_logger.debug(f'选择器 {selector} @ {scope_name} 失败: {e}')
                        continue
            return None, None, None, 0

        file_input, scope_name, matched_selector, count = await _find_file_input()
        if file_input:
            tencent_logger.info(f'[+]找到文件上传元素({scope_name}): {matched_selector} (共{count}个)')

        if not file_input:
            tencent_logger.warning('[+]未找到隐藏的文件上传input，尝试点击上传按钮触发')

            # 尝试点击上传按钮/区域来触发文件选择器
            upload_button_selectors = [
                'div.upload-content',  # 2024年最新：视频号上传区域
                'span.weui-icon-outlined-add',  # 2024年最新：上传图标
                'div.upload-content div.center',  # 上传中心区域
                'button:has-text("上传")',
                'button:has-text("选择文件")',
                'button:has-text("添加视频")',
                'div.upload-btn',
                'div.upload-area',
                'div[role="button"]:has-text("上传")',
                '.upload-trigger',
                'text=上传视频',
                'text=选择视频',
            ]

            button_clicked = False
            for btn_selector in upload_button_selectors:
                clicked = False
                for click_scope_name, click_scope in scopes:
                    try:
                        btn = click_scope.locator(btn_selector)
                        if await btn.count() > 0:
                            tencent_logger.info(f'[+]尝试点击上传按钮({click_scope_name}): {btn_selector}')
                            await btn.first.click()
                            clicked = True
                            break
                    except Exception as e:
                        tencent_logger.debug(f'点击按钮 {btn_selector} @ {click_scope_name} 失败: {e}')
                        continue

                if not clicked:
                    continue

                await page.wait_for_timeout(1000)  # 等待1秒
                file_input, scope_name, matched_selector, _count = await _find_file_input()
                if file_input:
                    tencent_logger.success(f'[+]点击按钮后找到文件上传元素({scope_name}): {matched_selector}')
                    button_clicked = True
                    break

            if not file_input:
                tencent_logger.error('[+]未找到文件上传元素，进行截图和HTML调试')
                await page.screenshot(path='logs/channels_no_file_input.png', full_page=True)

                # 额外调试：打印页面中所有input元素
                try:
                    all_inputs = await page.locator('input').all()
                    tencent_logger.info(f'[+]页面共有 {len(all_inputs)} 个input元素')
                    for idx, inp in enumerate(all_inputs[:10]):  # 只打印前10个
                        inp_type = await inp.get_attribute('type')
                        inp_id = await inp.get_attribute('id')
                        inp_class = await inp.get_attribute('class')
                        inp_accept = await inp.get_attribute('accept')
                        tencent_logger.info(f'  Input {idx}: type={inp_type}, id={inp_id}, class={inp_class}, accept={inp_accept}')
                except Exception as debug_error:
                    tencent_logger.error(f'调试信息获取失败: {debug_error}')

                raise Exception("未找到文件上传元素，请检查视频号页面是否改版")

        await file_input.set_input_files(self.file_path)
        tencent_logger.success('[+]文件已选择，等待上传确认...')

        # 2025 Fix: 文件选择后，需要点击"确认上传"或类似按钮来真正触发上传
        # 等待一小段时间让 DOM 更新
        await page.wait_for_timeout(800)

        # 查找并点击上传确认按钮
        upload_confirm_selectors = [
            'button:has-text("开始上传")',
            'button:has-text("确认上传")',
            'button:has-text("上传")',
            'div.upload-btn button',
            'button.upload-confirm',
            'button.start-upload',
            'div.ant-modal-footer button.ant-btn-primary',  # 如果有弹窗
        ]

        upload_confirmed = False
        for confirm_selector in upload_confirm_selectors:
            try:
                confirm_btn = page.locator(confirm_selector)
                if await confirm_btn.count() > 0 and await confirm_btn.first.is_visible():
                    tencent_logger.info(f'[+]找到上传确认按钮: {confirm_selector}')
                    await confirm_btn.first.click()
                    upload_confirmed = True
                    tencent_logger.success('[+]已点击上传确认按钮，开始上传')
                    break
            except Exception as e:
                tencent_logger.debug(f'尝试点击 {confirm_selector} 失败: {e}')
                continue

        if not upload_confirmed:
            tencent_logger.warning('[+]未找到明确的上传确认按钮，文件可能会自动上传（取决于页面逻辑）')

        # 再等待一小段时间让上传开始
        await page.wait_for_timeout(500)
        try:
            await try_close_guide(page, "channels")
        except Exception:
            pass
        # 填充标题和话题
        await self.add_title_tags(page)
        # 公众号文章挂载（真实链路：关联下拉 → 公众号文章 → 粘贴链接）
        if self.article_url:
            await self.add_article_link(page)
        # 小程序（短剧）挂载（真实链路：关联下拉 → 小程序短剧 → 弹窗搜索点选）
        if self.mini_program:
            await self.add_mini_program_link(page)
        # 合集功能
        await self.add_collection(page)
        # 只有用户在配置中显式选择原创，才勾选并确认平台声明。
        if self.declare_original:
            await self.add_original(page)
        if self.video_mark:
            await self.add_video_mark(page)
        # 检测上传状态
        await self.detect_upload_status(page)
        # 自定义封面：必须在上传完成、平台预览帧生成之后才进 DOM。
        # 发布 / 存草稿 / 手机预览三条链路共用同一步，避免各自实现。
        try:
            await self._apply_covers(page)
        except Exception:
            await context.close()
            await browser.close()
            raise
        if self.save_draft:
            try:
                await self._apply_extras(page)
                self.draft_result = await self._save_draft(page, context)
                self.draft_result["cover_check"] = self.cover_check
                self.draft_result["extras"] = self.extras_result
            finally:
                await context.close()
                await browser.close()
            return
        if self.preview_only:
            if os.getenv("PRISM_CHANNELS_INSPECT") == "1":
                # 只核对内容：不点“手机预览”，滚动截完整发表页 + 导出页面文本
                try:
                    await self._inspect_and_capture(page)
                    self.draft_result = {"success": True, "platform": "channels", "inspect_only": True,
                                         "published": False, "shots": getattr(self, "inspect_shots", [])}
                finally:
                    await context.close()
                    await browser.close()
                return
            try:
                # 短标题 / 清位置也要在预览里生效，否则手机预览看不到
                await self._apply_extras(page)
                for _esc in range(2):
                    try:
                        await page.keyboard.press("Escape")
                    except Exception:
                        pass
                    await page.wait_for_timeout(600)
                try:
                    await page.screenshot(path=str(_previews_dir() / "covers_before_preview.png"), full_page=True)
                except Exception:
                    pass
                # 封面卡片单独截图，核对自定义封面是否真的写进去了
                try:
                    card_dir = _previews_dir()
                    for sel, tag in ((".vertical-cover-wrap", "card_3x4"), (".horizon-cover-wrap", "card_4x3")):
                        loc = page.locator(sel).first
                        if await loc.count():
                            await loc.screenshot(path=str(card_dir / f"channels_{tag}.png"))
                            tencent_logger.info(f"[cover] 已截封面卡片 {tag}")
                except Exception as _card_err:
                    tencent_logger.warning(f"[cover] 封面卡片截图失败: {_card_err}")
                # 等视频处理完（“发表”可点、封面入口已生成），否则手机预览点了没反应。
                await self._wait_ready_for_preview(page)
                btn = page.get_by_role("button", name="手机预览", exact=True)
                try:
                    await btn.scroll_into_view_if_needed(timeout=5000)
                except Exception:
                    pass
                await btn.dispatch_event("click")
                shot = None
                try:
                    import time as _time
                    out_dir = _previews_dir()
                    # 弹窗不是瞬时出现，轮询等待，别只等 2.5s。
                    dialog = page.locator(".weui-desktop-dialog__wrp:visible").last
                    for _ in range(30):
                        if await dialog.count():
                            break
                        await page.wait_for_timeout(1000)
                    shot = str(out_dir / f"channels_preview_{int(_time.time())}.png")
                    if await dialog.count():
                        await page.wait_for_timeout(1500)
                        await dialog.screenshot(path=shot)
                        tencent_logger.success("[preview] 已截取手机预览弹窗")
                    else:
                        await page.screenshot(path=shot)
                        tencent_logger.warning("[preview] 未等到预览弹窗，截整页")
                    try:
                        txt = await page.locator(".weui-desktop-dialog__wrp:visible").last.inner_text()
                        tencent_logger.info(f"[preview] 弹窗文本: {txt[:200]}")
                    except Exception:
                        pass
                except Exception as _shot_err:
                    tencent_logger.warning(f"预览截图失败: {_shot_err}")
                    shot = None
                self.draft_result = {"success": True, "platform": "channels", "preview_requested": True, "published": False, "preview_screenshot": shot,
                                    "cover_check": self.cover_check, "extras": self.extras_result}
            finally:
                await context.close()
                await browser.close()
            return
        if self.publish_date != 0:
            try:
                await try_close_guide(page, "channels")
            except Exception:
                pass
            await self.set_schedule_time_tencent(page, self.publish_date)
        # 短标题 / 清位置：与存草稿、手机预览同一步，保证发出去的和预览看到的一致
        await self._apply_extras(page)

        await self.click_publish(page)

        await context.storage_state(path=f"{self.account_file}")  # 保存cookie
        tencent_logger.success('  [-]cookie更新完毕！')
        await asyncio.sleep(2)  # 这里延迟是为了方便眼睛直观的观看
        # 关闭浏览器上下文和浏览器实例
        await context.close()
        await browser.close()

    # 视频号两处自定义封面：3:4 个人主页卡片、4:3 分享卡片
    COVER_TARGETS = (
        (".vertical-cover-wrap .edit-btn", "cover_3x4", "3:4 个人主页卡片"),
        (".horizon-cover-wrap .edit-btn", "cover_4x3", "4:3 分享卡片"),
    )

    async def _apply_extras(self, page) -> None:
        """短标题 / 位置 / 视频标注。幂等：已是目标值就跳过。

        草稿、手机预览、发表三条链路共用；视频号没有标题字段，短标题是唯一标题位。
        """
        # 短标题：显式传入优先，否则从标题推导；推导不出 6-16 字就留空并告警
        short = self.short_title or derive_short_title(self.title)
        self.extras_result["short_title"] = short
        if not short:
            tencent_logger.warning("[extras] 未提供短标题且无法从标题推导出 6-16 字，短标题留空")
        try:
            st = page.get_by_placeholder("填写短标题有机会获得更多流量")
            if short and await st.count():
                cur = await st.first.input_value()
                if cur.strip() != short:
                    await st.first.fill(short, timeout=6000)
                    tencent_logger.info(f"[extras] 短标题已填: {short}")
                self.extras_result["short_title_on_page"] = (await st.first.input_value()).strip()
        except Exception as e:
            tencent_logger.warning(f"[extras] 短标题失败: {e}")
        # 位置：点「位置」行，下拉第一项就是「不显示位置」
        try:
            import re as _re
            city_pat = _re.compile(r"^[\u4e00-\u9fa5]{2,8}市$")
            if await page.get_by_text(city_pat).count():
                opened = False
                try:
                    row = page.get_by_text("位置", exact=True).locator("xpath=following-sibling::div").first
                    if await row.count():
                        await row.click(timeout=6000)
                        opened = True
                except Exception:
                    pass
                if not opened:
                    await page.get_by_text(city_pat).first.click(timeout=5000)
                await page.wait_for_timeout(1400)
                for label in ("不显示位置", "清空位置"):
                    opt = page.get_by_text(label, exact=True)
                    if await opt.count():
                        await opt.first.click(timeout=5000)
                        tencent_logger.info(f"[extras] 位置已清: {label}")
                        self.extras_result["location"] = "cleared"
                        await page.wait_for_timeout(900)
                        break
                else:
                    self.extras_result["location"] = "not_cleared"
                    await page.keyboard.press("Escape")
            else:
                self.extras_result["location"] = "already_empty"
                tencent_logger.info("[extras] 位置已是空/不显示，跳过")
        except Exception as e:
            self.extras_result["location"] = f"failed: {e}"
            tencent_logger.warning(f"[extras] 位置处理失败: {e}")
        # 视频标注（单选，已选则跳过）
        want = getattr(self, "video_mark", "") or ""
        if not want:
            return
        try:
            panel = page.locator(".post-with-mark-tag").first
            if not await panel.count():
                return
            cur_txt = (await panel.inner_text()).strip()
            if want in cur_txt:
                tencent_logger.info(f"[extras] 视频标注已是 {want}，跳过")
                return
            await panel.get_by_text("选择视频标注", exact=True).click(force=True, timeout=8000)
            await page.wait_for_timeout(1500)
            await panel.get_by_text(want, exact=True).first.dispatch_event("click")
            await page.wait_for_timeout(1200)
            after = (await panel.inner_text()).strip().replace("\n", "|")
            tencent_logger.info(f"[extras] 视频标注 → {after}")
        except Exception as e:
            tencent_logger.warning(f"[extras] 视频标注失败: {e}")

    async def _inspect_and_capture(self, page) -> None:
        """只做核对：不点手机预览，滚动截完整发表页，导出页面文本与滚动信息。

        视频号后台把发表页放在 wujie iframe 里：主 frame 只有“视频号 · 助手”，
        正文、封面、声明全在 iframe 内。截图和滚动都必须针对那个 iframe 做。
        """
        out_dir = _previews_dir()
        for _ in range(2):
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass
            await page.wait_for_timeout(500)
        await self._wait_ready_for_preview(page)

        # 0) 补短标题（视频号没有标题字段，短标题是唯一可控标题位）
        try:
            st = page.get_by_placeholder("填写短标题有机会获得更多流量")
            short = self.short_title or derive_short_title(self.title)
            if short and await st.count():
                await st.first.fill(short, timeout=6000)
                tencent_logger.info(f"[inspect] 短标题已填: {short}")
        except Exception as e:
            tencent_logger.warning(f"[inspect] 短标题填写失败: {e}")

        # 0b) 位置：默认会带一个城市。点开「位置」行，下拉第一项就是清空（用户实测）
        try:
            import re as _re
            cleared = False
            opened = False
            try:
                row = page.get_by_text("位置", exact=True).locator("xpath=following-sibling::div").first
                if await row.count():
                    await row.click(timeout=6000)
                    opened = True
            except Exception:
                pass
            if not opened:
                city = page.get_by_text(_re.compile(r"^[\u4e00-\u9fa5]{2,8}市$"))
                if await city.count():
                    await city.first.click(timeout=5000)
                    opened = True
            await page.wait_for_timeout(1400)
            dropped = await page.evaluate(
                """() => {
                    const all = [];
                    const walk = (r) => { r.querySelectorAll('*').forEach(e => { all.push(e); if (e.shadowRoot) walk(e.shadowRoot); }); };
                    walk(document);
                    const vis = all.filter(e => e.children.length === 0 && (e.innerText || '').trim()
                        && e.getBoundingClientRect().width > 0);
                    return [...new Set(vis.map(e => (e.innerText || '').trim()))].slice(0, 40);
                }"""
            )
            tencent_logger.info(f"[inspect] 位置下拉可见文本: {dropped}")
            for label in ("不显示位置", "清空位置", "不显示"):
                opt = page.get_by_text(label, exact=True)
                if await opt.count():
                    try:
                        await opt.first.click(timeout=5000)
                        cleared = True
                        tencent_logger.info(f"[inspect] 位置已清: {label}")
                        await page.wait_for_timeout(900)
                        break
                    except Exception:
                        continue
            if not cleared:
                # 下拉第一项即清空：依次尝试几种下拉列表结构
                for sel in (".weui-desktop-dropdown__list:visible > div",
                            ".option-list-wrap:visible > div",
                            "[class*='dropdown']:visible [class*='item']"):
                    try:
                        items = page.locator(sel)
                        if not await items.count():
                            continue
                        first = items.first
                        if not await first.is_visible():
                            continue
                        txt = (await first.inner_text()).strip().replace("\n", "|")
                        await first.click(timeout=5000)
                        cleared = True
                        tencent_logger.info(f"[inspect] 位置下拉第一项已点: {txt} ({sel})")
                        await page.wait_for_timeout(900)
                        break
                    except Exception as sel_err:
                        tencent_logger.info(f"[inspect] 位置列表 {sel} 失败: {str(sel_err)[:60]}")
            if not cleared:
                tencent_logger.warning("[inspect] 位置未能清空")
                try:
                    await page.keyboard.press("Escape")
                except Exception:
                    pass
            else:
                rest = await page.get_by_text(_re.compile(r"^[\u4e00-\u9fa5]{2,8}市$")).count()
                tencent_logger.info(f"[inspect] 清理后城市名元素: {rest}")
        except Exception as e:
            tencent_logger.warning(f"[inspect] 位置清理失败: {e}")

        # 0c) 视频标注：点开下拉，列出选项并选「内容包含营销广告」/含广告项
        try:
            panel = page.locator(".post-with-mark-tag").first
            if await panel.count():
                await panel.get_by_text("选择视频标注", exact=True).click(force=True, timeout=8000)
                await page.wait_for_timeout(1500)
                texts = [t.strip() for t in (await panel.inner_text()).split("\n") if t.strip()]
                tencent_logger.info(f"[inspect] 视频标注选项: {texts}")
                want = getattr(self, "video_mark", "") or ""
                target = want if want and want in texts else next(
                    (t for t in texts if "广告" in t), None
                )
                if target:
                    await panel.get_by_text(target, exact=True).first.dispatch_event("click")
                    await page.wait_for_timeout(1200)
                    after = [t.strip() for t in (await panel.inner_text()).split("\n") if t.strip()]
                    tencent_logger.info(f"[inspect] 视频标注已选 {target} → {after}")
                else:
                    tencent_logger.warning("[inspect] 未找到广告类标注选项")
                    await page.keyboard.press("Escape")
        except Exception as e:
            tencent_logger.warning(f"[inspect] 视频标注设置失败: {e}")

        target_el = None
        target_frame = None
        for i in range(await page.locator("iframe").count()):
            el = page.locator("iframe").nth(i)
            try:
                meta = await el.evaluate(
                    "e => ({src: e.src, id: e.id, w: e.clientWidth, h: e.clientHeight, vis: e.offsetParent !== null})"
                )
            except Exception:
                continue
            tencent_logger.info(f"[inspect] iframe#{i}: {meta}")
            if target_el is None and meta.get("vis") and (meta.get("w") or 0) > 600:
                target_el = el
                src = (meta.get("src") or "").split("?")[0]
                for fr in page.frames:
                    if fr != page.main_frame and src and src in (fr.url or ""):
                        target_frame = fr
                        break
        if target_el is None:
            tencent_logger.warning("[inspect] 没找到主内容 iframe")
            target_el = page.locator("body")

        # 2) 文本核对：内容在 wujie 的 shadow DOM 里，普通 locator 读不到，走 JS 递归
        txt_dump = await page.evaluate(
            """() => {
                const all = [];
                const walk = (root) => {
                    root.querySelectorAll('*').forEach(el => {
                        all.push(el);
                        if (el.shadowRoot) walk(el.shadowRoot);
                    });
                };
                walk(document);
                const pick = (sel) => all.filter(e => e.matches && e.matches(sel))
                    .map(e => (e.innerText || e.textContent || '').trim());
                const inputs = all.filter(e => e.tagName === 'INPUT' || e.tagName === 'TEXTAREA')
                    .map(e => ({ph: e.placeholder || '', val: e.value || ''}));
                return {
                    editor: pick('.input-editor'),
                    v34: pick('.vertical-cover-wrap'),
                    h43: pick('.horizon-cover-wrap'),
                    mark: pick('.post-with-mark-tag'),
                    inputs: inputs.slice(0, 12),
                    buttons: all.filter(e => e.tagName === 'BUTTON' ||
                            (e.className || '').toString().includes('btn'))
                        .map(e => (e.innerText || '').trim())
                        .filter(t => t && t.length < 24).slice(0, 60),
                };
            }"""
        )
        try:
            (out_dir / "channels_page_text.txt").write_text(
                json.dumps(txt_dump, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tencent_logger.info(f"[inspect] 文本已导出: {json.dumps(txt_dump, ensure_ascii=False)[:1200]}")
        except Exception as e:
            tencent_logger.warning(f"[inspect] 文本导出失败: {e}")

        # 3) 分段滚动截图：滚动发生在 shadow DOM 内，用 JS 直接设 scrollTop
        scroll_js = """(top) => {
            const list = [];
            const walk = (root) => {
                root.querySelectorAll('*').forEach(el => {
                    if (el.shadowRoot) walk(el.shadowRoot);
                    if (el.scrollHeight > el.clientHeight + 100 && el.clientHeight > 200) list.push(el);
                });
            };
            walk(document);
            list.sort((a, b) => b.scrollHeight - a.scrollHeight);
            const el = list[0];
            if (el) {
                el.scrollTop = top;
                return {sh: el.scrollHeight, ch: el.clientHeight,
                        cls: (el.className || '').toString().slice(0, 50)};
            }
            return {sh: document.documentElement.scrollHeight, ch: window.innerHeight, cls: 'window'};
        }"""
        shots = []
        try:
            first = await page.evaluate(scroll_js, 0)
            tencent_logger.info(f"[inspect] 滚动容器: {first}")
            total = int(first.get("sh") or 0)
            view = int(first.get("ch") or 720)
            pages = max(1, min(10, (total + view - 1) // max(view, 1)))
            for i in range(pages):
                await page.evaluate(scroll_js, i * view)
                await page.wait_for_timeout(700)
                p = str(out_dir / f"channels_full_{i}.png")
                await page.screenshot(path=p)
                shots.append(p)
            tencent_logger.success(f"[inspect] 已保存 {len(shots)} 张分屏截图（共 {total}px / 每屏 {view}px）")
        except Exception as e:
            tencent_logger.warning(f"[inspect] 分段截图失败: {e}")
        self.inspect_shots = shots

    async def _wait_ready_for_preview(self, page) -> None:
        """手机预览/封面前的就绪等待：等视频处理完、发表按钮可用、封面卡片入口出现。

        上传完成不等于平台处理完成；按钮还是 loading 时点“手机预览”不会弹码。
        """
        deadline = 180
        waited = 0
        while waited < deadline:
            try:
                btn = page.get_by_role("button", name="发表").first
                cls = (await btn.get_attribute("class")) or "" if await btn.count() else "missing"
                cover_ok = await page.locator(".vertical-cover-wrap .edit-btn, .horizon-cover-wrap .edit-btn").count()
                if "missing" not in cls and "weui-desktop-btn_disabled" not in cls and cover_ok:
                    tencent_logger.info(f"[ready] 发表可点且封面入口已生成（{waited}s）")
                    return
            except Exception:
                pass
            await page.wait_for_timeout(2000)
            waited += 2
            if waited % 20 == 0:
                tencent_logger.info(f"[ready] 等待视频处理完成… {waited}s")
        tencent_logger.warning("[ready] 等待超时，仍继续点手机预览")

    async def _apply_covers(self, page) -> None:
        """上传完成后写入自定义封面（发布/存草稿/预览共用）。

        `_upload_cover` 会点开“编辑…卡片”弹窗上传图片。封面入口只有在上传完成、
        平台生成预览帧之后才进 DOM，所以这里先整体等一次选择器，再逐个写入。
        指定了封面就必须写入并通过核验：任一槽位失败直接报错（预览/草稿即失败，
        发布链路在点「发表」之前中止），不再静默保留视频截帧。
        """
        targets = [(sel, getattr(self, attr, ""), label, attr) for sel, attr, label in self.COVER_TARGETS]
        if not any(path for _sel, path, _label, _attr in targets):
            return
        # 视频处理完、封面卡片入口生成后才会有“编辑”，先等就绪，别 20s 就判死。
        await self._wait_ready_for_preview(page)
        try:
            await page.wait_for_selector(",".join(sel for sel, _p, _l, _a in targets), timeout=20000)
        except Exception as wait_err:
            raise RuntimeError(f"视频号封面编辑入口未出现，无法写入自定义封面: {wait_err}")
        for selector, path, label, attr in targets:
            if not path:
                continue
            n_card = await page.locator(selector.split(" .edit-btn")[0]).count()
            tencent_logger.info(f"[cover] {label} 卡片数={n_card}")
            if not await page.locator(selector).count():
                self.cover_check[attr] = {"passed": False, "error": f"页面没有 {label} 入口"}
                continue
            last_err = ""
            for attempt in range(2):
                try:
                    self.cover_check[attr] = await self._upload_cover(page, selector, path)
                    break
                except Exception as cover_err:
                    last_err = str(cover_err)
                    tencent_logger.warning(f"[cover] {label} 第 {attempt + 1} 轮未写入: {cover_err}")
                    for _ in range(2):
                        try:
                            await page.keyboard.press("Escape")
                        except Exception:
                            pass
                        await page.wait_for_timeout(600)
                    await page.wait_for_timeout(1200)
            else:
                self.cover_check[attr] = {"passed": False, "error": last_err}
        failed = {k: v for k, v in self.cover_check.items() if not v.get("passed")}
        if failed:
            raise RuntimeError(f"视频号封面核验未通过，已停止（未发表）: {json.dumps(failed, ensure_ascii=False)}")

    async def _upload_cover(self, page, edit_selector: str, path: str) -> dict:
        """视频号封面：卡片“编辑”→ 弹窗“上传封面”→ 确认 → 核验卡片。

        只在封面弹窗内部找上传入口；成功 = 点到确认 + 弹窗关闭 + 卡片截图与源图一致。
        返回该槽位的核验结果（mae、截图路径、passed）。
        """
        import time as _t
        dbg_dir = _previews_dir()
        stamp = int(_t.time())

        async def snap(tag: str) -> str:
            f = str(dbg_dir / f"cover_{tag}_{stamp}.png")
            try:
                await page.screenshot(path=f)
            except Exception:
                pass
            return f

        card_sel = edit_selector.split(" .edit-btn")[0]

        async def card_shot(tag: str) -> str:
            """卡片元素截图，返回路径；失败返回空串。"""
            f = dbg_dir / f"cover_{tag}_{stamp}.png"
            try:
                loc = page.locator(card_sel).first
                if not await loc.count():
                    return ""
                await loc.screenshot(path=str(f))
                return str(f)
            except Exception:
                return ""

        before_shot = await card_shot("card_before")

        # 1) 打开封面弹窗：优先点卡片里的编辑按钮，失败则点整张卡片
        card = page.locator(edit_selector.split(" .edit-btn")[0]).first
        opened = False
        for act in ("btn", "hover", "card", "js"):
            try:
                if act == "btn":
                    target = page.locator(edit_selector).first
                    await target.scroll_into_view_if_needed(timeout=4000)
                    await target.click(timeout=6000, force=True)
                elif act == "hover":
                    await card.hover(timeout=5000)
                    await page.wait_for_timeout(700)
                    await page.locator(edit_selector).first.click(timeout=6000)
                elif act == "card":
                    await card.click(timeout=6000, force=True)
                else:
                    await card.evaluate("el => { const b = el.querySelector('.edit-btn') || el; b.click(); }")
            except Exception:
                continue
            for _ in range(20):
                # 平台可能先问「使用此素材作为封面？」（上一张上传的素材还在），
                # 不点“使用素材”就永远等不到裁剪弹窗。这里只为进入弹窗，之后仍必须注入本槽位图片并核验。
                try:
                    ask = page.get_by_text("使用此素材作为封面", exact=False)
                    if await ask.count():
                        use = page.get_by_text("使用素材", exact=True)
                        for j in range(await use.count()):
                            uel = use.nth(j)
                            if await uel.is_visible():
                                await uel.click(timeout=4000)
                                tencent_logger.info("[cover] 已处理「使用此素材作为封面」浮层（仅用于进入弹窗）")
                                await page.wait_for_timeout(1600)
                                break
                except Exception:
                    pass
                dlg = page.locator(".weui-desktop-dialog__wrp:visible").last
                if await dlg.count():
                    body = ""
                    try:
                        body = (await dlg.inner_text())[:400].replace("\n", "|")
                    except Exception:
                        pass
                    tencent_logger.info(f"[cover] 弹窗已出现: {body}")
                    opened = True
                    break
                await page.wait_for_timeout(1000)
            if opened:
                break
        if not opened:
            f = await snap("fail_noeditor")
            raise RuntimeError(f"视频号封面弹窗未出现；debug={f}")

        dialog = page.locator(".weui-desktop-dialog__wrp:visible").last
        # 弹窗内现有图片地址，用来判断新图是否真的进了裁剪框
        dialog_imgs_js = """() => {
            const all = [];
            const walk = (r) => { r.querySelectorAll('*').forEach(e => {
                all.push(e); if (e.shadowRoot) walk(e.shadowRoot); }); };
            walk(document);
            const dlgs = all.filter(e => e.matches && e.matches('.weui-desktop-dialog__wrp')
                && e.getBoundingClientRect().width > 200);
            const dlg = dlgs[dlgs.length - 1];
            if (!dlg) return [];
            const out = [];
            dlg.querySelectorAll('img').forEach(i => out.push(
                {src: (i.currentSrc || i.src || '').slice(0, 120), ok: i.complete && i.naturalWidth > 0}));
            dlg.querySelectorAll('*').forEach(e => {
                const bg = (e.ownerDocument.defaultView || window).getComputedStyle(e).backgroundImage || '';
                if (bg.includes('blob:') || bg.includes('data:image')) out.push({src: bg.slice(0, 120), ok: true});
            });
            return out;
        }"""
        try:
            baseline = {i["src"] for i in await page.evaluate(dialog_imgs_js)}
        except Exception:
            baseline = set()
        # 2) 上传封面图。发表页在 wujie 的 shadow DOM 里，直接 set_input_files 只改 value、
        #    不触发平台的预览逻辑（实测弹窗关了但卡片还是截帧）。优先用该文档自己的
        #    File/DataTransfer 构造文件再派发 change。只用弹窗内部的输入框。
        await page.wait_for_timeout(1200)
        uploaded = False
        try:
            import base64 as _b64
            b64 = _b64.b64encode(Path(path).read_bytes()).decode()
            mime = "image/png" if str(path).lower().endswith(".png") else "image/jpeg"
            js_res = await page.evaluate(
                """([b64, name, mime]) => {
                    const all = [];
                    const walk = (r) => { r.querySelectorAll('*').forEach(e => {
                        all.push(e); if (e.shadowRoot) walk(e.shadowRoot); }); };
                    walk(document);
                    const dlgs = all.filter(e => e.matches && e.matches('.weui-desktop-dialog__wrp')
                        && e.getBoundingClientRect().width > 200);
                    const dlg = dlgs[dlgs.length - 1];
                    if (!dlg) return 'no-dialog';
                    const input = dlg.querySelector('input[type=file]');
                    if (!input) return 'no-input';
                    const W = input.ownerDocument.defaultView || window;
                    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
                    const file = new W.File([bytes], name, {type: mime});
                    const dt = new W.DataTransfer();
                    dt.items.add(file);
                    input.files = dt.files;
                    input.dispatchEvent(new W.Event('change', {bubbles: true}));
                    return 'ok:' + file.size;
                }""",
                [b64, Path(path).name, mime],
            )
            tencent_logger.info(f"[cover] JS 注入图片: {js_res}")
            uploaded = str(js_res).startswith("ok")
        except Exception as js_err:
            tencent_logger.info(f"[cover] JS 注入失败: {str(js_err)[:120]}")
        if not uploaded:
            try:
                trigger = dialog.get_by_text("上传封面", exact=False).first
                if await trigger.count():
                    async with page.expect_file_chooser(timeout=6000) as fc:
                        await trigger.click(timeout=6000, force=True)
                    chooser = await fc.value
                    await chooser.set_files(path)
                    tencent_logger.info("[cover] filechooser 上传完成")
                    uploaded = True
            except Exception as fc_err:
                tencent_logger.info(f"[cover] filechooser 失败: {str(fc_err)[:100]}")
        if not uploaded:
            inputs = dialog.locator("input[type=file]")
            n = await inputs.count()
            if not n:
                f = await snap("fail_noinput")
                raise RuntimeError(f"封面弹窗内无上传入口；debug={f}")
            await inputs.last.set_input_files(path)
            tencent_logger.info(f"[cover] 兜底 set_input_files（弹窗内 {n} 个输入）")
        # 轮询裁剪框里出现新图片（最多 15s），代替固定等待
        loaded = False
        for _ in range(30):
            try:
                imgs = await page.evaluate(dialog_imgs_js)
                if any(i["ok"] and i["src"] and i["src"] not in baseline for i in imgs):
                    loaded = True
                    break
            except Exception:
                pass
            await page.wait_for_timeout(500)
        if loaded:
            tencent_logger.info("[cover] 裁剪框已加载新图片")
        else:
            tencent_logger.warning("[cover] 15s 内未检测到裁剪框新图片，继续确认，以确认后的卡片核验为准")
        await page.wait_for_timeout(800)
        await snap("after_upload")

        async def dialog_visible() -> bool:
            try:
                return bool(await page.locator(".weui-desktop-dialog__wrp:visible").count())
            except Exception:
                return False

        async def snap_dialog(tag: str) -> str:
            f = str(dbg_dir / f"cover_{tag}_{stamp}.png")
            try:
                dlg = page.locator(".weui-desktop-dialog__wrp:visible").last
                if await dlg.count():
                    await dlg.screenshot(path=f)
                else:
                    await page.screenshot(path=f)
            except Exception:
                pass
            return f

        # 2b) 平台会弹「使用此素材作为封面?」→ 使用素材（weui 里是 div/span，不是 role=button）
        try:
            use = page.get_by_text("使用素材", exact=True)
            for i in range(await use.count()):
                el = use.nth(i)
                try:
                    if await el.is_visible():
                        await el.click(timeout=5000)
                        tencent_logger.info("[cover] 已点 使用素材")
                        await page.wait_for_timeout(1800)
                        break
                except Exception:
                    continue
        except Exception as use_err:
            tencent_logger.info(f"[cover] 使用素材层跳过: {str(use_err)[:80]}")

        # 3) 确认：按钮在弹窗底部，weui 按钮不是 role=button（弹窗文本里是“取消确认”粘连）
        clicked = False
        dlg = page.locator(".weui-desktop-dialog__wrp:visible").last
        for sel in (":text-is('确认')", ".weui-desktop-btn_primary", "button:has-text('确认')"):
            try:
                cand = dlg.locator(sel)
                for i in range(await cand.count()):
                    b = cand.nth(i)
                    try:
                        if await b.is_visible():
                            await b.click(timeout=5000)
                            clicked = True
                            tencent_logger.info(f"[cover] 已点确认（{sel}）")
                            break
                    except Exception:
                        continue
            except Exception as click_err:
                tencent_logger.info(f"[cover] 确认定位失败 {sel}: {str(click_err)[:80]}")
            if clicked:
                break
        if not clicked:
            f = await snap_dialog("fail_noconfirm")
            raise RuntimeError(f"封面弹窗未点到「确认」；debug={f}")
        await page.wait_for_timeout(3000)
        # 判定必须看弹窗根节点，页面级“上传封面”文本在别处也存在，会误判未关闭
        closed = False
        for _ in range(15):
            if not await dialog_visible():
                closed = True
                break
            await page.wait_for_timeout(1000)
        if not closed:
            f = await snap_dialog("fail_stillopen")
            try:
                txt = (await page.locator(".weui-desktop-dialog__wrp:visible").last.inner_text())[:300].replace("\n", "|")
            except Exception:
                txt = ""
            raise RuntimeError(f"封面弹窗未关闭；debug={f} 弹窗文本={txt}")

        # 4) 核验：卡片截图要和源图一致，并且相对上传前截帧确实变了（卡片刷新可能慢，轮询 10s）
        result = {"passed": False, "source": str(path), "card_before": before_shot, "card_after": "",
                  "mae_source": None, "mae_before": None}
        try:
            import PIL  # noqa: F401
        except ImportError:
            result.update(passed=True, verified=False, warning="未安装 PIL，跳过像素核验")
            tencent_logger.warning("[cover] 未安装 PIL，跳过封面像素核验")
            return result
        for _ in range(10):
            await page.wait_for_timeout(1000)
            after_shot = await card_shot("card_after")
            if not after_shot:
                continue
            result["card_after"] = after_shot
            result["mae_source"] = cover_mae(after_shot, path)
            # 上传前卡片若本来就是这张源图（重复写入），不要求“变化”
            already = bool(before_shot) and cover_mae(before_shot, path) <= COVER_MAE_PASS
            result["mae_before"] = cover_mae(after_shot, before_shot, fit=False) if before_shot else None
            changed = already or (result["mae_before"] is not None and result["mae_before"] > COVER_MAE_CHANGED)
            if result["mae_source"] <= COVER_MAE_PASS and changed:
                result["passed"] = True
                result["verified"] = True
                tencent_logger.success(
                    f"[cover] 核验通过 mae_source={result['mae_source']} mae_before={result['mae_before']}")
                return result
        raise RuntimeError(
            f"封面核验未通过: mae_source={result['mae_source']}（需 <= {COVER_MAE_PASS}），"
            f"mae_before={result['mae_before']}（需 > {COVER_MAE_CHANGED}）；card={result['card_after']}")

    async def _save_draft(self, page, context) -> dict:
        screenshot = ""
        if self.debug:
            screenshot = str(Path(__file__).resolve().parents[2] / "logs" / "channels_draft_before_save.png")
            await page.screenshot(path=screenshot, full_page=True)
        await page.get_by_role("button", name="保存草稿", exact=True).dispatch_event("click")
        await page.wait_for_timeout(4000)
        await page.goto(CHANNELS_DRAFT_URL, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(6000)
        found = await page.get_by_text(self.title, exact=False).count()
        if not found:
            raise RuntimeError("保存后未在视频号草稿箱找到这条内容")
        await context.storage_state(path=f"{self.account_file}")
        return {
            "success": True,
            "platform": "channels",
            "saved_as": "draft",
            "published": False,
            "draft_list_url": CHANNELS_DRAFT_URL,
            "page_screenshot": screenshot,
        }

    async def add_short_title(self, page):
        short_title_element = page.get_by_text("短标题", exact=True).locator("..").locator(
            "xpath=following-sibling::div").locator(
            'span input[type="text"]')
        if await short_title_element.count():
            short_title = self.short_title or derive_short_title(self.title)
            if short_title:
                await short_title_element.fill(short_title)

    # 「发表」点击上限与确认时长：两道界限都到了就停，绝不无限点击
    PUBLISH_CLICK_MAX_ATTEMPTS = 3
    PUBLISH_CONFIRM_TIMEOUT_S = 90.0
    PUBLISH_POLL_INTERVAL_S = 1.0
    POST_LIST_MARKER = "platform/post/list"

    async def click_publish(self, page, *, max_attempts=None, confirm_timeout=None, poll_interval=None):
        """点击「发表」并等待跳转作品列表；结果写入 self.publish_result 并返回。

        - 只有确定上一次点击没有送达（找不到按钮 / Playwright 可操作性等待超时）才会重试，最多 max_attempts 次；
        - 点击一旦可能送达，就不再点第二次（避免重复发表），只在 confirm_timeout 内等待跳转；
        - 跳转作品列表 → status=submitted（页面跳转证据，不等于已回读平台作品状态）；
        - 已点击但超时未确认 → status=unknown、needs_verification=True，调用方不得自动重试发表。
        """
        attempts_max = int(max_attempts or self.PUBLISH_CLICK_MAX_ATTEMPTS)
        timeout = float(confirm_timeout or self.PUBLISH_CONFIRM_TIMEOUT_S)
        interval = float(poll_interval or self.PUBLISH_POLL_INTERVAL_S)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        attempts = 0
        clicked = False
        last_error = ""

        def _on_post_list() -> bool:
            try:
                return self.POST_LIST_MARKER in str(page.url or "")
            except Exception:
                return False

        while True:
            if _on_post_list():
                tencent_logger.success("  [-]已跳转作品列表，视频号发表已提交")
                self.publish_result = {
                    "success": True, "status": "submitted", "verified_by": "post_list_redirect",
                    "url": str(page.url), "click_attempts": attempts, "platform_readback": "not_performed",
                }
                return self.publish_result
            if loop.time() >= deadline:
                break
            if not clicked:
                if attempts >= attempts_max:
                    break
                attempts += 1
                try:
                    publish_button = page.locator('button.weui-desktop-btn_primary:has-text("发表")')
                    if await publish_button.count() == 0:
                        publish_button = page.locator('div.form-btns button:has-text("发表")')
                    if await publish_button.count() == 0:
                        last_error = "未找到「发表」按钮"
                    else:
                        # 只点一次：旧实现 dispatch_event + click 会连点两下
                        await publish_button.first.click(timeout=5000)
                        clicked = True
                        tencent_logger.info(f"  [-] 已点击「发表」（第 {attempts} 次尝试），等待跳转作品列表")
                except Exception as e:  # noqa: BLE001
                    last_error = f"{type(e).__name__}: {e}"
                    if type(e).__name__ != "TimeoutError":
                        # 非可操作性超时的异常无法排除点击已送达：按已点击处理，不再重点
                        clicked = True
                    tencent_logger.warning(f"  [-] 点击「发表」异常: {last_error}")
            await asyncio.sleep(interval)

        if clicked:
            message = (f"已点击「发表」但 {int(timeout)} 秒内未确认跳转作品列表：可能已经发表，"
                       "请到视频号助手作品列表核实；不要直接重试，以免重复发表")
            status = "unknown"
        else:
            message = f"「发表」未能点击（{attempts} 次尝试）：{last_error or '超时'}；未提交"
            status = "not_clicked"
        tencent_logger.error(f"  [-] {message}")
        self.publish_result = {
            "success": False, "status": status, "needs_verification": clicked, "message": message,
            "url": str(getattr(page, "url", "") or ""), "click_attempts": attempts, "last_error": last_error,
            "platform_readback": "not_performed",
        }
        return self.publish_result

    async def detect_upload_status(self, page):
        """检测视频上传状态（优化版：缩短轮询间隔，增加进度反馈）"""
        upload_start_time = asyncio.get_event_loop().time()
        last_log_time = upload_start_time
        check_count = 0

        while True:
            check_count += 1
            current_time = asyncio.get_event_loop().time()
            elapsed = int(current_time - upload_start_time)

            try:
                # 检查"发表"按钮状态
                publish_btn = page.get_by_role("button", name="发表")
                btn_class = await publish_btn.get_attribute('class')

                if btn_class and "weui-desktop-btn_disabled" not in btn_class:
                    tencent_logger.success(f"  [-]视频上传完毕（耗时 {elapsed} 秒）")
                    break

                # 检查是否有上传错误
                if await page.locator('div.status-msg.error').count() > 0:
                    if await page.locator('div.media-status-content div.tag-inner:has-text("删除")').count() > 0:
                        tencent_logger.error("  [-] 发现上传出错了...准备重试")
                        await self.handle_upload_error(page)
                        upload_start_time = asyncio.get_event_loop().time()  # 重置计时
                        continue

                # 尝试获取上传进度（如果页面有显示）
                progress_text = ""
                try:
                    # 常见的进度显示选择器
                    progress_selectors = [
                        'div.upload-progress',
                        'span.progress-text',
                        'div.percent',
                        'div:has-text("%")',
                    ]
                    for selector in progress_selectors:
                        progress_elem = page.locator(selector).first
                        if await progress_elem.count() > 0:
                            progress_text = await progress_elem.inner_text()
                            break
                except Exception:
                    pass

                # 每 5 秒输出一次日志（避免刷屏）
                if current_time - last_log_time >= 5:
                    if progress_text:
                        tencent_logger.info(f"  [-] 上传中... {progress_text} (已用 {elapsed}s, 检查 {check_count} 次)")
                    else:
                        tencent_logger.info(f"  [-] 上传中... (已用 {elapsed}s, 检查 {check_count} 次)")
                    last_log_time = current_time

                # 优化：缩短轮询间隔到 0.5 秒（响应更快）
                await asyncio.sleep(0.5)

            except Exception as e:
                # 出现异常时也缩短间隔
                tencent_logger.debug(f"  [-] 状态检查异常: {e}")
                await asyncio.sleep(0.5)

    async def add_title_tags(self, page):
        # 2025: selector updated to .input-editor
        await page.locator(".input-editor").click()
        desc = getattr(self, "description", "") or ""
        # 描述已以标题开头时不再重复敲标题
        if self.title and not desc.strip().startswith(str(self.title).strip()):
            await page.keyboard.type(self.title)
            await page.keyboard.press("Enter")
        if desc:
            await page.keyboard.type(self.description)
            await page.keyboard.press("Enter")
        for index, tag in enumerate(self.tags, start=1):
            await page.keyboard.type("#" + tag)
            await page.keyboard.press("Space")
        tencent_logger.info(f"成功添加hashtag: {len(self.tags)}")

    async def add_collection(self, page):
        collection_elements = page.get_by_text("添加到合集").locator("xpath=following-sibling::div").locator(
            '.option-list-wrap > div')
        if await collection_elements.count() > 1:
            await page.get_by_text("添加到合集").locator("xpath=following-sibling::div").click()
            await collection_elements.first.click()

    async def add_video_mark(self, page):
        panel = page.locator(".post-with-mark-tag")
        await panel.get_by_text("选择视频标注", exact=True).click(force=True, timeout=5000)
        option = panel.get_by_text(self.video_mark, exact=True).first
        if not await option.count():
            raise RuntimeError(f"视频号没有视频标注选项：{self.video_mark}")
        # The dropdown keeps inactive options in a hidden overlay. Dispatching
        # to the exact option invokes Vue's handler even when the overlay is hidden.
        await option.dispatch_event("click")
        selected = panel.get_by_text(self.video_mark, exact=True)
        if not any([await item.is_visible() for item in await selected.all()]):
            raise RuntimeError(f"视频号标注未生效：{self.video_mark}")

    async def add_original(self, page):
        """用户显式选择后才操作；找不到控件或弹窗时不伪称已声明。"""
        checkbox = page.locator('div.declare-original-checkbox input.ant-checkbox-input')
        if await checkbox.count():
            if await checkbox.is_disabled():
                raise RuntimeError("当前视频号账号不支持声明原创")
            if not await checkbox.is_checked():
                await checkbox.click()
            dialog = page.locator('div.declare-original-dialog:visible')
            if await dialog.count():
                terms = dialog.locator('input.ant-checkbox-input:visible').first
                if not await terms.is_checked():
                    await terms.click()
                await dialog.get_by_role("button", name="声明原创").click()
            return

        legacy = page.get_by_label("视频为原创")
        if await legacy.count():
            await legacy.check()
            terms = page.locator('label:has-text("我已阅读并同意")')
            if await terms.count():
                checkbox = terms.locator('input[type="checkbox"]')
                if not await checkbox.is_checked():
                    await terms.click()
                await page.get_by_role("button", name="声明原创").click()
            return
        raise RuntimeError("视频号页面未找到声明原创选项")

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)
