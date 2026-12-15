"""微信公众号（mp.weixin.qq.com）图文预览与存草稿上传器。

仅支持「预览（preview_only）」与「存草稿（save_draft）」，绝不触发群发或发表：
- 网络层强制拦截所有群发/发表接口（masssend / freepublish / publish）；
- 预览模式额外拦截草稿写入接口（operate_appmsg），只做填表 + 截图 + 字段回读。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from loguru import logger

from myUtils.browser_context import launch_optional_browser
from utils.automation_provider import async_playwright

MP_HOME_URL = "https://mp.weixin.qq.com/"
MP_PUBLISH_PATH_TOKENS = (
    "/cgi-bin/masssend",
    "/cgi-bin/freepublish",
    "/cgi-bin/masssendpage",
    "/cgi-bin/appmsgpublish",
)
MP_DRAFT_WRITE_SUBS = ("create", "update", "save", "add")


class WechatMPAuthError(RuntimeError):
    """公众号登录态失效或缺失。"""


class WechatMPPublishBlocked(RuntimeError):
    """安全护栏触发：禁止在预览/草稿模式下触发公众号群发或发表。"""


def is_wechat_mp_publish_request(method: str, url: str) -> bool:
    """判断是否为公众号群发/发表请求（预览与草稿模式一律拦截）。"""
    if method.upper() == "GET":
        return False
    parsed = urlparse(url)
    path = (parsed.path or "").lower()
    query = (parsed.query or "").lower()
    if any(token in path for token in MP_PUBLISH_PATH_TOKENS):
        return True
    if "/cgi-bin/operate_appmsg" in path and "publish" in query:
        return True
    return False


def is_wechat_mp_draft_write_request(method: str, url: str) -> bool:
    """判断是否为公众号草稿写入请求（预览模式额外拦截，存草稿模式放行）。"""
    if method.upper() == "GET":
        return False
    parsed = urlparse(url)
    path = (parsed.path or "").lower()
    if "/cgi-bin/operate_appmsg" not in path:
        return False
    params = parse_qs(parsed.query or "")
    sub = (params.get("sub") or [""])[0].lower()
    if sub in MP_DRAFT_WRITE_SUBS:
        return True
    return "sub=create" in (parsed.query or "").lower() or "sub=update" in (parsed.query or "").lower()


def _extract_token(url: str) -> str:
    params = parse_qs(urlparse(url).query or "")
    token = (params.get("token") or [""])[0].strip()
    if token:
        return token
    m = re.search(r"[?&]token=(\d+)", url or "")
    return m.group(1) if m else ""


def _preview_dir() -> Path:
    from fastapi_app.core.config import settings
    target = Path(settings.DATA_DIR) / "previews" / "wechat_mp"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _load_storage_state(account_file: str) -> Dict[str, Any]:
    path = Path(account_file)
    if not path.is_file():
        raise WechatMPAuthError(f"公众号账号 cookie 文件不存在: {account_file}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("cookies"), list):
        return raw
    if isinstance(raw, dict) and isinstance(raw.get("cookie"), dict) and isinstance(raw["cookie"].get("cookies"), list):
        return raw["cookie"]
    raise WechatMPAuthError("公众号账号 cookie 文件格式无效，缺少 cookies 列表")


async def cookie_auth(account_file: str, *, headless: bool = True) -> bool:
    """校验公众号 storage_state 是否仍可进入 mp.weixin.qq.com 后台并拿到 token。"""
    try:
        storage_state = _load_storage_state(account_file)
    except Exception:
        return False
    async with async_playwright() as playwright:
        browser = await launch_optional_browser(playwright, platform="wechat_mp", headless=headless)
        try:
            context = await browser.new_context(
                storage_state=storage_state,
                viewport={"width": 1366, "height": 900},
                locale="zh-CN",
            )
            page = await context.new_page()
            await page.goto(MP_HOME_URL, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)
            return bool(_extract_token(page.url))
        except Exception:
            return False
        finally:
            await browser.close()


class WechatMPNote:
    """微信公众号图文预览 / 存草稿执行器（不包含群发/发表路径）。"""

    def __init__(
        self,
        *,
        account_file: str,
        title: str,
        content: str = "",
        images: Optional[List[str]] = None,
        cover_image: str = "",
        author: str = "",
        digest: str = "",
        tags: Optional[List[str]] = None,
        mode: str = "article",
        preview_only: bool = False,
        save_draft: bool = False,
        headless: bool = True,
        debug: bool = False,
    ):
        if preview_only and save_draft:
            raise ValueError("preview_only 与 save_draft 不能同时为 True")
        if not (preview_only or save_draft):
            raise WechatMPPublishBlocked("微信公众号工具仅允许预览或存草稿，禁止直接群发/发表")
        self.account_file = str(account_file or "").strip()
        self.title = str(title or "").strip()
        self.content = str(content or "")
        self.images = [str(p).strip() for p in (images or []) if str(p).strip()]
        self.cover_image = str(cover_image or "").strip() or (self.images[0] if self.images else "")
        self.author = str(author or "").strip()
        self.digest = str(digest or "").strip()
        self.tags = [str(t).strip().lstrip("#") for t in (tags or []) if str(t).strip()]
        self.mode = str(mode or "article").strip().lower()
        if self.mode not in ("article", "image_text"):
            raise ValueError("mode 仅支持 'article'（公众号文章图文）或 'image_text'（图片消息/小绿书）")
        self.preview_only = bool(preview_only)
        self.save_draft = bool(save_draft)
        self.headless = bool(headless)
        self.debug = bool(debug)
        self.preview_result: Optional[Dict[str, Any]] = None
        self.draft_result: Optional[Dict[str, Any]] = None

    def validate_args(self) -> Dict[str, Any]:
        if not self.title:
            raise ValueError("公众号图文标题 title 必填")
        if len(self.title) > 64:
            raise ValueError(f"公众号标题超过 64 字上限（当前 {len(self.title)} 字），已拒绝")
        if self.author and len(self.author) > 16:
            raise ValueError(f"公众号作者名超过 16 字上限（当前 {len(self.author)} 字），已拒绝")
        if self.digest and len(self.digest) > 120:
            raise ValueError(f"公众号摘要超过 120 字上限（当前 {len(self.digest)} 字），已拒绝")
        for img in self.images:
            if not Path(img).is_file():
                raise ValueError(f"图文图片文件不存在: {img}")
        if self.cover_image and not Path(self.cover_image).is_file():
            raise ValueError(f"封面图片文件不存在: {self.cover_image}")
        return _load_storage_state(self.account_file)

    async def main(self) -> Dict[str, Any]:
        storage_state = self.validate_args()
        blocked_requests: List[str] = []
        draft_responses: List[Dict[str, Any]] = []

        async with async_playwright() as playwright:
            browser = await launch_optional_browser(playwright, platform="wechat_mp", headless=self.headless)
            try:
                context = await browser.new_context(
                    storage_state=storage_state,
                    viewport={"width": 1440, "height": 960},
                    locale="zh-CN",
                )

                async def guard(route):
                    req = route.request
                    if is_wechat_mp_publish_request(req.method, req.url):
                        blocked_requests.append(urlparse(req.url).path)
                        await route.abort()
                        return
                    if self.preview_only and is_wechat_mp_draft_write_request(req.method, req.url):
                        blocked_requests.append(urlparse(req.url).path)
                        await route.abort()
                        return
                    await route.continue_()

                async def on_response(response):
                    if is_wechat_mp_draft_write_request(response.request.method, response.url):
                        body: Dict[str, Any] = {}
                        try:
                            body = await response.json()
                        except Exception:
                            body = {}
                        draft_responses.append({
                            "path": urlparse(response.url).path,
                            "status": response.status,
                            "ret": (body.get("base_resp") or {}).get("ret"),
                            "appMsgId": body.get("appMsgId") or body.get("appmsgid"),
                        })

                await context.route("**/*", guard)
                context.on("response", on_response)

                page = await context.new_page()
                await page.goto(MP_HOME_URL, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(2500)
                token = _extract_token(page.url)
                if not token:
                    raise WechatMPAuthError("公众号登录态已失效或未进入后台首页，请重新扫码登录")

                # type=10 为公众号图文文章，type=77 为图片消息（小绿书）
                msg_type = "77" if self.mode == "image_text" else "10"
                editor_url = (
                    f"https://mp.weixin.qq.com/cgi-bin/appmsg"
                    f"?t=media/appmsg_edit_v2&action=edit&isNew=1&type={msg_type}"
                    f"&createType=0&token={token}&lang=zh_CN"
                )
                await page.goto(editor_url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(3000)

                # 1. 标题
                title_input = page.locator("#title, textarea[placeholder*='请输入标题'], input[placeholder*='请输入标题']").first
                await title_input.wait_for(state="visible", timeout=20000)
                await title_input.fill(self.title)

                # 2. 作者（可选）
                if self.author:
                    author_input = page.locator("#author, input[placeholder*='作者']").first
                    if await author_input.count():
                        await author_input.fill(self.author)

                # 3. 正文（含话题标签）
                full_body = self.content
                if self.tags:
                    tag_line = " ".join(f"#{t}" for t in self.tags)
                    full_body = f"{full_body}\n\n{tag_line}".strip() if full_body else tag_line
                if full_body:
                    editor = page.locator(".ProseMirror[contenteditable='true'], [contenteditable='true'].edui-body-container").first
                    if await editor.count():
                        await editor.click(timeout=5000)
                        await editor.fill(full_body)

                # 4. 摘要（可选）
                if self.digest:
                    digest_input = page.locator("#js_description, textarea[placeholder*='摘要']").first
                    if await digest_input.count():
                        await digest_input.fill(self.digest)

                # 5. 图片上传（图片消息模式或多图上传槽）
                uploaded_images = 0
                if self.images:
                    file_inputs = page.locator("input[type='file'][accept*='image']")
                    if await file_inputs.count():
                        try:
                            await file_inputs.first.set_input_files(self.images)
                            uploaded_images = len(self.images)
                            await page.wait_for_timeout(2500)
                        except Exception as exc:
                            logger.warning(f"[WechatMP] 多图直传失败，尝试单张封面上传: {exc}")

                # 6. 回读与截图
                readback_title = ""
                try:
                    readback_title = await title_input.input_value(timeout=3000)
                except Exception:
                    readback_title = ""
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                shot_path = str(_preview_dir() / f"wechat_mp_{'preview' if self.preview_only else 'draft'}_{stamp}.png")
                await page.screenshot(path=shot_path, full_page=True)

                readback = {
                    "title": readback_title,
                    "title_matches": readback_title.strip() == self.title,
                    "author": self.author,
                    "digest": self.digest,
                    "body_length": len(full_body),
                    "image_count": len(self.images),
                    "uploaded_images": uploaded_images,
                    "mode": self.mode,
                }

                if self.preview_only:
                    self.preview_result = {
                        "success": True,
                        "platform": "wechat_mp",
                        "kind": "note",
                        "mode": self.mode,
                        "preview_only": True,
                        "published": False,
                        "publish_clicked": False,
                        "blocked_publish_requests": blocked_requests,
                        "readback": readback,
                        "screenshot": shot_path,
                        "message": "微信公众号图文预览完成，已停在保存/发表前，未存草稿、未发表",
                    }
                    return self.preview_result

                # 7. 存草稿模式：点击「保存为草稿」
                draft_btn = page.locator("#js_submit button, button:has-text('保存为草稿')").first
                if not await draft_btn.count():
                    raise RuntimeError("公众号编辑页未找到「保存为草稿」按钮，已停止且未发表")
                await draft_btn.click()
                for _ in range(20):
                    if draft_responses:
                        break
                    await page.wait_for_timeout(500)
                await page.wait_for_timeout(1500)

                after_shot = str(_preview_dir() / f"wechat_mp_after_draft_{stamp}.png")
                await page.screenshot(path=after_shot, full_page=True)

                last_resp = draft_responses[-1] if draft_responses else {}
                draft_ok = bool(
                    last_resp and (last_resp.get("ret") in (0, None) and last_resp.get("status") in (200, 201))
                )
                draft_list_url = (
                    f"https://mp.weixin.qq.com/cgi-bin/appmsg"
                    f"?begin=0&count=10&type=77&action=list_card&token={token}&lang=zh_CN"
                )
                self.draft_result = {
                    "success": draft_ok,
                    "platform": "wechat_mp",
                    "kind": "note",
                    "mode": self.mode,
                    "saved_as": "draft",
                    "published": False,
                    "publish_clicked": False,
                    "blocked_publish_requests": blocked_requests,
                    "draft_response": last_resp,
                    "readback": readback,
                    "screenshot": shot_path,
                    "after_screenshot": after_shot,
                    "draft_list_url": draft_list_url,
                    "message": (
                        "微信公众号图文已保存至草稿箱，未发表"
                        if draft_ok
                        else "已点击「保存为草稿」，但未收到接口确认，请到公众号草稿箱核对"
                    ),
                }
                return self.draft_result
            finally:
                await browser.close()
