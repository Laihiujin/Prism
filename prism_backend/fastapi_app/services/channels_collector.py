"""视频号数据采集：两种数据源。

- ``tikhub``（备选/快速）：公开接口，能拿标题/封面/时长/链接 + 点赞/收藏/转发/评论、
  以及媒体直链。**拿不到播放量**（公开视图 read_count 恒为 0）。
- ``creator_center``（主选/深度）：用账号登录态进视频号创作者后台，在已登录页面里
  调后台作品列表接口。能拿到播放量等创作者侧指标。慢（要起浏览器、加载后台），
  但能拿到公开接口没有的字段。登录态失效时会明确报错，不静默回退。

设计要点（**全部是 2026-12 在容器里实测的结论，别改回去**）：

1. 作品列表接口的真实路径在 **``/micro/content/cgi-bin/``** 前缀下，不是
   ``/cgi-bin/mmfinderassistant-bin/post/post_list``：
   ``POST /micro/content/cgi-bin/mmfinderassistant-bin/post/post_list``
   旧的 ``/cgi-bin/...`` 路径实测恒返回空/非列表 —— 这就是「已登录但采不到作品」的原因。
2. 该接口必须**在已加载的创作者后台页面里 ``fetch``**（浏览器自动带 cookie 和
   ``x-wechat-uin`` 等头）。纯 HTTP + cookie 直连拿不到，页面里拿得到。
3. 请求体（缺字段会 400/空列表）::

       {"pageSize":50,"currentPage":1,"userpageType":11,"stickyOrder":false,
        "timestamp":"<ms>","_log_finder_uin":"","_log_finder_id":"",
        "rawKeyBuff":"","pluginSessionId":null,"scene":7,"reqScene":7}

4. **翻页靠 ``currentPage`` 递增**，不要只传 ``rawKeyBuff``（用 lastBuff 当
   rawKeyBuff 实测三页返回同一批数据）。终止条件：``continueFlag`` 为 false 或
   本页为空。
5. 作品字段：``objectId``、``desc.description``、``createTime``（秒）、
   ``readCount``（播放）、``likeCount``、``commentCount``、``forwardCount`` /
   ``forwardAggregationCount``、``favCount``、``fullPlayRate``（0~1 小数，需换算
   百分比）、``avgPlayTimeSec``、``followCount``。
6. 首次采集**不限量、抓到没有下一页**；之后只补最近半年，避免每次全扫。
   落库按 (platform, video_id, account_id) 幂等 upsert，不会重复。
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

# 视频号创作者后台
CHANNELS_PLATFORM_HOME = "https://channels.weixin.qq.com/platform"
CHANNELS_HOME_PAGE = "https://channels.weixin.qq.com/platform/home"
CHANNELS_POST_LIST_PAGE = "https://channels.weixin.qq.com/platform/post/list"
CHANNELS_STAT_POST_PAGE = "https://channels.weixin.qq.com/platform/statistic/post"
CHANNELS_STAT_FOLLOWER_PAGE = "https://channels.weixin.qq.com/platform/statistic/follower"
CHANNELS_LOGIN_MARKERS = ("login.html", "/login")

# 作品列表接口（实测可用的真实路径，见模块 docstring 第 1 条）
CHANNELS_POST_LIST_API = "/micro/content/cgi-bin/mmfinderassistant-bin/post/post_list"
# 旧路径：仅作改版回溯时的提示，不再调用
CHANNELS_POST_LIST_LEGACY = "/cgi-bin/mmfinderassistant-bin/post/post_list"

# 每页条数：接口接受 50，一次请求拿最多数据，减少往返。
CHANNELS_PAGE_SIZE = 50

# 默认增量窗口：半年
DEFAULT_INCREMENTAL_DAYS = 180


class CreatorCenterLoginRequired(RuntimeError):
    """登录态失效：需要用户重新扫码登录该账号。"""


def _is_login_redirect(url: str) -> bool:
    lowered = (url or "").lower()
    return any(marker in lowered for marker in CHANNELS_LOGIN_MARKERS)


def incremental_cutoff_ts(days: int = DEFAULT_INCREMENTAL_DAYS) -> int:
    """增量窗口起点（默认近半年）。"""
    return int((datetime.now() - timedelta(days=days)).timestamp())


def _to_int(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        digits = "".join(ch for ch in value if ch.isdigit())
        return int(digits) if digits else 0
    return 0


def _pct(value: Any) -> Optional[float]:
    """0~1 的小数换算成百分比；已经是百分比的原样保留。取不到返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num < 0:
        return None
    return round(num * 100.0, 2) if num <= 1.0 else round(num, 2)


