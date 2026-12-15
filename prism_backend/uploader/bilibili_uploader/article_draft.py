"""B站图文/专栏（member.bilibili.com/platform/upload/text/edit）预览与存草稿模块。

安全护栏：
- 网络层始终拦截专栏/动态发布接口（article/addup、article/submit、dynamic/feed/create/dyn）；
- preview_only=True 时额外拦截草稿写入接口（draft/addup、draft/save），只做填表 + 截图 + 回读。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

from myUtils.browser_context import launch_optional_browser
from utils.automation_provider import async_playwright
from utils.log import bilibili_logger

from .browser_draft import _load_cookies, _take_screenshot

ARTICLE_EDIT_URL = "https://member.bilibili.com/platform/upload/text/edit"
ARTICLE_DRAFT_LIST_URL = "https://member.bilibili.com/platform/upload/text/draft"
ARTICLE_SUBMIT_PATHS = (
    "/x/article/creative/article/addup",
    "/x/article/creative/article/submit",
    "/x/dynamic/feed/create/dyn",
)
ARTICLE_DRAFT_WRITE_PATHS = (
    "/x/article/creative/draft/addup",
    "/x/article/creative/draft/save",
)


class BilibiliArticleError(RuntimeError):
    pass


@dataclass
class BilibiliArticleRequest:
    cookie_file: str
    title: str
    content: str = ""
    images: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    headless: bool = True


def is_article_submit_request(method: str, url: str) -> bool:
    if method.upper() == "GET":
        return False
    path = (urlparse(url).path or "").lower()
    return any(path.startswith(item) for item in ARTICLE_SUBMIT_PATHS)


def is_article_draft_write_request(method: str, url: str) -> bool:
    if method.upper() == "GET":
        return False
    path = (urlparse(url).path or "").lower()
    return any(path.startswith(item) for item in ARTICLE_DRAFT_WRITE_PATHS)


def validate_article_request(req: BilibiliArticleRequest) -> None:
    title = str(req.title or "").strip()
    if not title:
        raise BilibiliArticleError("B站图文/专栏标题 title 必填")
    if len(title) > 40:
        raise BilibiliArticleError(f"B站图文/专栏标题超过 40 字上限（当前 {len(title)} 字），已拒绝")
    if not Path(req.cookie_file).is_file():
        raise BilibiliArticleError("B站账号 cookie 文件不存在")
    for img in req.images:
        if not Path(img).is_file():
            raise BilibiliArticleError(f"图文图片文件不存在: {img}")


async def preview_bilibili_article(req: BilibiliArticleRequest) -> Dict[str, Any]:
    return await _run_bilibili_article(req, preview_only=True, save_draft=False)


async def save_bilibili_article_draft(req: BilibiliArticleRequest) -> Dict[str, Any]:
    return await _run_bilibili_article(req, preview_only=False, save_draft=True)


async def _run_bilibili_article(
    req: BilibiliArticleRequest,
    *,
    preview_only: bool,
    save_draft: bool,
) -> Dict[str, Any]:
    if preview_only == save_draft:
        raise BilibiliArticleError("preview_only 与 save_draft 必须二选一")
    validate_article_request(req)
    blocked: List[str] = []
    draft_responses: List[Dict[str, Any]] = []

    async with async_playwright() as playwright:
        browser = await launch_optional_browser(playwright, platform="bilibili", headless=req.headless)
        try:
            context = await browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
            await context.add_cookies(_load_cookies(req.cookie_file))

            async def guard(route):
                method = route.request.method
                url = route.request.url
                if is_article_submit_request(method, url):
                    blocked.append(urlparse(url).path)
                    await route.abort()
                    return
                if preview_only and is_article_draft_write_request(method, url):
                    blocked.append(urlparse(url).path)
                    await route.abort()
                    return
                await route.continue_()

            async def on_response(response):
                if is_article_draft_write_request(response.request.method, response.url):
                    body: Dict[str, Any] = {}
                    try:
                        body = await response.json()
                    except Exception:
                        body = {}
                    draft_responses.append({
                        "path": urlparse(response.url).path,
                        "status": response.status,
                        "code": body.get("code"),
                        "data": body.get("data"),
                    })

            await context.route("**/*", guard)
            context.on("response", on_response)

            page = await context.new_page()
            await page.goto(ARTICLE_EDIT_URL, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(3000)

            title_input = page.locator(
                "textarea[placeholder*='请输入标题'], input[placeholder*='请输入标题'], textarea[placeholder*='标题']"
            ).first
            await title_input.wait_for(state="visible", timeout=20000)
            await title_input.fill(req.title)

            full_body = str(req.content or "")
            if req.tags:
                tag_line = " ".join(f"#{t}" for t in req.tags)
                full_body = f"{full_body}\n\n{tag_line}".strip() if full_body else tag_line
            if full_body:
                editor = page.locator(".ql-editor, [contenteditable='true']").first
                if await editor.count():
                    await editor.click(timeout=5000)
                    await editor.fill(full_body)

            uploaded_images = 0
            if req.images:
                img_input = page.locator("input[type='file'][accept*='image']").first
                if await img_input.count():
                    try:
                        await img_input.set_input_files(req.images)
                        uploaded_images = len(req.images)
                        await page.wait_for_timeout(2000)
                    except Exception as exc:
                        bilibili_logger.warning(f"[BilibiliArticle] 图片直传失败: {exc}")

            readback_title = ""
            try:
                readback_title = await title_input.input_value(timeout=3000)
            except Exception:
                readback_title = ""

            screenshots = [await _take_screenshot(page, "article_preview" if preview_only else "article_before_draft")]
            readback = {
                "title": readback_title,
                "title_matches": readback_title.strip() == req.title.strip(),
                "body_length": len(full_body),
                "tags": list(req.tags),
                "image_count": len(req.images),
                "uploaded_images": uploaded_images,
            }

            if preview_only:
                bilibili_logger.info("B站图文/专栏预览完成，已停在提交前（未存草稿、未发布）")
                return {
                    "success": True,
                    "platform": "bilibili",
                    "kind": "note",
                    "preview_only": True,
                    "published": False,
                    "saved_as": "preview",
                    "blocked_requests": blocked,
                    "readback": readback,
                    "screenshots": [s for s in screenshots if s],
                    "message": "B站图文/专栏预览完成，已停在提交前，未存草稿、未发布",
                }

            draft_btn = page.locator("button:has-text('存草稿'), .draft-btn").first
            if not await draft_btn.count():
                raise BilibiliArticleError("B站图文/专栏页未找到「存草稿」按钮，已停止且未发布")
            await draft_btn.click()
            for _ in range(20):
                if draft_responses:
                    break
                await page.wait_for_timeout(500)
            await page.wait_for_timeout(1500)
            screenshots.append(await _take_screenshot(page, "article_after_draft"))

            last_resp = draft_responses[-1] if draft_responses else {}
            draft_ok = bool(
                last_resp and (last_resp.get("code") in (0, None) and last_resp.get("status") in (200, 201))
            )
            return {
                "success": draft_ok,
                "platform": "bilibili",
                "kind": "note",
                "saved_as": "draft",
                "published": False,
                "blocked_requests": blocked,
                "draft_response": last_resp,
                "readback": readback,
                "screenshots": [s for s in screenshots if s],
                "draft_list_url": ARTICLE_DRAFT_LIST_URL,
                "message": (
                    "B站图文/专栏已存入草稿箱，未发布"
                    if draft_ok
                    else "已点击「存草稿」，但未收到接口确认，请到B站专栏草稿箱核对"
                ),
            }
        finally:
            await browser.close()
