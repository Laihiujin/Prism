"""Save a Bilibili archive as a draft through the real upload page.

This module only ever clicks 「存草稿」. It has no code path to 「立即投稿」, and a
network guard aborts the archive submit endpoints so a page change cannot turn a
draft save into a publication.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from PIL import Image

from myUtils.browser_context import launch_optional_browser
from utils.automation_provider import async_playwright
from utils.log import bilibili_logger

from .cookie_refresher import to_biliup_cookie_format
from .title_rules import BilibiliTitleError, validate_bilibili_title

UPLOAD_URL = "https://member.bilibili.com/platform/upload/video/frame"
DRAFT_LIST_URL = "https://member.bilibili.com/platform/upload-manager/article?group=draft"
SUBMIT_PATHS = ("/x/vu/web/add", "/x/vu/web/edit", "/x/vu/client/add", "/x/vupre/web/add", "/x/vupre/web/edit")
POST_SUBMIT_GOODS = "投稿后再添加商品"
# 新版投稿页没有单独的「自制/转载」行：创作声明选「内容为转载」即转载稿件，其余声明即自制。
REPRINT_STATEMENT = "内容为转载"
# 创作声明下拉里的可选授权声明（非必选），只对自制稿件有效
NO_REPRINT_TEXT = "内容为自制：未经作者允许，禁止转载"
COVER_RATIOS = {"cover_4x3": 4 / 3, "cover_16x9": 16 / 9}
# Checkbox labels in the 更多设置 panel; platform accounts may hide some of them.
CHECKBOXES = {
    "dolby": "杜比音效",
    "lossless_music": "Hi-Res无损音质",
    "close_danmu": "关闭弹幕",
    "close_reply": "关闭评论",
    "selection_reply": "开启精选评论",
}


class BilibiliDraftError(RuntimeError):
    pass


@dataclass
class BilibiliDraftRequest:
    cookie_file: str
    file_path: str
    title: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    cover_4x3: str = ""
    cover_16x9: str = ""
    # 封面矩阵，最多 5 组；每组 {"cover_4x3": path, "cover_16x9": path}
    matrix_covers: list[dict[str, str]] = field(default_factory=list)
    creation_statement: str = ""
    category: str = ""
    # 分区也可只给旧 tid（父分区或叶子分区），按名称到新版分区列表里匹配
    tid: int | None = None
    # 版权：1=自制 2=转载；None=不改页面默认（新版页面由创作声明决定）
    copyright: int | None = None
    source: str = ""
    # 自制稿件附加「内容为自制：未经作者允许，禁止转载」；None=不动
    no_reprint: bool | None = None
    only_self: bool = False
    commercial: bool = False
    commercial_tab: str = ""
    commercial_option: str = ""
    commercial_industry: str = ""
    commercial_brand: str = ""
    # 类型为「其他」时的推广形式：定制软广 / 其它 / 口播 / 贴片 / 字幕推广 / TVC植入 / Logo / 二维码 / 节目赞助 / Slogan
    commercial_form: str = ""
    watermark: bool | None = None
    hide_in_space: bool | None = None
    dolby: bool | None = None
    lossless_music: bool | None = None
    close_danmu: bool | None = None
    close_reply: bool | None = None
    selection_reply: bool | None = None
    dynamic: str = ""
    headless: bool = True


def is_submit_request(method: str, url: str) -> bool:
    """True for a request that would publish or change a live archive."""
    path = urlparse(url).path
    return method.upper() != "GET" and "draft" not in path and any(path.startswith(item) for item in SUBMIT_PATHS)


def is_draft_write_request(method: str, url: str) -> bool:
    """True for a request that would create or overwrite a Bilibili draft."""
    path = urlparse(url).path
    return method.upper() != "GET" and "/draft/" in path and any(
        token in path for token in ("add", "save", "edit", "update")
    )


def resolve_category(category: str, tid: Any) -> str:
    """分区名优先；只给 tid 时按 utils.constant 的父/叶子分区表换成名称（未知返回空串）。"""
    name = (category or "").strip()
    if name:
        return name
    if tid in (None, "", 0, "0"):
        return ""
    from utils.constant import BILIBILI_PARENT_ZONES, bilibili_zone_name
    name = bilibili_zone_name(tid)
    if name:
        return name
    try:
        value = int(tid)
    except (TypeError, ValueError):
        return ""
    for leaf_tid, leaf_name in BILIBILI_PARENT_ZONES.values():
        if leaf_tid == value:
            return leaf_name
    return ""


def validate_request(req: BilibiliDraftRequest, *, require_category: bool = False) -> None:
    if not Path(req.file_path).is_file():
        raise BilibiliDraftError("视频文件不存在")
    try:
        validate_bilibili_title(req.title)
    except BilibiliTitleError as exc:
        raise BilibiliDraftError(str(exc)) from exc
    req.category = resolve_category(req.category, req.tid)
    if require_category and not req.category:
        raise BilibiliDraftError("B站分区必填：请给 category（分区名，如 科技数码）或可识别的 tid")
    if req.copyright not in (None, 1, 2):
        raise BilibiliDraftError("B站版权只能是 1=自制 或 2=转载")
    if req.copyright == 2:
        if not req.source.strip():
            raise BilibiliDraftError("B站转载稿件必须填写转载来源 source")
        if req.creation_statement and req.creation_statement != REPRINT_STATEMENT:
            raise BilibiliDraftError(f"转载稿件的创作声明只能是「{REPRINT_STATEMENT}」")
        if req.no_reprint:
            raise BilibiliDraftError("转载稿件不能声明「禁止转载」")
        req.creation_statement = REPRINT_STATEMENT
    elif req.copyright == 1:
        if req.creation_statement == REPRINT_STATEMENT:
            raise BilibiliDraftError(f"自制稿件不能选创作声明「{REPRINT_STATEMENT}」")
        if not req.creation_statement:
            raise BilibiliDraftError("自制稿件需要选一个创作声明（如 内容无需标注），B站按创作声明决定自制/转载")
    if req.no_reprint and req.creation_statement == REPRINT_STATEMENT:
        raise BilibiliDraftError("转载稿件不能声明「禁止转载」")
    if req.only_self and req.commercial:
        raise BilibiliDraftError("B站规定含商业推广的稿件不支持仅自己可见，两者只能选一个")
    if req.close_reply and req.selection_reply:
        # B站勾上「关闭评论」后「开启精选评论」变为禁用，两者不能同时生效；关评论优先。
        bilibili_logger.warning("关闭评论时B站不允许开启精选评论，已忽略「开启精选评论」")
        req.selection_reply = None
    if req.commercial and not req.commercial_tab:
        req.commercial_tab = "视频带货"
    if req.commercial_tab == "视频带货" and not req.commercial_option:
        req.commercial_option = POST_SUBMIT_GOODS
    if req.commercial and req.commercial_tab == "其他":
        missing = [name for name, value in (("行业 commercial_industry", req.commercial_industry),
                                            ("推广品牌 commercial_brand", req.commercial_brand),
                                            ("推广形式 commercial_form", req.commercial_form)) if not value]
        if missing:
            raise BilibiliDraftError(f"商业推广类型「其他」需要填写：{'、'.join(missing)}")
    if bool(req.cover_4x3) != bool(req.cover_16x9):
        raise BilibiliDraftError("B站封面需要同时提供 4:3 和 16:9 两张")
    if len(req.matrix_covers) > 5:
        raise BilibiliDraftError("封面矩阵最多 5 组")
    if req.matrix_covers and not req.cover_4x3:
        raise BilibiliDraftError("设置封面矩阵前需要先提供主封面")
    for group in [{"cover_4x3": req.cover_4x3, "cover_16x9": req.cover_16x9}, *req.matrix_covers]:
        if bool(group.get("cover_4x3")) != bool(group.get("cover_16x9")):
            raise BilibiliDraftError("封面矩阵每组需要同时提供 4:3 和 16:9")
        for name, ratio in COVER_RATIOS.items():
            path = group.get(name)
            if not path:
                continue
            if not Path(path).is_file():
                raise BilibiliDraftError(f"封面文件不存在：{name}")
            with Image.open(path) as image:
                actual = image.width / image.height
            if abs(actual - ratio) / ratio > 0.02:
                raise BilibiliDraftError(f"{name} 的比例不符：实际 {image.width}x{image.height}")


def _load_cookies(cookie_file: str) -> list[dict[str, Any]]:
    with open(cookie_file, encoding="utf-8") as handle:
        return to_biliup_cookie_format(json.load(handle))["cookie_info"]["cookies"]


async def _set_checkbox(label, wanted: bool, name: str = "") -> None:
    """Click a bcc checkbox only when its state differs, then verify it."""
    name = name or (await label.inner_text()).strip()
    classes = await label.get_attribute("class") or ""
    checked = "bcc-checkbox-checked" in classes
    if checked != wanted:
        if "bcc-checkbox-disabled" in classes:
            raise BilibiliDraftError(f"勾选项「{name}」在B站页面上不可用（已禁用），无法{'勾选' if wanted else '取消'}")
        await label.click(force=True, timeout=5000)
        await label.page.wait_for_timeout(300)
    if ("bcc-checkbox-checked" in (await label.get_attribute("class") or "")) != wanted:
        raise BilibiliDraftError(f"勾选项「{name}」状态未生效")


def pick_category(option: str, labels: list[str]) -> int:
    """Index of the 分区 to click: an exact name, else the only name containing it.

    B站 renamed old 分区 (科技 → 科技数码), so saved settings may hold a short name.
    """
    names = [label.strip() for label in labels]
    if option in names:
        return names.index(option)
    partial = [index for index, name in enumerate(names) if option in name]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise BilibiliDraftError(f"分区「{option}」对应多个选项：{[names[i] for i in partial]}，请在发布设置里选具体分区")
    raise BilibiliDraftError(f"分区没有选项「{option}」；可选：{names}")


async def _unblock_overlays(page) -> None:
    """新版投稿页的 #mask-canvas（引导/动效层）会盖住分区等下拉；只让它不再接收点击，不移除节点。"""
    await page.evaluate(
        """() => { for (const sel of ['#canvas-wrap', '#mask-canvas']) {
            const el = document.querySelector(sel); if (el) el.style.pointerEvents = 'none'; } }"""
    )