def _opt_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 页面内取数脚本
# ---------------------------------------------------------------------------

# 在已登录页面里调用后台作品列表接口。参数：[apiPath, pageSize, currentPage]
_FETCH_POST_PAGE_JS = r"""
async ([apiPath, pageSize, currentPage]) => {
  try {
    const body = {
      pageSize: pageSize,
      currentPage: currentPage,
      userpageType: 11,
      stickyOrder: false,
      timestamp: String(Date.now()),
      _log_finder_uin: '',
      _log_finder_id: '',
      rawKeyBuff: '',
      pluginSessionId: null,
      scene: 7,
      reqScene: 7,
    };
    const r = await fetch(apiPath, {
      method: 'POST',
      credentials: 'include',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    const text = await r.text();
    let json = null;
    try { json = JSON.parse(text); } catch (e) { json = null; }
    if (!json) return {status: r.status, error: 'non-json', head: text.slice(0, 240)};
    const data = json.data || {};
    return {
      status: r.status,
      errCode: json.errCode,
      errMsg: json.errMsg,
      list: Array.isArray(data.list) ? data.list : [],
      continueFlag: Boolean(data.continueFlag),
      totalCount: data.totalCount,
      lastBuff: data.lastBuff || '',
    };
  } catch (e) {
    return {status: 0, error: String(e)};
  }
}
"""

# 账号信息（视频号 ID / 昵称 / 粉丝数）从首页读。
_READ_ACCOUNT_JS = r"""
() => {
  const text = document.body ? (document.body.innerText || '') : '';
  const sph = text.match(/视频号\s*ID[：:\s]*([A-Za-z0-9_-]{5,})|(sph[A-Za-z0-9_-]{8,})/);
  const id = sph ? (sph[1] || sph[2] || '') : '';
  const nameEl = document.querySelector('.finder-nickname, [class*="nickname"], h2, h1');
  const name = ((nameEl && nameEl.innerText) || '').trim().split('\n')[0].trim();
  const fans = text.match(/(?:关注者|粉丝|关注人数)\s*([0-9,]+)/);
  return { id, name, fans: fans ? Number(String(fans[1]).replace(/,/g, '')) : null };
}
"""

# 切到「近30天」：统计页默认近7天，控件在 shadow DOM 的 radio 里（value=2）。
_SELECT_30_DAYS_JS = r"""
() => {
  const roots = [document];
  for (let i = 0; i < roots.length && i < 24; i++) {
    let nodes;
    try { nodes = roots[i].querySelectorAll('*'); } catch (e) { continue; }
    for (const el of nodes) {
      try { if (el.shadowRoot && !roots.includes(el.shadowRoot)) roots.push(el.shadowRoot); } catch (e) {}
    }
  }
  let clicked = 0;
  for (const root of roots) {
    let radios = [];
    try { radios = [...root.querySelectorAll('input[type=radio]')]; } catch (e) { continue; }
    for (const radio of radios) {
      const label = radio.closest('label') || radio.parentElement;
      const text = ((label && (label.innerText || label.textContent)) || '').trim();
      if (text === '近30天' || (radio.value === '2' && /天/.test(text))) {
        if (!radio.checked) {
          radio.click();
          clicked += 1;
        }
      }
    }
  }
  return clicked;
}
"""

