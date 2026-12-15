# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from utils.automation_provider import Page, Playwright, async_playwright

from config.conf import APP_ROOT, DEBUG_MODE, LOCAL_CHROME_HEADLESS, LOCAL_CHROME_PATH
from uploader.base_video import BaseVideoUploader
from utils.base_social_media import set_init_script
from utils.login_qrcode import build_login_qrcode_path
from utils.login_qrcode import decode_qrcode_from_path
from utils.login_qrcode import print_terminal_qrcode
from utils.login_qrcode import remove_qrcode_file
from utils.login_qrcode import save_data_url_image
from utils.log import xiaohongshu_logger
from utils.browser_dom import handle_upload_error as shared_handle_upload_error
from utils.browser_dom import select_topics_exact_with_editor
from utils.browser_dom import _pick_topic_item_exact
from myUtils.browser_context import launch_optional_browser

XHS_DEFAULT_CREATOR_BASE_URL = "https://creator.xiaohongshu.com"
XHS_CREATOR_BASE_URL_ENV = "SAU_XHS_CREATOR_BASE_URL"
XHS_PUBLISH_SUCCESS_URL_PATTERN = "**/publish/success?**"
XHS_LOGIN_BOX_SELECTOR = "div[class*='login-box']"
XHS_LOGIN_SWITCH_SELECTOR = "img.css-wemwzq"
XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE = "immediate"
XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED = "scheduled"

# ---- 平台硬性上限：超限直接报错，不再静默截断/丢弃 ----
XHS_TITLE_MAX_LEN = 20
XHS_TAG_MAX_COUNT = 10
XHS_DESC_MAX_LEN = 1000
# ---- 发布按钮点击循环的硬上限（次数 + 总时长），防止无限点击「发布」 ----
XHS_PUBLISH_MAX_ATTEMPTS = 15
XHS_PUBLISH_MAX_SECONDS = 120
XHS_PUBLISH_SUCCESS_WAIT_MS = 8000
# 视频上传等待的总时长上限
XHS_UPLOAD_MAX_SECONDS = 20 * 60
# 精确匹配按钮文案（has-text 是子串匹配，"发布" 会同时命中 "定时发布"/"发布笔记" 等）
XHS_PUBLISH_BUTTON_TEXT_RE = re.compile(r"^\s*发布\s*$")
XHS_SCHEDULED_BUTTON_TEXT_RE = re.compile(r"^\s*定时发布\s*$")
# 话题联想下拉：候选项结构为 div.item > span.name(#话题) + span.num(浏览量)，
# 只有比对 span.name 才能精确命中（整项 innerText 带浏览量，永远不相等）
XHS_TOPIC_CONTAINER_SELECTOR = "#creator-editor-topic-container"
XHS_TOPIC_ITEM_SELECTORS = ("#creator-editor-topic-container .item .name",)
_XHS_INLINE_TOPIC_RE = re.compile(r"(#[^\s#]+)")
# 原创声明区域的精确文案
XHS_ORIGINAL_LABEL_RE = re.compile(r"^\s*(原创声明|声明原创)\s*$")
# 笔记创建（真正发布）接口；预览模式下网络层直接拦截
_XHS_PUBLISH_API_RE = re.compile(
    r"^https?://[^/]*xiaohongshu\.com/(?:api/)?web_api/sns/v\d+/note/?(?:\?.*)?$"
    r"|^https?://[^/]*xiaohongshu\.com/api/galaxy/(?:creator/)?note/(?:publish|create)\b"
)


XHS_COVER_RATIO_TOLERANCE = 0.05
XHS_COVER_SIZE_TIMEOUT_MS = 15000

_XHS_COVER_SIZE_JS = """
(el, timeoutMs) => new Promise((resolve) => {
  const bg = getComputedStyle(el).backgroundImage || '';
  const m = bg.match(/url\\(["']?(.*?)["']?\\)/);
  if (!m) { resolve({error: 'no background-image', bg: bg.slice(0, 120)}); return; }
  const img = new Image();
  const t = setTimeout(() => resolve({error: 'image load timeout'}), timeoutMs);
  img.onload = () => { clearTimeout(t); resolve({width: img.naturalWidth, height: img.naturalHeight, src: m[1].slice(0, 160)}); };
  img.onerror = () => { clearTimeout(t); resolve({error: 'image load error', src: m[1].slice(0, 160)}); };
  img.src = m[1];
})
"""


def source_image_size(path: str) -> tuple:
    """读源封面图像素尺寸。"""
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception as exc:
        raise XiaohongshuCoverAspectError(f"读不到源封面图尺寸：{path}（{exc}）")


def check_cover_aspect(source_size, shown_size, tolerance: float = XHS_COVER_RATIO_TOLERANCE) -> tuple:
    """返回 (是否通过, 相对差)。通过条件：显示图竖版（高>宽）且宽高比与源图相对差 ≤ tolerance。"""
    sw, sh = source_size
    w, h = shown_size
    if not (sw and sh and w and h):
        return False, 1.0
    src_ratio = sw / sh
    diff = abs((w / h) - src_ratio) / src_ratio
    return (h > w and diff <= tolerance), diff


def pick_crop_ratio_label(src_w: int, src_h: int) -> str:
    """新版编辑器可选 3:4 / 4:3 / 1:1，挑与源图最接近的一个。"""
    if not (src_w and src_h):
        return "3:4"
    r = src_w / src_h
    options = {"3:4": 3 / 4, "4:3": 4 / 3, "1:1": 1.0}
    return min(options, key=lambda k: abs(options[k] - r))


class XiaohongshuValidationError(ValueError):
    """标题/标签/正文超出小红书平台上限。"""


class XiaohongshuPublishBlocked(RuntimeError):
    """预览模式下任何试图点击「发布」的路径都会抛出此异常。"""


class XiaohongshuPublishTimeout(RuntimeError):
    """点击「发布」达到次数/时长上限仍未进入发布成功页。"""


class XiaohongshuCoverAspectError(RuntimeError):
    """封面区显示图不是竖版，或宽高比与源图相差超过 5%。"""


def validate_xhs_meta(title, tags, desc: str = "") -> None:
    """发布/预览前统一校验；任何超限都抛出明确的 XiaohongshuValidationError。"""
    errors = []
    title_text = str(title or "").strip()
    if len(title_text) > XHS_TITLE_MAX_LEN:
        errors.append(
            f"标题 {len(title_text)} 字，超过小红书上限 {XHS_TITLE_MAX_LEN} 字（不会自动截断）：「{title_text}」"
        )
    tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
    if len(tag_list) > XHS_TAG_MAX_COUNT:
        errors.append(
            f"话题 {len(tag_list)} 个，超过小红书上限 {XHS_TAG_MAX_COUNT} 个（不会自动丢弃）：{tag_list}"
        )
    desc_text = str(desc or "")
    if len(desc_text) > XHS_DESC_MAX_LEN:
        errors.append(f"正文 {len(desc_text)} 字，超过小红书上限 {XHS_DESC_MAX_LEN} 字")
    if errors:
        raise XiaohongshuValidationError("；".join(errors))


def is_publish_request(method: str, url: str) -> bool:
    """是否为小红书「创建/发布笔记」请求（预览模式下拦截）。"""
    return str(method or "").upper() in {"POST", "PUT"} and bool(_XHS_PUBLISH_API_RE.match(str(url or "")))


def xhs_preview_dir() -> Path:
    """预览截图/回读结果目录：<runtime-data>/previews/xiaohongshu（尊重 PRISM_RUNTIME_DATA_DIR）。"""
    runtime_data = Path(os.getenv("PRISM_RUNTIME_DATA_DIR") or (Path(APP_ROOT) / "runtime-data"))
    folder = runtime_data / "previews" / "xiaohongshu"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


_XHS_UPLOAD_STATUS_JS = r"""
() => {
  const txt = (el) => ((el && (el.innerText || el.textContent)) || '').trim();
  const nodes = Array.from(document.querySelectorAll('.stage, [class*="video-plugin"], [class*="upload-progress"], [class*="progress"]'));
  const all = Array.from(new Set(nodes.map(txt).filter(Boolean))).join(' | ').slice(0, 800);
  const progress = Array.from(document.querySelectorAll('[class*="progress"]'))
    .map(e => e.getAttribute('aria-valuenow') || (e.style && e.style.width) || '')
    .filter(Boolean).slice(0, 5);
  return {all, progress};
}
"""
_XHS_UPLOAD_DONE_RE = re.compile(r"检测为.{0,6}视频|上传成功")
_XHS_UPLOAD_FAIL_RE = re.compile(r"上传失败")
_XHS_UPLOAD_BUSY_RE = re.compile(r"上传中|处理中|转码中|(?<![\d.])\d{1,2}(?:\.\d+)?\s*%")