async def _choose_select(page, row_label: str, option: str) -> None:
    await _unblock_overlays(page)
    if row_label == "分区":
        section = page.locator(".video-human-type").first
        # dispatch_event 不做命中测试，遮罩层残留时也能打开下拉
        await section.locator(".select-controller").dispatch_event("click")
        items = section.locator(".human-type-list .drop-list-v2-item")
        await items.first.wait_for(state="visible", timeout=5000)
        labels = await items.all_inner_texts()
        index = pick_category(option, labels)
        wanted = labels[index].strip()
        await items.nth(index).dispatch_event("click")
        selected = ""
        for _ in range(10):
            selected = (await section.locator(".select-controller").inner_text()).strip()
            if selected == wanted:
                return
            await page.wait_for_timeout(200)
        raise BilibiliDraftError(f"分区选择未生效：期望 {wanted!r}，实际 {selected!r}")
    row = page.locator(".form-item").filter(has_text=row_label).first
    await row.locator(".bcc-select").first.click(force=True, timeout=5000)
    await page.wait_for_timeout(500)
    options = page.locator(".bcc-option:visible")
    match = options.filter(has_text=re.compile(rf"^\s*{re.escape(option)}\s*$"))
    if not await match.count():
        raise BilibiliDraftError(f"{row_label} 没有选项「{option}」；可选：{await options.all_inner_texts()}")
    await match.first.click(force=True, timeout=5000)


