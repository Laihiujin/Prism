"""
Video data auto-collection system.
Collects full video lists for supported platforms using saved cookies.
"""
import sys
import asyncio

# 修复 Windows 下 Playwright 的 NotImplementedError
# Playwright 需要 ProactorEventLoop 来创建子进程
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import os
import sqlite3
import json
import re
import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from utils.automation_provider import Page, async_playwright, TimeoutError as PlaywrightTimeoutError
from loguru import logger
from contextlib import asynccontextmanager
from myUtils.browser_context import launch_optional_browser

# Always define BASE_DIR first
BASE_DIR = Path(__file__).resolve().parent.parent

try:
    from fastapi_app.core.config import settings
    DB_PATH = Path(settings.DATABASE_PATH)
    from config.conf import PLAYWRIGHT_HEADLESS
    from fastapi_app.core.timezone_utils import now_beijing_naive
except ImportError:
    DB_PATH = BASE_DIR / os.getenv("DB_PATH_REL", "db/database.db")
    PLAYWRIGHT_HEADLESS = True  # Default to headless if config missing
    # Fallback timezone helper
    from datetime import datetime as dt
    def now_beijing_naive():
        return dt.now()

from myUtils.analytics_db import (
    ensure_analytics_schema,
    upsert_video_analytics_by_key,
    get_analytics_videos,
    find_analytics_key_for_published,
)
from myUtils.functional_route_manager import functional_route_manager
from myUtils.cookie_manager import cookie_manager
from myUtils.tikhub_client import (
    get_tikhub_client,
    TikHubClient,
    TIKHUB_NOT_CONFIGURED_MESSAGE,
    CHANNELS_FINDER_RE,
)

# 视频号 sph… → finder username 的进程内缓存：每次解析都要 0.01$，同一账号只解析一次。
_CHANNELS_USERNAME_CACHE: Dict[str, str] = {}

WAIT_TIMEOUT = int(os.getenv("COLLECT_WAIT_MS", "45000"))
HEADLESS = PLAYWRIGHT_HEADLESS
# TikHub 翻页上限：默认不限页（None = 抓到没有下一页为止）。想省钱可用环境变量收紧。
TIKHUB_MAX_PAGES: Optional[int] = (
    int(os.environ["TIKHUB_MAX_PAGES"]) if (os.getenv("TIKHUB_MAX_PAGES") or "").strip().isdigit() else None
)

# 增量窗口：首次全量之后只补最近 180 天（半年）。
INCREMENTAL_DAYS = int(os.getenv("PRISM_INCREMENTAL_DAYS", "180"))


def INCREMENTAL_CUTOFF_TS() -> int:
    """增量窗口起点的时间戳（默认近半年）。"""
    return int((datetime.now() - timedelta(days=INCREMENTAL_DAYS)).timestamp())
DEFAULT_UA = os.getenv(
    "PLAYWRIGHT_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36",
)


def _id_has_play_count(db_path: Path, platform: str, video_id: str, account_id: Optional[str]) -> bool:
    """该行是否已经存了真实播放量（用来决定合并时保留哪个 ID 的行）。"""
    try:
        with sqlite3.connect(db_path) as conn:
            row = conn.execute(
                "SELECT play_count FROM video_analytics "
                "WHERE platform = ? AND video_id = ? AND IFNULL(account_id, '') = IFNULL(?, '') "
                "ORDER BY last_updated DESC, id DESC LIMIT 1",
                (platform.lower(), str(video_id), account_id),
            ).fetchone()
        return bool(row and row[0] is not None and int(row[0]) > 0)
    except Exception:  # noqa: BLE001
        return False