# 统计页表格（播放/涨粉日趋势）。表头含中文列名，按列名归类。
_READ_STAT_TABLE_JS = r"""
() => {
  const roots = [document];
  for (let i = 0; i < roots.length && i < 24; i++) {
    let nodes;
    try { nodes = roots[i].querySelectorAll('*'); } catch (e) { continue; }
    for (const el of nodes) {
      try { if (el.shadowRoot && !roots.includes(el.shadowRoot)) roots.push(el.shadowRoot); } catch (e) {}
    }
  }
  const all = (sel) => roots.flatMap((r) => { try { return [...r.querySelectorAll(sel)]; } catch (e) { return []; } });
  const txt = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const isDate = (s) => /20\d{2}[/-]\d{1,2}[/-]\d{1,2}/.test(s || '');
  let best = null;
  for (const tbl of all('table')) {
    const rows = [...tbl.querySelectorAll('tr')];
    const dated = rows.filter((r) => isDate(txt(r)));
    if (dated.length >= 7 && (!best || dated.length > best.count)) best = { tbl, count: dated.length };
  }
  if (!best) {
    const rows = all('[role="row"]').map((r) => [...r.querySelectorAll('[role="columnheader"],[role="cell"],th,td')].map(txt).filter(Boolean));
    const hdr = rows.find((r) => r.some((c) => /日期|时间/.test(c))) || [];
    return { headers: hdr, rows: rows.filter((r) => r.some(isDate)) };
  }
  const trs = [...best.tbl.querySelectorAll('tr')];
  const headCells = [...best.tbl.querySelectorAll('thead th, thead td')].map(txt).filter(Boolean);
  const headers = headCells.length ? headCells : [...(trs[0] ? trs[0].querySelectorAll('th,td') : [])].map(txt);
  const rows = trs.map((tr) => [...tr.querySelectorAll('td')].map(txt))
    .filter((cells) => cells.length >= 2 && cells.some(isDate));
  return { headers, rows };
}
"""


def _map_backend_post(raw: Dict[str, Any]) -> Dict[str, Any]:
    """把后台作品列表条目映射成本项目 video_analytics 的字段。

    desc 可能是对象也可能是字符串；媒体/封面在 ``desc.media[0]``。
    取不到的指标不冒 0 以外的假值。
    """
    video_id = raw.get("objectId") or raw.get("object_id") or raw.get("id")
    if not video_id:
        return {}

    desc = raw.get("desc")
    desc_obj = desc if isinstance(desc, dict) else {}
    title = ""
    if isinstance(desc, str):
        title = desc
    elif isinstance(desc_obj.get("description"), str):
        title = desc_obj["description"]
    elif isinstance(raw.get("description"), str):
        title = raw["description"]

    media = desc_obj.get("media") or raw.get("media") or {}
    if isinstance(media, list):
        media = media[0] if media else {}
    if not isinstance(media, dict):
        media = {}

    cover = (
        media.get("coverUrl") or media.get("cover_url")
        or media.get("fullCoverUrl") or media.get("thumbUrl")
        or raw.get("coverUrl")
    )
    token = media.get("coverUrlToken") or media.get("cover_url_token")
    if cover and isinstance(token, str) and token.strip() and token.strip().startswith(("&", "?")):
        cover = f"{cover}{token.strip()}"

    create = raw.get("createTime") or raw.get("createtime")
    publish_time = None
    if isinstance(create, (int, float)) and create > 0:
        seconds = int(create / 1000) if create > 1e12 else int(create)
        publish_time = datetime.fromtimestamp(seconds).isoformat(timespec="seconds")

    extra: Dict[str, Any] = {}
    full_play = _pct(raw.get("fullPlayRate"))
    if full_play is not None:
        extra["fullPlayRate"] = full_play
    avg_play = _opt_float(raw.get("avgPlayTimeSec"))
    if avg_play is not None:
        extra["avgPlayTimeSec"] = avg_play
    follow = _opt_float(raw.get("followCount"))
    if follow is not None:
        extra["followCount"] = follow
    fast_flip = _pct(raw.get("fastFlipRate"))
    if fast_flip is not None:
        extra["fastFlipRate"] = fast_flip

    return {
        "video_id": str(video_id),
        "title": str(title).strip()[:500],
        # 播放量：创作者后台才有，公开接口不返回
        "play_count": _to_int(raw.get("readCount")),
        "like_count": _to_int(raw.get("likeCount")),
        "comment_count": _to_int(raw.get("commentCount")),
        "share_count": _to_int(raw.get("forwardCount") or raw.get("forwardAggregationCount")),
        "collect_count": _to_int(raw.get("favCount")),
        "cover_url": cover or None,
        "video_url": f"https://channels.weixin.qq.com/feed/{video_id}",
        "duration": _to_int(media.get("duration") or desc_obj.get("videoPlayLen") or raw.get("duration")),
        "publish_time": publish_time,
        "extraMetrics": extra,
        # 保留后台原始字段，便于改版后回溯
        "raw_data": dict(raw),
    }