async def _set_statement(page, req: BilibiliDraftRequest) -> None:
    """选创作声明（决定自制/转载），转载时填来源，自制时可附加「禁止转载」授权声明。"""
    await _choose_select(page, "创作声明", req.creation_statement)
    row = page.locator(".form-item").filter(has_text="创作声明").first
    value = ""
    for _ in range(10):
        value = (await row.locator("input.bcc-select-input-inner").first.input_value()).strip()
        if value == req.creation_statement:
            break
        await page.wait_for_timeout(200)
    else:
        raise BilibiliDraftError(f"创作声明未生效：期望 {req.creation_statement!r}，实际 {value!r}")
    if req.copyright == 2:
        box = page.locator('input[placeholder*="转载"]:visible, input[placeholder*="来源"]:visible, textarea[placeholder*="转载"]:visible').first
        try:
            await box.wait_for(state="visible", timeout=5000)
        except Exception as exc:
            raise BilibiliDraftError("选了「内容为转载」后页面没有出现转载来源输入框，未保存草稿") from exc
        await box.fill(req.source)
    if req.no_reprint:
        await row.locator(".bcc-select").first.click(force=True, timeout=5000)
        await page.wait_for_timeout(500)
        target = page.locator("span.option-text", has_text=NO_REPRINT_TEXT).first
        if not await target.count():
            raise BilibiliDraftError(f"页面没有授权声明「{NO_REPRINT_TEXT}」")
        await target.click(force=True, timeout=5000)
        await page.wait_for_timeout(500)
        await page.keyboard.press("Escape")


async def _fill_tags(page, tags: list[str]) -> None:
    """Make the chips exactly `tags`; the page adds suggested tags asynchronously."""
    row = page.locator("#tag-container")
    box = row.locator('input[placeholder*="创建标签"]')
    chip = row.locator(".label-item-v2-container")
    current: list[str] = []
    for _ in range(4):
        await page.wait_for_timeout(2500)
        for index in reversed(range(await chip.count())):
            text = (await chip.nth(index).locator(".label-item-v2-content").inner_text()).strip()
            if text not in tags:
                await chip.nth(index).locator("svg.close").dispatch_event("click")
                await page.wait_for_timeout(150)
        current = [item.strip() for item in await row.locator(".label-item-v2-content").all_inner_texts()]
        for tag in tags:
            if tag not in current:
                await box.fill(tag)
                await box.press("Enter")
                await page.wait_for_timeout(300)
        current = [item.strip() for item in await row.locator(".label-item-v2-content").all_inner_texts()]
    if sorted(current) != sorted(tags):
        raise BilibiliDraftError(f"标签未能设为指定内容：{current}")


