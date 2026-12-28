"""舆情控制中台服务：关键词全网监控、情绪/风险判定、分页检索与导出。

抓取策略（按用户偏好）：
1. 主通道（browser）：优先复用 Prism 本地已登录账号（抖音 / 小红书）的浏览器登录态，
   通过 Playwright 拦截平台真实 Web 搜索接口（0 费用）：
   - 抖音：/aweme/v1/web/general/search/single/ | /aweme/v1/web/search/item/
   - 小红书：/api/sns/web/v1/search/notes | /api/sns/web/v2/search/notes
2. 备用通道（tikhub_backup）：当本地无有效登录态、遇到验证码/登录墙或用户显式选择备用通道时，
   降级调用 TikHub 公开搜索接口（/api/v1/douyin/search/fetch_general_search_v1、
   /api/v1/xiaohongshu/web/search_notes），保障舆情监控不断流。
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from loguru import logger

from fastapi_app.core.config import settings

_SENTIMENT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sentiment_topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    keywords TEXT NOT NULL DEFAULT '[]',
    negative_words TEXT NOT NULL DEFAULT '[]',
    platforms TEXT NOT NULL DEFAULT '["douyin","xiaohongshu"]',
    source_mode TEXT NOT NULL DEFAULT 'browser_first',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_crawled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sentiment_topic_watch (
    topic_id INTEGER PRIMARY KEY,
    watch_enabled INTEGER NOT NULL DEFAULT 0,
    interval_seconds INTEGER NOT NULL DEFAULT 300,
    next_at INTEGER NOT NULL DEFAULT 0,
    lease_token TEXT,
    lease_until INTEGER NOT NULL DEFAULT 0,
    last_status TEXT
);

CREATE TABLE IF NOT EXISTS sentiment_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id INTEGER,
    platform TEXT NOT NULL,
    keyword TEXT NOT NULL,
    item_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    author_name TEXT NOT NULL DEFAULT '',
    author_id TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    cover_url TEXT NOT NULL DEFAULT '',
    publish_time TEXT,
    likes INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0,
    collects INTEGER NOT NULL DEFAULT 0,
    sentiment TEXT NOT NULL DEFAULT 'neutral',
    sentiment_score REAL NOT NULL DEFAULT 0.0,
    risk_level TEXT NOT NULL DEFAULT 'low',
    matched_risk_words TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'new',
    crawl_source TEXT NOT NULL DEFAULT 'browser',
    raw_json TEXT,
    collected_at TEXT NOT NULL,
    UNIQUE(platform, item_id)
);
CREATE INDEX IF NOT EXISTS idx_sentiment_items_topic ON sentiment_items(topic_id, collected_at DESC);
CREATE INDEX IF NOT EXISTS idx_sentiment_items_plat ON sentiment_items(platform, sentiment, collected_at DESC);

CREATE TABLE IF NOT EXISTS sentiment_item_trash (
    item_id INTEGER PRIMARY KEY,
    trashed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sentiment_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sentiment_item_id INTEGER NOT NULL,
    platform TEXT NOT NULL,
    item_id TEXT NOT NULL,
    comment_id TEXT NOT NULL,
    author_name TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    likes INTEGER NOT NULL DEFAULT 0,
    reply_count INTEGER NOT NULL DEFAULT 0,
    ip_location TEXT NOT NULL DEFAULT '',
    publish_time TEXT,
    sentiment TEXT NOT NULL DEFAULT 'neutral',
    risk_level TEXT NOT NULL DEFAULT 'low',
    matched_risk_words TEXT NOT NULL DEFAULT '[]',
    crawl_source TEXT NOT NULL DEFAULT 'browser',
    collected_at TEXT NOT NULL,
    UNIQUE(platform, comment_id)
);
CREATE INDEX IF NOT EXISTS idx_sentiment_comments_item ON sentiment_comments(sentiment_item_id, collected_at DESC);
"""

_DEFAULT_NEGATIVE_WORDS = (
    "避雷", "踩雷", "翻车", "拉黑", "垃圾", "骗子", "智商税", "虚假", "夸大", "维权",
    "投诉", "差评", "太差", "难用", "退货", "退款", "质量问题", "客服敷衍", "售后差",
    "割韭菜", "坑人", "千万别买", "不推荐", "后悔", "崩了", "故障", "漏水", "异响", "诈骗",
    "假货", "翻新", "敷衍", "推诿", "霸王条款", "曝光", "黑心", "劝退", "失望",
)

_HIGH_RISK_WORDS = (
    "维权", "投诉", "曝光", "诈骗", "骗子", "假货", "虚假宣传", "315", "起诉", "报警", "严重质量",
)

_DEFAULT_POSITIVE_WORDS = (
    "推荐", "好用", "真香", "惊艳", "满意", "好评", "宝藏", "值得", "回购", "神仙",
    "太赞", "绝了", "质感好", "性价比高", "贴心", "专业", "靠谱", "喜欢", "封神", "安利",
)

_AD_PROMO_KEYWORDS = (
    "京东自营", "旗舰店", "官方正品", "超值", "特惠", "安装特惠", "领券", "下单", "到手价",
    "立省", "团购", "国补", "优惠价", "活动价", "直播间", "橱窗", "同款链接", "专卖店",
    "好物馆", "挑物不踩坑", "好物治愈", "好物推荐", "好物分享", "力荐", "全网最低", "限时秒杀",
    "闭眼入", "买它", "种草好物", "严选好物", "全家安心", "功能超全面", "守护者",
)

_AD_AUTHOR_KEYWORDS = (
    "好物馆", "好物", "挑物", "严选", "旗舰店", "官方店", "专卖店", "百货", "种草", "特惠", "补贴", "师傅",
)


def detect_ad_promo(title: str, content: str, author_name: str) -> List[str]:
    """识别带货广子 / 营销搬运号（返回命中的广告特征词）。"""
    text = f"{title or ''} {content or ''}"
    author = author_name or ""
    hits = [w for w in _AD_PROMO_KEYWORDS if w in text]
    hits.extend(f"账号:{w}" for w in _AD_AUTHOR_KEYWORDS if w in author)
    return sorted(set(hits))


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_int(val: Any) -> int:
    if val is None or isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    text = str(val).strip().replace(",", "")
    if not text:
        return 0
    try:
        if text.endswith("万") or text.lower().endswith("w"):
            return int(float(text[:-1]) * 10000)
        if text.endswith("+"):
            text = text[:-1]
        return int(float(text))
    except ValueError:
        return 0


def _ts_to_str(val: Any) -> Optional[str]:
    if not val:
        return None
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts > 1e12:
            ts /= 1000.0
        if ts > 1e8:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    text = str(val).strip()
    return text or None


def analyze_sentiment(
    text: str,
    custom_negative_words: Optional[List[str]] = None,
    engagement: int = 0,
) -> Tuple[str, float, str, List[str]]:
    """中文舆情情绪与风险分级判定（纯本地、无外调延迟）。"""
    haystack = (text or "").lower()
    neg_vocab = list(_DEFAULT_NEGATIVE_WORDS) + [w.strip().lower() for w in (custom_negative_words or []) if w.strip()]
    matched_neg = sorted({w for w in neg_vocab if w and w in haystack})
    matched_pos = [w for w in _DEFAULT_POSITIVE_WORDS if w in haystack]
    matched_high = [w for w in _HIGH_RISK_WORDS if w in haystack]

    neg_score = len(matched_neg) * 1.2 + len(matched_high) * 1.5
    pos_score = len(matched_pos) * 1.0

    if neg_score > pos_score and neg_score >= 1.0:
        sentiment = "negative"
        score = -min(1.0, round(neg_score / (neg_score + pos_score + 1.0), 2))
    elif pos_score > neg_score and pos_score >= 1.0:
        sentiment = "positive"
        score = min(1.0, round(pos_score / (pos_score + neg_score + 1.0), 2))
    else:
        sentiment = "neutral"
        score = 0.0

    if sentiment == "negative" and (matched_high or len(matched_neg) >= 2 or engagement >= 500):
        risk_level = "high"
    elif sentiment == "negative":
        risk_level = "medium"
    else:
        risk_level = "low"

    return sentiment, score, risk_level, matched_neg


def _pick_platform_account_id(platform: str) -> Optional[str]:
    """挑一个可用于直采的平台账号 id（登录态有效优先）。

    create_context_with_policy 以 account_id 是否为空来决定是否启用 stealth
    初始化与指纹注入；直采若传 None，浏览器就是裸 Chrome，抖音会用静默风控
    拦下搜索接口（页面能开但 /general/search/ 一次都不发起）。
    """
    try:
        from myUtils.cookie_manager import cookie_manager  # noqa: PLC0415

        accounts = [
            acc for acc in cookie_manager.list_flat_accounts()
            if str(acc.get("platform") or "").lower() == platform
        ]
        for preferred in ("valid", None):
            for acc in accounts:
                if preferred is not None and acc.get("status") != preferred:
                    continue
                account_id = str(acc.get("account_id") or "").strip()
                if account_id:
                    return account_id
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[Sentiment] 选择 {platform} 直采账号失败: {exc}")
    return None