def classify_xhs_upload_status(text: str, progress=None) -> str:
    """返回 failed / uploading / done / unknown。只有出现「检测为xx视频」「上传成功」或进度 100% 且无进行中标记才算 done。"""
    text = str(text or "")
    if _XHS_UPLOAD_FAIL_RE.search(text):
        return "failed"
    if _XHS_UPLOAD_BUSY_RE.search(text):
        return "uploading"
    if _XHS_UPLOAD_DONE_RE.search(text):
        return "done"
    if any(str(p).strip() in {"100", "100%", "100.0%"} for p in (progress or [])) or "100%" in text:
        return "done"
    return "unknown"


async def wait_xhs_video_upload_complete(page: Page, timeout_s: int = XHS_UPLOAD_MAX_SECONDS, status_log: list | None = None) -> str:
    """严格等待视频上传完成（检测为高清视频 / 上传成功 / 进度 100%）。超时或失败抛 RuntimeError。"""
    started = time.monotonic()
    last = ""
    while True:
        try:
            info = await page.evaluate(_XHS_UPLOAD_STATUS_JS)
        except Exception as exc:
            info = {"all": f"<读取失败: {exc}>", "progress": []}
        text = info.get("all") or ""
        state = classify_xhs_upload_status(text, info.get("progress"))
        if text != last:
            last = text
            if status_log is not None and len(status_log) < 40:
                status_log.append({"t": round(time.monotonic() - started, 1), "state": state, "text": text[:200]})
            xiaohongshu_logger.debug(_msg("📶", f"上传状态[{state}]: {text[:120]}"))
        if state == "done":
            xiaohongshu_logger.success(_msg("🥳", f"视频上传完成（{time.monotonic() - started:.0f}s）"))
            return text
        if state == "failed":
            raise RuntimeError(f"小红书视频上传失败：{text[:200]}")
        if time.monotonic() - started > timeout_s:
            raise RuntimeError(f"小红书视频上传 {timeout_s} 秒内未出现完成标识（检测为高清视频/上传成功/100%），已停止。最后状态: {text[:200]}")
        await asyncio.sleep(2)


_XHS_BODY_VERBATIM_JS = r"""
() => {
  const ed = document.querySelector('.tiptap.ProseMirror');
  if (!ed) return null;
  const lines = [];
  for (const p of Array.from(ed.children)) {
    let line = '';
    const walk = (node) => {
      for (const n of Array.from(node.childNodes)) {
        if (n.nodeType === 3) { line += n.nodeValue; continue; }
        if (n.nodeType !== 1) continue;
        if (n.matches('a.tiptap-topic')) {
          let name = '';
          try { name = JSON.parse(n.getAttribute('data-topic') || '{}').name || ''; } catch (e) {}
          line += '#' + (name || (n.firstChild && n.firstChild.nodeValue || '').replace(/^#/, ''));
          continue;
        }
        if (n.tagName === 'BR') continue;
        walk(n);
      }
    };
    walk(p);
    lines.push(line.replace(/\u00a0/g, ' '));
  }
  const topics = Array.from(ed.querySelectorAll('a.tiptap-topic')).map(a => {
    try { return JSON.parse(a.getAttribute('data-topic') || '{}').name || ''; } catch (e) { return ''; }
  });
  return {text: lines.join('\n'), paragraphs: lines.length, topics};
}
"""


_XHS_PREVIEW_READBACK_JS = r"""
() => {
  const vis = (el) => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const txt = (el) => ((el && (el.innerText || el.textContent)) || '').trim();
  const stateOf = (el) => {
    if (!el) return null;
    if (el.tagName === 'INPUT') return !!el.checked;
    const aria = el.getAttribute('aria-checked');
    if (aria !== null) return aria === 'true';
    const cls = String(el.className || '');
    if (/(^|[\s_-])(checked|active|is-checked|on)([\s_-]|$)/i.test(cls)) return true;
    const inner = el.querySelector('input[type="checkbox"]');
    if (inner) return !!inner.checked;
    return false;
  };
  const titleEl = document.querySelector('input[placeholder*="填写标题"]') || document.querySelector('.title-container input');
  const editor = document.querySelector('.tiptap.ProseMirror') || document.querySelector('div.ql-editor')
    || document.querySelector('[contenteditable="true"]');
  const topicEls = editor ? Array.from(editor.querySelectorAll('.tiptap-topic, a[class*="topic"], span[class*="topic"], [data-topic]')) : [];
  const topics = topicEls.map(txt).filter(Boolean);
  let coverRoot = document.querySelector('.cover-plugin-preview');
  if (!coverRoot) {
    const t = Array.from(document.querySelectorAll('div')).find(d => d.children.length < 3 && /^设置封面$/.test(txt(d)));
    coverRoot = t ? (t.closest('[class*="cover"]') || t.parentElement) : null;
  }
  const coverImgs = coverRoot ? Array.from(coverRoot.querySelectorAll('img')).map(i => ({
    src: String(i.currentSrc || i.src || '').slice(0, 200), w: i.naturalWidth, h: i.naturalHeight, visible: vis(i)})) : [];
  const coverBg = coverRoot ? Array.from(coverRoot.querySelectorAll('*')).map(e => getComputedStyle(e).backgroundImage)
    .filter(b => b && b !== 'none').map(b => b.slice(0, 200)) : [];
  const leaves = Array.from(document.querySelectorAll('body *')).filter(e => e.children.length === 0 && vis(e));
  const original = [];
  for (const el of leaves) {
    const t = txt(el);
    if (!/^(原创声明|声明原创|原创)$/.test(t)) continue;
    let c = el, ctl = null;
    for (let i = 0; i < 5 && c && !ctl; i++) {
      c = c.parentElement;
      if (c) ctl = c.querySelector('.d-switch, [role="switch"], input[type="checkbox"], .d-checkbox');
    }
    original.push({label: t, container_text: txt(c).slice(0, 120), control_class: ctl ? String(ctl.className || ctl.tagName) : null, checked: stateOf(ctl)});
  }
  const videoPlugin = document.querySelector('.video-plugin-title') ? document.querySelector('.video-plugin-title').closest('[class*="video-plugin"]') : null;
  const uploadStatus = Array.from(document.querySelectorAll('.stage')).map(txt).filter(Boolean).slice(0, 5);
  const settings = leaves.map(txt).filter(t => /公开可见|仅自己可见|仅互关好友可见|内容类型声明|添加内容类型声明|虚构演绎|AI合成|含AI|笔记含|定时发布|添加地点|位置/.test(t)).slice(0, 30);
  const buttons = Array.from(document.querySelectorAll('button')).filter(vis).map(txt).filter(Boolean).slice(0, 30);
  return {
    url: location.href,
    title: titleEl ? titleEl.value : null,
    title_maxlength: titleEl ? titleEl.getAttribute('maxlength') : null,
    body_text: editor ? txt(editor) : null,
    topics: topics,
    cover: {found: !!coverRoot, text: txt(coverRoot).slice(0, 120), images: coverImgs, background_images: coverBg.slice(0, 5)},
    original_declaration: original,
    settings_texts: settings,
    visible_buttons: buttons,
    upload_status: uploadStatus,
    video_plugin_text: videoPlugin ? txt(videoPlugin).slice(0, 200) : null,
  };
}
"""


def _build_xhs_creator_url(path: str) -> str:
    base_url = os.getenv(
        XHS_CREATOR_BASE_URL_ENV,
        XHS_DEFAULT_CREATOR_BASE_URL,
    ).strip().rstrip("/")
    if not base_url:
        base_url = XHS_DEFAULT_CREATOR_BASE_URL
    return f"{base_url}/{path.lstrip('/')}"


def _msg(emoji: str, text: str) -> str:
    return f"{emoji} {text}"


async def _emit_qrcode_callback(qrcode_callback, payload: dict):
    if not qrcode_callback:
        return

    callback_result = qrcode_callback(payload)
    if inspect.isawaitable(callback_result):
        await callback_result


def _build_login_result(
    success: bool,
    status: str,
    message: str,
    account_file: str,
    qrcode: dict | None = None,
    current_url: str = "",
) -> dict:
    return {
        "success": success,
        "status": status,
        "message": message,
        "account_file": str(account_file),
        "qrcode": qrcode,
        "current_url": current_url,
    }


async def _open_xhs_qrcode_panel(page: Page) -> None:
    login_box = page.locator(XHS_LOGIN_BOX_SELECTOR).first
    await login_box.wait_for(state="visible", timeout=30000)

    scan_text = login_box.locator("div:has-text('扫一扫')").first
    if await scan_text.count():
        return

    switch_img = login_box.locator(XHS_LOGIN_SWITCH_SELECTOR).first
    await switch_img.wait_for(state="visible", timeout=10000)
    await switch_img.click()
    await login_box.locator("div:has-text('扫一扫')").first.wait_for(state="visible", timeout=10000)