class VideoDataCollector:
    def __init__(self):
        self.init_database()

    def _build_launch_args(self) -> Dict[str, Any]:
        """Build Playwright launch args with optional local Chrome path."""
        args: Dict[str, Any] = {
            "headless": HEADLESS,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        try:
            from config.conf import LOCAL_CHROME_PATH
            if LOCAL_CHROME_PATH:
                args["executable_path"] = str(LOCAL_CHROME_PATH)
        except Exception:
            pass
        return args

    def _resolve_cookie_path(self, cookie_file: str) -> Path:
        """Resolve cookie path from filename, relative path, or absolute path."""
        if not cookie_file:
            return cookie_manager._resolve_cookie_path("")
        return cookie_manager._resolve_cookie_path(cookie_file)

    def init_database(self):
        """Ensure the analytics table exists and has current schema."""
        db_str = str(DB_PATH)
        try:
            with sqlite3.connect(db_str) as conn:
                cursor = conn.cursor()
                
                # 1. Create table
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS video_analytics (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        account_id TEXT NOT NULL,
                        platform TEXT NOT NULL,
                        video_id TEXT NOT NULL,
                        title TEXT,
                        cover_url TEXT,
                        publish_time TEXT,
                        duration INTEGER,
                        play_count INTEGER DEFAULT 0,
                        like_count INTEGER DEFAULT 0,
                        comment_count INTEGER DEFAULT 0,
                        share_count INTEGER DEFAULT 0,
                        collect_count INTEGER DEFAULT 0,
                        status TEXT DEFAULT 'published',
                        collected_at TEXT NOT NULL,
                        UNIQUE(account_id, video_id)
                    )
                    """
                )

                # 2. Add missing columns (migration)
                cursor.execute("PRAGMA table_info(video_analytics)")
                existing_cols = {row[1] for row in cursor.fetchall()}

                def add_col(name, ddl):
                    if name not in existing_cols:
                        cursor.execute(f"ALTER TABLE video_analytics ADD COLUMN {name} {ddl}")

                add_col("cover_url", "TEXT")
                add_col("publish_time", "TEXT")
                add_col("duration", "INTEGER")
                add_col("play_count", "INTEGER DEFAULT 0")
                add_col("like_count", "INTEGER DEFAULT 0")
                add_col("comment_count", "INTEGER DEFAULT 0")
                add_col("share_count", "INTEGER DEFAULT 0")
                add_col("collect_count", "INTEGER DEFAULT 0")
                add_col("completion_rate", "REAL")
                add_col("avg_watch_time", "INTEGER")
                add_col("status", "TEXT DEFAULT 'published'")
                add_col("collected_at", "TEXT")

                # 3. Create indexes
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_v_a_account ON video_analytics(account_id)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_v_a_platform ON video_analytics(platform)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_v_a_collected ON video_analytics(collected_at)")
                
                conn.commit()
                print("[Collector] Database initialized (consolidated)")
        except Exception as e:
            logger.error(f"[Collector] Database init failed at {db_str}: {e}")

    async def _recover_id_by_clicking(self, page: Page, item_selector: str, index: int, platform: str) -> Optional[str]:
        """通过点击元素并在详情页提取 ID"""
        try:
            items = await page.query_selector_all(item_selector)
            if index < len(items):
                item = items[index]
                async with page.expect_popup() as popup_info:
                    await item.click()
                detail_page = await popup_info.value
                await detail_page.wait_for_load_state("networkidle")
                url = detail_page.url
                video_id = None
                if platform == "kuaishou":
                    m = re.search(r"photoId=([\w-]+)", url) or re.search(r"short-video/([\w-]+)", url)
                    if m: video_id = m.group(1)
                elif platform == "douyin":
                    m = re.search(r"work-detail/(\d+)", url) or re.search(r"video/(\d+)", url)
                    if m: video_id = m.group(1)
                
                await detail_page.close()
                return video_id
        except Exception as e:
            logger.warning(f"Failed to recover ID by clicking: {e}")
        return None

    def _proximity_match_and_recover(self, account_id: str, platform: str, scraped_video: Dict[str, Any]):
        """
        近似对比与 ID 回收逻辑。
        对比维度：标题、预览图、发布时间、标签。

        NOTE(2026-11-20): 本方法查询 `publish_tasks.video_id`，但该表从未有过
        `video_id` 列（作品 ID 只存在 video_analytics 里；publish_tasks 的
        external_user_id / external_account_id 是投放侧账号标识，不是作品 ID）。
        因此这段匹配在当前 schema 下必然抛 `no such column: video_id`，属于死逻辑。
        这里改成「先探测列是否存在，不存在就直接返回」，避免每次采集刷错误日志；
        真正的回写语义需要业务方确认后另行实现，不在此处擅自猜测。
        """
        try:
            with sqlite3.connect(DB_PATH) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                # 先确认列存在，避免必然失败的查询刷错误日志
                columns = {row[1] for row in cursor.execute("PRAGMA table_info(publish_tasks)")}
                if "video_id" not in columns:
                    logger.debug(
                        "[Collector] publish_tasks 无 video_id 列，跳过 ID 回写（已知 schema 差异）"
                    )
                    return

                title = scraped_video.get("title", "").strip()
                publish_time_str = scraped_video.get("publish_time", "")
                video_id = scraped_video.get("video_id")
                scraped_tags = scraped_video.get("tags", [])
                
                if not video_id:
                    return

                # 查找匹配的任务 (24小时内或待处理的)
                query = """
                SELECT * FROM publish_tasks 
                WHERE platform = ? AND account_id = ? AND (video_id IS NULL OR video_id = '')
                AND status IN ('pending', 'success', 'publishing')
                ORDER BY created_at DESC LIMIT 50
                """
                cursor.execute(query, (platform, account_id))
                tasks = cursor.fetchall()

                best_match = None
                for task in tasks:
                    task_title = (task["title"] or "").strip()
                    task_tags = json.loads(task["tags"]) if task["tags"] else []
                    
                    # 1. 标题完全匹配或高度相似
                    if title and task_title:
                        if title == task_title or title in task_title or task_title in title:
                            best_match = task
                            break
                    
                    # 2. 标签匹配 (如果有)
                    if scraped_tags and task_tags:
                        overlap = set(scraped_tags) & set(task_tags)
                        if len(overlap) >= 1: # 至少有一个标签相同
                            # 这里可以进一步结合标题或时间
                            if not title or not task_title or (title[:5] == task_title[:5]):
                                best_match = task
                                break

                if best_match:
                    task_id = best_match["task_id"]
                    cursor.execute(
                        "UPDATE publish_tasks SET video_id = ?, status = 'success', published_at = ? WHERE task_id = ?",
                        (video_id, publish_time_str, task_id)
                    )
                    logger.info(f"Recovered video_id {video_id} for platform {platform} matching task {task_id}")
                    conn.commit()
                    
                    # 同时尝试同步到 manual_tasks (如果 task_id 对应)
                    # ...
        except Exception as e:
            logger.error(f"Error in proximity matching: {e}")

    def save_video_data(self, account_id: str, platform: str, video: Dict[str, Any]):
        """Save video data using analytics_db helper and trigger recovery."""
        # ✅ CRITICAL: Validate video_id before saving
        video_id = video.get("video_id")
        if not video_id or not str(video_id).strip():
            logger.warning(f"[Collector] Skipping video without valid ID: {video.get('title', 'NO_TITLE')[:40]}")
            return

        unavailable_metrics = set(video.get("metrics_unavailable") or [])

        def _metric_value(key: str):
            """指标缺失与「0 播放」要区分：不可用指标写 NULL，已有平台不传该标记行为不变。"""
            if key in unavailable_metrics:
                return None
            return video.get(key) or 0

        data_to_save = {
            "account_id": account_id,
            "platform": platform,
            "video_id": str(video_id).strip(),
            "title": video.get("title") or "",
            "thumbnail": video.get("cover_url") or "",
            "publish_date": video.get("publish_time") or "",
            "play_count": _metric_value("play_count"),
            "like_count": _metric_value("like_count"),
            "comment_count": _metric_value("comment_count"),
            "share_count": _metric_value("share_count"),
            "collect_count": _metric_value("collect_count"),
            "collected_at": now_beijing_naive().isoformat(),
            "raw_data": video
        }
        # 增量能力（微博/微信公众号/视频号行自带原文链接与时长）：仅当调用方显式提供时才写入，
        # 不影响既有平台（它们不传 video_url/duration，行为与以前完全一致）。
        if video.get("video_url"):
            data_to_save["video_url"] = video["video_url"]
        if video.get("duration"):
            try:
                data_to_save["duration"] = int(video["duration"])
            except (TypeError, ValueError):
                pass

        try:
            # 同一作品可能被两条链路采到、ID 形式不同（视频号：TikHub 数字 ID vs
            # 创作者后台 export/… ID）。用「同平台+同账号+同发布时间(+标题)」复用已有行，
            # 否则同一条作品会被算两次，播放量看着翻倍。
            canonical_id = data_to_save["video_id"]
            try:
                existing_id = find_analytics_key_for_published(
                    DB_PATH,
                    platform=platform,
                    account_id=account_id,
                    publish_date=data_to_save.get("publish_date"),
                    title=data_to_save.get("title"),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[Collector] 跨链路去重查询失败，按新行写入: {exc}")
                existing_id = None
            if existing_id and existing_id != canonical_id:
                # 优先保留带播放量的那个 ID（创作者后台的 export/…），
                # 避免把已有播放量覆盖成公开接口的 NULL。
                incoming_has_play = data_to_save.get("play_count") is not None
                existing_has_play = _id_has_play_count(DB_PATH, platform, existing_id, account_id)
                if existing_has_play or not incoming_has_play:
                    canonical_id = existing_id
            upsert_video_analytics_by_key(
                DB_PATH,
                platform=platform,
                video_id=canonical_id,
                data={**data_to_save, "video_id": canonical_id}
            )
            logger.debug(f"[Collector] Saved {platform} video {canonical_id}: {data_to_save['title'][:30] if data_to_save['title'] else 'NO_TITLE'}")
        except Exception as e:
            logger.error(f"[Collector] Error saving to DB: {e}")
            return

        # 触发 ID 回写到后端任务表
        self._proximity_match_and_recover(account_id, platform, video)

    async def collect_douyin_data_api(self, cookie_file: str, account_id: str) -> Dict[str, Any]:
        cookies = self._load_cookie_list(cookie_file)
        if not cookies:
            return {"success": False, "error": "Cookie file not found or invalid"}

        cookie_header = self._cookie_header(cookies, domain_filter="douyin.com") or self._cookie_header(cookies)
        if not cookie_header:
            return {"success": False, "error": "No cookie header available"}

        headers = {
            "User-Agent": DEFAULT_UA,
            "Referer": "https://creator.douyin.com/",
            "Cookie": cookie_header,
        }

        url = "https://creator.douyin.com/web/api/media/aweme/list"
        cursor = 0
        has_more = True
        videos: List[Dict[str, Any]] = []
        rounds = 0

        async with httpx.AsyncClient(headers=headers, timeout=30.0) as client:
            while has_more and rounds < 200:
                rounds += 1
                try:
                    resp = await client.get(url, params={"cursor": cursor, "count": 20, "status": 1})
                except httpx.HTTPError as exc:  # noqa: BLE001
                    return {"success": False, "error": f"Request failed: {exc}"}

                if resp.status_code >= 400:
                    detail = ""
                    try:
                        detail = resp.text
                    except Exception:
                        pass
                    return {"success": False, "error": f"HTTP {resp.status_code}: {detail}"}

                data = resp.json()
                payload = data.get("data") or data
                aweme_list = payload.get("aweme_list") or []
                for item in aweme_list:
                    stats = item.get("statistics", {}) if isinstance(item, dict) else {}
                    title = item.get("desc") or item.get("title") or ""
                    cover = None
                    try:
                        cover = item.get("video", {}).get("cover", {}).get("url_list", [None])[0]
                    except Exception:
                        cover = None
                    videos.append(
                        {
                            "video_id": item.get("aweme_id") or "",
                            "title": title,
                            "cover_url": cover,
                            "play_count": stats.get("play_count") or stats.get("play_count_v2") or 0,  # ✅ Standardized
                            "like_count": stats.get("digg_count") or 0,  # ✅ Standardized
                            "comment_count": stats.get("comment_count") or 0,  # ✅ Standardized
                            "share_count": stats.get("share_count") or 0,  # ✅ Standardized
                            "publish_time": item.get("create_time"),
                        }
                    )

                has_more_raw = payload.get("has_more")
                has_more = has_more_raw in (1, "1", True)
                cursor = payload.get("cursor", cursor + 20)

        saved_count = 0
        for video in videos:
            if video.get("video_id"):
                self.save_video_data(account_id, "douyin", video)
                saved_count += 1

        return {"success": True, "count": saved_count, "videos": videos}

    def _load_cookie_list(self, cookie_file: str) -> List[Dict[str, Any]]:
        """Load cookies from playwright storage or raw list."""
        path = self._resolve_cookie_path(cookie_file)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return []

        cookies: List[Dict[str, Any]] = []
        if isinstance(data, dict):
            if isinstance(data.get("cookies"), list):
                cookies = data.get("cookies", [])
            elif isinstance(data.get("origins"), list):
                for origin in data.get("origins", []):
                    cookies.extend(origin.get("cookies", []))
        elif isinstance(data, list):
            cookies = data
        return cookies

    def _cookie_header(self, cookies: List[Dict[str, Any]], domain_filter: Optional[str] = None) -> str:
        """Build Cookie header string from cookie list."""
        pairs = []
        for c in cookies:
            if not c or "name" not in c or "value" not in c:
                continue
            if domain_filter and domain_filter not in (c.get("domain") or ""):
                continue
            pairs.append(f"{c['name']}={c['value']}")
        return "; ".join(pairs)

    async def collect_kuaishou_data_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
        max_pages: Optional[int],
        since_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        user_id = (account.get("user_id") or "").strip()
        if not user_id:
            return {"success": False, "error": "TikHub requires Kuaishou user_id (eid) in account.user_id"}
        if user_id.isdigit():
            return {"success": False, "error": "TikHub requires Kuaishou eid (non-numeric). Update account.user_id"}

        videos, pages = await client.collect_kuaishou_posts(user_id=user_id, max_pages=max_pages, since_ts=since_ts)
        saved_count = 0
        for video in videos:
            if video.get("video_id"):
                self.save_video_data(account["account_id"], "kuaishou", video)
                saved_count += 1

        return {
            "success": saved_count > 0,
            "count": saved_count,
            "videos": videos,
            "pages": pages,
            "source": "tikhub",
        }

    async def collect_xiaohongshu_data_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
        max_pages: Optional[int],
        since_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        user_id = (account.get("user_id") or "").strip()
        if not user_id:
            return {"success": False, "error": "TikHub requires Xiaohongshu user_id in account.user_id"}

        videos, pages = await client.collect_xiaohongshu_notes(user_id=user_id, max_pages=max_pages, since_ts=since_ts)
        saved_count = 0
        for video in videos:
            if video.get("video_id"):
                self.save_video_data(account["account_id"], "xiaohongshu", video)
                saved_count += 1

        return {
            "success": saved_count > 0,
            "count": saved_count,
            "videos": videos,
            "pages": pages,
            "source": "tikhub",
        }

    async def collect_channels_data_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
        max_pages: Optional[int],
        since_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        """视频号作品回收（TikHub WeChat-Channels V2）。

        max_pages: `None` = 全量抓到底（单页固定 15 条、每页 0.01$）。

        账号表里的 `user_id` 是对外可见的 `sph…` 短号，而 TikHub 的
        fetch_user_videos 只吃 finder username（`v2_…@finder`）。直接把短号
        发过去会被 Pydantic 校验拦成 422，所以这里先解析一次：
        - 已经是 `v2_…@finder` → 直接用，不发额外请求、不扣费；
        - `sph…` 短号 → fetch_channel_id_to_username（0.01$/次），并用
          channel_info 的 Channels ID 核对，防止解析到别人账号；
        - 解析不出来 → 明确中文失败，不静默返回 0 条。
        """
        raw_value = (account.get("user_id") or account.get("name") or "").strip()
        if not raw_value:
            return {"success": False, "error": "视频号账号缺少 user_id（视频号 ID 或 finder username）"}

        cached = (account.get("tikhub_username") or "").strip()
        username = cached if cached and CHANNELS_FINDER_RE.match(cached) else None
        if not username:
            cached = _CHANNELS_USERNAME_CACHE.get(account["account_id"]) or _CHANNELS_USERNAME_CACHE.get(raw_value)
            if cached and CHANNELS_FINDER_RE.match(cached):
                username = cached

        if not username:
            if CHANNELS_FINDER_RE.match(raw_value):
                username = raw_value
            else:
                try:
                    username = await client.resolve_channels_username(raw_value)
                except Exception as exc:  # noqa: BLE001
                    return {
                        "success": False,
                        "source": "tikhub",
                        "error": f"视频号 ID 解析失败（{raw_value}）：{exc}",
                    }
                if not username:
                    return {
                        "success": False,
                        "source": "tikhub",
                        "error": (
                            f"视频号 ID 解析失败：{raw_value} 未解析出 finder username，"
                            "请确认账号 user_id 是视频号 ID（sph…）或 v2_…@finder"
                        ),
                    }
                # 解析接口对不存在的短号会模糊搜索到别的账号，必须核对，否则会把
                # 他人作品写进本账号。核对不出（没有 Channels ID 字段）时放行并告警。
                try:
                    matched = await client.verify_channels_username(username, raw_value)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[Channels] 解析结果核对失败，按未确认处理: {exc}")
                    matched = None
                if matched is False:
                    return {
                        "success": False,
                        "source": "tikhub",
                        "username": username,
                        "error": (
                            f"视频号 ID 核对不通过：{raw_value} 被解析到另一个账号"
                            f"（{username}），已中止采集，避免写入他人作品。"
                            "请检查账号 user_id 是否正确"
                        ),
                    }
                if matched is None:
                    logger.warning(
                        f"[Channels] 无法核对 {raw_value} → {username}（响应缺少 Channels ID），已放行"
                    )
                _CHANNELS_USERNAME_CACHE[account["account_id"]] = username
                _CHANNELS_USERNAME_CACHE[raw_value] = username

        saved_count = 0
        saved_ids: set = set()

        def _persist_page(batch: List[Dict[str, Any]]) -> None:
            """边抓边落库：中途失败也不会整批丢失。"""
            nonlocal saved_count
            for video in batch:
                vid = video.get("video_id")
                if vid and vid not in saved_ids:
                    # 公开接口不提供播放量（read_count 恒为 0，访问者视图没有该数据）。
                    # 标为不可用 → 落库写 NULL，而不是写成 0 冒充「零播放」。
                    video.setdefault("metrics_unavailable", ["play_count"])
                    if "play_count" not in video["metrics_unavailable"]:
                        video["metrics_unavailable"].append("play_count")
                    self.save_video_data(account["account_id"], "channels", video)
                    saved_ids.add(vid)
                    saved_count += 1

        videos, pages = await client.collect_channels_home(
            username=username, max_pages=max_pages, on_page=_persist_page, since_ts=since_ts
        )
        # 兜底：on_page 未覆盖到的条目（或实现未回调）也要落库，避免静默丢数据
        _persist_page(videos)

        # 请求成功即视为采集成功（count=0 表示账号暂无作品，与 tiktok/youtube 一致）
        return {
            "success": True,
            "count": saved_count,
            "videos": videos,
            "pages": pages,
            "username": username,
            "source": "tikhub",
        }

    async def collect_weibo_data_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
        max_pages: Optional[int],
        since_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        """微博账号数据回收（TikHub Weibo Web V2）。需要 account.user_id（数字 uid）。"""
        uid = str(account.get("user_id") or "").strip().lstrip("@")
        if not uid:
            return {
                "success": False,
                "error": "微博账号缺少 uid（user_id），请在账号编辑中填写微博数字 uid 后重试",
            }

        videos, pages = await client.collect_weibo_posts(uid=uid, max_pages=max_pages, since_ts=since_ts)
        saved_count = 0
        for video in videos:
            if not video.get("video_id"):
                continue
            if not video.get("video_url"):
                video["video_url"] = f"https://weibo.com/{uid}/{video['video_id']}"
            self.save_video_data(account["account_id"], "weibo", video)
            saved_count += 1

        # TikHub 请求成功即视为采集成功（count=0 表示账号暂无作品，与 tiktok/youtube 一致）
        return {
            "success": True,
            "count": saved_count,
            "videos": videos,
            "pages": pages,
            "source": "tikhub",
        }

    async def collect_channels_profile_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
    ) -> Dict[str, Any]:
        """视频号 profile 补齐：只取资料，不写 video_analytics（spec §4.2）。"""
        raw_value = str(account.get("user_id") or account.get("name") or "").strip()
        if not raw_value:
            return {
                "success": False,
                "error": "视频号 profile 采集缺少 username（账号 user_id）",
                "profile": {},
                "errors": [],
                "source": "tikhub",
            }

        errors: List[str] = []
        username = raw_value
        if not CHANNELS_FINDER_RE.match(raw_value):
            cached = _CHANNELS_USERNAME_CACHE.get(account["account_id"]) or _CHANNELS_USERNAME_CACHE.get(raw_value)
            if cached and CHANNELS_FINDER_RE.match(cached):
                username = cached
            else:
                try:
                    resolved = await client.resolve_channels_username(raw_value)
                except Exception as exc:  # noqa: BLE001
                    resolved = None
                    errors.append(f"resolve_username: {exc}")
                if resolved:
                    username = resolved
                    try:
                        matched = await client.verify_channels_username(resolved, raw_value)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"[Channels] profile 解析结果核对失败，按未确认处理: {exc}")
                        matched = None
                    if matched is False:
                        return {
                            "success": False,
                            "error": (
                                f"视频号 ID 核对不通过：{raw_value} 被解析到另一个账号（{resolved}），已中止"
                            ),
                            "profile": {},
                            "errors": errors,
                            "source": "tikhub",
                        }
                    _CHANNELS_USERNAME_CACHE[account["account_id"]] = resolved
                    _CHANNELS_USERNAME_CACHE[raw_value] = resolved
                else:
                    return {
                        "success": False,
                        "error": f"视频号 ID 解析失败：{raw_value} 未解析出 finder username",
                        "profile": {},
                        "errors": errors,
                        "source": "tikhub",
                    }

        profile: Dict[str, Any] = {}
        try:
            payload = await client.fetch_channels_user_profile(username=username)
            profile = client.parse_channels_user_profile(payload)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"fetch_user_profile: {exc}")
        if not profile:
            try:
                payload = await client.fetch_channels_channel_info(username=username)
                profile = client.parse_channels_user_profile(payload)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"fetch_channel_info: {exc}")

        result: Dict[str, Any] = {
            "success": bool(profile),
            "profile": profile,
            "username": username,
            "resolved_from": raw_value if username != raw_value else "",
            "errors": errors,
            "source": "tikhub",
        }
        if not profile:
            result["error"] = "视频号资料获取失败：" + ("; ".join(errors) if errors else "响应为空")
        return result

    @staticmethod
    def _extract_article_url(value: str) -> Optional[str]:
        """从用户粘贴内容中提取公众号文章链接。"""
        text = (value or "").strip()
        match = re.search(r"https?://[^\s,，;；\"'<>]+", text)
        return match.group(0) if match else None

    @staticmethod
    def _wechat_mp_article_video_row(
        article: Dict[str, Any],
        stats: Dict[str, Any],
        username: str,
        stats_payload: Optional[Dict[str, Any]] = None,
        detail_payload: Optional[Dict[str, Any]] = None,
        stats_source: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """把公众号文章 + 统计转换成可落 video_analytics 的行。

        video_id：优先文章 id；无则用文章 URL 的 hash（去重且稳定）。
        指标来源优先级：fetch_article_stats（完整）→ 列表页字段；
        两边都拿不到的指标进 ``metrics_unavailable``，save_video_data 会写 NULL
        而不是 0（不把「未取得」冒充成 0 播放/0 赞）。
        raw_data 由 save_video_data 整体写入，这里平铺 article/stats/detail 便于追溯。
        """
        article = article or {}
        stats = stats or {}
        url = str(article.get("url") or "").strip()
        article_id = str(article.get("article_id") or "").strip()
        if not article_id:
            if not url:
                return None
            article_id = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]

        article_unavailable = set(article.get("metrics_unavailable") or [])

        def _metric(key: str) -> Optional[int]:
            value = stats.get(key)
            if value is not None:
                return int(value)
            if key not in article_unavailable and article.get(key) is not None:
                return int(article.get(key) or 0)
            return None

        metrics = {
            "play_count": _metric("read_num"),
            "like_count": _metric("like_count"),
            "comment_count": _metric("comment_count"),
            "share_count": _metric("share_count"),
            "collect_count": _metric("collect_count"),
        }
        metrics_unavailable = [key for key, value in metrics.items() if value is None]

        row: Dict[str, Any] = {
            "video_id": article_id,
            "video_url": url,
            "title": article.get("title") or "",
            "cover_url": article.get("cover_url"),
            "publish_time": article.get("publish_time"),
            **metrics,
            "metrics_unavailable": metrics_unavailable,
            "article": article,
            "stats": stats_payload if stats_payload is not None else stats,
            "detail": detail_payload or {},
        }
        if stats_source:
            row["stats_source"] = stats_source
        return row

    @staticmethod
    def _wechat_mp_article_summary(row: Dict[str, Any]) -> Dict[str, Any]:
        """分析页/接口用的文章简化结构；未取得指标返回 None（不是 0）。"""
        unavailable = set(row.get("metrics_unavailable") or [])

        def _summary_metric(key: str, source_key: str):
            return None if key in unavailable else row.get(source_key)

        return {
            "article_id": row.get("video_id"),
            "url": row.get("video_url") or "",
            "title": row.get("title") or "",
            "cover_url": row.get("cover_url") or "",
            "publish_time": row.get("publish_time") or "",
            "read_num": _summary_metric("play_count", "play_count"),
            "like_count": _summary_metric("like_count", "like_count"),
            "comment_count": _summary_metric("comment_count", "comment_count"),
            "share_count": _summary_metric("share_count", "share_count"),
            "collect_count": _summary_metric("collect_count", "collect_count"),
            "metrics_unavailable": sorted(unavailable),
            "stats_source": row.get("stats_source"),
        }

    @staticmethod
    def _article_from_detail(detail_payload: Dict[str, Any], url: str) -> Dict[str, Any]:
        """用户直接粘贴文章链接时，从详情响应中拼一条最小文章记录。"""
        data = detail_payload.get("data") if isinstance(detail_payload, dict) else detail_payload
        content: Dict[str, Any] = {}
        if isinstance(data, dict):
            for key in ("content", "article", "appmsg", "detail"):
                nested = data.get(key)
                if isinstance(nested, dict) and nested:
                    content = nested
                    break
            if not content:
                content = data
        title = content.get("title") or content.get("name") or ""
        cover = (
            content.get("cover")
            or content.get("cover_url")
            or content.get("thumb_url")
            or content.get("pic_url")
            or content.get("cdn_url")
            or content.get("round_head_img")
            or content.get("hd_head_img")
        )
        publish_time = (
            content.get("publish_time")
            or content.get("create_time")
            or content.get("update_time")
            or content.get("date_time")
            or content.get("ori_create_time")
        )
        article_id = content.get("article_id") or content.get("aid") or content.get("appmsgid") or content.get("id")
        return {
            "article_id": str(article_id) if article_id not in (None, "") else None,
            "url": url,
            "title": str(title),
            "cover_url": cover if isinstance(cover, str) else None,
            "publish_time": publish_time,
            "read_num": None,
            "like_count": None,
            "comment_count": None,
            "share_count": None,
            "collect_count": None,
            "metrics_unavailable": [
                "read_num",
                "like_count",
                "comment_count",
                "share_count",
                "collect_count",
            ],
        }

    async def collect_wechat_mp_articles(
        self,
        username: str,
        max_articles: int = 20,
    ) -> Dict[str, Any]:
        """微信公众号数据回收（不是账号循环，独立公开方法，spec §4.2）。

        流程：profile → 文章列表（最多 2 页、最多 max_articles 篇）→ 每篇 stats
        （每篇 1 次计费，默认上限 20）→ 落 analytics（account_id=wechat_mp:<username>）
        → 记录来源到 wechat_mp_store。支持直接粘贴文章 URL（自动解析 content.user_name）。
        """
        from myUtils import wechat_mp_store

        username = (username or "").strip()
        errors: List[str] = []
        result: Dict[str, Any] = {
            "success": False,
            "count": 0,
            "articles": [],
            "profile": {},
            "errors": errors,
            "username": username,
        }
        if not username:
            result["error"] = "请填写微信公众号 username（gh_ 开头 / 微信号）或文章链接"
            return result

        max_articles = max(1, min(int(max_articles or 20), 50))
        client = get_tikhub_client()
        if not client:
            result["error"] = TIKHUB_NOT_CONFIGURED_MESSAGE
            return result

        article_link = self._extract_article_url(username) if ("http" in username or "mp.weixin.qq.com" in username) else None
        source_username = username
        prefetched_detail: Optional[Dict[str, Any]] = None

        async with client as cli:
            if article_link:
                try:
                    prefetched_detail = await cli.fetch_wechat_mp_article_detail(article_link)
                except Exception as exc:  # noqa: BLE001
                    result["error"] = f"TikHub 公众号文章详情获取失败：{exc}"
                    return result
                detail_data = (
                    prefetched_detail.get("data")
                    if isinstance(prefetched_detail, dict)
                    else prefetched_detail
                )
                content: Dict[str, Any] = {}
                if isinstance(detail_data, dict):
                    nested = detail_data.get("content")
                    if isinstance(nested, dict):
                        content = nested
                resolved = None
                if isinstance(content, dict):
                    resolved = content.get("user_name") or content.get("username")
                if not resolved and isinstance(detail_data, dict):
                    resolved = detail_data.get("user_name") or detail_data.get("username")
                if not resolved:
                    result["error"] = "无法从文章详情中解析公众号 username，请直接填写 gh_ 开头的公众号原始 id"
                    return result
                source_username = str(resolved)

            # 1) 公众号资料
            try:
                profile_payload = await cli.fetch_wechat_mp_account_profile(source_username)
                result["profile"] = cli.parse_wechat_mp_profile(profile_payload)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"公众号资料获取失败：{exc}")

            # 2) 文章列表（最多 2 页 + max_articles 上限）
            collected: List[Dict[str, Any]] = []
            offset: Optional[str] = None
            pages = 0
            while pages < 2 and len(collected) < max_articles:
                try:
                    payload = await cli.fetch_wechat_mp_account_articles(source_username, offset=offset)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"公众号文章列表获取失败：{exc}")
                    break
                batch, next_offset = cli.parse_wechat_mp_articles(payload)
                pages += 1
                if not batch:
                    break
                for article in batch:
                    if len(collected) >= max_articles:
                        break
                    collected.append(article)
                if not next_offset or next_offset == offset:
                    break
                offset = next_offset

            if article_link and not any(str(a.get("url") or "") == article_link for a in collected):
                if prefetched_detail:
                    collected.insert(0, self._article_from_detail(prefetched_detail, article_link))
                else:
                    collected.insert(0, {"article_id": None, "url": article_link, "title": ""})
                collected = collected[:max_articles]

            # 3) 每篇文章统计（每篇 1 次计费，上限 max_articles）
                # fetch_article_stats 是唯一能给阅读/在看/分享/收藏的接口；
                # 报错时回退 fetch_article_stats_h5（仅评论数），缺失指标按「未取得」处理。
            for article in collected:
                article_url = str(article.get("url") or "").strip()
                stats_payload: Optional[Dict[str, Any]] = None
                stats: Dict[str, Any] = {}
                stats_source: Optional[str] = None
                if article_url:
                    try:
                        stats_payload = await cli.fetch_wechat_mp_article_stats(article_url)
                        stats = cli.parse_wechat_mp_article_stats(stats_payload)
                        stats_source = "fetch_article_stats"
                    except Exception as exc:  # noqa: BLE001
                        errors.append(
                            f"文章统计获取失败（{article.get('title') or article_url}）：{exc}"
                        )
                        try:
                            stats_payload = await cli.fetch_wechat_mp_article_stats_h5(article_url)
                            stats = cli.parse_wechat_mp_article_stats(stats_payload)
                            stats_source = "fetch_article_stats_h5"
                        except Exception as exc_h5:  # noqa: BLE001
                            errors.append(
                                f"文章 H5 统计兜底也失败（{article.get('title') or article_url}）：{exc_h5}"
                            )
                detail_payload = (
                    prefetched_detail
                    if article_link and article_url == article_link
                    else None
                )
                row = self._wechat_mp_article_video_row(
                    article,
                    stats,
                    source_username,
                    stats_payload=stats_payload,
                    detail_payload=detail_payload,
                    stats_source=stats_source,
                )
                if not row:
                    errors.append(f"文章缺少可用 id 与链接，跳过：{article.get('title') or ''}")
                    continue
                self.save_video_data(f"wechat_mp:{source_username}", "wechat_mp", row)
                result["count"] += 1
                result["articles"].append(self._wechat_mp_article_summary(row))

            result["success"] = not (errors and not result["articles"] and not result["profile"])
            if not result["success"]:
                result["error"] = errors[-1] if errors else "微信公众号数据采集失败"

        # 4) 记录来源（即使 0 篇也记录，方便前端回看）
        try:
            wechat_mp_store.upsert_source(
                source_username,
                nickname=result["profile"].get("nickname") or "",
                avatar=result["profile"].get("avatar") or "",
                description=result["profile"].get("description") or "",
                article_count=result["count"],
                raw_data={"profile": result["profile"], "errors": errors},
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"公众号来源保存失败：{exc}")

        result["username"] = source_username
        return result

    async def collect_tiktok_data_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
        max_pages: Optional[int],
        since_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        user_id = (account.get("user_id") or "").strip()
        if not user_id:
            return {"success": False, "error": "TikHub requires TikTok user_id in account.user_id"}

        videos, pages = await client.collect_tiktok_posts(user_id=user_id, max_pages=max_pages, since_ts=since_ts)
        saved_count = 0
        for video in videos:
            if video.get("video_id"):
                self.save_video_data(account["account_id"], "tiktok", video)
                saved_count += 1

        # TikHub 请求成功即视为采集成功（count=0 表示账号暂无作品，不算失败）
        return {
            "success": True,
            "count": saved_count,
            "videos": videos,
            "pages": pages,
            "source": "tikhub",
        }

    async def collect_youtube_data_tikhub(
        self,
        account: Dict[str, Any],
        client: TikHubClient,
        max_pages: Optional[int],
        since_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        channel = (account.get("user_id") or account.get("name") or "").strip()
        if not channel:
            return {"success": False, "error": "TikHub requires YouTube channel (handle/name/URL) in account.user_id"}

        videos, pages = await client.collect_youtube_videos(channel=channel, max_pages=max_pages, since_ts=since_ts)
        saved_count = 0
        for video in videos:
            if video.get("video_id"):
                self.save_video_data(account["account_id"], "youtube", video)
                saved_count += 1

        # TikHub 请求成功即视为采集成功（count=0 表示频道暂无视频，不算失败）
        return {
            "success": True,
            "count": saved_count,
            "videos": videos,
            "pages": pages,
            "source": "tikhub",
        }

    async def _collect_with_scroll(
        self,
        page: Page,
        extract_script: str,
        *,
        scroll_script: Optional[str] = None,
        max_rounds: int = 30,
        wait_ms: int = 800,
    ) -> List[Dict[str, Any]]:
        """
        Repeatedly extract items while scrolling to load more results.
        Stops after two rounds with no new items or hitting max_rounds.
        """
        collected: Dict[str, Dict[str, Any]] = {}
        idle_rounds = 0

        for _ in range(max_rounds):
            try:
                items = await page.evaluate(extract_script)
            except Exception as exc:  # noqa: BLE001
                print(f"[Collector] Extract failed: {exc}")
                break

            if not items:
                items = []

            new_items = 0
            for item in items:
                video_id = item.get("video_id") or item.get("id")
                if video_id and video_id not in collected:
                    collected[video_id] = item
                    new_items += 1

            if new_items == 0:
                idle_rounds += 1
            else:
                idle_rounds = 0

            scroll_js = scroll_script or "window.scrollTo(0, document.body.scrollHeight);"
            try:
                await page.evaluate(scroll_js)
            except Exception:
                pass
            await page.wait_for_timeout(wait_ms)

            if idle_rounds >= 2:
                break

        return list(collected.values())

    async def collect_kuaishou_data(self, cookie_file: str, account_id: str) -> Dict[str, Any]:
        """Collect Kuaishou videos for the given account."""
        print("[Kuaishou] Start collecting data...")

        cookie_path = self._resolve_cookie_path(cookie_file)
        if not cookie_path.exists():
            return {"success": False, "error": "Cookie file not found"}

        async with async_playwright() as p:
            browser = await launch_optional_browser(p, platform="kuaishou", **self._build_launch_args())
            context = await browser.new_context(
                storage_state=cookie_path,
                user_agent=DEFAULT_UA,
                viewport={"width": 1366, "height": 768},
            )
            page = await context.new_page()

            try:
                await page.goto("https://cp.kuaishou.com/article/manage/video", timeout=30000)
                await page.wait_for_load_state("networkidle")

                if "login" in page.url:
                    return {"success": False, "error": "Login expired"}

                # 执行关闭引导路由
                await functional_route_manager.execute_close_guides(page, "kuaishou")

                await page.wait_for_selector(".video-item", timeout=WAIT_TIMEOUT)

                # 获取视频列表
                videos = await self._collect_with_scroll(
                    page,
                    """
                    () => {
                        const items = document.querySelectorAll('.video-item');
                        return Array.from(items).map((item, index) => {
                            const title = item.querySelector('.video-item__detail__row__title')?.innerText || '';
                            const stats = Array.from(item.querySelectorAll('.video-item__detail__row__label')).map(l => l.innerText);
                            const time = item.querySelector('.video-item__detail__row__time')?.innerText || '';
                            return {
                                index,
                                title,
                                play_count: parseInt(stats[0] || '0'),
                                like_count: parseInt(stats[1] || '0'),
                                comment_count: parseInt(stats[2] || '0'),
                                publish_time: time
                            };
                        });
                    }
                    """,
                )

                # 增强型采集：如果缺少 ID，尝试通过点击回收
                for video in videos:
                    try:
                        # 点击视频卡片以跳转详情页获取 ID
                        selectors = [".video-item", ".video-item__detail__row__title"]
                        # 这里我们简单的通过位置点击
                        items = await page.query_selector_all(".video-item")
                        if video["index"] < len(items):
                            item = items[video["index"]]
                            # 开启新页面监听以防止主页面跳转
                            async with page.expect_popup() as popup_info:
                                await item.click()
                            detail_page = await popup_info.value
                            await detail_page.wait_for_load_state("networkidle")
                            # 从 URL 中提取 ID (e.g., .../detail?photoId=X or .../short-video/X)
                            url = detail_page.url
                            m = re.search(r"photoId=([\w-]+)", url) or re.search(r"short-video/([\w-]+)", url)
                            if m:
                                video["video_id"] = m.group(1)
                                logger.info(f"Successfully recovered photoId: {video['video_id']}")
                            await detail_page.close()
                    except Exception as e:
                        logger.warning(f"Failed to recover ID for video {video.get('title')}: {e}")

                saved_count = 0
                for video in videos:
                    if video.get("video_id"):
                        self.save_video_data(account_id, "kuaishou", video)
                        saved_count += 1

                if saved_count > 0:
                    print(f"[Kuaishou] Collected {saved_count} videos")
                    return {"success": True, "count": saved_count, "videos": videos}
                
                # Fallback to click-to-detail if no IDs found
                print("[Kuaishou] No ids from DOM, trying click-to-detail fallback...")
                click_videos = await self._collect_kuaishou_ids_by_click(page, max_items=30)
                click_saved = 0
                for video in click_videos:
                    if video.get("video_id"):
                        self.save_video_data(account_id, "kuaishou", video)
                        click_saved += 1
                
                if click_saved > 0:
                    return {"success": True, "count": click_saved, "videos": click_videos}

                return {"success": False, "error": "No videos found"}

            except PlaywrightTimeoutError:
                return {"success": False, "error": "Timeout waiting for video list"}
            except Exception as e:  # noqa: BLE001
                print(f"[Kuaishou] Collect failed: {e}")
                return {"success": False, "error": str(e)}
            finally:
                await browser.close()

    async def collect_xiaohongshu_data(self, cookie_file: str, account_id: str) -> Dict[str, Any]:
        """Collect Xiaohongshu videos for the given account."""
        print("[XHS] Start collecting data...")

        cookie_path = self._resolve_cookie_path(cookie_file)
        if not cookie_path.exists():
            return {"success": False, "error": "Cookie file not found"}

        async with async_playwright() as p:
            browser = await launch_optional_browser(p, platform="xiaohongshu", **self._build_launch_args())
            context = await browser.new_context(
                storage_state=cookie_path,
                user_agent=DEFAULT_UA,
                viewport={"width": 1366, "height": 768},
            )
            page = await context.new_page()

            try:
                await page.goto("https://creator.xiaohongshu.com/new/note-manager", timeout=WAIT_TIMEOUT)
                await page.wait_for_load_state("networkidle")

                if "login" in page.url:
                    return {"success": False, "error": "Login expired"}

                await page.wait_for_selector(
                    ".note-item, .content-card, .note-card, [data-note-id], [data-id]",
                    timeout=WAIT_TIMEOUT,
                )

                videos = await self._collect_with_scroll(
                    page,
                    """
                    () => {
                        const items = document.querySelectorAll('.note-item, .content-card, .note-card, [data-note-id], [data-id]');
                        return Array.from(items).map(item => {
                            const num = (selector) => {
                                const el = item.querySelector(selector);
                                return el ? parseInt(el.textContent.replace(/[^0-9]/g, '') || '0') : 0;
                            };
                            return {
                                video_id: item.getAttribute('data-note-id') || item.getAttribute('data-id') || '',
                                title: item.querySelector('.title, .note-title, .name')?.textContent.trim() || '',
                                cover_url: item.querySelector('img')?.src || '',
                                play_count: num('.view-count, [class*="view"]'),
                                like_count: num('.like-count, [class*="like"]'),
                                comment_count: num('.comment-count, [class*="comment"]'),
                                collect_count: num('.collect-count, [class*="collect"]'),
                                publish_time: item.querySelector('.publish-time, .time, .date, .time-text')?.textContent.trim() || ''
                            };
                        });
                    }
                    """,
                    max_rounds=40,
                    wait_ms=1200,
                )

                saved_count = 0
                for video in videos:
                    if video.get("video_id"):
                        self.save_video_data(account_id, "xiaohongshu", video)
                        saved_count += 1

                print(f"[XHS] Collected {saved_count} videos")
                return {"success": True, "count": saved_count, "videos": videos}

            except PlaywrightTimeoutError:
                return {"success": False, "error": "Timeout waiting for content list (login expired or layout changed)"}
            except Exception as e:  # noqa: BLE001
                print(f"[XHS] Collect failed: {e}")
                return {"success": False, "error": str(e)}
            finally:
                await browser.close()

    async def collect_douyin_data(self, cookie_file: str, account_id: str) -> Dict[str, Any]:
        """
        Collect Douyin videos for the given account.

        Collection Strategy:
        1. Try API method first (faster, but requires specific headers/cookies)
        2. Fall back to page DOM extraction
        3. Final fallback: click each item to get video_id from detail page URL

        Known Issues:
        - API method fails with "Url doesn't match" (requires additional auth headers)
        - Detail page is SPA-based, title/stats selectors may not match dynamic content
        - Click method only gets video_id reliably, title/stats often empty
        """
        print("[Douyin] Start collecting data...")

        cookie_path = self._resolve_cookie_path(cookie_file)
        if not cookie_path.exists():
            return {"success": False, "error": "Cookie file not found"}

        # Prefer API crawling for speed and stability
        api_result = await self.collect_douyin_data_api(cookie_file, account_id)
        if api_result.get("success") and api_result.get("count", 0) > 0:
            return api_result
        else:
            # success=true but count=0 is a common case; still fallback
            print(f"[Douyin] API collect failed, fallback to page: {api_result.get('error')}")

        async with async_playwright() as p:
            browser = await launch_optional_browser(p, platform="douyin", **self._build_launch_args())
            context = await browser.new_context(
                storage_state=cookie_path,
                user_agent=DEFAULT_UA,
                viewport={"width": 1366, "height": 768},
            )
            page = await context.new_page()

            try:
                await page.goto("https://creator.douyin.com/creator-micro/content/manage", timeout=WAIT_TIMEOUT)
                await page.wait_for_load_state("networkidle")
                await self._close_douyin_popups(page)

                if "login" in page.url or "passport" in page.url:
                    return {"success": False, "error": "Login expired"}

                # 执行关闭引导路由
                await functional_route_manager.execute_close_guides(page, "douyin")

                await page.wait_for_selector(
                    "a[href*='/creator-micro/work-management/work-detail/'], "
                    "div[class*='video-card-info'], "
                    "[data-row-key], [data-id], .semi-table-row",
                    timeout=WAIT_TIMEOUT,
                )

                # 优先使用功能路由抓取 (DY_VIDEO_LIST)
                videos = await functional_route_manager.run_scraper(page, "douyin", "DY_VIDEO_LIST")

                if not videos:
                    # 备选提取逻辑
                    videos = await self._collect_with_scroll(
                        page,
                        """
                        () => {
                            const nodes = document.querySelectorAll('[data-row-key], [data-id], .semi-table-row, [class*="video-card"]');
                            return Array.from(nodes).map(node => {
                                const id = node.getAttribute('data-row-key') || node.getAttribute('data-id') || '';
                                const titleEl = node.querySelector('[class*="title"], .video-title');
                                return {
                                    video_id: id,
                                    title: titleEl ? titleEl.textContent.trim() : '',
                                    play_count: 0, like_count: 0, comment_count: 0
                                };
                            } ).filter(v => v.title);
                        }
                        """
                    )

                saved_count = 0
                for video in videos:
                    if video.get("video_id"):  # ✅ Changed from title to video_id
                        self.save_video_data(account_id, "douyin", video)
                        saved_count += 1

                if saved_count > 0:
                    print(f"[Douyin] Page collect finished: {saved_count} videos")
                    return {"success": True, "count": saved_count, "videos": videos}

                # Fallback: click each video card to navigate to work-detail page and extract ID from URL.
                print("[Douyin] No ids from DOM, trying click-to-detail fallback...")
                click_videos = await self._collect_douyin_ids_by_click(page, max_items=50)
                click_saved = 0
                for video in click_videos:
                    if video.get("video_id"):
                        self.save_video_data(account_id, "douyin", video)
                        click_saved += 1

                if click_saved > 0:
                    print(f"[Douyin] Collected {click_saved} videos (click fallback)")
                    return {"success": True, "count": click_saved, "videos": click_videos}

                return {"success": False, "error": "No work ids found (layout changed?)"}

            except PlaywrightTimeoutError:
                try:
                    await page.screenshot(path=BASE_DIR / "logs" / f"douyin_timeout_{now_beijing_naive().strftime('%Y%m%d_%H%M%S')}.png")
                except Exception:
                    pass
                return {"success": False, "error": "Timeout waiting for video list (login expired or layout changed)"}
            except Exception as e:  # noqa: BLE001
                print(f"[Douyin] Collect failed: {e}")
                try:
                    await page.screenshot(path=BASE_DIR / "logs" / f"douyin_error_{now_beijing_naive().strftime('%Y%m%d_%H%M%S')}.png")
                except Exception:
                    pass
                return {"success": False, "error": str(e)}
            finally:
                await browser.close()

    async def _close_douyin_popups(self, page: Page) -> None:
        """Best-effort close of Douyin newbie popups that block clicks."""
        selectors = [
            "button:has-text('我知道了')",
            "button:has-text('知道了')",
            "button:has-text('跳过')",
            "[role='dialog'] button:has-text('我知道了')",
            "[aria-label='关闭']",
            "[aria-label='close']",
        ]
        for _ in range(6):
            closed = False
            for sel in selectors:
                try:
                    btn = page.locator(sel).first
                    if await btn.count() > 0 and await btn.is_visible():
                        await btn.click()
                        await page.wait_for_timeout(250)
                        closed = True
                        break
                except Exception:
                    continue
            if not closed:
                return

    async def _collect_douyin_ids_by_click(self, page: Page, max_items: int = 50) -> List[Dict[str, Any]]:
        """
        Extract Douyin work_id by clicking items in content manage list.
        The work detail URL looks like:
          https://creator.douyin.com/creator-micro/work-management/work-detail/<work_id>?...
        """
        manage_url = "https://creator.douyin.com/creator-micro/content/manage"
        work_re = re.compile(r"/creator-micro/work-management/work-detail/(\d+)")

        def parse_work_id(url: str) -> str:
            m = work_re.search(url or "")
            return m.group(1) if m else ""

        # Fast path: if there are links with href, parse directly without navigation.
        ids: List[str] = []
        try:
            link_loc = page.locator("a[href*='/creator-micro/work-management/work-detail/']")
            link_count = await link_loc.count()
            for i in range(min(link_count, max_items)):
                href = await link_loc.nth(i).get_attribute("href")
                work_id = parse_work_id(href or "")
                if work_id:
                    ids.append(work_id)
        except Exception:
            ids = []

        if ids:
            uniq = []
            seen = set()
            for wid in ids:
                if wid in seen:
                    continue
                seen.add(wid)
                uniq.append(wid)
            return [{"video_id": wid, "title": "", "cover_url": ""} for wid in uniq]

        results: List[Dict[str, Any]] = []
        seen_ids = set()

        # UI path: click card info area to open detail page, then parse URL for work_id.
        # User-provided XPath points to `div.video-card-info-*`.
        card_selectors = [
            "div[class*='video-card-info']",
            "div[class*='video-card-content'] div[class*='video-card-info']",
            ".video-card-info-aglKIQ",
        ]

        cards = None
        for sel in card_selectors:
            loc = page.locator(sel)
            try:
                if await loc.count() > 0:
                    cards = loc
                    break
            except Exception:
                continue

        if cards is None:
            return []

        count = await cards.count()
        for idx in range(min(count, max_items)):
            detail_page = page
            try:
                await self._close_douyin_popups(page)
                item = cards.nth(idx)
                await item.scroll_into_view_if_needed()
                # Some layouts open detail in a new tab; handle both.
                try:
                    async with page.expect_popup(timeout=1500) as popup_info:
                        await item.click()
                    detail_page = await popup_info.value
                except PlaywrightTimeoutError:
                    await item.click()

                # Poll URL until it becomes a work-detail page.
                work_id = ""
                for _ in range(20):  # ~10s
                    work_id = parse_work_id(detail_page.url)
                    if work_id:
                        break
                    await detail_page.wait_for_timeout(500)

                if work_id and work_id not in seen_ids:
                    seen_ids.add(work_id)
                    # Try scraping stats on detail page
                    stats = {"video_id": work_id, "title": "", "cover_url": "", "play_count": 0, "like_count": 0, "comment_count": 0, "share_count": 0}  # ✅ Standardized
                    try:
                        # Wait for page to stabilize
                        await detail_page.wait_for_load_state("domcontentloaded", timeout=5000)

                        # Try multiple selectors for title
                        title_selectors = [
                            "textarea[placeholder*='添加标题']",  # 编辑框
                            "input[placeholder*='标题']",
                            ".title-input",
                            "[class*='title-input']",
                            "h1",
                            ".video-title",
                            "[class*='video-title']",
                            "[class*='work-title']"
                        ]

                        for sel in title_selectors:
                            try:
                                title_loc = detail_page.locator(sel).first
                                if await title_loc.count() > 0:
                                    title_text = await title_loc.input_value() if 'textarea' in sel or 'input' in sel else await title_loc.inner_text()
                                    if title_text and title_text.strip():
                                        stats["title"] = title_text.strip()
                                        break
                            except: continue

                        # Try multiple selectors for stats
                        stat_selectors = [
                            "[class*='data-card']",
                            "[class*='work-data']",
                            "[class*='data-item']",
                            ".data-list",
                            "[class*='stat']"
                        ]

                        data_items = []
                        for sel in stat_selectors:
                            try:
                                items = await detail_page.locator(sel).all()
                                if items:
                                    data_items = items
                                    break
                            except: continue

                        for item in data_items:
                            try:
                                text = await item.inner_text()
                                # 提取数字 (支持万、亿等单位)
                                val = 0
                                if '万' in text:
                                    num_m = re.search(r'([\d.]+)万', text)
                                    if num_m: val = int(float(num_m.group(1)) * 10000)
                                elif '亿' in text:
                                    num_m = re.search(r'([\d.]+)亿', text)
                                    if num_m: val = int(float(num_m.group(1)) * 100000000)
                                else:
                                    val_m = re.search(r'(\d+)', text.replace(',', ''))
                                    val = int(val_m.group(1)) if val_m else 0

                                # ✅ Standardized field names
                                if "播放" in text or "观看" in text: stats["play_count"] = val
                                elif "点赞" in text: stats["like_count"] = val
                                elif "评论" in text: stats["comment_count"] = val
                                elif "分享" in text or "转发" in text: stats["share_count"] = val
                            except: pass

                        logger.debug(f"Scraped douyin video {work_id}: {stats['title'][:30] if stats['title'] else 'NO_TITLE'}, play_count={stats['play_count']}")  # ✅ Updated log
                    except Exception as e:
                        logger.warning(f"Failed to scrape stats for {work_id}: {e}")
                    results.append(stats)

            except Exception:
                pass
            finally:
                if detail_page is not page:
                    try:
                        await detail_page.close()
                    except Exception:
                        pass
                # Return to manage page for next item
                try:
                    await page.goto(manage_url, timeout=WAIT_TIMEOUT)
                    await page.wait_for_load_state("networkidle")
                    await self._close_douyin_popups(page)
                except Exception:
                    pass

        return results

    async def collect_channels_data(self, cookie_file: str, account_id: str) -> Dict[str, Any]:
        """Collect WeChat Channels videos for the given account."""
        print("[Channels] Start collecting data...")

        cookie_path = self._resolve_cookie_path(cookie_file)
        if not cookie_path.exists():
            return {"success": False, "error": "Cookie file not found"}

        async with async_playwright() as p:
            browser = await launch_optional_browser(p, platform="channels", **self._build_launch_args())
            context = await browser.new_context(
                storage_state=cookie_path,
                user_agent=DEFAULT_UA,
                viewport={"width": 1366, "height": 768},
            )
            page = await context.new_page()

            try:
                await page.goto("https://channels.weixin.qq.com/platform/post/list", timeout=30000)
                await page.wait_for_load_state("networkidle")

                if "login" in page.url:
                    return {"success": False, "error": "Login expired"}

                await page.wait_for_selector(".video-item, .post-item, [data-feedid], [data-id]", timeout=WAIT_TIMEOUT)

                videos = await self._collect_with_scroll(
                    page,
                    """
                    () => {
                        const items = document.querySelectorAll('.video-item, .post-item');
                        return Array.from(items).map(item => {
                            return {
                                video_id: item.getAttribute('data-feedid') || item.getAttribute('data-id') || '',
                                title: item.querySelector('.title, .post-title')?.textContent.trim() || '',
                                cover_url: item.querySelector('img')?.src || '',
                                play_count: parseInt(item.querySelector('.view-num, [class*="view"]')?.textContent.replace(/[^0-9]/g, '') || '0'),
                                like_count: parseInt(item.querySelector('.like-num, [class*="like"]')?.textContent.replace(/[^0-9]/g, '') || '0'),
                                comment_count: parseInt(item.querySelector('.comment-num, [class*="comment"]')?.textContent.replace(/[^0-9]/g, '') || '0'),
                                share_count: parseInt(item.querySelector('.share-num, [class*="share"]')?.textContent.replace(/[^0-9]/g, '') || '0'),
                                publish_time: item.querySelector('.publish-time, .time')?.textContent.trim() || ''
                            };
                        });
                    }
                    """,
                    max_rounds=40,
                    wait_ms=1200,
                )

                saved_count = 0
                for video in videos:
                    if video.get("video_id"):
                        self.save_video_data(account_id, "channels", video)
                        saved_count += 1

                print(f"[Channels] Collected {saved_count} videos")
                return {"success": True, "count": saved_count, "videos": videos}

            except PlaywrightTimeoutError:
                return {"success": False, "error": "Timeout waiting for post list (login expired or layout changed)"}
            except Exception as e:  # noqa: BLE001
                print(f"[Channels] Collect failed: {e}")
                return {"success": False, "error": str(e)}
            finally:
                await browser.close()

    async def _collect_kuaishou_ids_by_click(self, page: Page, max_items: int = 50) -> List[Dict[str, Any]]:
        """
        Extract Kuaishou photoId by clicking items in management list.
        The work detail URL usually matches:
          https://cp.kuaishou.com/article/manage/video/detail/<photoId>
        """
        manage_url = "https://cp.kuaishou.com/article/manage/video"
        photo_re = re.compile(r"/detail/([^/?#]+)")

        def parse_photo_id(url: str) -> str:
            m = photo_re.search(url or "")
            return m.group(1) if m else ""

        results: List[Dict[str, Any]] = []
        seen_ids = set()

        # Selection of work items
        card_selectors = [
            ".video-item",
            ".content-item",
            "[class*='item-wrapper']",
            "[class*='content-card']"
        ]

        cards = None
        for sel in card_selectors:
            loc = page.locator(sel)
            try:
                if await loc.count() > 0:
                    cards = loc
                    break
            except Exception:
                continue

        if cards is None:
            return []

        count = await cards.count()
        for idx in range(min(count, max_items)):
            detail_page = page
            try:
                item = cards.nth(idx)
                await item.scroll_into_view_if_needed()
                
                # Try clicking the item
                try:
                    async with page.expect_popup(timeout=2000) as popup_info:
                        await item.click()
                    detail_page = await popup_info.value
                except PlaywrightTimeoutError:
                    await item.click()

                # Poll URL for photoId
                photo_id = ""
                for _ in range(20):
                    photo_id = parse_photo_id(detail_page.url)
                    if photo_id:
                        break
                    await detail_page.wait_for_timeout(500)

                if photo_id and photo_id not in seen_ids:
                    seen_ids.add(photo_id)
                    # Try to extract title/stats on the detail page if possible
                    stats = {"video_id": photo_id, "title": "", "cover_url": "", "play_count": 0, "like_count": 0, "comment_count": 0}
                    try:
                        title_el = await detail_page.locator("h1, .video-title, [class*='title']").first
                        if await title_el.count() > 0:
                            stats["title"] = await title_el.inner_text()
                        
                        # Kuaishou detail stats
                        stats_el = await detail_page.locator(".data-num, [class*='data-item']").all()
                        for idx, s_el in enumerate(stats_el):
                            text = await s_el.inner_text()
                            val_m = re.search(r'(\d+)', text.replace(',', ''))
                            val = int(val_m.group(1)) if val_m else 0
                            # Guessing order if no text labels: play_count, like_count, comment_count
                            if idx == 0: stats["play_count"] = val
                            elif idx == 1: stats["like_count"] = val
                            elif idx == 2: stats["comment_count"] = val
                    except: pass
                    
                    results.append(stats)

            except Exception:
                pass
            finally:
                if detail_page is not page:
                    try: await detail_page.close()
                    except: pass
                # Navigation back if needed
                if page.url != manage_url:
                    try:
                        await page.goto(manage_url, timeout=WAIT_TIMEOUT)
                        await page.wait_for_load_state("networkidle")
                    except: pass

        return results


    async def collect_all_accounts(
        self,
        account_ids: Optional[List[str]] = None,
        platform_filter: Optional[str] = None,
        full: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Collect videos for all valid accounts, optionally filtered.

        full: 是否全量。
          - None（默认）：**首次全量、之后只补最近半年**。按账号在 video_analytics
            里是否已有记录判断「首次」，避免每次重扫全部历史。
          - True / False：调用方显式指定（如「重新抓取」按钮传 True）。
        """
        from myUtils.cookie_manager import cookie_manager
        from myUtils.analytics_db import get_analytics_videos

        allowed_ids = set(account_ids) if account_ids else None
        platform_name = platform_filter.lower() if platform_filter else None

        accounts = cookie_manager.list_flat_accounts()
        results: Dict[str, Any] = {"total": 0, "success": 0, "failed": 0, "details": []}

        tikhub_client = get_tikhub_client()

        @asynccontextmanager
        async def _maybe_tikhub(client: Optional[TikHubClient]):
            if not client:
                yield None
                return
            async with client as opened:
                yield opened

        async with _maybe_tikhub(tikhub_client) as tikhub:
            for account in accounts:
                if account.get("status") != "valid" or not account.get("cookie_file"):
                    continue
                if allowed_ids and account.get("account_id") not in allowed_ids:
                    continue
                if platform_name and account.get("platform") != platform_name:
                    continue

                platform = account["platform"]
                account_id = account["account_id"]
                cookie_file = account["cookie_file"]

                # 首次全量、之后只补最近半年：按该账号是否已有数据判断。
                if full is True:
                    since_ts: Optional[int] = None
                elif full is False:
                    since_ts = INCREMENTAL_CUTOFF_TS()
                else:
                    try:
                        has_rows = bool(get_analytics_videos(
                            DB_PATH, platform=platform, account_ids=[account_id], limit=1))
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"[Collector] {platform}/{account_id} 历史数据查询失败，按首次全量: {exc}")
                        has_rows = False
                    since_ts = INCREMENTAL_CUTOFF_TS() if has_rows else None
                window_label = "首次全量" if since_ts is None else "增量近180天"

                print("\n" + "=" * 50)
                print(f"[Collector] Collect account: {account['name']} ({platform}) [{window_label}]")
                print("=" * 50)

                result: Optional[Dict[str, Any]] = None
                if platform == "kuaishou":
                    if tikhub:
                        try:
                            result = await self.collect_kuaishou_data_tikhub(account, tikhub, TIKHUB_MAX_PAGES, since_ts=since_ts)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(f"[Kuaishou] TikHub error, falling back: {exc}")
                            result = {"success": False, "error": f"tikhub: {exc}"}
                        if result.get("success"):
                            pass
                        else:
                            logger.warning(f"[Kuaishou] TikHub failed, falling back: {result.get('error')}")
                            result = await self.collect_kuaishou_data(cookie_file, account_id)
                    else:
                        result = await self.collect_kuaishou_data(cookie_file, account_id)
                elif platform == "xiaohongshu":
                    if tikhub:
                        try:
                            result = await self.collect_xiaohongshu_data_tikhub(account, tikhub, TIKHUB_MAX_PAGES, since_ts=since_ts)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(f"[XHS] TikHub error, falling back: {exc}")
                            result = {"success": False, "error": f"tikhub: {exc}"}
                        if result.get("success"):
                            pass
                        else:
                            logger.warning(f"[XHS] TikHub failed, falling back: {result.get('error')}")
                            result = await self.collect_xiaohongshu_data(cookie_file, account_id)
                    else:
                        result = await self.collect_xiaohongshu_data(cookie_file, account_id)
                elif platform == "douyin":
                    result = await self.collect_douyin_data(cookie_file, account_id)
                elif platform == "channels":
                    if tikhub:
                        try:
                            result = await self.collect_channels_data_tikhub(account, tikhub, TIKHUB_MAX_PAGES, since_ts=since_ts)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(f"[Channels] TikHub error, falling back: {exc}")
                            result = {"success": False, "error": f"tikhub: {exc}"}
                        if result.get("success"):
                            pass
                        else:
                            logger.warning(f"[Channels] TikHub failed, falling back: {result.get('error')}")
                            result = await self.collect_channels_data(cookie_file, account_id)
                    else:
                        result = await self.collect_channels_data(cookie_file, account_id)
                elif platform == "tiktok":
                    if tikhub:
                        try:
                            result = await self.collect_tiktok_data_tikhub(account, tikhub, TIKHUB_MAX_PAGES, since_ts=since_ts)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(f"[TikTok] TikHub error: {exc}")
                            result = {"success": False, "error": f"tikhub: {exc}"}
                        # TikTok 无浏览器回退（需海外网络），TikHub 失败即失败
                    else:
                        result = {"success": False, "error": "TikHub API key not configured (TikTok requires TikHub)"}
                elif platform == "youtube":
                    if tikhub:
                        try:
                            result = await self.collect_youtube_data_tikhub(account, tikhub, TIKHUB_MAX_PAGES, since_ts=since_ts)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(f"[YouTube] TikHub error: {exc}")
                            result = {"success": False, "error": f"tikhub: {exc}"}
                        # YouTube 无浏览器回退（需海外网络），TikHub 失败即失败
                    else:
                        result = {"success": False, "error": "TikHub API key not configured (YouTube requires TikHub)"}
                elif platform == "weibo":
                    if tikhub:
                        try:
                            result = await self.collect_weibo_data_tikhub(account, tikhub, TIKHUB_MAX_PAGES, since_ts=since_ts)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(f"[Weibo] TikHub error: {exc}")
                            result = {"success": False, "error": f"tikhub: {exc}"}
                        # 微博只在 TikHub 做数据回收，无浏览器回退
                    else:
                        result = {"success": False, "error": TIKHUB_NOT_CONFIGURED_MESSAGE}

                if result:
                    results["total"] += 1
                    if result.get("success"):
                        results["success"] += 1
                    else:
                        results["failed"] += 1

                    results["details"].append(
                        {
                            "account": account["name"],
                            "account_id": account_id,
                            "platform": platform,
                            **result,
                        }
                    )

        return results


collector = VideoDataCollector()


if __name__ == "__main__":
    print("=" * 50)
    print("Video data auto-collector")
    print("=" * 50)

    results = asyncio.run(collector.collect_all_accounts())

    print("\n" + "=" * 50)
    print("Collection report")
    print("=" * 50)
    print(f"Total accounts: {results['total']}")
    print(f"Success: {results['success']}")
    print(f"Failed: {results['failed']}")

    for detail in results["details"]:
        status = "OK" if detail.get("success") else "FAIL"
        count = detail.get("count", 0)
        error = detail.get("error", "")
        if detail.get("success"):
            print(f"{status} {detail['account']} ({detail['platform']}): {count} videos")
        else:
            print(f"{status} {detail['account']} ({detail['platform']}): {error}")