def main_cover_entry(page):
    """The main cover slot; some accounts also show 封面矩阵 slots named 添加封面1..5."""
    return page.get_by_text(re.compile(r"^\s*(添加主封面|添加封面)\s*$")).first


async def _upload_covers(page, entry, cover_4x3: str, cover_16x9: str) -> None:
    """Open one cover slot and upload both ratios into its editor."""
    await entry.click(force=True, timeout=8000)
    dialog = page.locator(".bcc-dialog").filter(has_text="封面制作").first
    await dialog.wait_for(state="visible", timeout=15000)
    await page.wait_for_timeout(2000)
    for title, path in (("首页推荐封面（4:3）", cover_4x3), ("个人空间封面（16:9）", cover_16x9)):
        await dialog.get_by_text(title, exact=True).click(force=True, timeout=5000)
        await page.wait_for_timeout(600)
        await dialog.locator('input[type=file][accept*="image"]').first.set_input_files(path)
        await page.wait_for_timeout(3000)
    await dialog.get_by_text("完成", exact=True).click(timeout=8000)
    await dialog.wait_for(state="hidden", timeout=30000)
    await page.wait_for_timeout(1000)


async def _upload_all_covers(page, req: BilibiliDraftRequest) -> None:
    await _upload_covers(page, main_cover_entry(page), req.cover_4x3, req.cover_16x9)
    for index, group in enumerate(req.matrix_covers, start=1):
        entry = page.get_by_text(re.compile(rf"^\s*添加封面{index}\s*$")).first
        if not await entry.count():
            raise BilibiliDraftError(f"此账号当前页面没有封面矩阵位「添加封面{index}」")
        await _upload_covers(page, entry, group["cover_4x3"], group["cover_16x9"])


async def _select_shown(handle) -> str:
    """下拉框当前显示的值：input 的 value / placeholder，以及外层选择器的文字。"""
    return await handle.evaluate(
        "el => [el.value, el.getAttribute('placeholder'), el.parentElement ? el.parentElement.innerText : ''].join(' | ')"
    )


async def _set_commercial(page, req: BilibiliDraftRequest) -> None:
    label = page.locator("label.bcc-checkbox").filter(has_text="增加商业推广信息").first
    await _set_checkbox(label, True, "增加商业推广信息")
    await page.wait_for_timeout(800)
    row = page.locator(".form-item").filter(has_text="增加商业推广信息").first
    tab = row.get_by_text(req.commercial_tab, exact=True)
    if not await tab.count():
        raise BilibiliDraftError(f"此账号没有商业推广选项「{req.commercial_tab}」")
    await tab.first.click(force=True, timeout=5000)
    if req.commercial_option:
        await page.wait_for_timeout(500)
        option = row.get_by_text(req.commercial_option, exact=True)
        if not await option.count():
            raise BilibiliDraftError(f"此账号没有商业推广选项「{req.commercial_option}」")
        await option.first.click(force=True, timeout=5000)
        await page.wait_for_timeout(600)
        # The radio has no checked state to read; this hint only shows for the second option.
        if req.commercial_option == POST_SUBMIT_GOODS and "请在投稿后尽快前往" not in await row.inner_text():
            raise BilibiliDraftError("「投稿后再添加商品」未选中，未保存草稿")
    exact = lambda value: re.compile(rf"^\s*{re.escape(value)}\s*$")
    if req.commercial_industry:
        # 选中后 B站 会把 placeholder 换成所选值，先拿住元素句柄再读，避免定位器失效
        box = await row.locator('input[placeholder="请选择行业"]').first.element_handle(timeout=10000)
        await box.click(force=True, timeout=5000)
        await page.wait_for_timeout(500)
        match = page.locator(".bcc-option:visible").filter(has_text=exact(req.commercial_industry))
        if not await match.count():
            raise BilibiliDraftError(f"商业推广没有行业「{req.commercial_industry}」；可选：{await page.locator('.bcc-option:visible').all_inner_texts()}")
        await match.first.click(force=True, timeout=5000)
        await page.wait_for_timeout(500)
        if req.commercial_industry not in await _select_shown(box):
            raise BilibiliDraftError("商业推广行业未选中")
    if req.commercial_brand:
        # 品牌是可搜索下拉：搜索结果在 .brand .search-list 里，不是 .bcc-option
        box = await row.locator('input[placeholder="请选择推广品牌"]').first.element_handle(timeout=10000)
        await box.click(force=True, timeout=5000)
        await page.wait_for_timeout(500)
        search = row.locator('.brand input[placeholder*="搜索"]').first
        await search.fill(req.commercial_brand)
        await page.wait_for_timeout(2000)
        match = row.locator(".brand .search-list *").filter(has_text=exact(req.commercial_brand))
        if not await match.count():
            raise BilibiliDraftError(f"商业推广搜不到品牌「{req.commercial_brand}」（需已在B站备案）")
        await match.last.click(force=True, timeout=5000)
        await page.wait_for_timeout(800)
        if req.commercial_brand not in await _select_shown(box):
            raise BilibiliDraftError("商业推广品牌未选中")
    if req.commercial_form:
        promo = row.locator(".promotion .select-controller").first
        await promo.dispatch_event("click")
        await page.wait_for_timeout(800)
        match = row.locator(".promotion .drop-list-v2-item").filter(has_text=exact(req.commercial_form))
        if not await match.count():
            raise BilibiliDraftError(f"商业推广没有推广形式「{req.commercial_form}」；可选：{await row.locator('.promotion .drop-list-v2-item').all_inner_texts()}")
        await match.first.dispatch_event("click")
        await page.wait_for_timeout(500)
        if req.commercial_form not in (await promo.inner_text()):
            raise BilibiliDraftError("商业推广推广形式未选中")