async def _find_xhs_qrcode_locator(page: Page):
    await _open_xhs_qrcode_panel(page)

    qrcode_img = page.locator('.login-box-container').get_by_text("APP扫一扫登录").filter(visible=True).locator("xpath=..//following-sibling::div//img").nth(0)

    if await qrcode_img.count():
        return qrcode_img

    raise RuntimeError("未在扫一扫登录区域找到小红书二维码图片")


async def _extract_xhs_qrcode_src(page: Page) -> str:
    qrcode_img = await _find_xhs_qrcode_locator(page)
    await qrcode_img.wait_for(state="visible", timeout=30000)
    qrcode_src = await qrcode_img.get_attribute("src")
    if not qrcode_src:
        raise RuntimeError("未获取到小红书登录二维码地址")
    return qrcode_src


async def _save_xhs_qrcode(
    page: Page,
    account_file: str,
    previous_qrcode_path: Path | None = None,
    qrcode_callback=None,
) -> dict:
    qrcode_src = await _extract_xhs_qrcode_src(page)
    qrcode_path = build_login_qrcode_path(account_file, suffix="xhs_login_qrcode")
    qrcode_img = await _find_xhs_qrcode_locator(page)

    if qrcode_src.startswith("data:image/"):
        save_data_url_image(qrcode_src, qrcode_path)
    else:
        qrcode_path.parent.mkdir(parents=True, exist_ok=True)
        await qrcode_img.screenshot(path=str(qrcode_path))

    if previous_qrcode_path and previous_qrcode_path != qrcode_path:
        if remove_qrcode_file(previous_qrcode_path):
            xiaohongshu_logger.info(_msg("🧹", f"临时二维码文件已清理: {previous_qrcode_path}"))

    xiaohongshu_logger.info(_msg("🖼️", f"二维码已经准备好啦，已保存到: {qrcode_path}"))
    qrcode_content = decode_qrcode_from_path(qrcode_path)
    if qrcode_content:
        print_terminal_qrcode(qrcode_content, qrcode_path, "小红书APP")
    else:
        xiaohongshu_logger.warning(_msg("😵", f"终端没法完整显示二维码，请打开 {qrcode_path} 扫码"))

    qrcode_info = {
        "image_path": str(qrcode_path),
        "image_data_url": qrcode_src,
    }
    await _emit_qrcode_callback(qrcode_callback, qrcode_info)
    return qrcode_info


async def _is_xhs_login_completed(page: Page) -> bool:
    if page.url.startswith(_build_xhs_creator_url("/login")):
        return False

    login_box = page.locator(XHS_LOGIN_BOX_SELECTOR).first
    if not await login_box.count():
        return True

    try:
        return not await login_box.is_visible()
    except Exception:
        return True


async def cookie_auth(account_file):
    if not os.path.exists(account_file):
        return False

    async with async_playwright() as playwright:
        if LOCAL_CHROME_PATH:
            browser = await launch_optional_browser(playwright, platform="xiaohongshu", headless=True, executable_path=LOCAL_CHROME_PATH)
        else:
            browser = await launch_optional_browser(playwright, platform="xiaohongshu", headless=True, channel="chromium")
        try:
            context = await browser.new_context(storage_state=account_file)
            context = await set_init_script(context)
            page = await context.new_page()
            await page.goto(
                _build_xhs_creator_url(
                    "/publish/publish?from=homepage&target=video"
                )
            )
            await page.wait_for_timeout(3000)

            if page.url.startswith(_build_xhs_creator_url("/login")):
                xiaohongshu_logger.info(_msg("🥹", "cookie 已失效，得重新登录一下"))
                return False

            login_box = page.locator(XHS_LOGIN_BOX_SELECTOR).first
            if await login_box.count():
                try:
                    if await login_box.is_visible():
                        xiaohongshu_logger.info(_msg("🥹", "页面仍然停留在登录二维码页，按 cookie 失效处理"))
                        return False
                except Exception:
                    return False

            xiaohongshu_logger.success(_msg("🥳", "cookie 有效"))
            return True
        except Exception as exc:
            xiaohongshu_logger.warning(_msg("😵", f"cookie 校验时出错，按失效处理: {exc}"))
            return False
        finally:
            await browser.close()


async def xiaohongshu_setup(
    account_file,
    handle=False,
    return_detail=False,
    qrcode_callback=None,
    headless: bool = LOCAL_CHROME_HEADLESS,
):
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            result = _build_login_result(False, "cookie_invalid", "cookie文件不存在或已失效", account_file)
            return result if return_detail else False
        xiaohongshu_logger.info(_msg("🥹", "cookie 失效了，准备打开浏览器重新登录"))
        result = await xiaohongshu_cookie_gen(
            account_file,
            qrcode_callback=qrcode_callback,
            headless=headless,
        )
        return result if return_detail else result["success"]

    result = _build_login_result(True, "cookie_valid", "cookie有效", account_file)
    return result if return_detail else True


async def xiaohongshu_cookie_gen(
    account_file,
    qrcode_callback=None,
    poll_interval: int = 3,
    max_checks: int = 100,
    headless: bool = LOCAL_CHROME_HEADLESS,
):
    if headless:
        xiaohongshu_logger.info(_msg("🖼️", "小红书登录将以无头模式运行，小人会输出终端二维码并保存本地二维码图片"))

    account_path = Path(account_file)
    account_path.parent.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as playwright:
        launch_kwargs = {"headless": headless}
        if LOCAL_CHROME_PATH:
            launch_kwargs["executable_path"] = LOCAL_CHROME_PATH
        else:
            launch_kwargs["channel"] = "chromium"
        browser = await launch_optional_browser(playwright, platform="xiaohongshu", **launch_kwargs)
        context = await browser.new_context()
        context = await set_init_script(context)
        qrcode_path = None
        qrcode_info = None
        result = _build_login_result(False, "failed", "小红书登录失败", account_file)
        try:
            page = await context.new_page()
            await page.goto(_build_xhs_creator_url("/login"))
            qrcode_info = await _save_xhs_qrcode(page, account_file, qrcode_callback=qrcode_callback)
            qrcode_path = Path(qrcode_info["image_path"])
            xiaohongshu_logger.info(_msg("🧍", "请扫码，小人正在耐心等待登录完成"))

            for _ in range(max_checks):
                if await _is_xhs_login_completed(page):
                    await asyncio.sleep(2)
                    await context.storage_state(path=account_file)
                    if await cookie_auth(account_file):
                        xiaohongshu_logger.success(_msg("🥳", "小红书扫码登录成功，小人开心收工"))
                        result = _build_login_result(True, "success", "小红书扫码登录成功", account_file, qrcode_info, page.url)
                    else:
                        result = _build_login_result(
                            False,
                            "cookie_invalid",
                            "小红书扫码流程结束，但 cookie 校验失败",
                            account_file,
                            qrcode_info,
                            page.url,
                        )
                    return result

                await asyncio.sleep(poll_interval)

            result = _build_login_result(
                False,
                "timeout",
                "等待小红书扫码登录超时",
                account_file,
                qrcode_info,
                page.url,
            )
        except Exception as exc:
            result = _build_login_result(False, "failed", str(exc), account_file, current_url=page.url if "page" in locals() else "")
        finally:
            if remove_qrcode_file(qrcode_path):
                xiaohongshu_logger.info(_msg("🧹", f"临时二维码文件已清理: {qrcode_path}"))
            if not result["success"]:
                xiaohongshu_logger.error(_msg("😢", f"登录失败: {result['message']}"))
            await context.close()
            await browser.close()
        return result