def _load_platform_storage_state(platform: str) -> Optional[Dict[str, Any]]:
    """从当前工作区 cookie_manager 读取已登录的抖音/小红书账号 storage_state。"""
    try:
        from myUtils.cookie_manager import cookie_manager  # noqa: PLC0415

        for acc in cookie_manager.list_flat_accounts():
            if str(acc.get("platform") or "").lower() != platform:
                continue
            cookie_file = acc.get("cookie_file") or ""
            if not cookie_file:
                continue
            raw = cookie_manager._read_cookie_file(cookie_file) or {}
            cookies = []
            if isinstance(raw, dict) and isinstance(raw.get("cookies"), list):
                cookies = raw["cookies"]
            elif isinstance(raw, list):
                cookies = raw
            if cookies:
                return {"cookies": cookies, "origins": raw.get("origins", []) if isinstance(raw, dict) else []}
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[Sentiment] 读取 {platform} 本地登录态失败: {exc}")
    return None


def _parse_douyin_aweme(aweme: Dict[str, Any], keyword: str, source: str) -> Optional[Dict[str, Any]]:
    aweme_id = str(aweme.get("aweme_id") or aweme.get("awemeId") or "").strip()
    if not aweme_id:
        return None
    desc = str(aweme.get("desc") or "").strip()
    author = aweme.get("author") or {}
    stats = aweme.get("statistics") or {}
    video = aweme.get("video") or {}
    cover_list = (video.get("cover") or {}).get("url_list") or []
    return {
        "platform": "douyin",
        "keyword": keyword,
        "item_id": aweme_id,
        "title": desc[:120] or f"抖音视频 {aweme_id}",
        "content": desc,
        "author_name": str(author.get("nickname") or ""),
        "author_id": str(author.get("sec_uid") or author.get("uid") or ""),
        "url": f"https://www.douyin.com/video/{aweme_id}",
        "cover_url": str(cover_list[0]) if cover_list else "",
        "publish_time": _ts_to_str(aweme.get("create_time")),
        "likes": _safe_int(stats.get("digg_count")),
        "comments": _safe_int(stats.get("comment_count")),
        "shares": _safe_int(stats.get("share_count")),
        "collects": _safe_int(stats.get("collect_count")),
        "crawl_source": source,
        "raw": aweme,
    }


def _douyin_search_frames(raw: bytes):
    """Decode a regular response or the website's newline-framed search response."""
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError):
        # The stream includes framing / acknowledgement lines as well as JSON pages.
        for line in raw.splitlines():
            line = line.strip()
            if not line.startswith(b"{"):
                continue
            try:
                payload = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(payload, dict):
                yield payload
    else:
        if isinstance(payload, dict):
            yield payload


def _extract_douyin_items_from_payload(payload: Any, keyword: str, source: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen = set()
    if not isinstance(payload, dict):
        return items
    data_list = payload.get("data")
    if isinstance(data_list, dict):
        data_list = data_list.get("data") or data_list.get("aweme_list") or []
    if not isinstance(data_list, list):
        data_list = payload.get("aweme_list") or []
    for entry in data_list:
        if not isinstance(entry, dict):
            continue
        aweme = entry.get("aweme_info") or (entry if entry.get("aweme_id") else None)
        if not isinstance(aweme, dict):
            continue
        parsed = _parse_douyin_aweme(aweme, keyword, source)
        if parsed and parsed["item_id"] not in seen:
            seen.add(parsed["item_id"])
            items.append(parsed)
    return items


def _parse_xhs_note(entry: Dict[str, Any], keyword: str, source: str) -> Optional[Dict[str, Any]]:
    note_card = entry.get("note_card") or entry.get("note") or entry
    if not isinstance(note_card, dict):
        return None
    note_id = str(entry.get("id") or note_card.get("note_id") or note_card.get("id") or "").strip()
    if not note_id:
        return None
    title = str(note_card.get("display_title") or note_card.get("title") or "").strip()
    desc = str(note_card.get("desc") or title).strip()
    user = note_card.get("user") or {}
    interact = note_card.get("interact_info") or {}
    cover = note_card.get("cover") or {}
    xsec = str(entry.get("xsec_token") or note_card.get("xsec_token") or "").strip()
    url = f"https://www.xiaohongshu.com/explore/{note_id}" + (f"?xsec_token={quote(xsec)}" if xsec else "")
    return {
        "platform": "xiaohongshu",
        "keyword": keyword,
        "item_id": note_id,
        "title": title or desc[:120] or f"小红书笔记 {note_id}",
        "content": desc,
        "author_name": str(user.get("nickname") or user.get("nick_name") or ""),
        "author_id": str(user.get("user_id") or user.get("userid") or ""),
        "url": url,
        "cover_url": str(cover.get("url_default") or cover.get("url") or ""),
        "publish_time": _ts_to_str(note_card.get("time") or note_card.get("last_update_time")),
        "likes": _safe_int(interact.get("liked_count") or note_card.get("likes")),
        "comments": _safe_int(interact.get("comment_count") or note_card.get("comments_count")),
        "shares": _safe_int(interact.get("shared_count") or note_card.get("shared_count")),
        "collects": _safe_int(interact.get("collected_count") or note_card.get("collected_count")),
        "crawl_source": source,
        "raw": entry,
    }


def _extract_xhs_items_from_payload(payload: Any, keyword: str, source: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen = set()
    if not isinstance(payload, dict):
        return items
    data = payload.get("data")
    candidates = []
    if isinstance(data, dict):
        candidates = data.get("items") or data.get("notes") or (data.get("data") or {}).get("items") or []
    elif isinstance(data, list):
        candidates = data
    for entry in candidates:
        if not isinstance(entry, dict):
            continue
        if entry.get("model_type") and entry.get("model_type") != "note":
            continue
        parsed = _parse_xhs_note(entry, keyword, source)
        if parsed and parsed["item_id"] not in seen:
            seen.add(parsed["item_id"])
            items.append(parsed)
    return items


# ===========================================================================
# 主通道：自有浏览器登录态直采关键词（0 费用）
# ===========================================================================


class BrowserSearchError(RuntimeError):
    """A public-search failure safe to show without request or credential details."""


class BrowserSearchThrottled(BrowserSearchError):
    """平台临时风控/限流：可自动重试，不需要人工介入。"""


class SearchResults(list):
    """Platform items with an optional explanation for incomplete collection."""

    stop_reason: str | None = None


def _note_pagination(outcomes: set[str], data: Any) -> None:
    if isinstance(data, dict):
        for name in ("has_more", "hasMore"):
            value = data.get(name)
            if value is False or (type(value) is int and value == 0):
                outcomes.add("end")


_CAPTCHA_PROBE_JS = """() => {
  const node = document.querySelector(
    '[class*="captcha"],[id*="captcha"],[class*="verify-slide"],[class*="slide-verify"],.captcha_verify_container'
  );
  const text = (document.body ? document.body.innerText : '') || '';
  const visible = !!node && !!(node.offsetWidth || node.offsetHeight);
  return { visible, text: text.slice(0, 160) };
}"""


async def _detect_search_gate(page) -> Optional[str]:
    """识别登录墙/验证码，返回简短标签；正常页面返回 None。

    rmc-nocaptcha 的 iframe 连正常页面都常驻（空壳风控 SDK），只能按内容判断，
    否则会把正常页面误判成验证码。
    """
    try:
        title = await page.title() or ""
    except Exception:
        title = ""
    if "验证码" in title or "安全验证" in title:
        return "安全验证"
    try:
        blocked = await page.get_by_text(
            re.compile(r"^(请先登录|登录后查看|请完成安全验证|请完成验证|安全验证|拖动滑块|请完成下列验证.*)$")
        ).first.is_visible()
    except Exception:
        blocked = False
    if blocked:
        return "登录或安全验证"
    for frame in page.frames:
        frame_url = (frame.url or "").lower()
        if not any(k in frame_url for k in ("captcha", "verifycenter")):
            continue
        try:
            info = await frame.evaluate(_CAPTCHA_PROBE_JS)
        except Exception:
            continue
        if not isinstance(info, dict):
            continue
        if info.get("visible"):
            return "滑动验证"
        text = str(info.get("text") or "")
        if "拖动" in text or "滑块" in text:
            return "滑动验证"
    return None


async def _collect_search_pages(page, collected: SearchResults, outcomes: set[str]) -> None:
    """Continue while public results arrive, with no item or scroll-count ceiling."""
    loop = asyncio.get_running_loop()
    run_deadline = loop.time() + 70
    async def wait_for_progress(previous: int, seconds: float) -> bool:
        deadline = min(run_deadline, loop.time() + seconds)
        while True:
            if "restricted" in outcomes:
                raise BrowserSearchThrottled("平台临时限流，本轮已自动跳过，稍后自动重试")
            gate = await _detect_search_gate(page)
            if gate:
                # 滑块验证优先自动通过；同一轮只尝试一次，失败按临时风控退避。
                if "captcha_attempted" not in outcomes and gate != "登录或安全验证":
                    outcomes.add("captcha_attempted")
                    from myUtils.slider_captcha import try_solve_slider  # noqa: PLC0415
                    try:
                        solved = await try_solve_slider(page)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"[Sentiment] 滑块自动处理异常: {str(exc)[:150]}")
                        solved = False
                    if solved:
                        logger.info("[Sentiment] 滑块验证已自动通过，继续采集")
                        # 求解耗掉了等待窗，重置后再等结果，否则会被误判成零结果。
                        deadline = min(run_deadline, loop.time() + max(seconds, 12))
                        continue
                raise BrowserSearchThrottled(
                    f"平台临时要求{gate}，本轮已自动跳过，稍后自动重试"
                )
            if len(collected) > previous:
                return True
            if "end" in outcomes:
                return False
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(0.5, remaining))

    try:
        arrived = await wait_for_progress(0, 10)
        while arrived and "end" not in outcomes and loop.time() < run_deadline:
            previous = len(collected)
            await page.mouse.wheel(0, 1400)
            arrived = await wait_for_progress(previous, 5)
    except BrowserSearchError as exc:
        if not collected:
            raise
        collected.stop_reason = str(exc)
        return
    if loop.time() >= run_deadline and "end" not in outcomes:
        collected.stop_reason = "平台仍有结果或未声明结束，本次达到浏览器运行时限，已保留取得的数据"
    elif collected and "end" not in outcomes:
        collected.stop_reason = "滚动后没有新结果，平台未明确声明已到末页"
    if not collected:
        if "parsed" in outcomes:
            raise BrowserSearchError("平台返回了搜索响应，但没有读到可入库的公开作品")
        raise BrowserSearchError("搜索页未加载可读内容或搜索接口未响应，不能判为零结果")