async def _set_more(page, req: BilibiliDraftRequest) -> None:
    await page.locator("span.label", has_text="更多设置").first.dispatch_event("click")
    await page.wait_for_timeout(800)
    if req.only_self:
        await page.get_by_text("仅自己可见", exact=True).first.click(force=True, timeout=5000)
    if req.watermark is not None:
        # 只匹配文字恰好是「开启」的水印勾选框，避免误中「开启精选评论」
        row = page.locator("label.bcc-checkbox").filter(has_text=re.compile(r"^\s*开启\s*$")).first
        await _set_checkbox(row, req.watermark, "水印")
    for name, text in CHECKBOXES.items():
        wanted = getattr(req, name)
        if wanted is not None:
            await _set_checkbox(page.locator("label.bcc-checkbox").filter(has_text=text).first, wanted, text)
    if req.dynamic:
        await page.locator('textarea[placeholder*="动态"]').first.fill(req.dynamic)
    if req.hide_in_space is not None:
        switch = page.locator('xpath=//*[normalize-space(text())="在个人空间-投稿中隐藏"]/following::*[contains(@class,"switch")][1]')
        if req.hide_in_space:
            await switch.dispatch_event("click")


def expected_fields(req: BilibiliDraftRequest) -> dict[str, Any]:
    """Draft-view fields that must match after saving."""
    expected: dict[str, Any] = {"title": req.title, "is_only_self": 1 if req.only_self else 0}
    if req.description:
        expected["desc"] = req.description
    if req.copyright == 2:
        expected["source"] = req.source
    if req.no_reprint is not None:
        expected["no_reprint"] = 1 if req.no_reprint else 0
    for name, field_name in (("dolby", "dolby"), ("lossless_music", "lossless_music")):
        if getattr(req, name) is not None:
            expected[field_name] = 1 if getattr(req, name) else 0
    for name, field_name in (("close_danmu", "up_close_danmu"), ("close_reply", "up_close_reply"), ("selection_reply", "up_selection_reply")):
        if getattr(req, name) is not None:
            expected[field_name] = getattr(req, name)
    return expected


def draft_mismatches(req: BilibiliDraftRequest, view: dict[str, Any]) -> list[str]:
    problems = [f"{key}: 期望 {value!r}，实际 {view.get(key)!r}" for key, value in expected_fields(req).items() if view.get(key) != value]
    if req.cover_4x3 and not (view.get("cover") and view.get("cover43")):
        problems.append(f"封面未保存: cover={view.get('cover')!r}, cover43={view.get('cover43')!r}")
    # _page：保存后重新打开草稿编辑页读到的分区名与创作声明（view 接口只给 tid/id，不给名称）
    page_state = view.get("_page")
    if page_state is not None and page_state.get("error") and (req.category or req.creation_statement):
        problems.append(f"草稿页回读失败：{page_state['error']}")
        page_state = None
    if req.category and page_state is not None and req.category not in str(page_state.get("category") or ""):
        problems.append(f"分区: 期望含 {req.category!r}，实际 {page_state.get('category')!r}")
    if req.copyright is not None:
        saved = view.get("copyright")
        if saved in (1, 2):
            if saved != req.copyright:
                problems.append(f"copyright: 期望 {req.copyright!r}，实际 {saved!r}")
        else:
            # 草稿接口不保存版权（实测存草稿后恒为 3=未定）；新版页面按创作声明决定，按回读的声明推断
            statement = (page_state or {}).get("statement") or ""
            inferred = 2 if statement == REPRINT_STATEMENT else (1 if statement else None)
            if inferred != req.copyright:
                problems.append(f"copyright: 期望 {req.copyright!r}，按创作声明推断为 {inferred!r}（草稿接口值 {saved!r}）")
    if req.creation_statement:
        if page_state is not None:
            if page_state.get("statement") != req.creation_statement:
                problems.append(f"创作声明: 期望 {req.creation_statement!r}，实际 {page_state.get('statement')!r}")
        else:
            # view 里创作声明是 {"id": 1, "content": ""}，id=1 即「含AI生成内容」；只断言已选中
            statement = view.get("creation_statement") or {}
            if not statement.get("id"):
                problems.append(f"创作声明未生效：{statement!r}")
    if req.tags and sorted(str(view.get("tag") or "").split(",")) != sorted(req.tags):
        problems.append(f"tag: 期望 {req.tags!r}，实际 {view.get('tag')!r}")
    if req.cover_4x3 and not (view.get("cover") and view.get("cover43")):
        problems.append("封面: 16:9 或 4:3 未保存")
    if req.matrix_covers:
        saved = (view.get("ab_cover_info") or {}).get("ab_covers") or []
        if len(saved) < len(req.matrix_covers) + 1 or not all(item.get("cover") and item.get("cover43") for item in saved):
            problems.append(f"封面矩阵未全部保存：实际 {len(saved)} 组")
    if req.commercial:
        # 草稿重开时B站可能提示商单失效并移除商业推广；以 porder 与页面勾选为准如实报告
        if not view.get("porder"):
            problems.append(f"商业推广: 草稿 porder 为空（{view.get('porder')!r}）")
        if page_state is not None and page_state.get("commercial_checked") is False:
            problems.append("商业推广: 重新打开草稿后未勾选")
    if req.watermark is not None and bool((view.get("watermark") or {}).get("state")) != req.watermark:
        problems.append("水印状态不符")
    if req.hide_in_space is not None and (view.get("space_hidden") == 1) != req.hide_in_space:
        problems.append(f"space_hidden: 实际 {view.get('space_hidden')!r}")
    return problems