class XiaoHongShuBaseUploader(BaseVideoUploader):
    def __init__(
        self,
        publish_date: datetime | int,
        account_file,
        publish_strategy: str = XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
    ):
        self.publish_date = publish_date
        self.account_file = str(account_file)
        self.publish_strategy = publish_strategy
        self.debug = debug
        self.date_format = "%Y年%m月%d日 %H:%M"
        self.local_executable_path = LOCAL_CHROME_PATH
        self.headless = headless
        self.preview_only = False
        self.save_draft = False
        self.declare_original = False
        self.preview_result: dict | None = None
        self.draft_result: dict | None = None

    async def click_publish_until_success(self, page: Page, kind: str = "视频") -> None:
        """点击「发布/定时发布」直到进入成功页；有次数 + 时长硬上限，超限抛 XiaohongshuPublishTimeout。"""
        # 硬性护栏：预览或草稿模式绝不允许走到发布点击
        if getattr(self, "preview_only", False) or getattr(self, "save_draft", False):
            raise XiaohongshuPublishBlocked("预览/草稿模式禁止点击「发布」")
        scheduled = self.publish_strategy == XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED
        text_re = XHS_SCHEDULED_BUTTON_TEXT_RE if scheduled else XHS_PUBLISH_BUTTON_TEXT_RE
        button_label = "定时发布" if scheduled else "发布"
        started = time.monotonic()
        last_error = ""
        attempt = 0
        while attempt < XHS_PUBLISH_MAX_ATTEMPTS and time.monotonic() - started < XHS_PUBLISH_MAX_SECONDS:
            attempt += 1
            try:
                button = page.locator("button").filter(has_text=text_re).first
                await button.wait_for(state="visible", timeout=5000)
                await button.click()
                await page.wait_for_url(XHS_PUBLISH_SUCCESS_URL_PATTERN, timeout=XHS_PUBLISH_SUCCESS_WAIT_MS)
                xiaohongshu_logger.success(_msg("🥳", f"{kind}发布成功（第 {attempt} 次点击）"))
                return
            except Exception as exc:
                last_error = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else type(exc).__name__
                xiaohongshu_logger.info(
                    _msg("🏃", f"{kind}第 {attempt}/{XHS_PUBLISH_MAX_ATTEMPTS} 次点击「{button_label}」未进入成功页: {last_error}")
                )
                if self.debug:
                    await page.screenshot(full_page=True)
                await asyncio.sleep(0.5)
        elapsed = time.monotonic() - started
        shot = ""
        try:
            shot = str(xhs_preview_dir() / f"xhs_publish_timeout_{datetime.now():%Y%m%d_%H%M%S}.png")
            await page.screenshot(path=shot, full_page=True)
        except Exception:
            shot = ""
        raise XiaohongshuPublishTimeout(
            f"小红书{kind}点击「{button_label}」{attempt} 次 / {elapsed:.0f} 秒仍未进入发布成功页，已停止重试"
            f"（上限 {XHS_PUBLISH_MAX_ATTEMPTS} 次 / {XHS_PUBLISH_MAX_SECONDS} 秒）。"
            f"请先到创作中心确认是否已发出，避免重复发布。最后错误: {last_error}"
            + (f"；截图: {shot}" if shot else "")
        )

    async def validate_base_args(self):
        if not os.path.exists(self.account_file):
            raise RuntimeError(f"cookie文件不存在，请先完成小红书登录: {self.account_file}")
        if not await cookie_auth(self.account_file):
            raise RuntimeError(f"cookie文件已失效，请先完成小红书登录: {self.account_file}")

        if self.publish_strategy not in {
            XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE,
            XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED,
        }:
            raise ValueError(f"不支持的发布策略: {self.publish_strategy}")

        if self.publish_strategy == XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED:
            self.publish_date = self.validate_publish_date(self.publish_date)
        else:
            self.publish_date = 0

    async def set_schedule_time_xiaohongshu(self, page: Page, publish_date: datetime):
        xiaohongshu_logger.info(_msg("🕒", f"小人准备设置定时发布时间: {publish_date.strftime(self.date_format)}"))
        await page.locator('.custom-switch-card').filter(has_text="定时发布").locator('.d-switch').click()
        await asyncio.sleep(1)
        publish_date_hour = publish_date.strftime("%Y-%m-%d %H:%M")
        time_input = page.locator('.d-datepicker-input-filter input.d-text')
        await time_input.fill(str(publish_date_hour))
        await asyncio.sleep(1)

    async def set_location(self, page: Page, location: str = "青岛市"):
        if not location:
            return True

        xiaohongshu_logger.info(_msg("📍", f"小人准备设置位置: {location}"))
        loc_ele = await page.wait_for_selector('div.d-text.d-select-placeholder.d-text-ellipsis.d-text-nowrap')
        await loc_ele.click()
        await page.wait_for_timeout(1000)
        await page.keyboard.type(location)
        dropdown_selector = 'div.d-popover.d-popover-default.d-dropdown.--size-min-width-large'
        await page.wait_for_timeout(2000)
        try:
            await page.wait_for_selector(dropdown_selector, timeout=3000)
        except Exception:
            xiaohongshu_logger.warning(_msg("😵", "位置下拉列表没按预期出现，小人继续按旧逻辑查找"))
        await page.wait_for_timeout(1000)
        flexible_xpath = (
            f'//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
            f'//div[contains(@class, "d-options-wrapper")]'
            f'//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
            f'//div[contains(@class, "name") and text()="{location}"]'
        )
        await page.wait_for_timeout(3000)
        try:
            location_option = await page.wait_for_selector(
                flexible_xpath,
                timeout=3000
            )

            if not location_option:
                location_option = await page.wait_for_selector(
                    f'//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
                    f'//div[contains(@class, "d-options-wrapper")]'
                    f'//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
                    f'/div[1]//div[contains(@class, "name") and text()="{location}"]',
                    timeout=2000
                )

            await location_option.scroll_into_view_if_needed()
            await location_option.click()
            xiaohongshu_logger.success(_msg("🥳", f"位置已经设置成 {location}"))
            return True
        except Exception as e:
            xiaohongshu_logger.error(_msg("😢", f"设置位置失败: {e}"))
            try:
                all_options = await page.query_selector_all(
                    '//div[contains(@class, "d-popover") and contains(@class, "d-dropdown")]'
                    '//div[contains(@class, "d-options-wrapper")]'
                    '//div[contains(@class, "d-grid") and contains(@class, "d-options")]'
                    '/div'
                )
                xiaohongshu_logger.debug(_msg("🧍", f"位置下拉里一共找到 {len(all_options)} 个选项"))
                for i, option in enumerate(all_options[:3]):
                    option_text = await option.inner_text()
                    xiaohongshu_logger.debug(_msg("🧾", f"候选位置 {i + 1}: {option_text.strip()[:50]}"))
            except Exception as inner_e:
                xiaohongshu_logger.debug(_msg("😵", f"读取位置候选列表失败: {inner_e}"))
            return False

    async def fill_title(self, page: Page) -> None:
        title = str(self.title or "").strip()
        if len(title) > XHS_TITLE_MAX_LEN:
            raise XiaohongshuValidationError(
                f"标题 {len(title)} 字，超过小红书上限 {XHS_TITLE_MAX_LEN} 字（不会自动截断）：「{title}」"
            )
        title_container = page.locator('input[placeholder*="填写标题"]')
        await title_container.fill(title)
        filled = await title_container.input_value()
        if filled != title:
            raise XiaohongshuValidationError(f"标题填写后回读不一致：期望「{title}」，页面为「{filled}」")

    async def _pick_inline_topic(self, page: Page, tag: str) -> bool:
        """正文里已键入「#tag」后，在联想下拉里精确选中同名话题；选不中则关掉下拉保留原文。"""
        try:
            await page.locator(XHS_TOPIC_CONTAINER_SELECTOR).first.wait_for(state="visible", timeout=6000)
        except Exception:
            pass
        picked = await _pick_topic_item_exact(page, tag, XHS_TOPIC_ITEM_SELECTORS)
        if not picked:
            await page.keyboard.press("Escape")
        await page.wait_for_timeout(200)
        return picked

    @staticmethod
    async def _char_before_caret(page: Page) -> str:
        return await page.evaluate(
            """() => {
                const sel = window.getSelection();
                if (!sel || !sel.rangeCount) return '';
                const r = sel.getRangeAt(0);
                const n = r.startContainer;
                if (n.nodeType === 3) return r.startOffset > 0 ? n.nodeValue.charAt(r.startOffset - 1) : '';
                const prev = n.childNodes[r.startOffset - 1];
                if (!prev) return '';
                if (prev.nodeType === 3) return prev.nodeValue.slice(-1);
                return prev.matches && prev.matches('a.tiptap-topic') ? '#TOPIC' : '';
            }"""
        )

    async def _topic_count(self, page: Page) -> int:
        return await page.locator(".tiptap.ProseMirror a.tiptap-topic").count()

    async def fill_desc(self, page: Page) -> None:
        """逐字键入正文；正文里的 #话题 就地在联想中精确选中（选不中保留原文）。
        小红书选中话题后会自动补一个空格：原文下一个字符正好是空格就复用它，否则删掉自动空格，
        保证正文与原文逐字一致。换行前先 Escape 关闭联想，避免 Enter 误选候选。末尾不再额外回车。"""
        self.inline_topics_picked = []
        if not getattr(self, "desc", ""):
            return

        desc = page.locator('p[data-placeholder*="输入正文描述"]')
        await desc.click()
        await page.keyboard.press("Backspace")
        await page.keyboard.press("Control+KeyA")
        await page.keyboard.press("Delete")
        lines = str(self.desc).split("\n")
        for index, line in enumerate(lines):
            parts = [p for p in _XHS_INLINE_TOPIC_RE.split(line) if p]
            i = 0
            while i < len(parts):
                part = parts[i]
                if part:
                    await page.keyboard.type(part)
                if _XHS_INLINE_TOPIC_RE.fullmatch(part or ""):
                    await page.wait_for_timeout(400)
                    tag = part.lstrip("#")
                    if await self._pick_inline_topic(page, tag):
                        self.inline_topics_picked.append(tag)
                        await page.wait_for_timeout(150)
                        if (await self._char_before_caret(page)) in (" ", "\u00a0"):
                            nxt = parts[i + 1] if i + 1 < len(parts) else ""
                            if nxt.startswith(" "):
                                parts[i + 1] = nxt[1:]  # 复用平台自动补的空格
                            else:
                                before = await self._topic_count(page)
                                await page.keyboard.press("Backspace")
                                if await self._topic_count(page) < before:
                                    await page.keyboard.press("Control+KeyZ")
                i += 1
            if index < len(lines) - 1:
                await page.keyboard.press("Escape")
                await page.keyboard.press("Enter")
        await page.keyboard.press("Escape")

    async def fill_tags(self, page: Page) -> None:
        if not getattr(self, "tags", None):
            return

        # 小红书话题上限 10 个；超限明确报错，不再静默丢弃
        if len(self.tags) > XHS_TAG_MAX_COUNT:
            raise XiaohongshuValidationError(
                f"话题 {len(self.tags)} 个，超过小红书上限 {XHS_TAG_MAX_COUNT} 个（不会自动丢弃）：{self.tags}"
            )

        # 正文里已就地选中的话题不再重复追加
        already = set(getattr(self, "inline_topics_picked", []) or [])
        pending = [t for t in self.tags if str(t).lstrip("#") not in already]
        if not pending:
            xiaohongshu_logger.success(_msg("🏷️", f"话题已全部在正文中选中（{len(already)} 个）"))
            return

        if not getattr(self, "desc", ""):
            desc = page.locator('p[data-placeholder*="输入正文描述"]')
            await desc.click()
        else:
            # 额外话题另起一段，接在正文后面
            await page.keyboard.press("Enter")

        # 委托共享「话题精确选择」：输入 #tag 后在补全下拉里精确命中「文本一致」的候选（含重试），
        # 避免旧逻辑「点第一个候选」误选不相关话题。editor_selector 留空以沿用调用方已聚焦的输入框；
        # topic_wait_selector 保留小红书「等候选容器出现」的慢速联想容错；clear_on_fail=True 清除未成词的
        # #tag，避免其残留进正文（小红书只有选中候选才会渲染成真·话题）。
        picked = await select_topics_exact_with_editor(
            page,
            pending,
            editor_selector="",
            topic_item_selectors=XHS_TOPIC_ITEM_SELECTORS,
            tag_prefix="#",
            clear_on_fail=True,
            topic_wait_selector='#creator-editor-topic-container',
            logger=xiaohongshu_logger,
        )
        picked = int(picked)
        if picked < len(pending):
            xiaohongshu_logger.warning(
                _msg("🏷️", f"追加话题 {len(pending)} 个，成功精确选中 {picked} 个（未命中的已清除）；正文内已选 {len(already)} 个")
            )
        else:
            xiaohongshu_logger.success(_msg("🏷️", f"话题已全部精确选中（正文内 {len(already)} + 追加 {picked} 个）"))

    async def fill_meta(self, page: Page) -> None:
        await self.fill_title(page)
        await self.fill_desc(page)
        await self.fill_tags(page)

    async def _find_original_switch(self, page: Page):
        """精确定位「原创声明」开关：只认文案完全等于「原创声明/声明原创」的叶子元素，
        再在其最近的祖先（最多 5 层）里找 switch/checkbox 控件；找不到返回 None，绝不点击大容器。"""
        label = page.get_by_text(XHS_ORIGINAL_LABEL_RE).first
        if not await label.count():
            return None
        for depth in range(1, 6):
            container = label.locator(f"xpath=ancestor::*[{depth}]")
            control = container.locator(
                '.d-switch, [role="switch"], input[type="checkbox"], .d-checkbox'
            ).first
            if await control.count():
                return control
        return None

    @staticmethod
    async def _control_checked(control) -> bool:
        return bool(await control.evaluate(
            """(el) => {
                if (el.tagName === 'INPUT') return !!el.checked;
                const aria = el.getAttribute('aria-checked');
                if (aria !== null) return aria === 'true';
                const inner = el.querySelector('input[type="checkbox"]');
                if (inner) return !!inner.checked;
                return /(^|[\\s_-])(checked|active|is-checked)([\\s_-]|$)/i.test(String(el.className || ''));
            }"""
        ))

    async def check_original_declaration(self, page: Page) -> dict:
        """按 self.declare_original 勾选原创声明（如果页面上有）。只操作精确定位到的开关。"""
        status = {"requested": bool(getattr(self, "declare_original", False)), "found": False, "checked": None}
        if not status["requested"]:
            xiaohongshu_logger.info(_msg("🧾", "未要求声明原创，跳过"))
            return status
        try:
            control = await self._find_original_switch(page)
            if control is None:
                xiaohongshu_logger.info(_msg("🧾", "未精确找到「原创声明」开关，跳过（不做模糊点击）"))
                return status
            status["found"] = True
            if await self._control_checked(control):
                status["checked"] = True
                xiaohongshu_logger.info(_msg("✅", "原创声明已是勾选状态"))
                return status
            tag = await control.evaluate("(el) => el.tagName")
            if tag == "INPUT":
                await control.check()
            else:
                await control.click()
            await page.wait_for_timeout(800)
            # 部分账号会弹出原创声明须知：只勾同意并点精确文案的确认按钮
            modal = page.locator("div.d-modal:visible, [role='dialog']:visible").filter(has_text="原创").first
            if await modal.count():
                agree = modal.locator('input[type="checkbox"], .d-checkbox').first
                if await agree.count():
                    try:
                        await agree.check() if (await agree.evaluate("(el) => el.tagName")) == "INPUT" else await agree.click()
                    except Exception:
                        pass
                confirm = modal.locator("button").filter(has_text=re.compile(r"^\s*(声明原创|确定|确认|同意)\s*$")).first
                if await confirm.count():
                    await confirm.click()
                    await page.wait_for_timeout(800)
            status["checked"] = await self._control_checked(control)
            log = xiaohongshu_logger.success if status["checked"] else xiaohongshu_logger.warning
            log(_msg("🧾", f"原创声明勾选后状态: {status['checked']}"))
        except Exception as exc:
            xiaohongshu_logger.warning(_msg("⚠️", f"勾选原创声明时出错，跳过: {exc}"))
            status["error"] = str(exc)[:200]
        return status

    async def install_preview_publish_guard(self, page: Page) -> list:
        """预览模式：网络层拦截「创建笔记」接口，作为不点发布之外的第二道保险。返回被拦截请求列表。"""
        blocked: list = []

        async def _guard(route, request):
            if is_publish_request(request.method, request.url):
                blocked.append({"method": request.method, "url": request.url.split("?")[0]})
                xiaohongshu_logger.warning(_msg("🛑", f"预览模式拦截发布请求: {request.method} {request.url.split('?')[0]}"))
                await route.abort()
            else:
                await route.continue_()

        await page.context.route(_XHS_PUBLISH_API_RE, _guard)
        return blocked

    async def collect_preview(self, page: Page, expected: dict, blocked_requests: list, original_status: dict | None = None) -> dict:
        """停在发布前：截图 + 从页面回读各字段，写 JSON，返回结果。绝不点击发布。"""
        await page.wait_for_timeout(1500)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        folder = xhs_preview_dir()
        shot = folder / f"xhs_preview_{stamp}.png"
        await page.screenshot(path=str(shot), full_page=True)
        cover_shot = ""
        try:
            cover_area = page.locator(".cover-plugin-preview").first
            if await cover_area.count():
                cover_shot = str(folder / f"xhs_preview_cover_{stamp}.png")
                await cover_area.screenshot(path=cover_shot)
        except Exception:
            cover_shot = ""
        # 发布页是内部滚动容器，full_page 只能截到当前视口；分段滚动截「标题+正文」和「设置」两张
        section_shots = {}
        for name, locator in (
            ("title_body", page.locator('input[placeholder*="填写标题"]').first),
            ("settings", page.get_by_text(XHS_ORIGINAL_LABEL_RE).first),
        ):
            try:
                if await locator.count():
                    await locator.scroll_into_view_if_needed()
                    await page.wait_for_timeout(400)
                    path = folder / f"xhs_preview_{name}_{stamp}.png"
                    await page.screenshot(path=str(path))
                    section_shots[name] = str(path)
            except Exception:
                pass
        readback = await page.evaluate(_XHS_PREVIEW_READBACK_JS)
        verbatim = await page.evaluate(_XHS_BODY_VERBATIM_JS) or {}
        readback["body_verbatim"] = verbatim.get("text")
        readback["body_paragraphs"] = verbatim.get("paragraphs")
        readback["topic_names"] = verbatim.get("topics") or []
        html_path = folder / f"xhs_preview_{stamp}.html"
        try:
            html_path.write_text(await page.content(), encoding="utf-8")
        except Exception:
            html_path = None

        def _first_diff(a: str, b: str):
            if a == b:
                return None
            for k, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    return {"index": k, "page": a[max(0, k - 10):k + 10], "expected": b[max(0, k - 10):k + 10]}
            k = min(len(a), len(b))
            return {"index": k, "page": a[k:k + 20], "expected": b[k:k + 20], "len_page": len(a), "len_expected": len(b)}

        def _norm_topic(t: str) -> str:
            return str(t or "").replace("[话题]", "").strip().strip("#").strip()

        expected_tags = [_norm_topic(t) for t in expected.get("tags") or []]
        picked = [_norm_topic(t) for t in readback.get("topics") or []]
        body_text = readback.get("body_text") or ""
        expected_desc = str(expected.get("desc") or "")
        first_line = expected_desc.strip().splitlines()[0][:15] if expected_desc.strip() else ""
        checks = {
            "title_match": readback.get("title") == expected.get("title"),
            "body_contains_desc_start": (first_line in body_text) if first_line else True,
            "topics_missing": [t for t in expected_tags if t not in picked],
            "body_verbatim_equal": (verbatim.get("text") == expected_desc) if expected_desc else None,
            "body_first_diff_at": _first_diff(verbatim.get("text") or "", expected_desc),
            "topics_exact": (verbatim.get("topics") or []) == [str(t).lstrip("#") for t in expected.get("tags") or []]
            if expected.get("tags_exact", True) else None,
            "cover_replaced": bool(getattr(self, "_cover_bg_after", "")) and getattr(self, "_cover_bg_after", "") != getattr(self, "_cover_bg_before", ""),
            "cover_aspect_ok": bool((getattr(self, "_cover_aspect", None) or {}).get("ok")) if expected.get("thumbnail") else True,
            "cover_has_image": bool((readback.get("cover") or {}).get("images") or (readback.get("cover") or {}).get("background_images")),
        }
        result = {
            "success": True,
            "platform": "xiaohongshu",
            "preview_only": True,
            "published": False,
            "publish_clicked": False,
            "message": "小红书预览完成，已停在「发布」前，未点击发布",
            "expected": expected,
            "readback": readback,
            "original_declaration_action": original_status,
            "checks": checks,
            "blocked_publish_requests": blocked_requests,
            "upload_status_log": getattr(self, "upload_status_log", []),
            "screenshot": str(shot),
            "cover_screenshot": cover_shot,
            "section_screenshots": section_shots,
            "cover_modal_screenshot": getattr(self, "_cover_modal_shot", ""),
            "cover_editor": getattr(self, "_cover_editor", ""),
            "cover_crop_ratio": getattr(self, "_cover_crop_ratio", ""),
            "cover_aspect": getattr(self, "_cover_aspect", None),
            "cover_background_before": str(getattr(self, "_cover_bg_before", ""))[:200],
            "cover_background_after": str(getattr(self, "_cover_bg_after", ""))[:200],
            "page_html": str(html_path) if html_path else "",
        }
        json_path = folder / f"xhs_preview_{stamp}.json"
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        result["result_json"] = str(json_path)
        return result