def _pick_douyin_persistent_account() -> Optional[str]:
    """优先挑已有持久 browser_profiles 的抖音账号。

    抖音对「全新临时 profile + 登录 cookie」的组合必弹验证码中间页（实测：
    stealth/指纹生效也拦不住），搜索接口根本不会发起；而 worker 日常登录检查
    用的持久 profile 带历史信任，可以正常浏览。因此直采应复用该 profile。
    """
    try:
        from myUtils.cookie_manager import cookie_manager  # noqa: PLC0415
        from myUtils.browser_context import persistent_browser_manager  # noqa: PLC0415

        for acc in cookie_manager.list_flat_accounts():
            if str(acc.get("platform") or "").lower() != "douyin":
                continue
            account_id = str(acc.get("account_id") or "").strip()
            if not account_id:
                continue
            user_id = acc.get("user_id") or None
            try:
                profile_dir = persistent_browser_manager.get_user_data_dir(
                    account_id, "douyin", user_id=user_id)
            except Exception:  # noqa: BLE001
                continue
            if Path(profile_dir).is_dir():
                return account_id
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[Sentiment] 选择抖音持久 profile 账号失败: {exc}")
    return None


async def _crawl_douyin_keyword_browser(keyword: str) -> List[Dict[str, Any]]:
    state = _load_platform_storage_state("douyin")
    if not state:
        raise RuntimeError("工作区未找到已登录的抖音账号 Cookie")

    from utils.automation_provider import async_playwright  # noqa: PLC0415
    from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

    collected = SearchResults()
    seen = set()
    outcomes: set[str] = set()
    pw = await async_playwright().start()
    browser = ctx = None
    try:
        persistent_account = _pick_douyin_persistent_account()
        if persistent_account:
            # 复用 worker 日常使用、已积累信任的持久 profile（只读搜索浏览）。
            browser, ctx, _, _ = await create_context_with_policy(
                pw,
                platform="douyin",
                account_id=persistent_account,
                headless=False,
                disable_proxy=True,
            )
            # 持久 profile 可能滞后于 cookie 文件（抖音要求登录才能用关键词搜索，
            # 未登录只会停在空结果页且不发起 general/search）。注入最新登录态。
            try:
                if ctx is not None and state.get("cookies"):
                    await ctx.add_cookies(state["cookies"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Sentiment] 注入抖音登录 cookie 失败: %s", str(exc)[:200])
        else:
            # 没有现成持久 profile 时退回临时 profile + 登录 cookie。
            browser, ctx, _, _ = await create_context_with_policy(
                pw,
                platform="douyin",
                # 带真实账号启用 stealth/指纹，否则抖音静默风控会拦下搜索接口。
                account_id=_pick_platform_account_id("douyin"),
                # Use the regular visible search page on the existing Docker desktop.
                headless=False,
                storage_state=state,
                force_ephemeral=True,
                disable_proxy=True,
            )
        page = await ctx.new_page()

        async def _on_resp(resp):
            url = resp.url
            if any(k in url for k in ("/aweme/v1/web/general/search/", "/aweme/v1/web/search/item/")):
                try:
                    if resp.status in (401, 403, 429):
                        outcomes.add("restricted")
                    if resp.status == 200:
                        last_search_frame = None
                        for body in _douyin_search_frames(await resp.body()):
                            if "data" not in body and "aweme_list" not in body:
                                continue
                            outcomes.add("parsed")
                            items = _extract_douyin_items_from_payload(body, keyword, "browser")
                            if items or last_search_frame is None:
                                last_search_frame = body
                            for item in items:
                                if item["item_id"] not in seen:
                                    seen.add(item["item_id"])
                                    collected.append(item)
                        if last_search_frame is not None:
                            _note_pagination(outcomes, last_search_frame)
                            _note_pagination(outcomes, last_search_frame.get("data"))
                except Exception:
                    pass

        page.on("response", _on_resp)
        await page.goto(f"https://www.douyin.com/search/{quote(keyword)}?type=general", wait_until="domcontentloaded", timeout=30000)
        await _collect_search_pages(page, collected, outcomes)
        return collected
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def _crawl_xhs_keyword_browser(keyword: str) -> List[Dict[str, Any]]:
    state = _load_platform_storage_state("xiaohongshu")
    if not state:
        raise RuntimeError("工作区未找到已登录的小红书账号 Cookie")

    from utils.automation_provider import async_playwright  # noqa: PLC0415
    from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

    collected = SearchResults()
    seen = set()
    outcomes: set[str] = set()
    pw = await async_playwright().start()
    browser = ctx = None
    try:
        browser, ctx, _, _ = await create_context_with_policy(
            pw,
            platform="xiaohongshu",
            account_id=_pick_platform_account_id("xiaohongshu"),
            headless=True,
            storage_state=state,
            force_ephemeral=True,
            disable_proxy=True,
        )
        page = await ctx.new_page()

        async def _on_resp(resp):
            url = resp.url
            if any(k in url for k in ("/api/sns/web/v1/search/notes", "/api/sns/web/v2/search/notes")):
                try:
                    if resp.status in (401, 403, 429):
                        outcomes.add("restricted")
                    if resp.status == 200:
                        body = await resp.json()
                        outcomes.add("parsed")
                        _note_pagination(outcomes, body)
                        if isinstance(body, dict):
                            _note_pagination(outcomes, body.get("data"))
                        for item in _extract_xhs_items_from_payload(body, keyword, "browser"):
                            if item["item_id"] not in seen:
                                seen.add(item["item_id"])
                                collected.append(item)
                except Exception:
                    pass

        page.on("response", _on_resp)
        await page.goto(
            f"https://www.xiaohongshu.com/search_result?keyword={quote(keyword)}&source=web_search_result_notes",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await _collect_search_pages(page, collected, outcomes)
        return collected
    finally:
        if browser:
            await browser.close()
        await pw.stop()


# ===========================================================================
# 备用通道：TikHub 公开搜索接口
# ===========================================================================


async def _crawl_douyin_keyword_tikhub(keyword: str) -> List[Dict[str, Any]]:
    from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

    client = get_tikhub_client()
    if client is None:
        raise RuntimeError("未配置 TikHub API Key，无法启用备用通道")
    payload = await client.request_path(
        "/api/v1/douyin/search/fetch_general_search_v1",
        method="POST",
        json_body={"keyword": keyword, "cursor": 0, "sort_type": "0", "publish_time": "0", "filter_duration": "0", "content_type": "0"},
    )
    return _extract_douyin_items_from_payload(payload, keyword, "tikhub_backup")


async def _crawl_xhs_keyword_tikhub(keyword: str) -> List[Dict[str, Any]]:
    from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

    client = get_tikhub_client()
    if client is None:
        raise RuntimeError("未配置 TikHub API Key，无法启用备用通道")
    payload = await client.request_path(
        "/api/v1/xiaohongshu/web/search_notes",
        method="GET",
        params={"keyword": keyword, "page": 1, "sort": "general", "noteType": "_0"},
    )
    return _extract_xhs_items_from_payload(payload, keyword, "tikhub_backup")


# ===========================================================================
# B站 & 快手 关键词搜索（0 费用主通道 + TikHub 备用）
# ===========================================================================


async def _crawl_bilibili_keyword_direct(keyword: str) -> List[Dict[str, Any]]:
    """B站关键词视频搜索（优先复用本地 B 站登录态，无登录态也可匿名拉取公开搜索）。"""
    import re
    import httpx

    state = _load_platform_storage_state("bilibili")
    cookie_pairs = []
    if state and isinstance(state.get("cookies"), list):
        for c in state["cookies"]:
            if c.get("name") and c.get("value") is not None:
                cookie_pairs.append(f"{c['name']}={c['value']}")
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": "https://search.bilibili.com/",
    }
    if cookie_pairs:
        headers["Cookie"] = "; ".join(cookie_pairs)

    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        # 先访问一次主页拿 buvid3 防 412 风控
        if "Cookie" not in headers:
            await client.get("https://www.bilibili.com/")
        results = []
        received = set()
        page_num = 1
        stop_reason = None
        deadline = asyncio.get_running_loop().time() + 70
        while asyncio.get_running_loop().time() < deadline:
            try:
                resp = await client.get(
                    "https://api.bilibili.com/x/web-interface/search/type",
                    params={"search_type": "video", "keyword": keyword, "page": page_num, "page_size": 30},
                )
                resp.raise_for_status()
                body = resp.json()
                if body.get("code") != 0:
                    raise BrowserSearchError("B站未返回可读的公开搜索结果")
                data = body.get("data") or {}
            except (httpx.HTTPError, ValueError, BrowserSearchError) as exc:
                if not results:
                    raise BrowserSearchError("B站公开搜索请求失败") from exc
                stop_reason = "B站下一页请求失败，已保留取得的数据"
                break
            raw = data.get("result") or []
            advanced = False
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                key = str(entry.get("bvid") or entry.get("aid") or "")
                if key and key not in received:
                    received.add(key)
                    results.append(entry)
                    advanced = True
            last_page = _safe_int(data.get("numPages"))
            if not raw or (last_page and page_num >= last_page):
                break
            if not advanced:
                stop_reason = "B站下一页没有新增结果"
                break
            page_num += 1
        else:
            stop_reason = "B站达到本次请求时限，已保留取得的数据"

    items = SearchResults()
    items.stop_reason = stop_reason
    for entry in results:
        if not isinstance(entry, dict):
            continue
        bvid = str(entry.get("bvid") or entry.get("aid") or "").strip()
        if not bvid:
            continue
        raw_title = str(entry.get("title") or "")
        clean_title = re.sub(r"<[^>]+>", "", raw_title).strip()
        desc = str(entry.get("description") or "").strip()
        pic = str(entry.get("pic") or "")
        if pic.startswith("//"):
            pic = "https:" + pic
        items.append(
            {
                "platform": "bilibili",
                "keyword": keyword,
                "item_id": bvid,
                "title": clean_title or f"B站视频 {bvid}",
                "content": desc or clean_title,
                "author_name": str(entry.get("author") or ""),
                "author_id": str(entry.get("mid") or ""),
                "url": f"https://www.bilibili.com/video/{bvid}",
                "cover_url": pic,
                "publish_time": _ts_to_str(entry.get("pubdate")),
                "likes": _safe_int(entry.get("like")),
                "comments": _safe_int(entry.get("review")),
                "shares": 0,
                "collects": _safe_int(entry.get("favorites")),
                "crawl_source": "browser",
                "raw": entry,
            }
        )
    return items


async def _crawl_kuaishou_keyword_browser(keyword: str) -> List[Dict[str, Any]]:
    state = _load_platform_storage_state("kuaishou")
    if not state:
        raise RuntimeError("工作区未找到已登录的快手账号 Cookie")

    from utils.automation_provider import async_playwright  # noqa: PLC0415
    from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

    collected = SearchResults()
    seen = set()
    outcomes: set[str] = set()
    pw = await async_playwright().start()
    browser = ctx = None
    try:
        browser, ctx, _, _ = await create_context_with_policy(
            pw,
            platform="kuaishou",
            account_id=_pick_platform_account_id("kuaishou"),
            headless=True,
            storage_state=state,
            force_ephemeral=True,
            disable_proxy=True,
        )
        page = await ctx.new_page()

        async def _on_resp(resp):
            if "graphql" not in resp.url:
                return
            try:
                if resp.status != 200:
                    return
                body = await resp.json()
                search = ((body.get("data") or {}).get("visionSearchPhoto") or {})
                if "feeds" not in search:
                    return
                outcomes.add("parsed")
                _note_pagination(outcomes, search)
                if search.get("pcursor") == "no_more":
                    outcomes.add("end")
                feeds = search["feeds"] or []
                for f in feeds:
                    photo = f.get("photo") or {}
                    author = f.get("author") or {}
                    pid = str(photo.get("id") or "").strip()
                    if not pid or pid in seen:
                        continue
                    seen.add(pid)
                    caption = str(photo.get("caption") or "").strip()
                    collected.append(
                        {
                            "platform": "kuaishou",
                            "keyword": keyword,
                            "item_id": pid,
                            "title": caption[:120] or f"快手视频 {pid}",
                            "content": caption,
                            "author_name": str(author.get("name") or ""),
                            "author_id": str(author.get("id") or ""),
                            "url": f"https://www.kuaishou.com/short-video/{pid}",
                            "cover_url": str(photo.get("coverUrl") or ""),
                            "publish_time": _ts_to_str(photo.get("timestamp")),
                            "likes": _safe_int(photo.get("realLikeCount") or photo.get("likeCount")),
                            "comments": _safe_int(photo.get("commentCount")),
                            "shares": 0,
                            "collects": 0,
                            "crawl_source": "browser",
                            "raw": f,
                        }
                    )
            except Exception:
                pass

        page.on("response", _on_resp)
        await page.goto(
            f"https://www.kuaishou.com/search/video?searchKey={quote(keyword)}",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await _collect_search_pages(page, collected, outcomes)
        return collected
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def _crawl_kuaishou_keyword_tikhub(keyword: str) -> List[Dict[str, Any]]:
    from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

    client = get_tikhub_client()
    if client is None:
        raise RuntimeError("未配置 TikHub API Key")
    payload = await client.request_path(
        "/api/v1/kuaishou/web/fetch_search_video",
        method="GET",
        params={"keyword": keyword, "pcursor": ""},
    )
    feeds = (((payload.get("data") or {}).get("visionSearchPhoto") or {}).get("feeds")) or []
    items: List[Dict[str, Any]] = []
    for f in feeds:
        photo = f.get("photo") or {}
        author = f.get("author") or {}
        pid = str(photo.get("id") or "").strip()
        if not pid:
            continue
        caption = str(photo.get("caption") or "").strip()
        items.append(
            {
                "platform": "kuaishou",
                "keyword": keyword,
                "item_id": pid,
                "title": caption[:120] or f"快手视频 {pid}",
                "content": caption,
                "author_name": str(author.get("name") or ""),
                "author_id": str(author.get("id") or ""),
                "url": f"https://www.kuaishou.com/short-video/{pid}",
                "cover_url": str(photo.get("coverUrl") or ""),
                "publish_time": _ts_to_str(photo.get("timestamp")),
                "likes": _safe_int(photo.get("realLikeCount") or photo.get("likeCount")),
                "comments": _safe_int(photo.get("commentCount")),
                "shares": 0,
                "collects": 0,
                "crawl_source": "tikhub_backup",
                "raw": f,
            }
        )
    return items


# ===========================================================================
# 评论区批量深挖（抖音 / 小红书 / B站 / 快手）
# ===========================================================================


async def _crawl_comments_bilibili(item_id: str, max_comments: int = 40) -> List[Dict[str, Any]]:
    import httpx

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": f"https://www.bilibili.com/video/{item_id}",
    }
    state = _load_platform_storage_state("bilibili")
    if state and isinstance(state.get("cookies"), list):
        pairs = [f"{c['name']}={c['value']}" for c in state["cookies"] if c.get("name") and c.get("value") is not None]
        if pairs:
            headers["Cookie"] = "; ".join(pairs)

    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        aid = item_id if item_id.isdigit() else ""
        if not aid:
            vr = await client.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": item_id})
            vbody = vr.json() if vr.status_code == 200 else {}
            aid = str(((vbody.get("data") or {}).get("aid")) or "")
        if not aid:
            return []
        rr = await client.get(
            "https://api.bilibili.com/x/v2/reply/main",
            params={"type": 1, "oid": aid, "mode": 3, "ps": min(max_comments, 30)},
        )
        rbody = rr.json() if rr.status_code == 200 else {}
        replies = ((rbody.get("data") or {}).get("replies")) or []

    out: List[Dict[str, Any]] = []
    for r in replies[:max_comments]:
        if not isinstance(r, dict):
            continue
        cid = str(r.get("rpid") or "").strip()
        if not cid:
            continue
        member = r.get("member") or {}
        content = ((r.get("content") or {}).get("message")) or ""
        loc = ((r.get("reply_control") or {}).get("location")) or ""
        out.append(
            {
                "comment_id": cid,
                "author_name": str(member.get("uname") or ""),
                "content": str(content).strip(),
                "likes": _safe_int(r.get("like")),
                "reply_count": _safe_int(r.get("rcount")),
                "ip_location": str(loc).replace("IP属地：", "").strip(),
                "publish_time": _ts_to_str(r.get("ctime")),
                "crawl_source": "browser",
            }
        )
    return out


async def _crawl_comments_douyin(item_id: str, url: str, max_comments: int = 40) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    state = _load_platform_storage_state("douyin")
    if state:
        from utils.automation_provider import async_playwright  # noqa: PLC0415
        from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

        pw = await async_playwright().start()
        browser = ctx = None
        try:
            browser, ctx, _, _ = await create_context_with_policy(
                pw, platform="douyin", account_id=_pick_platform_account_id("douyin"), headless=True,
                storage_state=state, force_ephemeral=True, disable_proxy=True,
            )
            page = await ctx.new_page()

            async def _on_resp(resp):
                if "/comment/list/" not in resp.url:
                    return
                try:
                    if resp.status != 200:
                        return
                    body = await resp.json()
                    for c in body.get("comments") or []:
                        cid = str(c.get("cid") or "").strip()
                        if not cid or cid in seen:
                            continue
                        seen.add(cid)
                        user = c.get("user") or {}
                        out.append(
                            {
                                "comment_id": cid,
                                "author_name": str(user.get("nickname") or ""),
                                "content": str(c.get("text") or "").strip(),
                                "likes": _safe_int(c.get("digg_count")),
                                "reply_count": _safe_int(c.get("reply_comment_total")),
                                "ip_location": str(c.get("ip_label") or ""),
                                "publish_time": _ts_to_str(c.get("create_time")),
                                "crawl_source": "browser",
                            }
                        )
                except Exception:
                    pass

            page.on("response", _on_resp)
            await page.goto(url or f"https://www.douyin.com/video/{item_id}", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(4.5)
            await page.mouse.wheel(0, 900)
            await asyncio.sleep(2.5)
        finally:
            if browser:
                await browser.close()
            await pw.stop()

    # TikHub 备用
    if not out:
        from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

        client = get_tikhub_client()
        if client is not None:
            payload = await client.request_path(
                "/api/v1/douyin/web/fetch_video_comments",
                method="GET",
                params={"aweme_id": item_id, "cursor": 0, "count": min(max_comments, 30)},
            )
            for c in ((payload.get("data") or {}).get("comments")) or []:
                cid = str(c.get("cid") or "").strip()
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                user = c.get("user") or {}
                out.append(
                    {
                        "comment_id": cid,
                        "author_name": str(user.get("nickname") or ""),
                        "content": str(c.get("text") or "").strip(),
                        "likes": _safe_int(c.get("digg_count")),
                        "reply_count": _safe_int(c.get("reply_comment_total")),
                        "ip_location": str(c.get("ip_label") or ""),
                        "publish_time": _ts_to_str(c.get("create_time")),
                        "crawl_source": "tikhub_backup",
                    }
                )
    return out[:max_comments]


async def _crawl_comments_xhs(item_id: str, url: str, max_comments: int = 40) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    state = _load_platform_storage_state("xiaohongshu")
    if state:
        from utils.automation_provider import async_playwright  # noqa: PLC0415
        from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

        pw = await async_playwright().start()
        browser = ctx = None
        try:
            browser, ctx, _, _ = await create_context_with_policy(
                pw, platform="xiaohongshu", account_id=_pick_platform_account_id("xiaohongshu"), headless=True,
                storage_state=state, force_ephemeral=True, disable_proxy=True,
            )
            page = await ctx.new_page()

            async def _on_resp(resp):
                if "/api/sns/web/v2/comment/page" not in resp.url:
                    return
                try:
                    if resp.status != 200:
                        return
                    body = await resp.json()
                    for c in ((body.get("data") or {}).get("comments")) or []:
                        cid = str(c.get("id") or "").strip()
                        if not cid or cid in seen:
                            continue
                        seen.add(cid)
                        user = c.get("user_info") or {}
                        out.append(
                            {
                                "comment_id": cid,
                                "author_name": str(user.get("nickname") or ""),
                                "content": str(c.get("content") or "").strip(),
                                "likes": _safe_int(c.get("like_count")),
                                "reply_count": _safe_int(c.get("sub_comment_count")),
                                "ip_location": str(c.get("ip_location") or ""),
                                "publish_time": _ts_to_str(c.get("create_time")),
                                "crawl_source": "browser",
                            }
                        )
                except Exception:
                    pass

            page.on("response", _on_resp)
            await page.goto(url or f"https://www.xiaohongshu.com/explore/{item_id}", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(4.5)
            await page.mouse.wheel(0, 900)
            await asyncio.sleep(2.5)
        finally:
            if browser:
                await browser.close()
            await pw.stop()

    if not out:
        from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

        client = get_tikhub_client()
        if client is not None:
            payload = await client.request_path(
                "/api/v1/xiaohongshu/web/get_note_comments",
                method="GET",
                params={"note_id": item_id},
            )
            for c in ((payload.get("data") or {}).get("comments")) or []:
                cid = str(c.get("id") or "").strip()
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                user = c.get("user_info") or {}
                out.append(
                    {
                        "comment_id": cid,
                        "author_name": str(user.get("nickname") or ""),
                        "content": str(c.get("content") or "").strip(),
                        "likes": _safe_int(c.get("like_count")),
                        "reply_count": _safe_int(c.get("sub_comment_count")),
                        "ip_location": str(c.get("ip_location") or ""),
                        "publish_time": _ts_to_str(c.get("create_time")),
                        "crawl_source": "tikhub_backup",
                    }
                )
    return out[:max_comments]


# ===========================================================================
# 舆情中台持久化与查询服务
# ===========================================================================


# The trash marker is separate from moderation status and survives collection upserts.
_IN_TRASH = "EXISTS (SELECT 1 FROM sentiment_item_trash AS t WHERE t.item_id = sentiment_items.id)"
_NOT_IN_TRASH = "NOT " + _IN_TRASH


def validate_crawl_quantity(value: Optional[int]) -> None:
    if value is not None and (type(value) is not int or value < 1):
        raise ValueError("抓取条数必须为正整数，或留空表示不限")


def take_search_results(records, observed, limit):
    """Take the first unique records in this keyword/platform's source order."""
    selected = []
    for row in records:
        if limit is not None and len(observed) >= limit:
            break
        key = (row["platform"], row["item_id"])
        if key not in observed:
            observed.add(key)
            selected.append(row)
    return selected


class SentimentHub:
    def __init__(self, db_path: Optional[str] = None) -> None:
        self._db_path = str(db_path or settings.DATABASE_PATH)

    def _connect(self) -> sqlite3.Connection:
        path = Path(self._db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        conn.executescript(_SENTIMENT_SCHEMA_SQL)
        return conn

    def login_readiness(self) -> Dict[str, Any]:
        from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

        return {
            "douyin_browser_ready": _load_platform_storage_state("douyin") is not None,
            "xiaohongshu_browser_ready": _load_platform_storage_state("xiaohongshu") is not None,
            "bilibili_browser_ready": _load_platform_storage_state("bilibili") is not None,
            "kuaishou_browser_ready": _load_platform_storage_state("kuaishou") is not None,
            "tikhub_backup_ready": get_tikhub_client() is not None,
        }

    # ------------------------------ 主题管理
    def list_topics(self) -> List[Dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """SELECT t.*, COALESCE(w.watch_enabled, 0) AS watch_enabled,
                          COALESCE(w.interval_seconds, 300) AS watch_interval,
                          w.next_at AS watch_next_at, w.last_status AS watch_last_status
                   FROM sentiment_topics AS t LEFT JOIN sentiment_topic_watch AS w ON w.topic_id=t.id
                   ORDER BY t.id DESC"""
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["keywords"] = json.loads(d.get("keywords") or "[]")
                d["negative_words"] = json.loads(d.get("negative_words") or "[]")
                d["platforms"] = json.loads(d.get("platforms") or '["douyin","xiaohongshu"]')
                d["enabled"] = bool(d.get("enabled", 1))
                d["watch_enabled"] = bool(d["watch_enabled"])
                cnt = conn.execute(
                    f"SELECT COUNT(*) AS total, SUM(CASE WHEN sentiment='negative' THEN 1 ELSE 0 END) AS neg FROM sentiment_items WHERE topic_id=? AND {_NOT_IN_TRASH}",
                    (d["id"],),
                ).fetchone()
                d["item_count"] = int(cnt["total"] or 0) if cnt else 0
                d["negative_count"] = int(cnt["neg"] or 0) if cnt else 0
                result.append(d)
            return result

    def create_topic(
        self,
        *,
        name: str,
        keywords: List[str],
        negative_words: Optional[List[str]] = None,
        platforms: Optional[List[str]] = None,
        source_mode: str = "browser_first",
    ) -> Dict[str, Any]:
        clean_name = (name or "").strip()
        clean_kw = [k.strip() for k in keywords if k and k.strip()]
        if not clean_name:
            raise ValueError("监控主题名称不能为空")
        if not clean_kw:
            raise ValueError("请至少填写一个监控关键词")
        clean_neg = [w.strip() for w in (negative_words or []) if w and w.strip()]
        clean_plats = [
            p for p in (platforms or ["douyin", "xiaohongshu", "bilibili", "kuaishou"])
            if p in ("douyin", "xiaohongshu", "bilibili", "kuaishou")
        ] or ["douyin", "xiaohongshu", "bilibili", "kuaishou"]
        mode = source_mode if source_mode in ("browser_first", "browser_only", "tikhub_backup") else "browser_first"
        now = _now_str()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO sentiment_topics (name, keywords, negative_words, platforms, source_mode, enabled, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    clean_name,
                    json.dumps(clean_kw, ensure_ascii=False),
                    json.dumps(clean_neg, ensure_ascii=False),
                    json.dumps(clean_plats, ensure_ascii=False),
                    mode,
                    now,
                    now,
                ),
            )
            conn.commit()
            topic_id = int(cur.lastrowid)
        return self.get_topic(topic_id)  # type: ignore[return-value]

    def get_topic(self, topic_id: int) -> Optional[Dict[str, Any]]:
        for t in self.list_topics():
            if t["id"] == topic_id:
                return t
        return None

    def delete_topic(self, topic_id: int) -> bool:
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM sentiment_topics WHERE id = ?", (topic_id,))
            conn.execute("DELETE FROM sentiment_topic_watch WHERE topic_id = ?", (topic_id,))
            conn.commit()
            return cur.rowcount > 0

    def set_watch(self, topic_id: int, *, enabled: bool, interval: int, now: int) -> bool:
        if not 60 <= interval <= 3600:
            raise ValueError("巡检间隔必须在 1 至 60 分钟之间")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM sentiment_topics WHERE id=?", (topic_id,)).fetchone():
                return False
            conn.execute(
                """INSERT INTO sentiment_topic_watch(topic_id, watch_enabled, interval_seconds, next_at)
                   VALUES (?, ?, ?, ?) ON CONFLICT(topic_id) DO UPDATE SET
                   watch_enabled=excluded.watch_enabled, interval_seconds=excluded.interval_seconds,
                   next_at=excluded.next_at""",
                (topic_id, enabled, interval, now),
            )
            conn.commit()
            return True

    def claim_watch(self, now: int, token: str, lease: int) -> int | None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT w.topic_id FROM sentiment_topic_watch w
                   JOIN sentiment_topics t ON t.id=w.topic_id AND t.enabled=1
                   WHERE w.watch_enabled=1 AND w.next_at<=? AND w.lease_until<=?
                   ORDER BY w.next_at, w.topic_id LIMIT 1""",
                (now, now),
            ).fetchone()
            if row is None:
                return None
            topic = row["topic_id"]
            conn.execute(
                "UPDATE sentiment_topic_watch SET lease_token=?, lease_until=?, last_status='running' WHERE topic_id=?",
                (token, now + lease, topic),
            )
            conn.commit()
            return topic

    def renew_watch(self, topic: int, token: str, until: int) -> bool:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "UPDATE sentiment_topic_watch SET lease_until=? WHERE topic_id=? AND lease_token=? AND watch_enabled=1",
                (until, topic, token),
            )
            conn.commit()
            return cur.rowcount == 1

    def finish_watch(self, topic: int, token: str, now: int, status: str):
        with closing(self._connect()) as conn:
            conn.execute(
                """UPDATE sentiment_topic_watch SET lease_token=NULL, lease_until=0,
                   next_at=?+interval_seconds, last_status=? WHERE topic_id=? AND lease_token=?""",
                (now, status, topic, token),
            )
            conn.commit()

    def upsert_items(
        self,
        items: List[Dict[str, Any]],
        *,
        topic_id: Optional[int],
        custom_negative_words: Optional[List[str]] = None,
    ) -> Dict[str, int]:
        now = _now_str()
        inserted = updated = 0
        seen = set()
        with closing(self._connect()) as conn:
            if items or topic_id is not None:
                conn.execute("BEGIN IMMEDIATE")
            for item in items:
                key = (item["platform"], item["item_id"])
                if key in seen:
                    continue
                seen.add(key)
                existed = conn.execute(
                    "SELECT 1 FROM sentiment_items WHERE platform = ? AND item_id = ?", key
                ).fetchone() is not None
                full_text = f"{item.get('title', '')} {item.get('content', '')}"
                engagement = _safe_int(item.get("likes")) + _safe_int(item.get("comments")) * 3 + _safe_int(item.get("shares")) * 2
                sentiment, score, risk_level, matched = analyze_sentiment(full_text, custom_negative_words, engagement)
                conn.execute(
                    """
                    INSERT INTO sentiment_items (
                        topic_id, platform, keyword, item_id, title, content,
                        author_name, author_id, url, cover_url, publish_time,
                        likes, comments, shares, collects,
                        sentiment, sentiment_score, risk_level, matched_risk_words,
                        status, crawl_source, raw_json, collected_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)
                    ON CONFLICT(platform, item_id) DO UPDATE SET
                        topic_id = COALESCE(excluded.topic_id, sentiment_items.topic_id),
                        likes = MAX(sentiment_items.likes, excluded.likes),
                        comments = MAX(sentiment_items.comments, excluded.comments),
                        shares = MAX(sentiment_items.shares, excluded.shares),
                        collects = MAX(sentiment_items.collects, excluded.collects),
                        sentiment = excluded.sentiment,
                        sentiment_score = excluded.sentiment_score,
                        risk_level = excluded.risk_level,
                        matched_risk_words = excluded.matched_risk_words,
                        crawl_source = excluded.crawl_source,
                        collected_at = excluded.collected_at
                    """,
                    (
                        topic_id,
                        item["platform"],
                        item["keyword"],
                        item["item_id"],
                        item.get("title", ""),
                        item.get("content", ""),
                        item.get("author_name", ""),
                        item.get("author_id", ""),
                        item.get("url", ""),
                        item.get("cover_url", ""),
                        item.get("publish_time"),
                        _safe_int(item.get("likes")),
                        _safe_int(item.get("comments")),
                        _safe_int(item.get("shares")),
                        _safe_int(item.get("collects")),
                        sentiment,
                        score,
                        risk_level,
                        json.dumps(matched, ensure_ascii=False),
                        item.get("crawl_source", "browser"),
                        json.dumps(item.get("raw") or {}, ensure_ascii=False)[:8000],
                        now,
                    ),
                )
                if existed:
                    updated += 1
                else:
                    inserted += 1
            if topic_id is not None:
                conn.execute("UPDATE sentiment_topics SET last_crawled_at = ?, updated_at = ? WHERE id = ?", (now, now, topic_id))
            conn.commit()
        return {"saved": inserted + updated, "inserted": inserted, "updated": updated}

    # ------------------------------ 执行抓取
    def crawl_plan(self, *, topic_id=None, keyword=None, platforms=None, source_mode="browser_first"):
        keywords: List[str] = []
        negative_words: List[str] = []
        target_platforms = platforms or ["douyin", "xiaohongshu"]

        if topic_id is not None:
            topic = self.get_topic(topic_id)
            if not topic:
                raise ValueError(f"未找到监控主题 #{topic_id}")
            keywords = topic["keywords"]
            negative_words = topic["negative_words"]
            target_platforms = platforms or topic["platforms"]
            source_mode = source_mode or topic["source_mode"]
        elif keyword and keyword.strip():
            keywords = [k.strip() for k in keyword.replace("，", ",").split(",") if k.strip()]
        else:
            raise ValueError("请提供 topic_id 或搜索关键词 keyword")

        if not keywords or len(keywords) > 5:
            raise ValueError("每次请输入 1 至 5 个有效搜索关键词")
        targets = list(dict.fromkeys(target_platforms))
        if not targets or any(p not in {"douyin", "xiaohongshu", "bilibili", "kuaishou"} for p in targets):
            raise ValueError("请选择支持的舆情平台")
        if source_mode not in {"browser_first", "browser_only", "tikhub_backup"}:
            raise ValueError("不支持的采集通道")
        return list(dict.fromkeys(keywords)), targets, negative_words, source_mode

    @staticmethod
    async def crawl_pair(kw: str, plat: str, source_mode: str):
        fetched: List[Dict[str, Any]] = []
        used_source = ""
        stop_reason = None
        err_msg: Optional[str] = None
        transient = False

        if source_mode in ("browser_first", "browser_only"):
            try:
                if plat == "douyin":
                    fetched = await _crawl_douyin_keyword_browser(kw)
                elif plat == "xiaohongshu":
                    fetched = await _crawl_xhs_keyword_browser(kw)
                elif plat == "bilibili":
                    fetched = await _crawl_bilibili_keyword_direct(kw)
                else:
                    fetched = await _crawl_kuaishou_keyword_browser(kw)
                if fetched:
                    used_source = "browser"
                    stop_reason = getattr(fetched, "stop_reason", None)
                else:
                    err_msg = "直采未截获到搜索结果（可能触发登录墙或风控）"
            except BrowserSearchThrottled as exc:
                # 风控/限流是暂时的，交给任务层退避重试，不要转人工。
                err_msg = str(exc)
                transient = True
            except BrowserSearchError as exc:
                err_msg = str(exc)
            except Exception as exc:  # noqa: BLE001
                # 不落日志的话，线上只会看到这句通用文案，永远查不到真因。
                logger.warning(
                    "[Sentiment] %s 关键词直采浏览器异常: %s: %s",
                    plat, type(exc).__name__, str(exc)[:300],
                )
                err_msg = "直采浏览器未能完成搜索，请检查账号登录状态和网络"

        if not fetched and not transient and source_mode in ("browser_first", "tikhub_backup"):
            try:
                if plat == "douyin":
                    fetched = await _crawl_douyin_keyword_tikhub(kw)
                elif plat == "xiaohongshu":
                    fetched = await _crawl_xhs_keyword_tikhub(kw)
                elif plat == "bilibili":
                    fetched = await _crawl_bilibili_keyword_direct(kw)
                else:
                    fetched = await _crawl_kuaishou_keyword_tikhub(kw)
                used_source = "tikhub_backup" if plat != "bilibili" else "browser"
                stop_reason = (
                    "TikHub 备用通道只读取一次接口响应，不自动消耗额外配额"
                    if fetched and plat != "bilibili" else getattr(fetched, "stop_reason", None)
                )
                if not fetched:
                    err_msg = f"{err_msg + '；' if err_msg else ''}备用接口返回 0 条结果"
            except Exception:  # noqa: BLE001
                err_msg = f"{err_msg + '；' if err_msg else ''}备用通道请求失败"

        return fetched, {
            "keyword": kw, "platform": plat, "count": len(fetched),
            "source": used_source or "none", "error": err_msg, "stop_reason": stop_reason,
            # 风控/限流属于暂时状态：标记 transient，由任务层退避后自动重试，
            # 不消耗 TikHub 配额、也不需要人工介入。
            "transient": transient,
            "retry_after": 120 if transient else 0,
            "retryable": bool(
                transient or (
                    used_source == "browser" and fetched and
                    (
                        (stop_reason is None and plat in {"douyin", "xiaohongshu", "kuaishou"})
                        or (stop_reason or "").startswith(
                            ("滚动后没有新结果", "平台仍有结果或未声明结束", "B站达到本次请求时限")
                        )
                    )
                )
            ),
        }

    async def crawl(
        self, *, topic_id: Optional[int] = None, keyword: Optional[str] = None,
        platforms: Optional[List[str]] = None, source_mode: str = "browser_first",
        max_items_per_pair: Optional[int] = None,
    ) -> Dict[str, Any]:
        validate_crawl_quantity(max_items_per_pair)
        keywords, targets, negative_words, source_mode = self.crawl_plan(
            topic_id=topic_id, keyword=keyword, platforms=platforms, source_mode=source_mode,
        )
        all_items, runs = [], []
        for kw in keywords:
            for plat in targets:
                fetched, run = await self.crawl_pair(kw, plat, source_mode)
                if max_items_per_pair is not None:
                    fetched = take_search_results(fetched, set(), max_items_per_pair)
                    run["count"] = len(fetched)
                    if len(fetched) == max_items_per_pair:
                        run["stop_reason"] = "已达到目标条数"
                        run["retryable"] = False
                all_items.extend(fetched)
                runs.append(run)
        counts = self.upsert_items(all_items, topic_id=topic_id, custom_negative_words=negative_words)
        return {"topic_id": topic_id, "fetched": len(all_items), **counts, "runs": runs}

    # ------------------------------ 概览 & 图表
    def overview(
        self,
        *,
        topic_id: Optional[int] = None,
        platform: Optional[str] = None,
        days: int = 30,
    ) -> Dict[str, Any]:
        days = max(1, min(int(days or 30), 180))
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
        where = ["collected_at >= ?", _NOT_IN_TRASH]
        args: List[Any] = [since]
        if topic_id is not None:
            where.append("topic_id = ?")
            args.append(topic_id)
        if platform and platform != "all":
            where.append("platform = ?")
            args.append(platform)
        where_sql = " AND ".join(where)

        with closing(self._connect()) as conn:
            row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN sentiment='positive' THEN 1 ELSE 0 END) AS positive,
                    SUM(CASE WHEN sentiment='neutral' THEN 1 ELSE 0 END) AS neutral,
                    SUM(CASE WHEN sentiment='negative' THEN 1 ELSE 0 END) AS negative,
                    SUM(CASE WHEN risk_level='high' THEN 1 ELSE 0 END) AS high_risk,
                    SUM(likes + comments + shares + collects) AS total_engagement
                FROM sentiment_items
                WHERE {where_sql}
                """,
                args,
            ).fetchone()

            daily_rows = conn.execute(
                f"""
                SELECT
                    substr(COALESCE(publish_time, collected_at), 1, 10) AS day,
                    SUM(CASE WHEN sentiment='positive' THEN 1 ELSE 0 END) AS positive,
                    SUM(CASE WHEN sentiment='neutral' THEN 1 ELSE 0 END) AS neutral,
                    SUM(CASE WHEN sentiment='negative' THEN 1 ELSE 0 END) AS negative,
                    COUNT(*) AS total
                FROM sentiment_items
                WHERE {where_sql}
                GROUP BY day
                ORDER BY day ASC
                """,
                args,
            ).fetchall()

            plat_rows = conn.execute(
                f"""
                SELECT
                    platform,
                    COUNT(*) AS total,
                    SUM(CASE WHEN sentiment='negative' THEN 1 ELSE 0 END) AS negative,
                    SUM(likes + comments + shares + collects) AS engagement
                FROM sentiment_items
                WHERE {where_sql}
                GROUP BY platform
                """,
                args,
            ).fetchall()

            return {
                "summary": {
                    "total": int(row["total"] or 0),
                    "positive": int(row["positive"] or 0),
                    "neutral": int(row["neutral"] or 0),
                    "negative": int(row["negative"] or 0),
                    "high_risk": int(row["high_risk"] or 0),
                    "total_engagement": int(row["total_engagement"] or 0),
                },
                "daily": [dict(r) for r in daily_rows],
                "by_platform": [dict(r) for r in plat_rows],
                "readiness": self.login_readiness(),
            }

    _ITEM_SORT = {
        "risk": "CASE risk_level WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, collected_at DESC, id DESC",
        "published": "publish_time IS NULL, publish_time DESC, collected_at DESC, id DESC",
        "collected": "collected_at DESC, id DESC",
        "engagement": "(likes + comments + shares + collects) DESC, collected_at DESC, id DESC",
        "comments": "comments DESC, collected_at DESC, id DESC",
    }

    @staticmethod
    def _item_filter_sql(*, topic_id=None, platform=None, sentiment=None, status=None, keyword=None, risk_level=None):
        where = [_IN_TRASH if status == "trashed" else _NOT_IN_TRASH]
        args: List[Any] = []
        if topic_id is not None:
            where.append("topic_id = ?")
            args.append(topic_id)
        if platform and platform != "all":
            where.append("platform = ?")
            args.append(platform)
        if sentiment and sentiment != "all":
            where.append("sentiment = ?")
            args.append(sentiment)
        if status and status not in ("all", "trashed"):
            where.append("status = ?")
            args.append(status)
        if risk_level and risk_level != "all":
            where.append("risk_level = ?")
            args.append(risk_level)
        if keyword and keyword.strip():
            like = f"%{keyword.strip()}%"
            where.append("(keyword LIKE ? OR title LIKE ? OR content LIKE ? OR author_name LIKE ?)")
            args.extend([like, like, like, like])
        return " AND ".join(where), args

    # ------------------------------ 分页列表 & 状态更新 & 导出
    def list_items(
        self,
        *,
        topic_id: Optional[int] = None,
        platform: Optional[str] = None,
        sentiment: Optional[str] = None,
        risk_level: Optional[str] = None,
        status: Optional[str] = None,
        keyword: Optional[str] = None,
        hide_ads: bool = False,
        sort: str = "risk",
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 20), 100))
        where_sql, args = self._item_filter_sql(
            topic_id=topic_id,
            platform=platform,
            sentiment=sentiment,
            status=status,
            keyword=keyword,
            risk_level=risk_level,
        )
        order_sql = self._ITEM_SORT.get(sort, self._ITEM_SORT["risk"])

        with closing(self._connect()) as conn:
            if not hide_ads:
                total = int(conn.execute(f"SELECT COUNT(*) FROM sentiment_items WHERE {where_sql}", args).fetchone()[0])
                rows = conn.execute(
                    f"""
                    SELECT id, topic_id, platform, keyword, item_id, title, content,
                           author_name, author_id, url, cover_url, publish_time,
                           likes, comments, shares, collects,
                           sentiment, sentiment_score, risk_level, matched_risk_words,
                           status, crawl_source, collected_at
                    FROM sentiment_items
                    WHERE {where_sql}
                    ORDER BY {order_sql}
                    LIMIT ? OFFSET ?
                    """,
                    [*args, page_size, (page - 1) * page_size],
                ).fetchall()
                items = []
                for r in rows:
                    d = dict(r)
                    d["matched_risk_words"] = json.loads(d.get("matched_risk_words") or "[]")
                    ad_hits = detect_ad_promo(d.get("title", ""), d.get("content", ""), d.get("author_name", ""))
                    d["is_ad"] = bool(ad_hits)
                    d["ad_reasons"] = ad_hits
                    items.append(d)
                return {"items": items, "total": total, "page": page, "page_size": page_size}

            # hide_ads=True：过滤广子与营销搬运号
            all_rows = conn.execute(
                f"""
                SELECT id, topic_id, platform, keyword, item_id, title, content,
                       author_name, author_id, url, cover_url, publish_time,
                       likes, comments, shares, collects,
                       sentiment, sentiment_score, risk_level, matched_risk_words,
                       status, crawl_source, collected_at
                FROM sentiment_items
                WHERE {where_sql}
                ORDER BY {order_sql}
                """,
                args,
            ).fetchall()
            filtered = []
            for r in all_rows:
                d = dict(r)
                ad_hits = detect_ad_promo(d.get("title", ""), d.get("content", ""), d.get("author_name", ""))
                if ad_hits:
                    continue
                d["matched_risk_words"] = json.loads(d.get("matched_risk_words") or "[]")
                d["is_ad"] = False
                d["ad_reasons"] = []
                filtered.append(d)
            total = len(filtered)
            start = (page - 1) * page_size
            return {"items": filtered[start : start + page_size], "total": total, "page": page, "page_size": page_size}

    def update_item(self, item_id: int, *, status: Optional[str] = None, sentiment: Optional[str] = None) -> bool:
        sets = []
        args: List[Any] = []
        if status in ("new", "reviewed", "ignored"):
            sets.append("status = ?")
            args.append(status)
        if sentiment in ("positive", "neutral", "negative"):
            sets.append("sentiment = ?")
            args.append(sentiment)
        if not sets:
            return False
        args.append(item_id)
        with closing(self._connect()) as conn:
            cur = conn.execute(f"UPDATE sentiment_items SET {', '.join(sets)} WHERE id = ? AND {_NOT_IN_TRASH}", args)
            conn.commit()
            return cur.rowcount > 0

    def delete_item(self, item_id: int) -> bool:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM sentiment_comments WHERE sentiment_item_id = ?", (item_id,))
            conn.execute("DELETE FROM sentiment_item_trash WHERE item_id = ?", (item_id,))
            cur = conn.execute("DELETE FROM sentiment_items WHERE id = ?", (item_id,))
            conn.commit()
            return cur.rowcount > 0

    def delete_items(self, item_ids: List[int]) -> Dict[str, int]:
        clean_ids: List[int] = []
        seen = set()
        for raw_id in item_ids:
            try:
                val = int(raw_id)
            except (TypeError, ValueError):
                continue
            if val > 0 and val not in seen:
                seen.add(val)
                clean_ids.append(val)
        if not clean_ids:
            return {"deleted": 0, "comments_deleted": 0}
        placeholders = ",".join("?" for _ in clean_ids)
        with closing(self._connect()) as conn:
            cur_comments = conn.execute(
                f"DELETE FROM sentiment_comments WHERE sentiment_item_id IN ({placeholders})",
                clean_ids,
            )
            conn.execute(
                f"DELETE FROM sentiment_item_trash WHERE item_id IN ({placeholders})",
                clean_ids,
            )
            cur_items = conn.execute(
                f"DELETE FROM sentiment_items WHERE id IN ({placeholders})",
                clean_ids,
            )
            conn.commit()
            return {
                "deleted": int(cur_items.rowcount or 0),
                "comments_deleted": int(cur_comments.rowcount or 0),
            }

    def clear_items(
        self,
        *,
        topic_id: Optional[int] = None,
        platform: Optional[str] = None,
        sentiment: Optional[str] = None,
        status: Optional[str] = None,
        keyword: Optional[str] = None,
        risk_level: Optional[str] = None,
    ) -> Dict[str, int]:
        where_sql, args = self._item_filter_sql(
            topic_id=topic_id,
            platform=platform,
            sentiment=sentiment,
            status=status,
            keyword=keyword,
            risk_level=risk_level,
        )
        with closing(self._connect()) as conn:
            cur_comments = conn.execute(
                f"DELETE FROM sentiment_comments WHERE sentiment_item_id IN (SELECT id FROM sentiment_items WHERE {where_sql})",
                args,
            )
            conn.execute(
                f"DELETE FROM sentiment_item_trash WHERE item_id IN (SELECT id FROM sentiment_items WHERE {where_sql})",
                args,
            )
            cur = conn.execute(f"DELETE FROM sentiment_items WHERE {where_sql}", args)
            conn.commit()
            return {
                "deleted": int(cur.rowcount or 0),
                "comments_deleted": int(cur_comments.rowcount or 0),
            }

    def clear_all_data(self) -> Dict[str, int]:
        with closing(self._connect()) as conn:
            deleted: Dict[str, int] = {}
            for tbl in (
                "sentiment_comments",
                "sentiment_item_trash",
                "sentiment_items",
                "sentiment_topic_watch",
                "sentiment_topics",
            ):
                cur = conn.execute(f"DELETE FROM {tbl}")
                deleted[tbl] = int(cur.rowcount or 0)
            conn.commit()
            return deleted

    def clear_item_comments(self, sentiment_item_id: int) -> int:
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM sentiment_comments WHERE sentiment_item_id = ?", (sentiment_item_id,))
            conn.commit()
            return int(cur.rowcount or 0)

    def trash_platform_items(self, platform: str, *, expected_count: int) -> Optional[int]:
        """Move a confirmed batch to the recycle bin without altering posts or comments."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute(
                f"SELECT COUNT(*) FROM sentiment_items WHERE platform = ? AND {_NOT_IN_TRASH}",
                (platform,),
            ).fetchone()[0]
            if count != expected_count:
                return None
            conn.execute(
                f"""INSERT INTO sentiment_item_trash (item_id, trashed_at)
                    SELECT id, ? FROM sentiment_items WHERE platform = ? AND {_NOT_IN_TRASH}""",
                (_now_str(), platform),
            )
            conn.commit()
            return count

    def set_item_trashed(self, item_id: int, *, trashed: bool) -> bool:
        """Soft-delete or restore only records in this hub's workspace database."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM sentiment_items WHERE id = ?", (item_id,)).fetchone():
                return False
            if trashed:
                conn.execute(
                    "INSERT OR IGNORE INTO sentiment_item_trash (item_id, trashed_at) VALUES (?, ?)",
                    (item_id, _now_str()),
                )
            else:
                conn.execute("DELETE FROM sentiment_item_trash WHERE item_id = ?", (item_id,))
            conn.commit()
            return True

    @staticmethod
    def _safe_csv_value(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        if isinstance(value, str) and value.startswith(("\t", "\r", "\n")):
            return "'" + value
        return value

    def iter_csv(self, *, sort: str = "risk", **filters: Any):
        """Yield one consistently sorted snapshot, independent of the list page size."""
        fields = (
            ("平台", "platform"), ("关键词", "keyword"), ("情感倾向", "sentiment"),
            ("风险等级", "risk_level"), ("状态", "status"), ("作者", "author_name"),
            ("标题", "title"), ("点赞", "likes"), ("评论", "comments"),
            ("收藏", "collects"), ("分享", "shares"), ("命中风险词", "matched_risk_words"),
            ("采集通道", "crawl_source"), ("发布时间", "publish_time"), ("采集时间", "collected_at"),
            ("链接", "url"),
        )
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(label for label, _ in fields)
        yield ("\ufeff" + buf.getvalue()).encode("utf-8")
        if filters.get("status") == "trashed":
            return
        where_sql, args = self._item_filter_sql(**filters)
        order_sql = self._ITEM_SORT.get(sort, self._ITEM_SORT["risk"])
        columns = ", ".join(key for _, key in fields)
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                f"SELECT {columns} FROM sentiment_items WHERE {where_sql} ORDER BY {order_sql}",
                args,
            )
            while rows := cursor.fetchmany(250):
                buf.seek(0)
                buf.truncate(0)
                for row in rows:
                    values = dict(row)
                    try:
                        words = json.loads(values["matched_risk_words"] or "[]")
                    except (TypeError, ValueError):
                        words = []
                    values["matched_risk_words"] = ",".join(str(w) for w in words) if isinstance(words, list) else ""
                    # Export only the public path; browser session/signed query values stay in Prism.
                    values["url"] = (values["url"] or "").split("?", 1)[0].split("#", 1)[0]
                    writer.writerow(self._safe_csv_value(values[key]) for _, key in fields)
                yield buf.getvalue().encode("utf-8")

    def export_csv(self, **filters: Any) -> bytes:
        return b"".join(self.iter_csv(**filters))

    # ------------------------------ 评论区深挖与查询
    async def crawl_item_comments(self, sentiment_item_id: int, max_comments: int = 40) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT id, topic_id, platform, item_id, url FROM sentiment_items WHERE id = ? AND {_NOT_IN_TRASH}",
                (sentiment_item_id,),
            ).fetchone()
        if not row:
            raise ValueError(f"未找到舆情记录 #{sentiment_item_id}")

        plat = str(row["platform"])
        item_id = str(row["item_id"])
        url = str(row["url"] or "")
        neg_words: List[str] = []
        if row["topic_id"]:
            t = self.get_topic(int(row["topic_id"]))
            if t:
                neg_words = t.get("negative_words") or []

        if plat == "bilibili":
            raw_comments = await _crawl_comments_bilibili(item_id, max_comments)
        elif plat == "douyin":
            raw_comments = await _crawl_comments_douyin(item_id, url, max_comments)
        elif plat == "xiaohongshu":
            raw_comments = await _crawl_comments_xhs(item_id, url, max_comments)
        else:
            raw_comments = []

        now = _now_str()
        saved = 0
        with closing(self._connect()) as conn:
            for c in raw_comments:
                sentiment, _, risk_level, matched = analyze_sentiment(
                    c.get("content", ""), neg_words, _safe_int(c.get("likes"))
                )
                conn.execute(
                    """
                    INSERT INTO sentiment_comments (
                        sentiment_item_id, platform, item_id, comment_id,
                        author_name, content, likes, reply_count, ip_location,
                        publish_time, sentiment, risk_level, matched_risk_words,
                        crawl_source, collected_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(platform, comment_id) DO UPDATE SET
                        likes = MAX(sentiment_comments.likes, excluded.likes),
                        reply_count = MAX(sentiment_comments.reply_count, excluded.reply_count),
                        sentiment = excluded.sentiment,
                        risk_level = excluded.risk_level,
                        matched_risk_words = excluded.matched_risk_words,
                        collected_at = excluded.collected_at
                    """,
                    (
                        sentiment_item_id,
                        plat,
                        item_id,
                        c["comment_id"],
                        c.get("author_name", ""),
                        c.get("content", ""),
                        _safe_int(c.get("likes")),
                        _safe_int(c.get("reply_count")),
                        c.get("ip_location", ""),
                        c.get("publish_time"),
                        sentiment,
                        risk_level,
                        json.dumps(matched, ensure_ascii=False),
                        c.get("crawl_source", "browser"),
                        now,
                    ),
                )
                saved += 1
            conn.commit()
        return {"sentiment_item_id": sentiment_item_id, "platform": plat, "fetched": len(raw_comments), "saved": saved}

    def list_item_comments(
        self,
        sentiment_item_id: int,
        *,
        sentiment: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 20), 100))
        where = ["sentiment_item_id = ?"]
        args: List[Any] = [sentiment_item_id]
        if sentiment and sentiment != "all":
            where.append("sentiment = ?")
            args.append(sentiment)
        where_sql = " AND ".join(where)

        with closing(self._connect()) as conn:
            summary_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN sentiment='negative' THEN 1 ELSE 0 END) AS negative,
                    SUM(CASE WHEN sentiment='neutral' THEN 1 ELSE 0 END) AS neutral,
                    SUM(CASE WHEN sentiment='positive' THEN 1 ELSE 0 END) AS positive
                FROM sentiment_comments
                WHERE sentiment_item_id = ?
                """,
                (sentiment_item_id,),
            ).fetchone()
            total = int(conn.execute(f"SELECT COUNT(*) FROM sentiment_comments WHERE {where_sql}", args).fetchone()[0])
            rows = conn.execute(
                f"""
                SELECT id, sentiment_item_id, platform, item_id, comment_id,
                       author_name, content, likes, reply_count, ip_location,
                       publish_time, sentiment, risk_level, matched_risk_words,
                       crawl_source, collected_at
                FROM sentiment_comments
                WHERE {where_sql}
                ORDER BY
                    CASE risk_level WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                    likes DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                [*args, page_size, (page - 1) * page_size],
            ).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["matched_risk_words"] = json.loads(d.get("matched_risk_words") or "[]")
                items.append(d)
            return {
                "items": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "summary": {
                    "total": int(summary_row["total"] or 0),
                    "negative": int(summary_row["negative"] or 0),
                    "neutral": int(summary_row["neutral"] or 0),
                    "positive": int(summary_row["positive"] or 0),
                },
            }