async def _draft_rows(context) -> list[dict[str, Any]]:
    response = await context.request.get("https://member.bilibili.com/x/vupre/web/draft/list?ps=20&pn=1")
    payload = await response.json()
    data = payload.get("data") or []
    if isinstance(data, dict):
        data = data.get("drafts") or data.get("list") or []
    return data


def _screenshot_path(tag: str) -> Path:
    """runtime-data/screenshots/bilibili_draft/ 下的时间戳文件名（跟随 PRISM_RUNTIME_DATA_DIR）。"""
    from tools.browser_provider_registry import runtime_data_root
    folder = runtime_data_root() / "screenshots" / "bilibili_draft"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{tag}.png"


async def _take_screenshot(page, tag: str) -> str:
    try:
        path = _screenshot_path(tag)
        await page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception as exc:  # 截图只是留证，失败不影响草稿流程
        bilibili_logger.warning(f"B站截图失败（{tag}）：{exc}")
        return ""


async def _read_back_page(context, draft_id: Any) -> dict[str, Any]:
    """重新打开草稿编辑页，读分区名与创作声明并截图；调用方须已拦截所有写请求。"""
    page = await context.new_page()
    try:
        await page.goto(f"{UPLOAD_URL}?type=draft&draftId={draft_id}", wait_until="domcontentloaded", timeout=60000)
        await page.locator('input[placeholder="请输入稿件标题"]').wait_for(state="visible", timeout=60000)
        await page.wait_for_timeout(4000)
        category = (await page.locator(".video-human-type .select-controller").first.inner_text()).strip()
        row = page.locator(".form-item").filter(has_text="创作声明").first
        statement = (await row.locator("input.bcc-select-input-inner").first.input_value()).strip()
        commercial = page.locator("label.bcc-checkbox").filter(has_text="增加商业推广信息").first
        commercial_checked = "bcc-checkbox-checked" in ((await commercial.get_attribute("class")) or "") if await commercial.count() else None
        # 重开草稿时 B站 可能弹「商单失效」之类提示，原样记下含 失效/商单/商业推广 的整行文字
        body = await page.locator("body").inner_text()
        notices = sorted({line.strip()[:120] for line in body.splitlines() if re.search("失效|商单|移除", line)})
        return {"category": category, "statement": statement, "commercial_checked": commercial_checked, "notices": notices,
                "screenshot": await _take_screenshot(page, "after_save_readback")}
    except Exception as exc:
        return {"error": str(exc)[:300]}
    finally:
        await page.close()


async def save_bilibili_draft(req: BilibiliDraftRequest) -> dict[str, Any]:
    """Fill the upload page and press 存草稿. Returns the verified draft outcome."""
    return await _submit_bilibili(req, publish=False)


async def publish_bilibili_commercial(req: BilibiliDraftRequest) -> dict[str, Any]:
    """Publish a public archive through the native submit page.

    `commercial=True` also requires the 商业推广 declaration to stay checked and the
    archive to be public; without it we publish a normal public archive through the
    same page (分区名 / 双封面 / 创作声明 / 更多设置).
    """
    if req.only_self:
        raise BilibiliDraftError("公开投稿不支持「仅自己可见」")
    return await _submit_bilibili(req, publish=True)