class XiaoHongShuVideo(XiaoHongShuBaseUploader):
    def __init__(
        self,
        title,
        file_path,
        tags,
        publish_date: datetime | int,
        account_file,
        thumbnail_path=None,
        desc: str | None = None,
        publish_strategy: str = XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        preview_only: bool = False,
        save_draft: bool = False,
        declare_original: bool = False,  # 与 legacy 上传器、视频号一致：默认不勾原创，需要时显式开启
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
        )
        self.title = title
        self.file_path = file_path
        self.tags = tags or []
        self.thumbnail_path = thumbnail_path
        self.desc = desc or ""
        self.preview_only = bool(preview_only)
        self.save_draft = bool(save_draft)
        self.declare_original = bool(declare_original)
        if self.preview_only or self.save_draft:
            # 预览/草稿不做定时发布点击，避免任何「定时发布」相关交互
            self.publish_strategy = XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE

    async def validate_upload_args(self):
        if not self.title or not str(self.title).strip():
            raise ValueError("视频模式下，title 是必须的")
        validate_xhs_meta(self.title, self.tags, self.desc)
        await self.validate_base_args()

        self.file_path = str(self.validate_video_file(self.file_path))
        if self.thumbnail_path:
            self.thumbnail_path = str(self.validate_image_file(self.thumbnail_path))

    async def handle_upload_error(self, page: Page):
        # 委托共享模块：上传失败触发重新上传（best-effort，默认选择器与小红书一致）
        await shared_handle_upload_error(page, self.file_path)

    async def _cover_displayed_size(self, page: Page) -> dict:
        """读封面区实际显示图片的原始像素尺寸（background-image 的 naturalWidth/Height）。"""
        try:
            return await page.locator(".cover-plugin-preview .cover .default").first.evaluate(
                _XHS_COVER_SIZE_JS, XHS_COVER_SIZE_TIMEOUT_MS
            ) or {}
        except Exception as exc:
            return {"error": str(exc)[:200]}

    async def verify_cover_aspect(self, page: Page, thumbnail_path: str) -> dict:
        """封面回读：封面区显示图必须竖版，且宽高比与源图相差不超过 5%，否则直接抛错。"""
        src_w, src_h = source_image_size(thumbnail_path)
        shown = await self._cover_displayed_size(page)
        result = {
            "source_size": [src_w, src_h],
            "source_ratio": round(src_w / src_h, 4) if src_w and src_h else None,
            "displayed_size": [shown.get("width"), shown.get("height")],
            "displayed_ratio": None,
            "ratio_diff": None,
            "portrait": False,
            "ok": False,
        }
        self._cover_aspect = result
        if not (shown.get("width") and shown.get("height")):
            raise XiaohongshuCoverAspectError(f"封面回读失败：读不到封面区图片尺寸 {shown}")
        w, h = int(shown["width"]), int(shown["height"])
        result["displayed_ratio"] = round(w / h, 4)
        result["portrait"] = h > w
        ok, diff = check_cover_aspect((src_w, src_h), (w, h))
        result["ratio_diff"] = round(diff, 4)
        result["ok"] = ok
        if not ok:
            raise XiaohongshuCoverAspectError(
                f"封面比例核对不通过：源图 {src_w}x{src_h}（{src_w / src_h:.3f}），"
                f"封面区显示 {w}x{h}（{w / h:.3f}），竖版={h > w}，相差 {diff:.1%}（上限 {XHS_COVER_RATIO_TOLERANCE:.0%}）"
            )
        return result

    async def _new_editor_crop_to_source_ratio(self, page: Page, modal, thumbnail_path: str) -> str:
        """新版封面编辑器默认按视频比例（4:3）裁剪；点「裁剪」→ 选与源图一致的比例。返回选中的比例。"""
        src_w, src_h = source_image_size(thumbnail_path)
        want = pick_crop_ratio_label(src_w, src_h)
        crop_item = modal.locator(".item").filter(has=page.locator("span.name", has_text=re.compile(r"^\s*裁剪\s*$"))).first
        if not await crop_item.count():
            crop_item = modal.locator(".item").filter(has_text=re.compile(r"^\s*裁剪\s*$")).first
        await crop_item.wait_for(state="visible", timeout=10000)
        await crop_item.click()
        ratio_list = modal.locator(".ratio-list").first
        await ratio_list.wait_for(state="visible", timeout=10000)
        option = ratio_list.locator("button.ratio-option").filter(
            has=page.locator(".ratio-label", has_text=re.compile(rf"^\s*{re.escape(want)}\s*$"))
        ).first
        if not await option.count():
            option = ratio_list.locator("button.ratio-option").filter(
                has=page.locator(".ratio-label", has_text=re.compile(r"^\s*原图\s*$"))
            ).first
        if not await option.count():
            labels = await ratio_list.locator(".ratio-label").all_inner_texts()
            raise XiaohongshuCoverAspectError(f"新版封面编辑器裁剪面板里没有 {want} / 原图 比例，可选：{labels}")
        await option.click()
        await page.wait_for_timeout(1200)
        cls = (await option.get_attribute("class")) or ""
        label = (await option.inner_text()).strip()
        if "active" not in cls.split():
            raise XiaohongshuCoverAspectError(f"新版封面编辑器：点了比例「{label}」但没有变成选中状态")
        xiaohongshu_logger.info(_msg("✂️", f"新版封面编辑器已切到裁剪比例 {label}"))
        return label

    async def _cover_background(self, page: Page) -> str:
        try:
            return await page.locator(".cover-plugin-preview .cover .default").first.evaluate(
                "(el) => getComputedStyle(el).backgroundImage || ''"
            )
        except Exception:
            return ""

    async def set_thumbnail(self, page: Page, thumbnail_path: str):
        if not thumbnail_path:
            return

        xiaohongshu_logger.info(_msg("🖼️", "小人准备设置封面"))
        # 「PK封面」新功能引导浮层会盖住封面区，拦截所有点击，先关掉
        guide_close = page.locator(".pk-cover-guide-close").first
        if await guide_close.count() and await guide_close.is_visible():
            await guide_close.click()
            await page.wait_for_timeout(500)

        cover_default = page.locator(".cover-plugin-preview .cover .default").first
        await cover_default.wait_for(state="visible", timeout=30000)
        self._cover_bg_before = await self._cover_background(page)
        await cover_default.hover()
        await page.wait_for_timeout(500)
        edit_entry = page.locator(".cover-plugin-preview .cover-edit-entry").first
        if await edit_entry.count() and await edit_entry.is_visible():
            await edit_entry.click()
        else:
            await cover_default.click()

        modal = page.locator("div.d-modal").filter(
            has=page.locator(".d-modal-header", has_text="设置封面")
        ).first
        await modal.wait_for(state="visible", timeout=30000)

        upload_tab = modal.locator(".d-tabs-header").filter(has_text=re.compile(r"^\s*上传封面\s*$")).first
        self._cover_editor = "classic" if await upload_tab.count() else "new"
        if self._cover_editor == "new":
            # 新版封面编辑器（AI修改/裁剪/模板 + 「完成」）会把竖版封面按视频比例裁成横图；
            # 它自带「点击回到旧版本」入口，切回经过验证的旧版「上传封面」流程
            back = modal.get_by_text("点击回到旧版本").first
            if await back.count():
                try:
                    await back.evaluate("(el) => el.click()")
                    await page.wait_for_timeout(1500)
                    modal = page.locator("div.d-modal").filter(
                        has=page.locator(".d-modal-header", has_text="设置封面")
                    ).first
                    await modal.wait_for(state="visible", timeout=15000)
                    upload_tab = modal.locator(".d-tabs-header").filter(has_text=re.compile(r"^\s*上传封面\s*$")).first
                    if await upload_tab.count():
                        self._cover_editor = "new->classic"
                except Exception as exc:
                    xiaohongshu_logger.warning(_msg("⚠️", f"切回旧版封面编辑器失败，继续用新版: {exc}"))
            if self._cover_editor == "new":
                xiaohongshu_logger.warning(_msg("⚠️", "使用新版封面编辑器：上传后改裁剪比例为源图比例再「完成」"))
        if await upload_tab.count():
            await upload_tab.click()
            await page.wait_for_timeout(800)

        file_input = modal.locator('input[type="file"][accept*="image"]').first
        if not await file_input.count():
            file_input = modal.locator('input[type="file"]').first
        await file_input.wait_for(state="attached", timeout=10000)
        await file_input.set_input_files(thumbnail_path)
        await page.wait_for_timeout(3000)

        self._cover_crop_ratio = ""
        if self._cover_editor == "new":
            self._cover_crop_ratio = await self._new_editor_crop_to_source_ratio(page, modal, thumbnail_path)

        if getattr(self, "preview_only", False):
            try:
                _stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                self._cover_modal_shot = str(xhs_preview_dir() / f"xhs_preview_cover_modal_{_stamp}.png")
                await modal.screenshot(path=self._cover_modal_shot)
                (xhs_preview_dir() / f"xhs_preview_cover_modal_{_stamp}.html").write_text(
                    await modal.evaluate("(el) => el.outerHTML"), encoding="utf-8"
                )
            except Exception:
                self._cover_modal_shot = ""

        # 两种封面编辑器：旧版底部「确定」，新版（AI 修改/裁剪/模板）右下「完成」
        confirm_button = modal.locator("button").filter(has_text=re.compile(r"^\s*(确定|完成)\s*$")).first
        await confirm_button.wait_for(state="visible", timeout=10000)
        await confirm_button.click()

        await modal.wait_for(state="hidden", timeout=30000)
        await page.wait_for_timeout(1500)
        self._cover_bg_after = await self._cover_background(page)
        if self._cover_bg_before and self._cover_bg_after == self._cover_bg_before:
            raise RuntimeError("封面弹窗已确认，但封面区仍是原来的视频截帧，封面未替换成功")
        aspect = await self.verify_cover_aspect(page, thumbnail_path)
        xiaohongshu_logger.success(_msg(
            "🥳", f"封面已经设置完成：显示 {aspect['displayed_size'][0]}x{aspect['displayed_size'][1]}，"
                  f"宽高比 {aspect['displayed_ratio']}（源图 {aspect['source_ratio']}，相差 {aspect['ratio_diff']:.1%}）"
        ))

    async def upload_video_content(self, page: Page) -> None:
        xiaohongshu_logger.info(_msg("🏃", f"小人开始搬运视频: {self.title}.mp4"))
        xiaohongshu_logger.info(_msg("🧭", "小人正在赶往视频发布页"))
        publish_url = _build_xhs_creator_url(
            "/publish/publish?from=homepage&target=video"
        )
        blocked_requests: list = []
        if self.preview_only or self.save_draft:
            blocked_requests = await self.install_preview_publish_guard(page)
        await page.goto(publish_url)
        await page.wait_for_url(publish_url)
        await page.locator("div[class^='upload-content'] input[class='upload-input']").set_input_files(self.file_path)

        # 严格判定上传完成：只认「检测为xx视频」「上传成功」或进度 100%，有总时长上限
        self.upload_status_log = []
        await wait_xhs_video_upload_complete(page, XHS_UPLOAD_MAX_SECONDS, self.upload_status_log)

        xiaohongshu_logger.info(_msg("✍️", "小人开始填标题、描述和话题"))
        step_errors: dict = {}

        async def _step(name, coro):
            # 发布模式：任何一步失败照旧抛出；预览模式：记录错误继续走到截图/回读，便于定位
            if not self.preview_only:
                return await coro
            try:
                return await coro
            except (XiaohongshuValidationError, XiaohongshuPublishBlocked):
                raise
            except Exception as exc:
                step_errors[name] = (str(exc).strip().splitlines() or [type(exc).__name__])[0][:300]
                xiaohongshu_logger.warning(_msg("⚠️", f"预览步骤「{name}」失败，继续截图回读: {step_errors[name]}"))
                return None

        await _step("fill_meta", self.fill_meta(page))

        await _step("set_thumbnail", self.set_thumbnail(page, self.thumbnail_path))

        # await self.set_location(page, "青岛市")

        original_status = await _step("original_declaration", self.check_original_declaration(page))

        if self.preview_only:
            # 预览模式到此为止：截图 + 回读后直接返回，下面的发布点击永远不会执行
            self.preview_result = await self.collect_preview(
                page,
                expected={
                    "title": self.title,
                    "desc": self.desc,
                    "tags": list(self.tags),
                    "thumbnail": self.thumbnail_path or "",
                    "declare_original": self.declare_original,
                },
                blocked_requests=blocked_requests,
                original_status=original_status,
            )
            if step_errors:
                self.preview_result["success"] = False
                self.preview_result["step_errors"] = step_errors
                self.preview_result["message"] = "小红书预览已停在「发布」前（未点击发布），但部分步骤失败：" + "、".join(step_errors)
                try:
                    Path(self.preview_result["result_json"]).write_text(
                        json.dumps(self.preview_result, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                except Exception:
                    pass
            xiaohongshu_logger.success(_msg("🛑", "预览模式：已停在「发布」前，未点击发布"))
            return

        if self.save_draft:
            preview_snapshot = await self.collect_preview(
                page,
                expected={
                    "title": self.title,
                    "desc": self.desc,
                    "tags": list(self.tags),
                    "thumbnail": self.thumbnail_path or "",
                    "declare_original": self.declare_original,
                },
                blocked_requests=blocked_requests,
                original_status=original_status,
            )
            draft_btn = page.get_by_role("button", name="暂存离开", exact=True).first
            if not await draft_btn.count():
                draft_btn = page.locator("button:has-text('暂存离开'), button:has-text('存草稿')").first
            if not await draft_btn.count():
                raise RuntimeError("小红书视频页未找到「暂存离开 / 存草稿」按钮，已停止且未发布")
            await draft_btn.click()
            await page.wait_for_timeout(2000)
            self.draft_result = {
                "success": True,
                "platform": "xiaohongshu",
                "kind": "video",
                "saved_as": "draft",
                "published": False,
                "publish_clicked": False,
                "blocked_publish_requests": blocked_requests,
                "readback": preview_snapshot.get("readback"),
                "checks": preview_snapshot.get("checks"),
                "screenshot": preview_snapshot.get("screenshot", ""),
                "message": "小红书视频已点击「暂存离开」存入草稿箱，未发布",
            }
            xiaohongshu_logger.success(_msg("💾", "草稿模式：小红书视频已点击「暂存离开」，未发布"))
            return

        if self.publish_strategy == XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
            await self.set_schedule_time_xiaohongshu(page, self.publish_date)

        await self.click_publish_until_success(page, "视频")

    async def upload(self, playwright: Playwright) -> None:
        xiaohongshu_logger.info(_msg("🧍", "小人先检查 cookie、视频文件、封面和发布时间"))
        await self.validate_upload_args()
        xiaohongshu_logger.info(_msg("🥳", "上传前检查通过"))
        launch_kwargs = {"headless": self.headless}
        if LOCAL_CHROME_PATH:
            launch_kwargs["executable_path"] = LOCAL_CHROME_PATH
        else:
            launch_kwargs["channel"] = "chromium"
        browser = await launch_optional_browser(playwright, platform="xiaohongshu", **launch_kwargs)
        context = await browser.new_context(
            permissions=["geolocation"],
            storage_state=self.account_file,
        )
        context = await set_init_script(context)

        try:
            page = await context.new_page()
            await self.upload_video_content(page)
            await context.storage_state(path=self.account_file)
            xiaohongshu_logger.success(_msg("🥳", "cookie 更新完毕"))
        finally:
            await context.close()
            await browser.close()

    async def xiaohongshu_upload_video(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)

    async def main(self):
        await self.xiaohongshu_upload_video()


class XiaoHongShuNote(XiaoHongShuBaseUploader):
    def __init__(
        self,
        image_paths,
        note,
        tags,
        publish_date: datetime | int,
        account_file,
        title: str | None = None,
        desc: str | None = None,
        publish_strategy: str = XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        preview_only: bool = False,
        save_draft: bool = False,
        declare_original: bool = False,
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
        )
        self.image_paths = image_paths
        self.note = note or ""
        self.tags = tags or []
        self.desc = desc if desc is not None else self.note
        self.title = title or ((self.desc or self.note)[:20] if (self.desc or self.note) else "")
        self.preview_only = bool(preview_only)
        self.save_draft = bool(save_draft)
        self.declare_original = bool(declare_original)
        self.preview_result: dict | None = None
        self.draft_result: dict | None = None

    async def validate_upload_args(self):
        if not self.image_paths:
            raise ValueError("图文模式下，图片是必须的")
        if not self.title or not str(self.title).strip():
            raise ValueError("图文模式下，title 是必须的")
        validate_xhs_meta(self.title, self.tags, self.desc)
        await self.validate_base_args()

        if isinstance(self.image_paths, (str, Path)):
            self.image_paths = [self.image_paths]

        normalized_image_paths = []
        for image_path in self.image_paths:
            normalized_image_paths.append(str(self.validate_image_file(image_path)))
        self.image_paths = normalized_image_paths

    async def upload_note_content(self, page: Page) -> None:
        xiaohongshu_logger.info(_msg("🏃", f"小人开始搬运图文，共 {len(self.image_paths)} 张图片"))
        xiaohongshu_logger.info(_msg("🧭", "小人正在赶往图文发布页"))
        publish_url = _build_xhs_creator_url(
            "/publish/publish?from=homepage&target=image"
        )
        blocked_requests: list = []
        if self.preview_only or self.save_draft:
            blocked_requests = await self.install_preview_publish_guard(page)
        await page.goto(publish_url)
        await page.wait_for_url(publish_url)

        upload_input = page.locator('input[type="file"][accept*="image"]').first
        if not await upload_input.count():
            upload_input = page.locator("div[class^='upload-content'] input[class='upload-input']").first

        await upload_input.wait_for(state="attached", timeout=30000)
        xiaohongshu_logger.info(_msg("📤", "小人正在上传图片"))
        await upload_input.set_input_files(self.image_paths)

        upload_started = time.monotonic()
        while True:
            if time.monotonic() - upload_started > XHS_UPLOAD_MAX_SECONDS:
                raise RuntimeError(f"小红书图文上传等待超过 {XHS_UPLOAD_MAX_SECONDS // 60} 分钟仍未完成，已停止")
            try:
                title_container = page.locator('input[placeholder*="填写标题"]').first
                await title_container.wait_for(state="visible", timeout=3000)
                xiaohongshu_logger.success(_msg("🥳", "图文素材已经传完，可以开始填写内容了"))
                break
            except Exception:
                xiaohongshu_logger.debug(_msg("🧍", "图文素材还在上传，小人继续等一会"))
                await asyncio.sleep(1)

        xiaohongshu_logger.info(_msg("✍️", "小人开始填标题、描述和话题"))
        await self.fill_meta(page)

        original_status = await self.check_original_declaration(page)

        if self.publish_strategy == XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
            await self.set_schedule_time_xiaohongshu(page, self.publish_date)

        if self.preview_only:
            self.preview_result = await self.collect_preview(
                page,
                expected={
                    "title": self.title,
                    "desc": self.desc,
                    "tags": list(self.tags),
                    "thumbnail": "",
                    "declare_original": self.declare_original,
                    "image_count": len(self.image_paths),
                },
                blocked_requests=blocked_requests,
                original_status=original_status,
            )
            self.preview_result["kind"] = "note"
            self.preview_result["image_count"] = len(self.image_paths)
            self.preview_result["message"] = "小红书图文预览完成，已停在「发布」前，未点击发布"
            return

        if self.save_draft:
            preview_snapshot = await self.collect_preview(
                page,
                expected={
                    "title": self.title,
                    "desc": self.desc,
                    "tags": list(self.tags),
                    "thumbnail": "",
                    "declare_original": self.declare_original,
                    "image_count": len(self.image_paths),
                },
                blocked_requests=blocked_requests,
                original_status=original_status,
            )
            draft_btn = page.get_by_role("button", name="暂存离开", exact=True).first
            if not await draft_btn.count():
                draft_btn = page.locator("button:has-text('暂存离开'), button:has-text('存草稿')").first
            if not await draft_btn.count():
                raise RuntimeError("小红书图文页未找到「暂存离开 / 存草稿」按钮，已停止且未发布")
            await draft_btn.click()
            await page.wait_for_timeout(2000)
            self.draft_result = {
                "success": True,
                "platform": "xiaohongshu",
                "kind": "note",
                "saved_as": "draft",
                "published": False,
                "publish_clicked": False,
                "image_count": len(self.image_paths),
                "blocked_publish_requests": blocked_requests,
                "readback": preview_snapshot.get("readback"),
                "checks": preview_snapshot.get("checks"),
                "screenshot": preview_snapshot.get("screenshot", ""),
                "message": "小红书图文已点击「暂存离开」存入草稿箱，未发布",
            }
            return

        await self.click_publish_until_success(page, "图文")

    async def upload(self, playwright: Playwright) -> None:
        xiaohongshu_logger.info(_msg("🧍", "小人先检查 cookie、图片和发布时间"))
        await self.validate_upload_args()
        xiaohongshu_logger.info(_msg("🥳", "图文上传前检查通过"))
        launch_kwargs = {"headless": self.headless}
        if LOCAL_CHROME_PATH:
            launch_kwargs["executable_path"] = LOCAL_CHROME_PATH
        else:
            launch_kwargs["channel"] = "chromium"
        browser = await launch_optional_browser(playwright, platform="xiaohongshu", **launch_kwargs)
        context = await browser.new_context(
            permissions=["geolocation"],
            storage_state=self.account_file,
        )
        context = await set_init_script(context)

        try:
            page = await context.new_page()
            await self.upload_note_content(page)
            await context.storage_state(path=self.account_file)
            xiaohongshu_logger.success(_msg("🥳", "cookie 更新完毕"))
        finally:
            await context.close()
            await browser.close()

    async def xiaohongshu_upload_note(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)

    async def main(self):
        await self.xiaohongshu_upload_note()
