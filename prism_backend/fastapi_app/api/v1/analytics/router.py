import csv
import importlib
import io
import logging
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Query, HTTPException, Body
from pydantic import BaseModel, Field
from fastapi.responses import StreamingResponse
from fastapi_app.core.config import settings
from myUtils.analytics_db import (
    delete_video_analytics,
    ensure_analytics_schema,
    get_analytics_summary,
    get_analytics_videos,
    get_chart_data,
    insert_video_analytics,
    update_video_analytics,
    upsert_video_analytics_by_key,
)
from datetime import datetime
from typing import Any, Dict, List
import sys
import os
import httpx
import re
import asyncio
import contextvars
import threading
from functools import wraps
import json
import subprocess
from myUtils.cookie_manager import cookie_manager
from platforms.path_utils import resolve_cookie_file

router = APIRouter(prefix="/analytics", tags=["数据分析"])
logger = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_MEDIACRAWLER_PROFILE_IDS = {
    "kuaishou": "mediacrawler_kuaishou",
    "xiaohongshu": "mediacrawler_xiaohongshu",
}

# Ensure DB schema exists on import



_pinned_db_path = contextvars.ContextVar("analytics_pinned_db_path", default=None)
_schema_ready = set()
_schema_lock = threading.Lock()

def _current_workspace_db_path() -> Path:
    return Path(settings.DATABASE_PATH)

def _analytics_db_path() -> Path:
    """Pinned job DB if inside a collection, else the current workspace DB; schema ensured once per path."""
    path = _pinned_db_path.get() or _current_workspace_db_path()
    key = str(path)
    if key not in _schema_ready:
        with _schema_lock:
            if key not in _schema_ready:
                path.parent.mkdir(parents=True, exist_ok=True)
                ensure_analytics_schema(path)
                _schema_ready.add(key)
    return path


def _workspace_collection(operation):
    @wraps(operation)
    async def pinned(*args, **kwargs):
        token = _pinned_db_path.set(_analytics_db_path())
        try:
            return await operation(*args, **kwargs)
        finally:
            _pinned_db_path.reset(token)
    return pinned


class CollectTask(BaseModel):
    platform: str = Field(..., description="平台：douyin/xiaohongshu/kuaishou")
    work_id: str = Field(..., description="作品 ID（aweme_id / note_id / photoId）")


class CollectPayload(BaseModel):
    mode: Optional[str] = Field(None, description="采集模式 accounts/works，默认按账号采集")
    platform: Optional[str] = Field(None, description="平台，可选：douyin/xiaohongshu/kuaishou/channels/all")
    account_ids: Optional[List[str]] = Field(None, description="账号ID列表，空为所有有效账号")
    work_ids: Optional[List[str]] = Field(None, description="作品 ID 列表，若提供 platform 则全部使用该平台")
    tasks: Optional[List[CollectTask]] = Field(None, description="自定义任务列表，含平台与作品 ID")
    data_source: Optional[str] = Field(
        None,
        description=(
            "数据源（当前仅视频号支持选择）："
            "creator_center=创作者后台，慢但含播放量等深度数据；"
            "tikhub=公开接口，快但无播放量；"
            "auto=优先创作者后台，失败回退 TikHub。不传按 auto"
        ),
    )



def _ensure_douyin_api_on_path() -> None:
    douyin_root = Path(settings.BASE_DIR) / "douyin_tiktok_api"
    if douyin_root.exists():
        sys.path.insert(0, str(douyin_root))



def _ensure_mediacrawler_cookie_file(platform: str) -> str:
    cookie_dir = Path(settings.COOKIE_FILES_DIR)
    cookie_dir.mkdir(parents=True, exist_ok=True)
    cookie_path = cookie_dir / f"mediacrawler_{platform}.json"
    if not cookie_path.exists():
        cookie_path.write_text('{"cookies":[],"origins":[]}', encoding="utf-8")
    return str(cookie_path)

def _extract_cookie_list(cookie_data: Any) -> List[Dict[str, Any]]:
    if isinstance(cookie_data, dict):
        if isinstance(cookie_data.get("cookies"), list):
            return cookie_data.get("cookies") or []
        if isinstance(cookie_data.get("cookie_info"), dict) and isinstance(cookie_data["cookie_info"].get("cookies"), list):
            return cookie_data["cookie_info"]["cookies"] or []
        if isinstance(cookie_data.get("origins"), list):
            cookies: List[Dict[str, Any]] = []
            for origin in cookie_data.get("origins") or []:
                cookies.extend(origin.get("cookies") or [])
            return cookies
    if isinstance(cookie_data, list):
        return [c for c in cookie_data if isinstance(c, dict)]
    return []


def _extract_xhs_user_id(cookie_data: Any) -> Optional[str]:
    if not isinstance(cookie_data, dict):
        return None
    origins = cookie_data.get("origins") or []
    for origin in origins:
        if not isinstance(origin, dict):
            continue
        local_storage = origin.get("localStorage") or []
        for item in local_storage:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            value = item.get("value")
            if name == "snsWebPublishCurrentUser" and value:
                return str(value)
            if name == "USER_INFO_FOR_BIZ" and value:
                try:
                    parsed = json.loads(value)
                    user_id = parsed.get("userId")
                    if user_id:
                        return str(user_id)
                except Exception:
                    continue
            if name == "USER_INFO" and value:
                try:
                    parsed = json.loads(value)
                    user_id = (parsed.get("user") or {}).get("value", {}).get("userId")
                    if user_id:
                        return str(user_id)
                except Exception:
                    continue
    return None