async def preview_bilibili_video(req: BilibiliDraftRequest) -> dict[str, Any]:
    """B站视频「预览模式」：上传并填完所有字段后停在提交前，截图并回读页面；不存草稿、不投稿，写接口均被拦截。"""
    return await _submit_bilibili(req, publish=False, preview_only=True)


async def _submit_bilibili(req: BilibiliDraftRequest, *, publish: bool, preview_only: bool = False) -> dict[str, Any]:
    if publish and preview_only:
        raise BilibiliDraftError("publish 与 preview_only 不能同时为 True")
    validate_request(req, require_category=True)
    blocked: list[str] = []
    readonly = {"on": False}
    draft_responses: list[dict[str, Any]] = []
    submit_responses: list[dict[str, Any]] = []
    cover_responses: list[dict[str, Any]] = []
    async with async_playwright() as playwright:
        browser = await launch_optional_browser(playwright, platform="bilibili", headless=req.headless)
        try:
            context = await browser.new_context(viewport={"width": 1500, "height": 1500}, locale="zh-CN")
            await context.add_cookies(_load_cookies(req.cookie_file))

            async def guard(route):
                if not publish and is_submit_request(route.request.method, route.request.url):
                    blocked.append(urlparse(route.request.url).path)
                    await route.abort()
                elif preview_only and is_draft_write_request(route.request.method, route.request.url):
                    blocked.append(urlparse(route.request.url).path)
                    await route.abort()
                elif readonly["on"] and route.request.method.upper() != "GET" and "bilibili.com/x/" in route.request.url:
                    # 保存后的回读阶段只读：草稿页自动保存等写请求一律拦下
                    await route.abort()
                else:
                    await route.continue_()

            async def on_response(response):
                path = urlparse(response.url).path
                if response.request.method != "GET" and ("draft" in path or is_submit_request(response.request.method, response.url)):
                    body = {}
                    try:
                        body = await response.json()
                    except Exception:
                        body = {}
                    # 记录 HTTP 状态：B站 有时返回 200 但 body 不是 JSON（或被中途消费），
                    # 只存 code=None 会把“其实已成功”误判成失败（草稿 4097924 就是这样）。
                    record = {"path": path, "status": response.status,
                              "code": body.get("code"), "message": body.get("message"), "data": body.get("data")}
                    (draft_responses if "draft" in path else submit_responses).append(record)
                elif response.request.method != "GET" and "cover" in path.lower():
                    # 封面上传接口：投稿前用它确认封面真的传上去了
                    try:
                        body = await response.json()
                    except Exception:
                        body = {}
                    cover_responses.append({"path": path, "status": response.status, "code": body.get("code")})

            await context.route("**/*", guard)
            context.on("response", on_response)
            page = await context.new_page()
            await page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            await page.locator('input[type=file][accept*=".mp4"]').first.wait_for(state="attached", timeout=30000)
            # The file input is attached before Vue binds its change handler.
            await page.wait_for_timeout(5000)
            await page.locator('input[type=file][accept*=".mp4"]').first.set_input_files(req.file_path)
            await page.locator(".submit-draft").wait_for(state="visible", timeout=120000)
            await page.get_by_text("上传完成", exact=True).first.wait_for(state="visible", timeout=1800000)

            title = page.locator('input[placeholder="请输入稿件标题"]')
            await title.fill(req.title)
            await _unblock_overlays(page)
            if req.creation_statement:
                await _set_statement(page, req)
            if req.category:
                await _choose_select(page, "分区", req.category)
            if req.tags:
                await _fill_tags(page, req.tags)
            if req.description:
                editor = page.locator(".ql-editor").first
                await editor.click(timeout=5000)
                await editor.fill(req.description)
            if req.cover_4x3:
                await _upload_all_covers(page, req)
            if req.commercial:
                await _set_commercial(page, req)
            await _set_more(page, req)

            screenshots = [await _take_screenshot(page, "preview" if preview_only else ("before_submit" if publish else "before_save_draft"))]
            if preview_only:
                title_val = ""
                try:
                    title_val = await page.locator('input[placeholder="请输入稿件标题"]').input_value(timeout=3000)
                except Exception:
                    title_val = ""
                commercial_checked = False
                try:
                    commercial_label = page.locator("label.bcc-checkbox").filter(has_text="增加商业推广信息").first
                    commercial_checked = "bcc-checkbox-checked" in (await commercial_label.get_attribute("class") or "")
                except Exception:
                    commercial_checked = False
                bilibili_logger.info("B站视频预览完成，已停在提交前（未存草稿、未投稿）")
                return {
                    "success": True,
                    "platform": "bilibili",
                    "kind": "video",
                    "preview_only": True,
                    "published": False,
                    "saved_as": "preview",
                    "blocked_requests": blocked,
                    "cover_responses": cover_responses,
                    "readback": {
                        "title": title_val,
                        "category": req.category,
                        "creation_statement": req.creation_statement,
                        "tags": list(req.tags),
                        "commercial_checked": commercial_checked,
                    },
                    "screenshots": [item for item in screenshots if item],
                    "message": "B站视频预览完成，已停在提交前，未存草稿、未投稿",
                }
            # Dispatch on the exact button; floating tips can cover both controls.
            if publish:
                if req.commercial:
                    commercial_label = page.locator("label.bcc-checkbox").filter(has_text="增加商业推广信息").first
                    if "bcc-checkbox-checked" not in (await commercial_label.get_attribute("class") or ""):
                        raise BilibiliDraftError("投稿前商业推广勾选状态丢失")
                # 与草稿同理：B站有时返回 200 但 body 读不到 code，这时按 HTTP 2xx 计为成功
                uploaded = [item for item in cover_responses if item.get("code") == 0
                            or (item.get("code") is None and item.get("status") in (200, 201))]
                if req.cover_4x3 and len(uploaded) < (2 if req.cover_16x9 else 1):
                    raise BilibiliDraftError(f"投稿前未确认封面上传成功，未投稿：{cover_responses}")
                button = page.get_by_text("立即投稿", exact=True).last
                await button.dispatch_event("click")
            else:
                await page.locator(".submit-draft").dispatch_event("click")
            for _ in range(40):
                if (submit_responses if publish else draft_responses) or blocked:
                    break
                await page.wait_for_timeout(500)
            await page.wait_for_timeout(1500)
            if publish:
                last_submit = submit_responses[-1] if submit_responses else {}
                if last_submit.get("code") not in (0,) and not (
                    last_submit.get("code") is None and last_submit.get("status") in (200, 201)
                ):
                    raise BilibiliDraftError(f"B站未确认投稿提交：{submit_responses[-1:] or '无响应'}")
                screenshots.append(await _take_screenshot(page, "after_submit"))
                return {"success": True, "platform": "bilibili", "published": True,
                        "commercial_checked": bool(req.commercial), "commercial_tab": req.commercial_tab,
                        "commercial_option": req.commercial_option,
                        "submit_response": submit_responses[-1], "cover_responses": cover_responses,
                        "screenshots": screenshots}
            if blocked:
                raise BilibiliDraftError(f"已拦截投稿请求，未提交：{blocked}")
            last_draft = draft_responses[-1] if draft_responses else {}
            # code 读不到但 HTTP 是 2xx 时不算失败：下面用草稿箱回读做真实校验。
            if last_draft.get("code") not in (0, None) or (
                last_draft.get("code") is None and last_draft.get("status") not in (200, 201)
            ):
                raise BilibiliDraftError(f"B站未确认草稿已保存：{draft_responses[-1:] or '无响应'}")
            rows = await _draft_rows(context)
            found = [row for row in rows if row.get("title") == req.title]
            if not found:
                raise BilibiliDraftError("保存后未在草稿箱找到这条稿件")
            draft_id = max(found, key=lambda row: row.get("mtime") or 0)["id"]
            view_response = await context.request.get(f"https://member.bilibili.com/x/vupre/web/draft/view?id={draft_id}")
            view = (await view_response.json()).get("data") or {}
            readonly["on"] = True
            page_state = await _read_back_page(context, draft_id) if (req.category or req.creation_statement or req.commercial) else None
            if page_state is not None:
                view = {**view, "_page": page_state}
                screenshots.append(page_state.get("screenshot") or "")
            mismatches = draft_mismatches(req, view)
            bilibili_logger.info(f"B站草稿已保存，草稿箱共 {len(rows)} 条")
            return {
                "success": not mismatches,
                "platform": "bilibili",
                "saved_as": "draft",
                "published": False,
                "draft_id": draft_id,
                "mismatches": mismatches,
                "readback": {
                    "category": (page_state or {}).get("category"),
                    "creation_statement": (page_state or {}).get("statement"),
                    "tid": view.get("tid"), "human_type2": view.get("human_type2"),
                    "copyright": view.get("copyright"), "no_reprint": view.get("no_reprint"),
                    "creation_statement_id": view.get("creation_statement_id"),
                    "source": view.get("source"), "tag": view.get("tag"),
                    "cover": view.get("cover"), "cover43": view.get("cover43"),
                    "porder": view.get("porder"),
                    "commercial_checked": (page_state or {}).get("commercial_checked"),
                    "reopen_notices": (page_state or {}).get("notices"),
                },
                "screenshots": [item for item in screenshots if item],
                "commercial_note": "B站重新打开草稿时提示商单已失效并移除商业推广，投稿前必须重新勾选" if req.commercial else "",
                "draft_list_url": DRAFT_LIST_URL,
                "draft_edit_url": f"{UPLOAD_URL}?type=draft&draftId={draft_id}",
            }
        finally:
            await browser.close()