def _parse_cell(raw: Any) -> Optional[int]:
    text = str(raw or "").strip().replace(",", "")
    if not text or text in ("-", "--"):
        return None
    multiplier = 1
    if text.endswith("万"):
        multiplier, text = 10000, text[:-1]
    try:
        return int(round(float(text) * multiplier))
    except ValueError:
        return None


def _merge_daily(payload: Dict[str, Any], day_map: Dict[str, Dict[str, Any]]) -> None:
    """把统计页表格按中文表头归到日级指标（播放/点赞/评论/分享/涨粉）。"""
    headers = payload.get("headers") or []
    for cells in payload.get("rows") or []:
        date_cell = next(
            (c for c in cells if isinstance(c, str) and re.search(r"20\d{2}[/-]\d{1,2}[/-]\d{1,2}", c)),
            None,
        )
        if not date_cell:
            continue
        match = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", date_cell)
        if not match:
            continue
        stat_date = f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
        day = day_map.setdefault(
            stat_date,
            {"statDate": stat_date, "views": None, "likes": None, "comments": None,
             "shares": None, "favorites": None, "followersTotal": None,
             "netFollowers": None, "extraMetrics": {}},
        )
        for index, header in enumerate(headers):
            if index >= len(cells):
                break
            value = _parse_cell(cells[index])
            if value is None:
                continue
            name = str(header or "")
            if "播放" in name or "浏览" in name:
                day["views"] = value
            elif "喜欢" in name or "点赞" in name:
                day["likes"] = value
            elif "评论" in name:
                day["comments"] = value
            elif "分享" in name or "转发" in name:
                day["shares"] = value
            elif "推荐" in name:
                day["extraMetrics"]["recommendations"] = value
            elif "新增关注" in name or "新增粉丝" in name:
                day["extraMetrics"]["newFollowers"] = value
            elif "取消关注" in name or "取关" in name:
                day["extraMetrics"]["unfollows"] = value
            elif "净增关注" in name or "净增粉" in name:
                day["netFollowers"] = value
            elif "累计关注" in name or "总关注" in name or "粉丝总数" in name:
                day["followersTotal"] = value


async def _read_stat_table(page: Any, url: str, frames: List[Any]) -> Dict[str, Any]:
    """读统计页表格。

    统计页有两个坑（实测）：
    1. 直接 ``goto`` ``/platform/statistic/*`` 会被重定向回 ``/platform``；
       必须从左侧菜单点进去。
    2. 表格在 ``statistic`` 这个 iframe（``/micro/statistic/post``）里，
       主 frame 查不到，得逐个 frame 尝试。
    """
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3.0)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[Channels] 打开统计页失败 {url}: {exc}")
        return {"headers": [], "rows": []}

    # 点「近30天」（默认近7天，样本太少）。控件在 shadow DOM 里，用 JS 点。
    try:
        if page.url.rstrip("/").endswith("/platform"):
            await _click_menu(page, "数据中心")
            await asyncio.sleep(2.5)
            await _click_menu(page, "视频数据")
            await asyncio.sleep(3.5)
        clicked = await page.evaluate(_SELECT_30_DAYS_JS)
        if clicked:
            logger.info(f"[Channels] 已切换到近30天（{clicked} 个控件）")
        await asyncio.sleep(3.0)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[Channels] 切换统计时间窗口失败（继续读默认窗口）: {exc}")

    for frame in page.frames:
        try:
            result = await frame.evaluate(_READ_STAT_TABLE_JS)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(result, dict) and result.get("rows"):
            return result
    return {"headers": [], "rows": []}