def _normalize_xhs_note(account_id: str, note: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(note, dict):
        return None
    note_id = note.get("note_id") or note.get("id")
    if not note_id:
        return None
    cover = None
    cover_obj = note.get("cover") or {}
    if isinstance(cover_obj, dict):
        cover = (cover_obj.get("url_list") or [None])[0] or cover_obj.get("url")
    image_list = note.get("image_list") or note.get("images_list") or []
    if not cover and isinstance(image_list, list) and image_list:
        first = image_list[0] or {}
        if isinstance(first, dict):
            cover = first.get("url") or first.get("image_url")
    interact = note.get("interact_info") or note.get("interact") or {}
    return {
        "account_id": account_id,
        "platform": "xiaohongshu",
        "video_id": str(note_id),
        "video_url": f"https://www.xiaohongshu.com/explore/{note_id}",
        "title": note.get("title") or note.get("desc") or "",
        "thumbnail": cover,
        "publish_date": _to_date_str(note.get("time") or note.get("create_time")),
        "play_count": interact.get("played_count") or interact.get("expose_count") or 0,
        "like_count": interact.get("liked_count") or 0,
        "comment_count": interact.get("comment_count") or 0,
        "collect_count": interact.get("collected_count") or 0,
        "share_count": interact.get("shared_count") or 0,
        "raw_data": note,
    }


def _normalize_kuaishou_item(account_id: str, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    photo = item.get("photo") if isinstance(item.get("photo"), dict) else item
    photo_id = photo.get("id") or item.get("photo_id")
    if not photo_id:
        return None
    cover = photo.get("coverUrl")
    if not cover:
        cover_urls = photo.get("coverUrls") or photo.get("cover_urls") or []
        if isinstance(cover_urls, list) and cover_urls:
            cover = cover_urls[0]
    return {
        "account_id": account_id,
        "platform": "kuaishou",
        "video_id": str(photo_id),
        "video_url": f"https://www.kuaishou.com/short-video/{photo_id}",
        "title": photo.get("caption") or photo.get("title") or "",
        "thumbnail": cover,
        "publish_date": _to_date_str(photo.get("timestamp") or photo.get("time")),
        "play_count": photo.get("viewCount") or 0,
        "like_count": photo.get("likeCount") or photo.get("realLikeCount") or 0,
        "comment_count": photo.get("commentCount") or 0,
        "collect_count": photo.get("collectCount") or 0,
        "share_count": photo.get("shareCount") or 0,
        "raw_data": item,
    }


def _build_cookie_header(cookie_data: Any, domain_filter: Optional[str] = None) -> str:
    cookies = _extract_cookie_list(cookie_data)
    pairs: List[str] = []
    for cookie in cookies:
        name = cookie.get("name")
        value = cookie.get("value")
        if not name or value is None:
            continue
        if domain_filter:
            domain = cookie.get("domain") or ""
            if domain_filter not in domain:
                continue
        pairs.append(f"{name}={value}")
    return "; ".join(pairs)


def _set_bilibili_cookie(cookie_header: str) -> None:
    if not cookie_header:
        return
    try:
        from crawlers.bilibili.web import web_crawler as bili_mod  # type: ignore
        if isinstance(getattr(bili_mod, "config", None), dict):
            bili_mod.config["TokenManager"]["bilibili"]["headers"]["cookie"] = cookie_header
    except Exception:
        return


async def _set_douyin_cookie(crawler: Any, cookie_header: str) -> None:
    if not cookie_header or crawler is None:
        return
    try:
        await crawler.set_account_cookie(cookie_header)
    except Exception as exc:
        raise RuntimeError("无法加载账号 Cookie 到抖音采集器") from exc


def _read_cookie_file_for_account(account: Dict[str, Any]) -> Dict[str, Any]:
    return cookie_manager._read_cookie_file(account.get("cookie_file") or "")


def _extract_sec_uid_from_cookie(cookie_data: Any) -> Optional[str]:
    if not isinstance(cookie_data, dict):
        return None
    user_info = cookie_data.get("user_info") or {}
    for key in ("sec_uid", "sec_user_id", "secUserId", "secUid"):
        value = user_info.get(key)
        if value:
            return str(value)
    return None


def _get_douyin_sec_uid_resolver():
    module = importlib.import_module("fastapi_app.api.v1.analytics.douyin_sec_uid_resolver")
    return getattr(module, "resolve_douyin_sec_uid")


async def _resolve_douyin_sec_uid(account: Dict[str, Any], cookie_data: Dict[str, Any]) -> Optional[str]:
    """
    解析抖音账号的 sec_uid。

    顺序：
    1. 按作品列表反查（最可靠）：数字 uid 可直接作为 sec_user_id 请求作品列表，
       `aweme_list[].author.sec_uid` 就是该账号真正的 sec_uid。实测这是唯一稳定路径。
    2. 三层降级解析器（cookie → 签名搜索 → 主页），作为兜底。

    注意：`user/profile/other` 用数字 uid 反查会返回 status_code=3170 + 空 user，
    所以解析器里的 `_resolve_via_numeric_uid` 走到这里基本恒为 None，不能只靠它。
    """
    candidate = account.get("user_id") or account.get("account_id")
    if not candidate:
        return None

    cookie_header = _build_cookie_header(cookie_data, domain_filter="douyin.com") or _build_cookie_header(cookie_data)

    # 1) 用数字 uid 拉一次作品列表，从 author 反查 sec_uid
    if cookie_header:
        sec_uid = await _sec_uid_from_own_aweme_list(cookie_header, str(candidate))
        if sec_uid:
            return sec_uid

    # 2) 降级到解析器（默认不使用 Playwright，性能优先）
    resolver = _get_douyin_sec_uid_resolver()
    sec_uid = await resolver(
        user_id=str(candidate),
        cookie_header=cookie_header,
        use_playwright=False  # 可以通过环境变量或配置控制
    )
    if sec_uid:
        return sec_uid
    return None


async def _sec_uid_from_own_aweme_list(cookie_header: str, uid: str) -> Optional[str]:
    """数字 uid → sec_uid：请求自己的作品列表，取 author.sec_uid。

    抖音的 USER_POST 接口同时接受 sec_uid 与数字 uid；返回的 aweme_list 里
    每条作品的 author 都带该账号的 sec_uid，所以一条作品就够反查出身份。
    账号还没发过作品时拿不到，返回 None 交给后续兜底。
    """
    try:
        _ensure_douyin_api_on_path()
        from crawlers.douyin.web.web_crawler import DouyinWebCrawler

        crawler = DouyinWebCrawler()
        await crawler.set_account_cookie(cookie_header)
        payload = await crawler.fetch_user_post_videos(sec_user_id=uid, max_cursor=0, count=5)
        data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
        if not isinstance(data, dict):
            return None
        for item in data.get("aweme_list") or []:
            if not isinstance(item, dict):
                continue
            author = item.get("author") or {}
            sec_uid = author.get("sec_uid")
            if sec_uid:
                return str(sec_uid)
    except Exception as exc:  # noqa: BLE001 - 反查失败只是少一条捷径，继续走兜底
        logger.warning(f"[Analytics] 用作品列表反查 sec_uid 失败(uid={uid}): {exc}")
    return None



def _persist_douyin_sec_uid(account: Dict[str, Any], sec_uid: str) -> None:
    if not sec_uid:
        return
    try:
        cookie_file = account.get("cookie_file") or ""
        cookie_data = cookie_manager._read_cookie_file(cookie_file)
        if isinstance(cookie_data, dict):
            if "user_info" not in cookie_data:
                cookie_data["user_info"] = {}
            cookie_data["user_info"]["sec_uid"] = sec_uid
            cookie_manager._write_cookie_file(cookie_file, cookie_data)
    except Exception:
        return


def _looks_like_sec_uid(value: Optional[str]) -> bool:
    if not value:
        return False
    value = str(value)
    return value.startswith("MS4w") and len(value) > 20




def _extract_bilibili_uid(cookie_data: Any) -> Optional[str]:
    if not isinstance(cookie_data, dict):
        return None
    cookies = cookie_data.get("cookies")
    if not cookies and isinstance(cookie_data.get("cookie_info"), dict):
        cookies = cookie_data.get("cookie_info", {}).get("cookies")
    if not isinstance(cookies, list):
        return None
    for cookie in cookies:
        if isinstance(cookie, dict) and cookie.get("name") == "DedeUserID":
            value = cookie.get("value")
            if value:
                return str(value)
    return None

def _parse_bilibili_vlist(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict) and "list" in data:
        data = data.get("list")
    if isinstance(data, dict):
        vlist = data.get("vlist")
        if isinstance(vlist, list):
            return vlist
    return []

def _account_lookup() -> Dict[str, Dict[str, Any]]:
    lookup: Dict[str, Dict[str, Any]] = {}
    try:
        for acc in cookie_manager.list_flat_accounts():
            account_id = str(acc.get("account_id") or "")
            if account_id:
                lookup[account_id] = acc
    except Exception:
        return {}
    return lookup


def _to_date_str(ts: Any) -> str:
    try:
        ts_int = int(ts)
        if ts_int > 1e12:
            ts_int = ts_int / 1000
        return datetime.utcfromtimestamp(ts_int).date().isoformat()
    except Exception:
        return datetime.utcnow().date().isoformat()


def _analytics_concurrency() -> int:
    """采集并发度：默认最高档 64，可用 PRISM_ANALYTICS_CONCURRENCY 覆盖。"""
    try:
        raw = int(os.getenv("PRISM_ANALYTICS_CONCURRENCY", "64"))
    except (TypeError, ValueError):
        raw = 64
    return max(1, min(raw, 64))


def _platform_accounts(platform: str, account_ids: Optional[List[str]]) -> List[Dict[str, Any]]:
    """按平台取账号列表，可按 account_ids 过滤。"""
    accounts = [acc for acc in cookie_manager.list_flat_accounts() if acc.get("platform") == platform]
    if account_ids:
        requested = set(account_ids)
        accounts = [acc for acc in accounts if acc.get("account_id") in requested]
    return accounts


def _save_records(platform: str, records: List[Dict[str, Any]], db_path: Optional[Path] = None) -> None:
    """同步落库一批记录；供 asyncio.to_thread 调用，避免阻塞事件循环。"""
    target = db_path or _analytics_db_path()
    for record in records:
        upsert_video_analytics_by_key(
            target, platform=platform, video_id=record["video_id"], data=record)


async def _save_records_async(platform: str, records: List[Dict[str, Any]], db_path: Optional[Path] = None) -> None:
    if records:
        await asyncio.to_thread(_save_records, platform, records, db_path)


@_workspace_collection
async def _collect_bilibili_accounts(account_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    _ensure_douyin_api_on_path()
    try:
        from crawlers.bilibili.web.web_crawler import BilibiliWebCrawler  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Bilibili crawler import failed: {exc}")

    accounts = _platform_accounts("bilibili", account_ids)

    account_slots = asyncio.Semaphore(_analytics_concurrency())
    detail_slots = asyncio.Semaphore(_analytics_concurrency())
    db_path = _analytics_db_path()

    class AccountCrawler(BilibiliWebCrawler):
        def __init__(self, cookie_header):
            self._cookie_header = cookie_header

        async def get_bilibili_headers(self):
            opts = await super().get_bilibili_headers()
            return {**opts, "headers": {**opts["headers"], "cookie": self._cookie_header}}

    async def collect_one(account):
        account_id = account.get("account_id")
        updated = detail_failures = 0
        async with account_slots:
            try:
                cookie_data = await asyncio.to_thread(cookie_manager._read_cookie_file, account.get("cookie_file") or "")
                cookie_header = _build_cookie_header(cookie_data, domain_filter="bilibili.com") or _build_cookie_header(cookie_data)
                uid = (account.get("user_id") or cookie_manager._extract_user_id_from_cookie("bilibili", cookie_data)
                       or _extract_bilibili_uid(cookie_data))
                if not uid or not cookie_header:
                    raise RuntimeError("B站账号缺少可用登录配置或 UID")
                crawler = AccountCrawler(cookie_header)
                pn, seen = 1, set()

                def save(records):
                    _save_records("bilibili", records, db_path)

                async def details(record):
                    async with detail_slots:
                        try:
                            from .bilibili_metrics import detail_metrics
                            result = await crawler.fetch_one_video(record["video_id"])
                            return {**record, **detail_metrics(result),
                                    "raw_data": {**record["raw_data"], "detail": result["data"]}}
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            return None

                while True:
                    payload = await crawler.fetch_user_post_videos(uid=str(uid), pn=pn)
                    data = payload.get("data") if isinstance(payload, dict) else None
                    listing = data.get("list", data) if isinstance(data, dict) else None
                    if (not isinstance(listing, dict) or not isinstance(listing.get("vlist"), list)
                            or payload.get("code", 0) != 0):
                        raise RuntimeError("B站返回错误或缺少视频列表，未把结果当作全量")
                    vlist = listing["vlist"]
                    if not vlist:
                        break
                    batch = []
                    for item in vlist:
                        key = str(item.get("bvid") or item.get("aid") or "")
                        if not key or key in seen:
                            continue
                        seen.add(key)
                        locator = str(item.get("bvid") or ("av" + key))
                        batch.append({
                            "account_id": account_id, "platform": "bilibili", "video_id": key,
                            "video_url": f"https://www.bilibili.com/video/{locator}",
                            "title": item.get("title") or "", "thumbnail": item.get("pic"),
                            "publish_date": _to_date_str(item.get("created")), "play_count": item.get("play") or 0,
                            "like_count": item.get("like") or 0, "comment_count": item.get("comment") or 0,
                            "collect_count": item.get("favorites") or 0, "share_count": item.get("share") or 0,
                            "raw_data": item,
                        })
                    if not batch:
                        raise RuntimeError("B站分页重复，已停止并保留此前已采数据")
                    await asyncio.to_thread(save, batch)
                    updated += len(batch)
                    enriched = await asyncio.gather(*(details(rec) for rec in batch))
                    detail_failures += sum(item is None for item in enriched)
                    await asyncio.to_thread(save, [item for item in enriched if item is not None])
                    # Sequential list pages preserve upstream ordering; bounded async detail requests
                    # deliver throughput without mixing account cookies or flooding the platform.
                    pn += 1
                    await asyncio.sleep(0.2)
                if detail_failures:
                    raise RuntimeError(f"{detail_failures} 个作品详情不可用，作品列表已保留")
                return {"ok": True, "videos_updated": updated}
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                return {"ok": False, "account_id": account_id, "videos_updated": updated,
                        "error": (str(exc).splitlines() or [type(exc).__name__])[0][:600]}

    rows = await asyncio.gather(*(collect_one(account) for account in accounts))
    failed = [row for row in rows if not row["ok"]]
    return {"success": len(rows) - len(failed), "failed": len(failed), "total": len(rows), "errors": failed,
            "videos_updated": sum(row["videos_updated"] for row in rows)}


async def _collect_douyin_api_posts(
    cookie_header: str, sec_uid: str, max_pages: Optional[int], page_size: int,
    on_page: Optional[callable] = None,
) -> Dict[str, Any]:
    """Keep douyin_tiktok_api as the default transport, one cookie jar per account.

    on_page(items) 每页回调（可选）：传入时逐批消费，抓完一页立即处理/落库，
    不再等全部页抓完才返回——中途失败时此前各页已入库，损失从全量降为单页。
    """
    _ensure_douyin_api_on_path()
    from crawlers.douyin.web.web_crawler import DouyinWebCrawler
    crawler = DouyinWebCrawler()
    await _set_douyin_cookie(crawler, cookie_header)
    cursor, items, has_more = 0, {}, False
    seen_cursors = {cursor}
    number = 0
    while max_pages is None or number < max_pages:
        number += 1
        payload = await crawler.fetch_user_post_videos(sec_user_id=sec_uid, max_cursor=cursor, count=page_size)
        data = payload.get('data') if isinstance(payload,dict) and isinstance(payload.get('data'),dict) else payload
        if not isinstance(data,dict) or data.get('status_code',payload.get('status_code') if isinstance(payload,dict) else None) != 0:
            raise RuntimeError('douyin_tiktok_api 未返回有效作品响应；不会用缓存或空列表冒充刷新成功')
        if not isinstance(data.get('aweme_list'),list):
            raise RuntimeError('douyin_tiktok_api 作品列表字段缺失；需要核对上游接口响应')
        page_items = []
        for item in data['aweme_list']:
            if isinstance(item,dict) and item.get('aweme_id'):
                items[str(item['aweme_id'])]=item
                page_items.append(item)
        if on_page is not None:
            await on_page(page_items)
        has_more = bool(data.get('has_more'))
        if not has_more:break
        next_cursor=data.get('max_cursor')
        if next_cursor is None or next_cursor in seen_cursors:
            raise RuntimeError('douyin_tiktok_api 分页游标未推进；已停止以避免重复请求')
        seen_cursors.add(next_cursor)
        cursor=next_cursor
    return {'status_code':0,'aweme_list':list(items.values()),'has_more':0,
            'source':'douyin_tiktok_api','truncated':has_more}


@_workspace_collection
async def _collect_douyin_tiktok_accounts(
    account_ids: Optional[List[str]] = None,
    sec_user_ids: Optional[Dict[str, str]] = None,
    max_pages: Optional[int] = None,  # None = 全量抓取（靠 has_more 自然终止）
    page_size: int = 50,
) -> Dict[str, Any]:
    """Video data is HTTP only; credential repair may reuse the OWN login profile."""
    accounts = _platform_accounts("douyin", account_ids)
    if max_pages is not None:
        max_pages = max(1, min(int(max_pages), 50))
    page_size = max(1, min(int(page_size), 50))
    # This is this collector's bounded pool, not a global browser/publish lock.
    slots = asyncio.Semaphore(_analytics_concurrency())

    async def collect_one(account):
        account_id = account.get("account_id")
        async with slots:
            try:
                from .douyin_account_session import load_douyin_account_session
                from utils.douyin_login_identity import has_douyin_web_identity
                from fastapi_app.services.douyin_identity_sync import sync_account_http_identity
                cookie_data, cookie_header, state = await asyncio.to_thread(load_douyin_account_session, cookie_manager, account)
                identity_attempted, identity_synced = False, False
                if not has_douyin_web_identity(state["cookies"]):
                    identity_attempted = True
                    repaired = await sync_account_http_identity(account_id, automatic=True, manager=cookie_manager)
                    identity_synced = bool(repaired.get("changed"))
                    cookie_data, cookie_header, state = await asyncio.to_thread(load_douyin_account_session, cookie_manager, account)
                sec_uid = (sec_user_ids or {}).get(account_id) or _extract_sec_uid_from_cookie(cookie_data)
                if not sec_uid and _looks_like_sec_uid(account.get("user_id")):
                    sec_uid = str(account["user_id"])
                if not sec_uid:
                    sec_uid = await _resolve_douyin_sec_uid(account, cookie_data)
                    if sec_uid:
                        await asyncio.to_thread(_persist_douyin_sec_uid, account, sec_uid)
                if not sec_uid:
                    raise ValueError("该账号缺少 sec_uid，请先在账号管理确认登录并解析身份")
                try:
                    seen_ids: set = set()
                    saved_count = 0

                    def _record(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                        if not isinstance(item, dict) or not item.get("aweme_id"):
                            return None
                        video_id = str(item["aweme_id"])
                        if video_id in seen_ids:
                            return None
                        seen_ids.add(video_id)
                        stats = item.get("statistics") or {}
                        urls = ((item.get("video") or {}).get("cover") or {}).get("url_list") or []
                        raw = dict(item)
                        raw["metrics_unavailable"] = [key for key in ("play_count", "digg_count", "comment_count", "share_count", "collect_count") if key not in stats]
                        return {
                            "account_id": account_id, "platform": "douyin", "video_id": video_id,
                            "video_url": f"https://www.douyin.com/video/{video_id}",
                            "title": item.get("desc") or item.get("title") or "",
                            "thumbnail": urls[0] if urls else None, "publish_date": _to_date_str(item.get("create_time")),
                            "play_count": stats.get("play_count") if stats.get("play_count") is not None else stats.get("play_count_v2"),
                            "like_count": stats.get("digg_count"), "comment_count": stats.get("comment_count"),
                            "share_count": stats.get("share_count"), "collect_count": stats.get("collect_count"),
                            "raw_data": raw,
                        }

                    async def persist_page(page_items: List[Dict[str, Any]]) -> None:
                        """每页回调：转记录并立即落库（分批回收，中途失败损失仅单页）。"""
                        nonlocal saved_count
                        records = [r for r in (_record(item) for item in page_items) if r]
                        if not records:
                            return
                        await _save_records_async("douyin", records)
                        saved_count += len(records)

                    payload = await _collect_douyin_api_posts(
                        cookie_header, str(sec_uid), max_pages, page_size, on_page=persist_page)
                except Exception as exc:
                    # One credential repair only; never rotate identities or
                    # retry unchanged cookies against a real platform block.
                    if identity_attempted or "403" not in str(exc):
                        raise
                    repaired = await sync_account_http_identity(account_id, automatic=True, force=True, manager=cookie_manager)
                    if not repaired.get("changed"):
                        raise
                    identity_synced = True
                    cookie_data, cookie_header, state = await asyncio.to_thread(load_douyin_account_session, cookie_manager, account)
                    payload = await _collect_douyin_api_posts(
                        cookie_header, str(sec_uid), max_pages, page_size, on_page=persist_page)
                if not isinstance(payload, dict) or payload.get("status_code") != 0:
                    raise RuntimeError("平台未返回有效作品数据；没有用旧缓存冒充成功")
                return {"account_id": account_id, "ok": True, "videos_updated": saved_count,
                        "login_state_synced": identity_synced,
                        "truncated": bool(payload.get("truncated"))}
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                text = str(exc).splitlines()[0][:600] or type(exc).__name__
                code = "collection_failed"
                if any(word in text for word in ("ERR_", "network", "连接", "timed out")):
                    code = "http_network_error"
                elif any(word in text for word in ("登录", "Cookie", "401")):
                    code = "login_required"
                elif any(word in text for word in ("403", "验证")):
                    code = "platform_verification_required"
                return {"account_id": account_id, "ok": False, "code": getattr(exc,"code",code), "error": text,
                        **({"recovery":exc.recovery} if getattr(exc,"recovery",None) else {})}
    rows = await asyncio.gather(*(collect_one(account) for account in accounts))
    failed = [{k:v for k,v in row.items() if k != "ok"} for row in rows if not row["ok"]]
    return {"success": len(rows)-len(failed), "failed": len(failed), "total": len(rows),
            "videos_updated": sum(row.get("videos_updated",0) for row in rows), "errors": failed,
            "login_states_synced": sum(bool(row.get("login_state_synced")) for row in rows),
            "truncated_accounts": sum(bool(row.get("truncated")) for row in rows),
            "source": "douyin_tiktok_api"}


def _douyin_collection_response(result: Dict[str, Any]) -> Dict[str, Any]:
    ok = result.get("success", 0) > 0
    error = None
    if not result.get("total"):
        error = "没有可采集的抖音账号，请先在账号管理添加并登录"
    elif not ok:
        error = (result.get("errors") or [{}])[0].get("error") or "所有抖音账号采集失败，保留上次缓存"
    return {"success": ok, "data": result, "error": error, "code": "no_accounts" if not result.get("total") else "ok" if ok else "collection_failed",
            "message": "部分账号采集失败" if ok and result.get("failed") else "抖音采集完成" if ok else "抖音采集失败；未更新的缓存不是本次结果"}


@_workspace_collection
async def _collect_channels_with_source(
    data_source: str,
    account_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """视频号采集的「双数据源」调度。

    - ``creator_center``：只走创作者后台（深度数据，含播放量）；登录失效明确报错，不静默降级。
    - ``tikhub``：只走 TikHub 公开接口（快，无播放量）。
    - ``auto``：先创作者后台；登录失效/接口不通时回退 TikHub，并在结果里标明实际用了哪条链路。
    """
    source = (data_source or "auto").strip().lower()
    if source not in ("creator_center", "tikhub", "auto"):
        raise HTTPException(
            status_code=400,
            detail=f"data_source 取值无效：{data_source}（可选 creator_center / tikhub / auto）",
        )

    if source == "tikhub":
        result = await _collect_via_repo_collector("channels", account_ids)
        result["data_source_used"] = "tikhub"
        return result

    from fastapi_app.services.channels_collector import (  # noqa: PLC0415
        collect_channels_creator_center,
        incremental_cutoff_ts,
    )
    from myUtils.cookie_manager import cookie_manager  # noqa: PLC0415

    accounts = cookie_manager.list_flat_accounts()
    targets = [a for a in accounts if a.get("platform") in ("channels", "tencent")]
    if account_ids:
        wanted = set(account_ids)
        targets = [a for a in targets if a.get("account_id") in wanted]
    if not targets:
        return {
            "total": 0, "success": 0, "failed": 0,
            "errors": [{"error": "没有可采集的视频号账号"}],
            "details": [], "data_source_used": "creator_center",
        }

    details: List[Dict[str, Any]] = []
    cc_ok = cc_failed = 0
    login_lost = False

    for account in targets:
        # 首次全量、之后只补最近半年：看该账号在 video_analytics 里是否已有数据。
        existing = 0
        try:
            from myUtils.analytics_db import get_analytics_videos  # noqa: PLC0415

            rows = get_analytics_videos(
                _analytics_db_path(), platform="channels",
                account_ids=[account["account_id"]], limit=1,
            ) or []
            existing = len(rows)
        except Exception:  # noqa: BLE001
            existing = 0
        cc = await collect_channels_creator_center(
            account_id=account["account_id"],
            headless=True,
            max_pages=None,   # 不限页数：一直翻到没有下一页
            since_ts=incremental_cutoff_ts() if existing else None,
        )
        if cc.get("login_required"):
            login_lost = True
        if cc.get("success"):
            saved = _persist_channels_videos(account["account_id"], cc.get("videos") or [])
            cc_ok += 1
            details.append({
                "account": account.get("name"),
                "account_id": account.get("account_id"),
                "platform": "channels",
                "success": True,
                "count": saved,
                "pages": cc.get("pages"),
                "with_play_count": cc.get("with_play_count"),
                "window": cc.get("window"),
                "stop_reason": cc.get("stop_reason"),
                "notes": cc.get("notes"),
                "source": "creator_center",
            })
        else:
            cc_failed += 1
            details.append({
                "account": account.get("name"),
                "account_id": account.get("account_id"),
                "platform": "channels",
                "success": False,
                "error": cc.get("error"),
                "login_required": bool(cc.get("login_required")),
                "final_url": cc.get("final_url"),
                "source": "creator_center",
            })

    used = "creator_center"
    fallback_errors: List[Dict[str, Any]] = []

    # auto：创作者后台全挂了才回退 TikHub；指定 creator_center 时不回退（避免让人误以为拿到了深度数据）
    if source == "auto" and cc_ok == 0:
        fallback = await _collect_via_repo_collector("channels", account_ids)
        used = "tikhub"
        fallback_errors = fallback.get("errors") or []
        if fallback.get("success"):
            # TikHub 成功：用它填计数，但保留创作者后台的失败原因，便于定位
            return {
                **fallback,
                "data_source_used": "tikhub",
                "creator_center_failed": details,
                "login_required": login_lost,
            }

    return {
        "total": len(targets),
        "success": cc_ok,
        "failed": cc_failed,
        "errors": [d for d in details if not d.get("success")] or fallback_errors,
        "details": details,
        "data_source_used": used,
        "login_required": login_lost,
    }


def _persist_channels_videos(account_id: str, videos: List[Dict[str, Any]]) -> int:
    """把创作者后台取到的作品写入 video_analytics（含播放量）。返回写入条数。"""
    if not videos:
        return 0
    from myUtils.video_collector import collector  # noqa: PLC0415

    saved = 0
    for video in videos:
        if not video.get("video_id"):
            continue
        collector.save_video_data(account_id, "channels", video)
        saved += 1
    return saved


@_workspace_collection
async def _collect_via_repo_collector(
    platform: str,
    account_ids: Optional[List[str]] = None,
    full: Optional[bool] = None,
) -> Dict[str, Any]:
    """复用仓库现成的采集管道（myUtils.video_collector.collect_all_accounts）。

    快手/小红书/视频号：TikHub 优先，失败自动回退到 Cookie/浏览器采集，
    并包含任务 ID 回写（数据回收）逻辑，最终写入 analytics 的 video_analytics 表。

    full: 是否全量。None（默认）= 首次全量、之后只补最近半年。
    """
    from myUtils.video_collector import collector  # noqa: PLC0415

    result = await collector.collect_all_accounts(
        account_ids=account_ids, platform_filter=platform, full=full)
    details = result.get("details") or []
    errors: List[Dict[str, Any]] = []
    for detail in details:
        if not detail.get("success"):
            errors.append(
                {
                    "account_id": detail.get("account_id"),
                    "account": detail.get("account"),
                    "platform": detail.get("platform"),
                    "error": detail.get("error") or "collection failed",
                }
            )
    return {
        "total": result.get("total", 0),
        "success": result.get("success", 0),
        "failed": result.get("failed", 0),
        "errors": errors,
        "details": details,
    }


@router.get("/", summary="获取分析数据", include_in_schema=True)
@router.get("", include_in_schema=False)
async def get_analytics(
    startDate: Optional[str] = Query(None, description="Start Date YYYY-MM-DD"),
    endDate: Optional[str] = Query(None, description="End Date YYYY-MM-DD"),
    platform: Optional[str] = Query(None, description="Legacy single platform"),
    platforms: Optional[List[str]] = Query(None, description="List of platforms"),
    accounts: Optional[List[str]] = Query(None, description="List of account IDs"),
    workspace_id: Optional[str] = Query(None),
    offset: int = Query(0, ge=0),
    videos_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=10000, description="Limit")
):
    """获取汇总、视频列表和图表数据"""
    if workspace_id is not None and workspace_id != settings.WORKSPACE_ID:
        raise HTTPException(status_code=409, detail="工作区已切换，请重新加载视频数据")
    try:
        # Support legacy single platform param by adding it to list if present
        if platform and platform != "all":
            if not platforms:
                platforms = []
            platforms.append(platform)

        # Build account_ids list from accounts param
        account_ids = accounts

        summary = None if videos_only else get_analytics_summary(_analytics_db_path(), startDate, endDate, platforms=platforms, account_ids=account_ids)
        videos = get_analytics_videos(_analytics_db_path(), startDate, endDate, limit, platforms=platforms, account_ids=account_ids, offset=offset)
        
        account_map = _account_lookup()
        for video in videos:
            account_id = str(video.get("accountId") or video.get("account_id") or "")
            account = account_map.get(account_id)
            if account:
                video["accountName"] = account.get("name") or ""
                video["accountAvatar"] = account.get("avatar") or ""
                video["accountId"] = account_id
                
        # Pass filters to chart data as well
        chart_data = None if videos_only else get_chart_data(_analytics_db_path(), startDate, endDate, platforms=platforms, account_ids=account_ids)
        
        return {
            "code": 200,
            "summary": summary,
            "videos": videos,
            "chartData": chart_data
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))



@router.get("/export", summary="导出分析数据")
async def export_analytics(
    startDate: Optional[str] = Query(None),
    endDate: Optional[str] = Query(None),
    platform: Optional[str] = Query(None, description="Legacy single platform"),
    platforms: Optional[List[str]] = Query(None, description="List of platforms"),
    accounts: Optional[List[str]] = Query(None, description="List of account IDs"),
    format: str = Query("csv", pattern="^(csv|excel)$", description="导出格式 csv 或 excel")
):
    """导出分析数据为 CSV（默认）或 Excel（若依赖存在）"""
    try:
        # Support legacy single platform param by adding it to list if present
        if platform and platform != "all":
            if not platforms:
                platforms = []
            platforms.append(platform)

        # Build account_ids list from accounts param
        account_ids = accounts

        videos = get_analytics_videos(
            _analytics_db_path(),
            startDate,
            endDate,
            limit=10000,
            platforms=platforms,
            account_ids=account_ids
        )
        if format == "excel":
            try:
                import openpyxl  # type: ignore
                from openpyxl.styles import Font, Alignment  # type: ignore
            except ImportError:
                format = "csv"

        if format == "csv":
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow([
                'ID', '视频ID', '标题', '平台', '视频链接',
                '发布日期', '播放量', '点赞量', '评论量', '收藏量', '最后更新'
            ])
            for video in videos:
                writer.writerow([
                    video.get('id'),
                    video.get('videoId'),
                    video.get('title'),
                    video.get('platform'),
                    video.get('videoUrl', ''),
                    video.get('publishDate'),
                    video.get('playCount', 0),
                    video.get('likeCount', 0),
                    video.get('commentCount', 0),
                    video.get('collectCount', 0),
                    video.get('lastUpdated')
                ])
            output.seek(0)
            return StreamingResponse(
                iter([output.getvalue()]),
                media_type="text/csv",
                headers={
                    "Content-Disposition": "attachment; filename=analytics_export.csv",
                    "Content-Type": "text/csv; charset=utf-8-sig"
                }
            )
        else:
            # Excel 导出
            import openpyxl  # type: ignore
            from openpyxl.styles import Font, Alignment  # type: ignore

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "视频数据"
            headers = [
                'ID', '视频ID', '标题', '平台', '视频链接',
                '发布日期', '播放量', '点赞量', '评论量', '收藏量', '最后更新'
            ]
            header_font = Font(bold=True)
            header_alignment = Alignment(horizontal='center', vertical='center')
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=1, column=col, value=header)
                cell.font = header_font
                cell.alignment = header_alignment
            for row_idx, video in enumerate(videos, 2):
                ws.cell(row=row_idx, column=1, value=video.get('id'))
                ws.cell(row=row_idx, column=2, value=video.get('videoId'))
                ws.cell(row=row_idx, column=3, value=video.get('title'))
                ws.cell(row=row_idx, column=4, value=video.get('platform'))
                ws.cell(row=row_idx, column=5, value=video.get('videoUrl', ''))
                ws.cell(row=row_idx, column=6, value=video.get('publishDate'))
                ws.cell(row=row_idx, column=7, value=video.get('playCount', 0))
                ws.cell(row=row_idx, column=8, value=video.get('likeCount', 0))
                ws.cell(row=row_idx, column=9, value=video.get('commentCount', 0))
                ws.cell(row=row_idx, column=10, value=video.get('collectCount', 0))
                ws.cell(row=row_idx, column=11, value=video.get('lastUpdated'))
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            return StreamingResponse(
                iter([output.getvalue()]),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=analytics_export.xlsx"}
            )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/video", summary="新增视频分析记录")
async def add_video_analytics(payload: dict):
    """新增视频分析记录"""
    try:
        video_id = insert_video_analytics(_analytics_db_path(), payload)
        return {"code": 200, "msg": "Success", "videoId": video_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/video/{video_id}", summary="更新视频分析数据")
async def update_video(video_id: int, payload: dict):
    """更新视频分析数据"""
    try:
        update_video_analytics(_analytics_db_path(), video_id, payload)
        return {"code": 200, "msg": "Updated successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _tikhub_client_or_400():
    """数据回收扩展（微博/公众号）无 TikHub key 时返回中文 400，而不是 500/静默跳过。"""
    from myUtils.tikhub_client import TIKHUB_NOT_CONFIGURED_MESSAGE, get_tikhub_client  # noqa: PLC0415

    client = get_tikhub_client()
    if not client:
        raise HTTPException(status_code=400, detail=TIKHUB_NOT_CONFIGURED_MESSAGE)
    return client


class WechatMpCollectPayload(BaseModel):
    username: Optional[str] = Field(
        None,
        description="可选：外部公众号 username（gh_ 开头 / 微信号）或文章链接；留空则直接采集当前工作区已登录的公众号/服务号",
    )
    account_ids: Optional[List[str]] = Field(
        None,
        description="可选：指定要采集的已绑定公众号账号 ID 列表",
    )
    mode: str = Field(
        "official",
        description="采集模式：official（默认，直接用已登录公众号 Cookie 采集 mp.weixin.qq.com，无需 TikHub）或 tikhub",
    )
    max_articles: int = Field(
        20,
        ge=1,
        le=50,
        description="最多采集文章数（默认 20）",
    )


@router.post("/collect/wechat_mp", summary="微信公众号文章数据采集（默认官方后台 Cookie 直采，无需 TikHub）")
async def collect_wechat_mp_analytics(payload: Optional[WechatMpCollectPayload] = Body(default=None)):
    """优先使用当前工作区已扫码登录的公众号/服务号 Cookie 直采 mp.weixin.qq.com 官方后台；
    仅在显式指定 mode='tikhub' 或传入未绑定的外部 username 时才回落 TikHub。
    """
    req = payload or WechatMpCollectPayload()
    target_username = (req.username or "").strip()
    mode = (req.mode or "official").strip().lower()

    if mode != "tikhub" and not target_username:
        from fastapi_app.services.creator_center_crawler import run_local_creator_crawl  # noqa: PLC0415

        crawl_res = await run_local_creator_crawl(
            platform="wechat",
            account_ids=req.account_ids,
        )
        if crawl_res.get("total_accounts", 0) == 0:
            raise HTTPException(
                status_code=400,
                detail="当前工作区尚未绑定公众号/服务号，请先前往「账号管理」扫码登录公众号后再采集",
            )
        if crawl_res.get("success_accounts", 0) == 0:
            errs = crawl_res.get("errors") or []
            first_err = errs[0].get("error") if errs and isinstance(errs[0], dict) else None
            raise HTTPException(
                status_code=400,
                detail=first_err or "公众号官方后台采集失败，请检查账号登录状态后重试",
            )
        total_works = sum(
            int(((item.get("receipt") or {}).get("works") or {}).get("total") or 0)
            for item in (crawl_res.get("results") or [])
        )
        return {
            "success": True,
            "data": {
                "mode": "official",
                "count": total_works,
                "total_accounts": crawl_res.get("total_accounts", 0),
                "success_accounts": crawl_res.get("success_accounts", 0),
                "failed_accounts": crawl_res.get("failed_accounts", 0),
                "results": crawl_res.get("results") or [],
                "errors": crawl_res.get("errors") or [],
            },
            "message": f"公众号官方后台采集完成（{crawl_res.get('success_accounts', 0)}/{crawl_res.get('total_accounts', 0)} 个账号），共同步 {total_works} 篇文章",
        }

    # 如果传入了 username 但正好对应当前工作区已绑定的公众号账号，同样优先走官方后台直采
    if mode != "tikhub" and target_username:
        from fastapi_app.services.creator_center_crawler import _list_platform_accounts, run_local_creator_crawl  # noqa: PLC0415

        matched = [
            str(acc.get("account_id") or acc.get("id") or "")
            for acc in _list_platform_accounts("wechat")
            if target_username.lower()
            in {
                str(acc.get("user_id") or "").strip().lower(),
                str(acc.get("account_id") or "").strip().lower(),
                str(acc.get("id") or "").strip().lower(),
                str(acc.get("name") or "").strip().lower(),
            }
        ]
        if matched:
            crawl_res = await run_local_creator_crawl(platform="wechat", account_ids=matched)
            if crawl_res.get("success_accounts", 0) > 0:
                total_works = sum(
                    int(((item.get("receipt") or {}).get("works") or {}).get("total") or 0)
                    for item in (crawl_res.get("results") or [])
                )
                return {
                    "success": True,
                    "data": {
                        "mode": "official",
                        "username": target_username,
                        "count": total_works,
                        "results": crawl_res.get("results") or [],
                        "errors": crawl_res.get("errors") or [],
                    },
                    "message": f"公众号官方后台采集完成，共同步 {total_works} 篇文章",
                }

    _tikhub_client_or_400()
    from myUtils.video_collector import collector  # noqa: PLC0415

    result = await collector.collect_wechat_mp_articles(target_username, req.max_articles)
    if not result.get("success"):
        raise HTTPException(
            status_code=400,
            detail=result.get("error") or "微信公众号数据采集失败",
        )
    return {
        "success": True,
        "data": {
            "mode": "tikhub",
            "username": result.get("username") or target_username,
            "profile": result.get("profile") or {},
            "count": result.get("count", 0),
            "errors": result.get("errors") or [],
            "articles": result.get("articles") or [],
        },
        "message": f"微信公众号数据回收完成，共 {result.get('count', 0)} 篇",
    }


@router.post("/collect/{platform}", summary="Platform-specific analytics collection (Bilibili ready)")
async def collect_platform(platform: str, payload: Optional[CollectPayload] = Body(default=None)):
    platform = (platform or "").lower()
    account_ids = payload.account_ids if payload else None

    if platform == "bilibili":
        result = await _collect_bilibili_accounts(account_ids=account_ids)
        return {"success": True, "data": result, "message": "Bilibili collection completed"}
    if platform == "douyin":
        result = await _collect_douyin_tiktok_accounts(account_ids=account_ids)
        return _douyin_collection_response(result)
    if platform == "xiaohongshu":
        result = await _collect_via_repo_collector("xiaohongshu", account_ids)
        return {"success": True, "data": result, "message": "Xiaohongshu collection completed"}
    if platform == "kuaishou":
        result = await _collect_via_repo_collector("kuaishou", account_ids)
        return {"success": True, "data": result, "message": "Kuaishou collection completed"}
    if platform == "channels" or platform == "tencent":
        data_source = (payload.data_source if payload else None) or "auto"
        result = await _collect_channels_with_source(data_source, account_ids)
        return {"success": True, "data": result, "message": "Channels collection completed"}
    if platform == "tiktok":
        result = await _collect_via_repo_collector("tiktok", account_ids)
        return {"success": True, "data": result, "message": "TikTok collection completed"}
    if platform == "youtube":
        result = await _collect_via_repo_collector("youtube", account_ids)
        return {"success": True, "data": result, "message": "YouTube collection completed"}
    if platform in ("wechat", "wechat_mp"):
        from fastapi_app.services.creator_center_crawler import run_local_creator_crawl  # noqa: PLC0415

        result = await run_local_creator_crawl(platform="wechat", account_ids=account_ids)
        return {"success": True, "data": result, "message": "WeChat MP collection completed"}
    if platform == "weibo":
        # 微博只在 TikHub 做数据回收（无浏览器回退）；无 key 明确中文 400
        _tikhub_client_or_400()
        result = await _collect_via_repo_collector("weibo", account_ids)
        return {"success": True, "data": result, "message": "Weibo collection completed"}

    raise HTTPException(status_code=501, detail="Not implemented")


class DouyinTiktokCollectPayload(BaseModel):
    account_ids: Optional[List[str]] = Field(None, description="Douyin account IDs")
    sec_user_ids: Optional[Dict[str, str]] = Field(None, description="Map of account_id to sec_user_id")
    max_pages: Optional[int] = Field(None, ge=1, le=50, description="不传即全量抓取；传入则限制最多 50 页")
    page_size: int = Field(50, ge=1, le=50)


@router.post("/douyin-tiktok/collect", summary="Collect Douyin data via douyin_tiktok_api with per-account cookies")
async def collect_douyin_tiktok(payload: DouyinTiktokCollectPayload):
    result = await _collect_douyin_tiktok_accounts(
        account_ids=payload.account_ids,
        sec_user_ids=payload.sec_user_ids,
        max_pages=payload.max_pages,
        page_size=payload.page_size,
    )
    return _douyin_collection_response(result)


class DouyinSecUidResolvePayload(BaseModel):
    account_ids: Optional[List[str]] = Field(None, description="Douyin account IDs")


@router.post("/douyin-tiktok/resolve-sec-uid", summary="Resolve Douyin sec_uid for accounts")
async def resolve_douyin_sec_uid(payload: DouyinSecUidResolvePayload):
    accounts = [
        acc for acc in cookie_manager.list_flat_accounts()
        if acc.get("platform") == "douyin"
    ]
    if payload.account_ids:
        accounts = [acc for acc in accounts if acc.get("account_id") in set(payload.account_ids)]

    resolved: Dict[str, Any] = {}
    failed: Dict[str, str] = {}

    for account in accounts:
        cookie_data = _read_cookie_file_for_account(account)
        sec_uid = _extract_sec_uid_from_cookie(cookie_data) or await _resolve_douyin_sec_uid(account, cookie_data)
        if sec_uid:
            _persist_douyin_sec_uid(account, sec_uid)
            resolved[str(account.get("account_id"))] = sec_uid
        else:
            failed[str(account.get("account_id"))] = "resolve_failed"

    return {"success": True, "data": {"resolved": resolved, "failed": failed}}


class DouyinIdToSecUidPayload(BaseModel):
    """抖音 ID 转 sec_uid 请求体"""
    user_ids: List[str] = Field(..., description="抖音号列表（数字ID）")
    cookie_header: Optional[str] = Field(None, description="可选的 Cookie 字符串")
    use_playwright: bool = Field(False, description="是否使用 Playwright 降级方案（较慢但更稳定）")


@router.post("/douyin/id-to-secuid", summary="抖音 ID 转 sec_uid", tags=["抖音工具"])
async def douyin_id_to_secuid(payload: DouyinIdToSecUidPayload):
    """
    通过抖音号（数字ID）批量查询 sec_uid
    
    支持三层降级策略：
    1. 搜索接口（最快，需要 a_bogus 签名）
    2. Playwright 模拟搜索（可选，较慢但稳定）
    3. 访问用户主页（降级方案）
    
    示例请求：
    ```json
    {
        "user_ids": ["12188823", "987654321"],
        "cookie_header": "可选的cookie字符串",
        "use_playwright": false
    }
    ```
    """
    resolved: Dict[str, str] = {}
    failed: Dict[str, str] = {}
    
    for user_id in payload.user_ids:
        try:
            resolver = _get_douyin_sec_uid_resolver()
            sec_uid = await resolver(
                user_id=user_id,
                cookie_header=payload.cookie_header,
                use_playwright=payload.use_playwright
            )
            
            if sec_uid:
                resolved[user_id] = sec_uid
            else:
                failed[user_id] = "resolve_failed"
                
        except Exception as e:
            failed[user_id] = str(e)
    
    return {
        "success": len(failed) == 0,
        "data": {
            "resolved": resolved,
            "failed": failed,
            "total": len(payload.user_ids),
            "success_count": len(resolved),
            "failed_count": len(failed)
        }
    }


@router.get("/douyin/id-to-secuid/{user_id}", summary="单个抖音 ID 转 sec_uid", tags=["抖音工具"])
async def douyin_single_id_to_secuid(
    user_id: str,
    cookie: Optional[str] = Query(None, description="可选的 Cookie 字符串"),
    use_playwright: bool = Query(False, description="是否使用 Playwright")
):
    """
    通过抖音号（数字ID）查询单个 sec_uid
    
    示例：
    GET /api/v1/analytics/douyin/id-to-secuid/12188823
    """
    try:
        resolver = _get_douyin_sec_uid_resolver()
        sec_uid = await resolver(
            user_id=user_id,
            cookie_header=cookie,
            use_playwright=use_playwright
        )
        
        if sec_uid:
            return {
                "success": True,
                "data": {
                    "user_id": user_id,
                    "sec_uid": sec_uid
                }
            }
        else:
            raise HTTPException(status_code=404, detail=f"无法解析用户 ID: {user_id}")
            
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── 抓取数据删除 / 重新抓取 ──────────────────────────────────────────


class VideoDeletePayload(BaseModel):
    """按条件删除已抓取的视频数据（任选其一或组合，全空则拒绝）"""
    ids: Optional[List[int]] = Field(None, description="video_analytics 主键 id 列表")
    platform: Optional[str] = Field(None, description="平台，如 douyin/bilibili")
    video_ids: Optional[List[str]] = Field(None, description="平台视频 id 列表（与 platform 组合）")
    account_id: Optional[str] = Field(None, description="仅删该账号的数据")
    before_date: Optional[str] = Field(None, description="仅删采集时间早于此日期的数据（YYYY-MM-DD）")
    after_date: Optional[str] = Field(None, description="仅删采集时间晚于此日期的数据（YYYY-MM-DD）")


@router.delete("/videos", summary="删除已抓取的视频数据（单条/批量/按条件）")
async def delete_videos(payload: VideoDeletePayload):
    """删除 video_analytics 记录并连带清理 analytics_history 趋势快照。

    不删视频文件本身（文件管理走 /files 接口）；全空条件返回 400 防误删。
    """
    if not any([payload.ids, payload.platform, payload.video_ids, payload.account_id,
                payload.before_date, payload.after_date]):
        raise HTTPException(status_code=400, detail="至少提供一个删除条件（ids/platform/video_ids/account_id/日期范围）")
    try:
        result = await asyncio.to_thread(
            delete_video_analytics,
            _analytics_db_path(),
            ids=payload.ids,
            platform=payload.platform,
            video_ids=payload.video_ids,
            account_id=payload.account_id,
            before_date=payload.before_date,
            after_date=payload.after_date,
        )
        return {
            "success": True,
            "data": result,
            "message": f"已删除 {result['videos']} 条视频数据（含 {result['history']} 条历史快照）",
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"删除失败: {exc}")


class VideoRecrawlPayload(BaseModel):
    """重新抓取指定平台的视频数据（复用现有采集链路）"""
    platform: str = Field(..., description="平台：douyin/bilibili/kuaishou/xiaohongshu/channels/tiktok/youtube/weibo")
    account_ids: Optional[List[str]] = Field(None, description="限定账号；不填则该平台全部账号")
    workspace_id: Optional[str] = None
    full: bool = Field(
        True,
        description="是否全量重扫全部历史。默认 True（手动重抓就是要把历史补齐）；"
                    "定时增量请传 false，只补最近半年。",
    )


@router.post("/videos/recrawl", summary="重新抓取视频数据（异步，立即返回任务号）")
async def recrawl_videos(payload: VideoRecrawlPayload):
    """后台异步执行采集，逐批落库；前端轮询 /videos/recrawl/status/{job_id} 看进度。

    B站已解除页数上限全量抓取；每页落库后立即可查（渐进呈现）。
    """
    if payload.workspace_id is not None and payload.workspace_id != settings.WORKSPACE_ID:
        raise HTTPException(status_code=409, detail="工作区已切换，请重新发起采集")
    platform = (payload.platform or "").lower()
    if platform not in {"douyin", "bilibili", "kuaishou", "xiaohongshu", "channels", "tiktok", "youtube", "weibo"}:
        raise HTTPException(status_code=400, detail=f"不支持的平台: {payload.platform}")

    if any(job["platform"] == platform and job["status"] == "running" for job in _recrawl_jobs.values()):
        raise HTTPException(status_code=409, detail="该工作区已有同平台采集任务正在运行")
    job_id = f"recrawl_{platform}_{int(datetime.utcnow().timestamp()*1000)}"
    _recrawl_jobs[job_id] = {"status": "running", "platform": platform, "started_at": datetime.utcnow().isoformat(), "result": None}
    task = asyncio.create_task(_run_recrawl_job(job_id, platform, payload.account_ids, _analytics_db_path(), full=payload.full))
    _recrawl_tasks[job_id] = task
    return {"success": True, "data": {"job_id": job_id, "platform": platform}, "message": f"{platform} 重新抓取已启动"}


@router.get("/videos/recrawl/status/{job_id}", summary="查询重新抓取任务进度")
async def recrawl_status(job_id: str):
    job = _recrawl_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    return {"success": True, "data": job}


# 后台重抓任务登记（进程内生命周期，重启即清空——任务本身是幂等采集，重启重发即可）
_recrawl_jobs: Dict[str, Dict[str, Any]] = {}
_recrawl_tasks: Dict[str, "asyncio.Task[None]"] = {}


async def _run_recrawl_job(job_id: str, platform: str, account_ids: Optional[List[str]], db_path: Optional[Path] = None, full: Optional[bool] = None) -> None:
    job = _recrawl_jobs[job_id]
    token = _pinned_db_path.set(db_path or _analytics_db_path())
    try:
        if platform == "bilibili":
            result = await _collect_bilibili_accounts(account_ids=account_ids)
        elif platform == "douyin":
            result = await _collect_douyin_tiktok_accounts(account_ids=account_ids, max_pages=None)
        else:
            result = await _collect_via_repo_collector(platform, account_ids, full=full)
        job["status"] = "partial" if result.get("failed") else "done"
        job["finished_at"] = datetime.utcnow().isoformat()
        job["result"] = result
    except asyncio.CancelledError:
        job["status"] = "cancelled"
        raise
    except Exception as exc:  # noqa: BLE001
        job["status"] = "failed"
        job["finished_at"] = datetime.utcnow().isoformat()
        job["result"] = {"error": str(exc)}
    finally:
        _pinned_db_path.reset(token)
        _recrawl_tasks.pop(job_id, None)