async def _click_menu(page: Any, label: str) -> bool:
    """按文字点左侧菜单项（菜单在 shadow DOM 里，且没有 href，只能点）。"""
    script = """
    (label) => {
      const roots = [document];
      for (let i = 0; i < roots.length && i < 24; i++) {
        let nodes;
        try { nodes = roots[i].querySelectorAll('*'); } catch (e) { continue; }
        for (const el of nodes) {
          try { if (el.shadowRoot && !roots.includes(el.shadowRoot)) roots.push(el.shadowRoot); } catch (e) {}
        }
      }
      for (const root of roots) {
        let nodes = [];
        try { nodes = [...root.querySelectorAll('span,div,a,button,li')]; } catch (e) { continue; }
        for (const el of nodes) {
          const t = ((el.textContent || '') || '').trim();
          if (t === label && el.children.length === 0) { el.click(); return true; }
        }
      }
      return false;
    }
    """
    try:
        return bool(await page.evaluate(script, label))
    except Exception:  # noqa: BLE001
        return False


async def collect_channels_creator_center(
    *,
    account_id: str,
    headless: bool = True,
    max_pages: Optional[int] = None,
    page_size: int = CHANNELS_PAGE_SIZE,
    since_ts: Optional[int] = None,
    account_hint: Optional[Dict[str, Any]] = None,
    with_daily: bool = True,
) -> Dict[str, Any]:
    """用创作者后台取视频号作品数据（含播放量）。

    Args:
        max_pages: 页数上限；``None`` = 一直翻到 ``continueFlag`` 为 false（默认，不限量）。
        since_ts: 只保留发布时间不早于该时间戳的作品；``None`` = 不限时间（首次全量）。
        page_size: 每页条数（接口接受最大 50）。
        with_daily: 是否顺带抓日趋势（统计页表格）。

    Returns:
        ``{"success": bool, "videos": [...], "pages": int, "source": "creator_center",
        "error": str|None, "login_required": bool, "daily": [...]}``
    """
    from myUtils.cookie_manager import cookie_manager

    account = account_hint or cookie_manager.get_account_by_id(account_id)
    if not account:
        return {"success": False, "source": "creator_center", "error": f"账号不存在: {account_id}",
                "videos": [], "pages": 0, "daily": []}

    cookie_file = account.get("cookie_file")
    if not cookie_file:
        return {"success": False, "source": "creator_center", "error": "该账号缺少 cookie 文件",
                "videos": [], "pages": 0, "daily": []}

    cookie_path = Path(cookie_manager._resolve_cookie_path(cookie_file))
    if not cookie_path.exists():
        return {"success": False, "source": "creator_center",
                "error": f"Cookie 文件不存在: {cookie_path}", "videos": [], "pages": 0, "daily": []}

    try:
        state = json.loads(cookie_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "source": "creator_center",
                "error": f"Cookie 文件无法解析: {exc}", "videos": [], "pages": 0, "daily": []}

    from utils.automation_provider import async_playwright
    from myUtils.automation_context_factory import create_context_with_policy

    pw = await async_playwright().start()
    browser = context = page = None
    seen: set = set()
    videos: List[Dict[str, Any]] = []
    pages = 0
    account_info: Dict[str, Any] = {}
    day_map: Dict[str, Dict[str, Any]] = {}
    page_size = max(1, min(int(page_size or CHANNELS_PAGE_SIZE), CHANNELS_PAGE_SIZE))

    try:
        browser, context, _, _ = await create_context_with_policy(
            pw, platform="channels", account_id=None, headless=headless,
            storage_state=state, force_ephemeral=True, disable_proxy=True,
        )
        page = await context.new_page()

        # 1) 首页拿账号标识（视频号 ID / 昵称 / 粉丝）
        try:
            await page.goto(CHANNELS_HOME_PAGE, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(2.5)
            if _is_login_redirect(page.url):
                return {
                    "success": False, "source": "creator_center", "login_required": True,
                    "error": "视频号登录已失效，请在账号管理里重新扫码登录后再采集",
                    "final_url": page.url, "videos": [], "pages": 0, "daily": [],
                }
            info = await page.evaluate(_READ_ACCOUNT_JS)
            if isinstance(info, dict):
                account_info = info
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[Channels] 读取账号信息失败（继续采作品）: {exc}")

        # 2) 打开作品管理页，让页面上下文带上后台所需 cookie / 头，再在页面里调接口
        await page.goto(CHANNELS_POST_LIST_PAGE, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3.0)
        if _is_login_redirect(page.url):
            return {
                "success": False, "source": "creator_center", "login_required": True,
                "error": "视频号登录已失效，请在账号管理里重新扫码登录后再采集",
                "final_url": page.url, "videos": [], "pages": 0, "daily": [],
            }

        current_page = 1
        stop_reason = "no_more"
        while True:
            if max_pages is not None and pages >= max_pages:
                stop_reason = "max_pages"
                break
            res = await page.evaluate(
                _FETCH_POST_PAGE_JS, [CHANNELS_POST_LIST_API, page_size, current_page])
            if not isinstance(res, dict):
                if pages == 0:
                    return {
                        "success": False, "source": "creator_center",
                        "error": "作品列表接口调用失败（返回值无法解析）", "videos": [], "pages": 0, "daily": [],
                    }
                stop_reason = "evaluate_failed"
                break
            if res.get("error") == "non-json" or res.get("status") in (401, 403):
                if pages == 0:
                    return {
                        "success": False, "source": "creator_center", "login_required": True,
                        "error": (
                            "视频号后台作品接口返回未登录/非 JSON，请在账号管理里重新扫码登录后再采集"
                            f"（HTTP {res.get('status')}）"
                        ),
                        "final_url": page.url, "videos": [], "pages": 0, "daily": [],
                    }
                stop_reason = "auth_lost_midway"
                break
            if res.get("errCode") not in (None, 0):
                if pages == 0:
                    return {
                        "success": False, "source": "creator_center",
                        "error": f"作品列表接口报错：{res.get('errMsg') or res.get('errCode')}",
                        "videos": [], "pages": 0, "daily": [],
                    }
                stop_reason = "api_error"
                break

            items = res.get("list") or []
            if not items:
                break

            oldest_sec: Optional[int] = None
            batch: List[Dict[str, Any]] = []
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                video = _map_backend_post(raw)
                if not video.get("video_id"):
                    continue
                create = raw.get("createTime")
                if isinstance(create, (int, float)) and create > 0:
                    sec = int(create / 1000) if create > 1e12 else int(create)
                    if oldest_sec is None or sec < oldest_sec:
                        oldest_sec = sec
                batch.append(video)

            pages += 1
            for video in batch:
                if video["video_id"] in seen:
                    continue
                seen.add(video["video_id"])
                videos.append(video)

            if since_ts and oldest_sec is not None and oldest_sec < since_ts:
                stop_reason = "reached_window"
                break
            if not res.get("continueFlag"):
                break
            current_page += 1

        # 3) 日趋势（播放/涨粉统计页）。表格在 iframe 里，且需点菜单进入。
        if with_daily:
            # 只抓「视频数据」一张表：播放/评论/分享/关注都在同一张表里，
            # 再点「关注者数据」会覆盖同一个日期行，没必要多跑一遍。
            table = await _read_stat_table(page, CHANNELS_STAT_POST_PAGE, list(page.frames))
            _merge_daily(table, day_map)

        if _is_login_redirect(page.url):
            return {
                "success": False, "source": "creator_center", "login_required": True,
                "error": "视频号登录已失效，请在账号管理里重新扫码登录后再采集",
                "final_url": page.url, "videos": [], "pages": 0, "daily": [],
            }

        # 4) 时间窗口过滤（首次全量；增量只留最近半年）
        if since_ts:
            kept: List[Dict[str, Any]] = []
            for video in videos:
                published = video.get("publish_time")
                if not published:
                    kept.append(video)
                    continue
                try:
                    if datetime.fromisoformat(published).timestamp() >= since_ts:
                        kept.append(video)
                except ValueError:
                    kept.append(video)
            videos = kept

        with_plays = sum(1 for v in videos if v.get("play_count"))
        notes: List[str] = []
        if videos and not with_plays:
            notes.append(
                "后台作品列表里播放量全为 0：可能该账号后台未展示播放量，或接口改版后字段名变了"
            )
        daily = sorted(day_map.values(), key=lambda x: x["statDate"])

        return {
            "success": True,
            "source": "creator_center",
            "videos": videos,
            "daily": daily,
            "pages": pages,
            "count": len(videos),
            "with_play_count": with_plays,
            "window": "incremental" if since_ts else "full",
            "stop_reason": stop_reason,
            "account_info": account_info or {},
            "notes": notes,
            "error": None,
        }
    finally:
        try:
            if context:
                await context.close()
            if browser:
                await browser.close()
        finally:
            await pw.stop()
