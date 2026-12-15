from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import httpx
from sqlalchemy import text

from fastapi_app.core.config import settings
from fastapi_app.db.runtime import mysql_enabled, sa_connection

# TikHub 端点配置：由 scripts/update_tikhub_api.py 从官网 OpenAPI 自动生成。
# 当官方升级接口（v4/v5/v6…）后，运行该脚本即可自动更新，无需手改代码。
_TIKHUB_ENDPOINTS_FILE = Path(__file__).resolve().parent / "tikhub_endpoints.json"

# 未配置 TikHub API Key 时的统一中文提示（spec §2：缺 key 统一提示）
TIKHUB_NOT_CONFIGURED_MESSAGE = "TikHub API Key 未配置，请在 系统设置 → TikHub 数据接口 配置后重试"

# 公众号文章互动指标（spec §4.1 字段映射）
MP_METRIC_KEYS = ("read_num", "like_count", "comment_count", "share_count", "collect_count")

# 视频号 finder username 的官方正则：TikHub wechat_channels/v2 系列接口全部按此校验入参。
# 账号表里存的 `user_id` 是对外可见的 `sph…` 短号，不是 username，直接透传会 422。
CHANNELS_FINDER_RE = re.compile(r"^v2_[0-9a-fA-F]+@finder$")

# 内置默认端点（兜底）：若配置文件缺失或语义键未匹配，则回退到这些路径。
# 注意：这些默认值会随官方 API 演进而过期，请优先使用 update_tikhub_api.py 生成的配置。
DEFAULT_ENDPOINTS: Dict[str, Dict[str, Any]] = {
    "kuaishou_user_posts": {"path": "/api/v1/kuaishou/app/fetch_user_post_v2", "method": "GET", "params": {"user_id": "user_id", "pcursor": "pcursor"}},
    "kuaishou_user_info": {"path": "/api/v1/kuaishou/web/fetch_user_info", "method": "GET", "params": {"user_id": "user_id"}},
    "kuaishou_one_video": {"path": "/api/v1/kuaishou/web/fetch_one_video", "method": "GET", "params": {"share_text": "share_text"}},
    "kuaishou_one_video_by_url": {"path": "/api/v1/kuaishou/web/fetch_one_video_by_url", "method": "GET", "params": {"url": "url"}},
    "kuaishou_hot_list": {"path": "/api/v1/kuaishou/web/fetch_kuaishou_hot_list_v1", "method": "GET", "params": {}},
    "xhs_user_notes": {"path": "/api/v1/xiaohongshu/app_v2/get_user_posted_notes", "method": "GET", "params": {"user_id": "user_id", "cursor": "cursor"}},
    "xhs_user_info": {"path": "/api/v1/xiaohongshu/web_v3/fetch_user_info", "method": "GET", "params": {"user_id": "user_id"}},
    "xhs_note_id_and_xsec_token": {"path": "/api/v1/xiaohongshu/web/get_note_id_and_xsec_token", "method": "GET", "params": {"url": "url"}},
    "channels_channel_id_to_username": {"path": "/api/v1/wechat_channels/v2/fetch_channel_id_to_username", "method": "POST", "params": {"channel_id": "channel_id", "raw": "raw"}},
    "channels_user_videos": {"path": "/api/v1/wechat_channels/v2/fetch_user_videos", "method": "POST", "params": {"username": "username", "last_buffer": "last_buffer", "raw": "raw"}},
    "channels_channel_info": {"path": "/api/v1/wechat_channels/v2/fetch_channel_info", "method": "POST", "params": {"username": "username"}},
    "channels_video_detail": {"path": "/api/v1/wechat_channels/v2/fetch_video_detail", "method": "POST", "params": {"object_id": "object_id", "export_id": "export_id"}},
    "wechat_channels_user_profile": {"path": "/api/v1/wechat_channels/v2/fetch_user_profile", "method": "POST", "params": {"username": "username", "raw": "raw"}},
    "weibo_user_info": {"path": "/api/v1/weibo/web_v2/fetch_user_info", "method": "GET", "params": {"uid": "uid", "custom": "custom"}},
    "weibo_user_posts": {"path": "/api/v1/weibo/web_v2/fetch_user_posts", "method": "GET", "params": {"uid": "uid", "page": "page", "feature": "feature", "since_id": "since_id"}},
    "weibo_user_videos": {"path": "/api/v1/weibo/web_v2/fetch_user_video_list", "method": "GET", "params": {"uid": "uid", "cursor": "cursor"}},
    "wechat_mp_account_profile": {"path": "/api/v1/wechat_mp/v2/fetch_account_profile", "method": "POST", "params": {"username": "username", "raw": "raw"}},
    "wechat_mp_account_articles": {"path": "/api/v1/wechat_mp/v2/fetch_account_articles", "method": "POST", "params": {"username": "username", "offset": "offset", "raw": "raw"}},
    "wechat_mp_article_detail": {"path": "/api/v1/wechat_mp/v2/fetch_article_detail_h5", "method": "POST", "params": {"url": "url", "raw": "raw"}},
    "wechat_mp_article_stats": {"path": "/api/v1/wechat_mp/v2/fetch_article_stats", "method": "POST", "params": {"url": "url", "raw": "raw"}},
    "tiktok_user_profile": {"path": "/api/v1/tiktok/web/fetch_user_profile", "method": "GET", "params": {"secUid": "secUid", "unique_id": "uniqueId"}},
    "tiktok_user_posts": {"path": "/api/v1/tiktok/web/fetch_user_post", "method": "GET", "params": {"secUid": "secUid", "cursor": "cursor", "count": "count", "cover_format": "coverFormat"}},
    "youtube_channel_id": {"path": "/api/v1/youtube/web/get_channel_id", "method": "GET", "params": {"channel_name": "channel_name"}},
    "youtube_channel_id_v2": {"path": "/api/v1/youtube/web/get_channel_id_v2", "method": "GET", "params": {"channel_url": "channel_url"}},
    "youtube_channel_info": {"path": "/api/v1/youtube/web/get_channel_info", "method": "GET", "params": {"channel_id": "channel_id"}},
    "youtube_channel_videos": {"path": "/api/v1/youtube/web/get_channel_videos_v2", "method": "GET", "params": {"channel_id": "channel_id", "next_token": "nextToken", "sort_by": "sortBy", "content_type": "contentType"}},
    "health_check": {"path": "/api/v1/health/check", "method": "GET", "params": {}},
    "tikhub_user_info": {"path": "/api/v1/tikhub/user/get_user_info", "method": "GET", "params": {}},
}


def _load_endpoint_config() -> Dict[str, Dict[str, Any]]:
    """加载 update_tikhub_api.py 生成的端点配置；缺失时回退到内置默认值。"""
    try:
        if _TIKHUB_ENDPOINTS_FILE.exists():
            raw = json.loads(_TIKHUB_ENDPOINTS_FILE.read_text(encoding="utf-8"))
            endpoints = raw.get("endpoints") or {}
            merged = dict(DEFAULT_ENDPOINTS)
            for key, entry in endpoints.items():
                if isinstance(entry, dict) and entry.get("path"):
                    merged[key] = entry
            return merged
    except Exception:
        pass
    return dict(DEFAULT_ENDPOINTS)


# 模块级缓存：进程内只解析一次；通过 _reload_endpoint_config() 可强制刷新（供 CLI 热更新使用）。
_ENDPOINT_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _reload_endpoint_config() -> Dict[str, Dict[str, Any]]:
    global _ENDPOINT_CACHE
    _ENDPOINT_CACHE = _load_endpoint_config()
    return _ENDPOINT_CACHE


def _get_endpoint_config() -> Dict[str, Dict[str, Any]]:
    global _ENDPOINT_CACHE
    if _ENDPOINT_CACHE is None:
        _ENDPOINT_CACHE = _load_endpoint_config()
    return _ENDPOINT_CACHE


@dataclass(frozen=True)
class TikHubConfig:
    api_key: str
    base_url: str
    is_active: bool = True


def _normalize_base_url(value: str) -> str:
    base = (value or "").strip()
    if not base:
        return "https://api.tikhub.io"
    if not base.startswith("http://") and not base.startswith("https://"):
        base = f"https://{base}"
    return base.rstrip("/")


def load_tikhub_config() -> Optional[TikHubConfig]:
    api_key = (os.getenv("TIKHUB_API_KEY") or "").strip()
    base_url = _normalize_base_url(os.getenv("TIKHUB_BASE_URL") or "https://api.tikhub.io")

    try:
        row: Optional[Dict[str, Any]] = None
        if mysql_enabled():
            with sa_connection() as conn:
                row = conn.execute(
                    text("SELECT * FROM ai_model_configs WHERE service_type = :t"),
                    {"t": "tikhub"},
                ).mappings().first()
                row = dict(row) if row else None
        else:
            import sqlite3

            conn = sqlite3.connect(settings.DATABASE_PATH)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM ai_model_configs WHERE service_type = ?", ("tikhub",))
            fetched = cursor.fetchone()
            conn.close()
            row = dict(fetched) if fetched else None

        if row:
            api_key = (row.get("api_key") or api_key).strip()
            base_url = _normalize_base_url(row.get("base_url") or base_url)
            is_active = bool(row.get("is_active", 1))
            if api_key:
                return TikHubConfig(api_key=api_key, base_url=base_url, is_active=is_active)
    except Exception:
        if api_key:
            return TikHubConfig(api_key=api_key, base_url=base_url, is_active=True)
        return None

    if api_key:
        return TikHubConfig(api_key=api_key, base_url=base_url, is_active=True)
    return None


def get_tikhub_client() -> Optional["TikHubClient"]:
    config = load_tikhub_config()
    if not config or not config.api_key or not config.is_active:
        return None
    return TikHubClient(api_key=config.api_key, base_url=config.base_url)


def _choose(*values: Any) -> Optional[Any]:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _to_int(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        digits = re.sub(r"[^\d]", "", value)
        return int(digits) if digits else 0
    return 0


def _normalize_timestamp(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            try:
                return _normalize_timestamp(int(text))
            except Exception:
                return text
        return text
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts = ts / 1000.0
        elif ts > 1e10:
            ts = ts / 1000.0
        try:
            return datetime.fromtimestamp(ts).isoformat()
        except Exception:
            return str(value)
    return str(value)


def _ts_older_than(value: Optional[str], since_ts: Optional[int]) -> bool:
    """publish_time 字符串是否早于窗口起点。取不到时间时返回 False（保留）。"""
    if not since_ts or not value:
        return False
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return False
    try:
        return parsed.timestamp() < since_ts
    except (OSError, OverflowError):
        return False


def _extract_url(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("url", "url_default", "url_default2", "url_default3"):
            if key in value and value.get(key):
                return value.get(key)
        for key in ("url_list", "urlList", "urls"):
            urls = value.get(key)
            if isinstance(urls, list) and urls:
                first = urls[0]
                if isinstance(first, str):
                    return first
    return None


# ── 数据回收新增数据源（微博 / 微信公众号 / 视频号 profile）的容错解析辅助 ──
# 真实 TikHub 响应结构不完全稳定，这些 helper 只做「尽量取到、取不到不炸」。


def _payload_data(payload: Any) -> Any:
    """兼容 TikHub 信封 `{code, message, data}` 与裸数据对象/列表两种形态。"""
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, (dict, list)) and data:
            return data
        return payload
    return payload


def _find_first_list(data: Any, keys: Iterable[str], max_depth: int = 3) -> List[Any]:
    """在嵌套 dict 中按优先键名查找第一个非空列表；兼容 data.content / data.data 再包一层。"""
    if isinstance(data, list):
        return data
    if not isinstance(data, dict) or max_depth <= 0:
        return []
    for key in keys:
        candidate = data.get(key)
        if isinstance(candidate, list) and candidate:
            return candidate
    for key in keys:
        candidate = data.get(key)
        if isinstance(candidate, dict):
            found = _find_first_list(candidate, keys, max_depth - 1)
            if found:
                return found
    # 键名未知时兜底：任意非空 list（常见于 data.content / data.data）
    for value in data.values():
        if isinstance(value, list) and value:
            return value
    for value in data.values():
        if isinstance(value, dict):
            found = _find_first_list(value, keys, max_depth - 1)
            if found:
                return found
    return []


def _strip_html(value: Any) -> str:
    """微博/公众号文本字段常带 HTML 标签，统一去标签。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return re.sub(r"<[^>]+>", "", value).strip()


def _extract_media_url(value: Any) -> Optional[str]:
    """从字符串 / 列表 / 图片多尺寸 dict（largest/bmiddle/thumbnail…）中取封面 URL。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _extract_media_url(item)
            if found:
                return found
        return None
    if isinstance(value, dict):
        for key in (
            "largest",
            "bmiddle",
            "thumbnail",
            "url",
            "url_default",
            "url_default2",
            "page_pic",
            "cover",
            "cover_url",
            "coverUrl",
        ):
            if value.get(key):
                found = _extract_media_url(value[key])
                if found:
                    return found
        for key in ("url_list", "urlList", "urls"):
            found = _extract_media_url(value.get(key))
            if found:
                return found
        # pic_infos 形如 {pic_id: {largest: {url: ...}}}：兜底递归任意子 dict
        for nested in value.values():
            found = _extract_media_url(nested)
            if found:
                return found
    return None


def _extract_mp_metrics(source: Any) -> Dict[str, int]:
    """从公众号文章/统计对象中提取互动指标，缺失给 0。"""
    if not isinstance(source, dict):
        return {}
    metrics: Dict[str, int] = {}
    for out_key, aliases in (
        ("read_num", ("read_num", "readNum", "read_count")),
        ("like_count", ("like_count", "likeNum", "like_num", "old_like_count")),
        ("comment_count", ("comment_count", "commentNum", "comment_num")),
        ("share_count", ("share_count", "shareNum", "share_num")),
        ("collect_count", ("collect_count", "collectNum", "collect_num", "star_num")),
    ):
        for alias in aliases:
            if alias in source and source.get(alias) is not None:
                metrics[out_key] = _to_int(source.get(alias))
                break
    return metrics


def _find_nested_dict(data: Any, keys: Iterable[str], max_depth: int = 2) -> Dict[str, Any]:
    """在 dict / list 中按优先键名找第一个 dict（用于 user/profile/content 等容器字段）。"""
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                return item
        return {}
    if not isinstance(data, dict) or max_depth <= 0:
        return {}
    for key in keys:
        candidate = data.get(key)
        if isinstance(candidate, dict) and candidate:
            return candidate
    for key in keys:
        candidate = data.get(key)
        if isinstance(candidate, dict):
            found = _find_nested_dict(candidate, keys, max_depth - 1)
            if found:
                return found
    for value in data.values():
        if isinstance(value, dict):
            found = _find_nested_dict(value, keys, max_depth - 1)
            if found:
                return found
    return {}


def _find_username_in_raw_search(data: Any, max_nodes: int = 4000) -> Optional[str]:
    """raw=true 的短号搜索结果兜底：按宽度优先找第一个 `@finder` 形式的 userName。

    官方路径：`data.data[N].items[M].jumpInfo.userName` / `.noticeParam.finderUsername`，
    也兼容 subBoxes[].items[]；用迭代而非递归，避免异常响应导致栈过深。
    """
    queue: List[Any] = [data]
    visited = 0
    while queue and visited < max_nodes:
        node = queue.pop(0)
        visited += 1
        if isinstance(node, list):
            queue.extend(node[:50])
            continue
        if not isinstance(node, dict):
            continue
        for key in ("userName", "username", "finderUsername"):
            value = node.get(key)
            if isinstance(value, str) and CHANNELS_FINDER_RE.match(value.strip()):
                return value.strip()
        for key in ("jumpInfo", "noticeParam", "items", "subBoxes"):
            value = node.get(key)
            if isinstance(value, (dict, list)):
                queue.append(value)
    return None


class TikHubClient:
    def __init__(self, api_key: str, base_url: str) -> None:
        self.api_key = api_key.strip()
        self.base_url = _normalize_base_url(base_url)
        self.api_root = f"{self.base_url}/api/v1"
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self) -> "TikHubClient":
        if not self._client:
            self._client = httpx.AsyncClient(timeout=60.0)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _endpoint(self, key: str) -> Dict[str, Any]:
        """按语义键取端点（路径/方法/参数映射），配置缺失时回退默认值。"""
        config = _get_endpoint_config()
        return config.get(key) or DEFAULT_ENDPOINTS.get(key) or {"path": "", "method": "GET", "params": {}}

    def _ensure_client(self) -> httpx.AsyncClient:
        if not self._client:
            self._client = httpx.AsyncClient(timeout=60.0)
        return self._client

    async def _request(self, key: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """按语义键 + 语义参数发起请求，自动处理 query 参数与 JSON body。"""
        ep = self._endpoint(key)
        path = ep.get("path") or ""
        if not path:
            raise ValueError(f"TikHub endpoint not configured: {key}")
        # 配置文件里的路径自带 /api/v1 前缀，api_root 已包含，需去掉避免重复
        if path.lower().startswith("/api/v1"):
            path = path[len("/api/v1"):]
        method = (ep.get("method") or "GET").upper()
        param_map = ep.get("params") or {}

        # 将语义参数名映射为官方实际参数名，并剔除 None/空值
        final: Dict[str, Any] = {}
        for semantic, value in params.items():
            if value is None or value == "":
                continue
            actual = param_map.get(semantic, semantic)
            final[actual] = value

        client = self._ensure_client()
        headers = {"Authorization": f"Bearer {self.api_key}", "User-Agent": "Prism/1.0"}
        url = f"{self.api_root}{path}"
        if method == "POST":
            resp = await client.post(url, json=final, headers=headers)
        else:
            resp = await client.get(url, params=final, headers=headers)
        resp.raise_for_status()
        return resp.json()

    async def request_path(
        self,
        path: str,
        method: str = "GET",
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """按官方原始路径调用 TikHub 接口（供配置化 / 动态端点使用）。

        与 ``_request()`` 的区别：不经过 ``tikhub_endpoints.json`` 的语义键映射，
        直接使用 ``/api/v1/...`` 原始路径。适用于官方数据中台这类按平台目录批量
        接入、且路径已经调研确认的场景；调用方需按官方文档原样传参数名。

        Args:
            path: 官方路径，可带或不带 ``/api/v1`` 前缀。
            method: GET / POST。
            params: query 参数（GET；POST 时作为 query 一并传递）。
            json_body: JSON body（POST）。
        """
        clean = (path or "").strip()
        if not clean:
            raise ValueError("TikHub path must not be empty")
        if clean.lower().startswith("/api/v1"):
            clean = clean[len("/api/v1"):]
        if not clean.startswith("/"):
            clean = "/" + clean
        url = f"{self.api_root}{clean}"
        client = self._ensure_client()
        headers = {"Authorization": f"Bearer {self.api_key}", "User-Agent": "Prism/1.0"}
        method = (method or "GET").upper()
        if method == "POST":
            resp = await client.post(url, json=json_body or {}, params=params or None, headers=headers)
        else:
            resp = await client.get(url, params=params or None, headers=headers)
        resp.raise_for_status()
        return resp.json()

    async def fetch_kuaishou_user_posts(self, user_id: str, pcursor: Optional[str] = None) -> Dict[str, Any]:
        return await self._request("kuaishou_user_posts", {"user_id": user_id, "pcursor": pcursor})

    async def fetch_kuaishou_user_info(self, user_id: str) -> Dict[str, Any]:
        return await self._request("kuaishou_user_info", {"user_id": user_id})

    async def fetch_kuaishou_video_by_share_text(self, share_text: str) -> Dict[str, Any]:
        return await self._request("kuaishou_one_video", {"share_text": share_text})

    async def fetch_kuaishou_video_by_url(self, url: str) -> Dict[str, Any]:
        return await self._request("kuaishou_one_video_by_url", {"url": url})

    async def fetch_kuaishou_hot_list(self) -> Dict[str, Any]:
        return await self._request("kuaishou_hot_list", {})

    async def fetch_xiaohongshu_home_notes(self, user_id: str, cursor: Optional[str] = None) -> Dict[str, Any]:
        return await self._request("xhs_user_notes", {"user_id": user_id, "cursor": cursor})

    async def fetch_xiaohongshu_user_info(self, user_id: str) -> Dict[str, Any]:
        return await self._request("xhs_user_info", {"user_id": user_id})

    async def fetch_xiaohongshu_user_notes_v2(
        self,
        user_id: str,
        last_cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self.fetch_xiaohongshu_home_notes(user_id=user_id, cursor=last_cursor)

    async def fetch_xiaohongshu_note_id_and_xsec_token(self, url: str) -> Dict[str, Any]:
        return await self._request("xhs_note_id_and_xsec_token", {"url": url})

    async def fetch_channels_home(self, username: str, last_buffer: Optional[str] = None) -> Dict[str, Any]:
        """视频号作品列表（raw=false 精简结构：data.videos[] / data.last_buffer / data.up_continue）。"""
        return await self._request(
            "channels_user_videos",
            {"username": username, "last_buffer": last_buffer, "raw": False},
        )

    async def fetch_channels_channel_id_to_username(self, channel_id: str) -> Dict[str, Any]:
        """把视频号公开短号（sph…）解析成 finder username（v2_…@finder）。

        官方契约：POST {channel_id, raw}；raw=false 返回 {username, nickname, desc}。
        该接口响应较慢（官方建议 timeout ≥ 30s），本客户端 httpx 超时为 60s。
        """
        return await self._request(
            "channels_channel_id_to_username",
            {"channel_id": channel_id, "raw": False},
        )

    def parse_channels_username(self, payload: Dict[str, Any]) -> Optional[str]:
        """从 fetch_channel_id_to_username 响应里取 finder username。"""
        data = _payload_data(payload)
        if isinstance(data, dict):
            username = data.get("username")
            if isinstance(username, str) and CHANNELS_FINDER_RE.match(username.strip()):
                return username.strip()
        # raw=true 兜底：data.data[N].items[M].jumpInfo.userName / noticeParam.finderUsername
        found = _find_username_in_raw_search(data)
        return found

    async def resolve_channels_username(self, value: str) -> Optional[str]:
        """把视频号账号标识解析成 TikHub 需要的 finder username。

        - `v2_…@finder`：已经是合法 username，直接返回（不发请求、不扣费）；
        - `sph…` 短号 / 裸字符串：走 fetch_channel_id_to_username（0.01$/次）；
        - 解析失败返回 None（调用方据此给出中文提示，不静默当成空数据）。
        """
        text = (value or "").strip()
        if not text:
            return None
        if CHANNELS_FINDER_RE.match(text):
            return text
        payload = await self.fetch_channels_channel_id_to_username(text)
        return self.parse_channels_username(payload)

    async def fetch_channels_video_detail(
        self,
        video_id: Optional[str] = None,
        export_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self._request(
            "channels_video_detail",
            {"object_id": video_id, "export_id": export_id},
        )

    async def fetch_channels_hot_words(self) -> Dict[str, Any]:
        # 旧端点已移除：改为健康检查 + 用户信息，用于连通性测试
        return await self.health_check()

    async def fetch_channels_user_profile(self, username: str) -> Dict[str, Any]:
        """视频号用户主页资料（spec §2.3：POST body {username, raw:false}）。"""
        return await self._request("wechat_channels_user_profile", {"username": username, "raw": False})

    async def fetch_channels_channel_info(self, username: str) -> Dict[str, Any]:
        """视频号 channel_info 资料（既有语义键，补方法）。

        必须用 raw=true：只有原始结构 sections[] 才带「Channels ID」（= sph 公开
        短号）。raw=false 的精简结构对**所有**账号都不含该字段，与是否认证无关。
        """
        return await self._request("channels_channel_info", {"username": username, "raw": True})

    def parse_channels_channel_id(self, payload: Dict[str, Any]) -> Optional[str]:
        """从 channel_info 响应里取视频号公开短号（sph…）。"""
        data = _payload_data(payload)
        if not isinstance(data, dict):
            return None
        direct = data.get("channel_id")
        if isinstance(direct, str) and direct.strip():
            return direct.strip()
        for section in data.get("sections") or []:
            if not isinstance(section, dict):
                continue
            for item in section.get("items") or []:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip().lower()
                content = str(item.get("content") or "").strip()
                if title in ("channels id", "视频号id", "视频号 id") and content:
                    return content
        return None

    async def verify_channels_username(self, username: str, channel_id: str) -> Optional[bool]:
        """核对 username 对应的账号短号是否等于 channel_id。

        背景：fetch_channel_id_to_username 对不存在的短号会做**模糊搜索**并返回
        另一个真实账号（实测 sphNOTEXIST000 → 某真人号），不校验就会把别人的
        作品写进本账号。channel_info 的「Channels ID」是精确核对依据。

        Returns: True=一致；False=不一致（必须中止）；None=响应里没有该字段。
        """
        payload = await self.fetch_channels_channel_info(username)
        actual = self.parse_channels_channel_id(payload)
        if not actual:
            return None
        return actual.strip().lower() == (channel_id or "").strip().lower()

    # ── 微博（TikHub Weibo Web V2，均 GET，无需 cookie）──
    async def fetch_weibo_user_info(self, uid: Optional[str] = None, custom: Optional[str] = None) -> Dict[str, Any]:
        """微博用户信息（uid 与 custom 至少给一个；Web V2 不需要 cookie）。"""
        return await self._request("weibo_user_info", {"uid": uid, "custom": custom})

    async def fetch_weibo_user_posts(
        self,
        uid: str,
        page: int = 0,
        feature: Optional[int] = None,
        since_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self._request(
            "weibo_user_posts",
            {"uid": uid, "page": page or None, "feature": feature, "since_id": since_id},
        )

    async def fetch_weibo_user_videos(self, uid: str, cursor: Optional[str] = None) -> Dict[str, Any]:
        return await self._request("weibo_user_videos", {"uid": uid, "cursor": cursor})

    # ── 微信公众号（TikHub WeChat-Media-Platform V2，POST JSON body）──
    async def fetch_wechat_mp_account_profile(self, username: str) -> Dict[str, Any]:
        return await self._request("wechat_mp_account_profile", {"username": username, "raw": False})

    async def fetch_wechat_mp_account_articles(self, username: str, offset: Optional[str] = None) -> Dict[str, Any]:
        return await self._request(
            "wechat_mp_account_articles",
            {"username": username, "offset": offset, "raw": False},
        )

    async def fetch_wechat_mp_article_detail(self, url: str) -> Dict[str, Any]:
        return await self._request("wechat_mp_article_detail", {"url": url, "raw": False})

    async def fetch_wechat_mp_article_stats(self, url: str) -> Dict[str, Any]:
        return await self._request("wechat_mp_article_stats", {"url": url, "raw": False})

    async def fetch_wechat_mp_article_stats_h5(self, url: str) -> Dict[str, Any]:
        """回退接口：H5 文章统计（仅评论数等；阅读/在看/分享/收藏为 null 且列入 unavailable[]）。

        官方调研（tmp/tikhub-research）确认 `fetch_article_stats` 才是唯一能给
        阅读/在看/分享/收藏的接口；本方法只在 primary 报错时作为兜底，指标缺失
        按「未取得」处理，不写 0 冒充。
        """
        return await self.request_path(
            "/api/v1/wechat_mp/v2/fetch_article_stats_h5",
            "POST",
            json_body={"url": url, "raw": False},
        )

    async def fetch_tiktok_user_profile(self, secUid: Optional[str] = None, unique_id: Optional[str] = None) -> Dict[str, Any]:
        return await self._request("tiktok_user_profile", {"secUid": secUid, "unique_id": unique_id})

    async def fetch_tiktok_user_posts(self, secUid: str, cursor: Optional[str] = None, count: int = 15) -> Dict[str, Any]:
        return await self._request("tiktok_user_posts", {"secUid": secUid, "cursor": cursor, "count": count, "cover_format": 2})

    async def fetch_youtube_channel_id(self, channel_name: str) -> Dict[str, Any]:
        return await self._request("youtube_channel_id", {"channel_name": channel_name})

    async def fetch_youtube_channel_id_v2(self, channel_url: str) -> Dict[str, Any]:
        return await self._request("youtube_channel_id_v2", {"channel_url": channel_url})

    async def fetch_youtube_channel_info(self, channel_id: str) -> Dict[str, Any]:
        return await self._request("youtube_channel_info", {"channel_id": channel_id})

    async def fetch_youtube_channel_videos(self, channel_id: str, next_token: Optional[str] = None) -> Dict[str, Any]:
        return await self._request(
            "youtube_channel_videos",
            {"channel_id": channel_id, "next_token": next_token, "sort_by": "newest", "content_type": "video"},
        )

    async def health_check(self) -> Dict[str, Any]:
        return await self._request("health_check", {})

    async def get_tikhub_user_info(self) -> Dict[str, Any]:
        return await self._request("tikhub_user_info", {})

    def parse_kuaishou_posts(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        data = payload.get("data") or {}
        feeds = data.get("feeds") or []
        videos: List[Dict[str, Any]] = []
        for feed in feeds:
            photo = feed.get("photo") or {}
            video_id = _choose(photo.get("id"), photo.get("photoId"), photo.get("photo_id"))
            title = _choose(photo.get("caption"), photo.get("title"), photo.get("desc")) or ""
            cover = _choose(
                photo.get("coverUrl"),
                photo.get("overrideCoverUrl"),
                photo.get("animatedCoverUrl"),
                photo.get("cover_url"),
            )
            videos.append(
                {
                    "video_id": video_id,
                    "title": title,
                    "cover_url": cover,
                    "play_count": _to_int(_choose(photo.get("viewCount"), photo.get("playCount"), photo.get("view_count"))),
                    "like_count": _to_int(_choose(photo.get("likeCount"), photo.get("like_count"))),
                    "comment_count": _to_int(_choose(photo.get("commentCount"), photo.get("comment_count"), (feed.get("comment") or {}).get("us_c"))),
                    "share_count": _to_int(_choose(photo.get("shareCount"), photo.get("share_count"))),
                    "collect_count": _to_int(_choose(photo.get("collectCount"), photo.get("collect_count"))),
                    "publish_time": _normalize_timestamp(_choose(photo.get("timestamp"), photo.get("publishTime"), photo.get("uploadTime"))),
                }
            )
        return videos, data.get("pcursor")

    def parse_xiaohongshu_notes(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        data = payload.get("data") if isinstance(payload, dict) else payload
        cursor = None
        items: List[Any] = []

        if isinstance(data, dict):
            cursor = _choose(data.get("cursor"), data.get("next_cursor"), data.get("nextCursor"))
            for key in ("items", "notes", "note_list", "list", "data"):
                candidate = data.get(key)
                if isinstance(candidate, list):
                    items = candidate
                    break
        elif isinstance(data, list):
            items = data

        videos: List[Dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            note = raw.get("note_card") or raw.get("note") or raw.get("note_info") or raw
            video_id = _choose(
                note.get("id"),
                note.get("note_id"),
                note.get("noteId"),
                note.get("note_id_str"),
            )
            title = _choose(note.get("display_title"), note.get("title"), note.get("desc"), note.get("description")) or ""

            cover = note.get("cover") or note.get("cover_url") or note.get("coverUrl")
            cover_url = _extract_url(cover)

            if not cover_url:
                image_list = note.get("image_list") or note.get("images") or []
                if isinstance(image_list, list) and image_list:
                    cover_url = _extract_url(image_list[0]) or cover_url

            video_block = note.get("video") or {}
            if not cover_url and isinstance(video_block, dict):
                cover_url = _extract_url(
                    _choose(
                        video_block.get("cover"),
                        video_block.get("cover_url"),
                        video_block.get("coverUrl"),
                        video_block.get("cover_image"),
                    )
                )

            interact = note.get("interact_info") or note.get("interactInfo") or note.get("interaction_info") or {}

            videos.append(
                {
                    "video_id": video_id,
                    "title": title,
                    "cover_url": cover_url,
                    "play_count": _to_int(_choose(note.get("view_count"), video_block.get("view_count"), video_block.get("play_count"))),
                    "like_count": _to_int(_choose(interact.get("liked_count"), interact.get("like_count"), interact.get("likes"))),
                    "comment_count": _to_int(_choose(interact.get("comment_count"), interact.get("comments"))),
                    "share_count": _to_int(_choose(interact.get("share_count"), interact.get("share"))),
                    "collect_count": _to_int(_choose(interact.get("collected_count"), interact.get("collect_count"), interact.get("collects"))),
                    "publish_time": _normalize_timestamp(
                        _choose(
                            note.get("time"),
                            note.get("publish_time"),
                            note.get("update_time"),
                            note.get("post_time"),
                        )
                    ),
                }
            )
        return videos, cursor

    def parse_channels_home(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """解析视频号作品列表，返回 (视频列表, 下一页 last_buffer)。

        优先读 raw=false 精简结构（fetch_channels_home 固定传 raw=false）：
          data.videos[].{id,title,read_count,like_count,fav_count,forward_count,
                         comment_count,create_time,cover_img_url,media}
          data.last_buffer / data.up_continue
        兼容旧假设 object_list 与 raw=true 的 data.object[]（camelCase）。
        真实响应里分页游标在 **顶层** last_buffer，不在列表末项里。
        """
        data = _payload_data(payload)
        if not isinstance(data, dict):
            return [], None

        items = data.get("videos") or data.get("object_list") or data.get("object") or []
        if not isinstance(items, list):
            items = []

        next_cursor = _choose(data.get("last_buffer"), data.get("lastBuffer"))
        # 注意：up_continue / upContinueFlag 实测恒为 0（即使还有下一页），不能用来判断终止。
        # 分页终止只能靠「游标是否为空/是否与上一页相同」由调用方判定。

        videos: List[Dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            obj = raw.get("object_desc") or raw.get("objectDesc") or {}
            media_list = obj.get("media") or raw.get("media") or []
            media = media_list[0] if isinstance(media_list, list) and media_list else (media_list or {})
            if not isinstance(media, dict):
                media = {}
            # 封面优先级（实测 raw=false 结构）：
            #   media.cover_url  = 该作品的视频封面（每条不同，正确来源）
            #   cover_img_url    = 账号头像（整个列表共用同一张，不是封面！）
            # 因此 media.cover_url 必须排在 cover_img_url 前面，否则 322 条会共用一张头像。
            cover_url = _extract_url(
                _choose(
                    media.get("cover_url"),
                    media.get("coverUrl"),
                    media.get("fullCoverUrl"),
                    media.get("thumb_url"),
                    media.get("thumbUrl"),
                    raw.get("coverUrl"),
                    raw.get("cover_img_url"),
                )
            )
            # 微信视频 CDN 防盗链：裸 cover_url 实测返回 HTTP 400，
            # 必须拼上 cover_url_token 才能拿到图（拼后 200，且各条内容不同）。
            cover_token = _choose(media.get("cover_url_token"), media.get("coverUrlToken"))
            cover_src = _choose(media.get("cover_url"), media.get("coverUrl"))
            if cover_url and isinstance(cover_token, str) and cover_token.strip():
                token = cover_token.strip()
                if token.startswith("&") or token.startswith("?"):
                    cover_url = f"{cover_url}{token}"
            elif cover_url and cover_src:
                # 是视频封面但缺 token：早期作品媒体对象不带 cover_url_token，
                # 该地址实测无法加载（HTTP 400），留空并在 raw_data 里标注原因，
                # 不用账号头像/视频直链冒充封面。
                cover_url = None
            elif cover_url == raw.get("cover_img_url"):
                # 落到账号头像（整列表共用一张），不是作品封面，同样不冒充。
                cover_url = None
            videos.append(
                {
                    "video_id": _choose(raw.get("id"), raw.get("object_id"), obj.get("object_id"), obj.get("id")),
                    "title": _choose(
                        raw.get("title"),
                        raw.get("description"),
                        obj.get("description"),
                        obj.get("title"),
                        obj.get("shortTitle"),
                    ) or "",
                    "cover_url": cover_url,
                    "duration": _to_int(
                        _choose(media.get("duration"), obj.get("videoPlayLen"), raw.get("duration"))
                    ),
                    "video_url": self._channels_video_url(raw, media),
                    "play_count": _to_int(
                        _choose(raw.get("read_count"), raw.get("readCount"), obj.get("read_count"), obj.get("readCount"))
                    ),
                    "like_count": _to_int(
                        _choose(raw.get("like_count"), raw.get("likeCount"), obj.get("like_count"), obj.get("likeCount"))
                    ),
                    "comment_count": _to_int(
                        _choose(raw.get("comment_count"), raw.get("commentCount"), obj.get("comment_count"), obj.get("commentCount"))
                    ),
                    "share_count": _to_int(
                        _choose(raw.get("forward_count"), raw.get("forwardCount"), obj.get("forward_count"), obj.get("forwardCount"))
                    ),
                    "collect_count": _to_int(
                        _choose(raw.get("fav_count"), raw.get("favCount"), obj.get("fav_count"), obj.get("favCount"))
                    ),
                    "publish_time": _normalize_timestamp(
                        _choose(
                            raw.get("create_time"),
                            raw.get("createtime"),
                            raw.get("publish_time"),
                            obj.get("create_time"),
                            obj.get("createtime"),
                        )
                    ),
                    # 媒体直链与解密密钥：视频号 CDN 防盗链，必须 url + url_token 拼接；
                    # 下载的 mp4 是加密文件，需 decode_key（每次响应都不同）。
                    "media_url": _choose(media.get("full_url"), media.get("fullUrl"), media.get("url")),
                    "media_url_token": _choose(media.get("url_token"), media.get("urlToken")),
                    "media_decode_key": _choose(media.get("decode_key"), media.get("decodeKey")),
                    # 封面 token：微信 CDN 防盗链，部分地址需覆盖 url + cover_url_token 才可访问
                    "cover_url_token": _choose(media.get("cover_url_token"), media.get("coverUrlToken")),
                    "media_width": _to_int(media.get("width")),
                    "media_height": _to_int(media.get("height")),
                    "object_nonce_id": _choose(raw.get("object_nonce_id"), raw.get("objectNonceId")),
                }
            )
        return videos, next_cursor

    @staticmethod
    def _channels_video_url(raw: Dict[str, Any], media: Dict[str, Any]) -> Optional[str]:
        """视频号作品的可访问链接。

        公开接口不返回网页链接（feedH5Url 需另调 fetch_video_share_url，0.01$/次），
        这里优先用响应里已有的 share_url/feedH5Url；都没有则拼官方 feed 页地址。
        该地址可直接在浏览器打开作品页，避免为每个作品额外付费。
        """
        direct = _choose(
            raw.get("share_url"),
            raw.get("shareUrl"),
            raw.get("feedH5Url"),
            media.get("share_url"),
        )
        if isinstance(direct, str) and direct.strip():
            return direct.strip()
        object_id = _choose(raw.get("id"), raw.get("object_id"))
        if object_id:
            return f"https://channels.weixin.qq.com/feed/{object_id}"
        return None

    async def collect_kuaishou_posts(self, user_id: str, max_pages: Optional[int] = None, since_ts: Optional[int] = None) -> Tuple[List[Dict[str, Any]], int]:
        pcursor: Optional[str] = None
        videos: List[Dict[str, Any]] = []
        pages = 0
        while max_pages is None or pages < max_pages:
            payload = await self.fetch_kuaishou_user_posts(user_id=user_id, pcursor=pcursor)
            batch, next_cursor = self.parse_kuaishou_posts(payload)
            if not batch:
                break
            older = False
            for item in batch:
                if _ts_older_than(item.get("publish_time"), since_ts):
                    older = True
                else:
                    videos.append(item)
            pages += 1
            if older or not next_cursor or next_cursor == pcursor:
                break
            pcursor = next_cursor
        return videos, pages

    async def collect_xiaohongshu_notes(self, user_id: str, max_pages: Optional[int] = None, since_ts: Optional[int] = None) -> Tuple[List[Dict[str, Any]], int]:
        cursor: Optional[str] = None
        videos: List[Dict[str, Any]] = []
        pages = 0
        while max_pages is None or pages < max_pages:
            payload = await self.fetch_xiaohongshu_home_notes(user_id=user_id, cursor=cursor)
            batch, next_cursor = self.parse_xiaohongshu_notes(payload)
            if not batch:
                break
            older = False
            for item in batch:
                if _ts_older_than(item.get("publish_time"), since_ts):
                    older = True
                else:
                    videos.append(item)
            pages += 1
            if older or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        return videos, pages

    async def collect_channels_home(
        self,
        username: str,
        max_pages: Optional[int] = None,
        on_page: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        since_ts: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """视频号作品列表（翻页）。

        Args:
            max_pages: 页数上限；`None` = 全量（靠游标重复/为空自然终止）。
            on_page: 每页回调，便于边抓边落库（断点不会整批丢失）。

        终止条件只有两条：本页无数据、或游标为空/与上一页相同。实测
        `up_continue`/`upContinueFlag` 恒为 0，不能用来判断还有没有下一页。
        每页固定 15 条、单价 0.01$，因此 max_pages=None 的花费 ≈ 页数 × 0.01$。
        """
        last_buffer: Optional[str] = None
        videos: List[Dict[str, Any]] = []
        pages = 0
        while max_pages is None or pages < max_pages:
            payload = await self.fetch_channels_home(username=username, last_buffer=last_buffer)
            batch, next_cursor = self.parse_channels_home(payload)
            if not batch:
                break
            older = False
            fresh: List[Dict[str, Any]] = []
            for item in batch:
                if _ts_older_than(item.get("publish_time"), since_ts):
                    older = True
                else:
                    fresh.append(item)
            videos.extend(fresh)
            pages += 1
            if on_page and fresh:
                on_page(fresh)
            if older or not next_cursor or next_cursor == last_buffer:
                break
            last_buffer = next_cursor
        return videos, pages

    def parse_tiktok_posts(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """解析 TikTok fetch_user_post 响应，返回 (视频列表, 下一页游标)。

        TikTok Web API 响应结构: data.itemList = [{id, desc, createTime, stats, video, author, ...}]
        """
        data = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(data, dict):
            return [], None

        items = data.get("itemList") or data.get("item_list") or []
        has_more = data.get("hasMore") or False
        cursor = data.get("cursor") if has_more else None

        videos: List[Dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            video_id = _choose(raw.get("id"), raw.get("aweme_id"), raw.get("itemId"), raw.get("item_id"))
            stats = raw.get("stats") or raw.get("statistics") or {}
            video_block = raw.get("video") or {}
            author = raw.get("author") or {}

            videos.append(
                {
                    "video_id": video_id,
                    "title": _choose(raw.get("desc"), raw.get("title"), raw.get("description")) or "",
                    "cover_url": _extract_url(
                        _choose(
                            video_block.get("cover"),
                            video_block.get("originCover"),
                            video_block.get("dynamicCover"),
                        )
                    ),
                    "play_count": _to_int(_choose(stats.get("playCount"), stats.get("play_count"), stats.get("vv"))),
                    "like_count": _to_int(_choose(stats.get("diggCount"), stats.get("digg_count"), stats.get("like_count"))),
                    "comment_count": _to_int(_choose(stats.get("commentCount"), stats.get("comment_count"))),
                    "share_count": _to_int(_choose(stats.get("shareCount"), stats.get("share_count"))),
                    "collect_count": _to_int(_choose(stats.get("collectCount"), stats.get("collect_count"), stats.get("favoriteCount"))),
                    "publish_time": _normalize_timestamp(
                        _choose(raw.get("createTime"), raw.get("create_time"), raw.get("timestamp"))
                    ),
                    "author_name": author.get("nickname") or author.get("uniqueId") or "",
                }
            )
        return videos, cursor

    def parse_youtube_channel_id(self, payload: Dict[str, Any]) -> Optional[str]:
        """解析 YouTube get_channel_id 响应，返回 channel_id。"""
        data = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(data, dict):
            for key in ("channel_id", "channelId", "browseId"):
                value = data.get(key)
                if value:
                    return str(value)
            for key in ("content", "result", "data"):
                nested = data.get(key)
                if isinstance(nested, dict):
                    for k2 in ("channel_id", "channelId", "browseId"):
                        v2 = nested.get(k2)
                        if v2:
                            return str(v2)
        return None

    def parse_youtube_channel_videos(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """解析 YouTube get_channel_videos_v2 响应，返回 (视频列表, 下一页游标)。"""
        data = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(data, dict):
            return [], None

        items: List[Any] = []
        # v2 接口返回结构通常为 data.data / data.content / data.items
        for key in ("items", "videos", "video_list", "contents"):
            candidate = data.get(key)
            if isinstance(candidate, list):
                items = candidate
                break
        else:
            nested = data.get("data") or data.get("content") or data.get("result")
            if isinstance(nested, dict):
                for key in ("items", "videos", "video_list", "contents"):
                    candidate = nested.get(key)
                    if isinstance(candidate, list):
                        items = candidate
                        break

        next_token = _choose(data.get("nextToken"), data.get("next_token"), data.get("continuation_token"))
        if isinstance(next_token, dict):
            next_token = next_token.get("token") or next_token.get("continuation") or None

        videos: List[Dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            item = raw.get("video") or raw.get("videoRenderer") or raw.get("content") or raw
            video_id = _choose(
                item.get("video_id"),
                item.get("videoId"),
                item.get("id"),
                raw.get("video_id"),
                raw.get("videoId"),
                raw.get("id"),
            )
            title = _choose(item.get("title"), raw.get("title"), raw.get("name")) or ""
            if isinstance(title, dict):
                title = title.get("runs") or title.get("simpleText") or ""
                if isinstance(title, list):
                    title = "".join(r.get("text", "") if isinstance(r, dict) else "" for r in title)
                elif isinstance(title, dict):
                    title = ""
            elif isinstance(title, list):
                title = "".join(r.get("text", "") if isinstance(r, dict) else str(r) for r in title)

            thumbnails = item.get("thumbnail") or item.get("thumbnails") or raw.get("thumbnail") or {}
            cover_url = _extract_url(thumbnails) if isinstance(thumbnails, dict) else None

            view_text = _choose(item.get("view_count"), item.get("viewCount"), item.get("views"), raw.get("view_count"))
            if isinstance(view_text, dict):
                view_text = view_text.get("simpleText") or ""

            videos.append(
                {
                    "video_id": video_id,
                    "title": str(title),
                    "cover_url": cover_url,
                    "play_count": _to_int(view_text),
                    "like_count": 0,
                    "comment_count": 0,
                    "share_count": 0,
                    "collect_count": 0,
                    "publish_time": _normalize_timestamp(
                        _choose(item.get("published_time"), item.get("publishedTime"), item.get("publish_date"), raw.get("published_time"))
                    ),
                }
            )
        return videos, next_token

    async def resolve_tiktok_sec_uid(self, user_id: str) -> Optional[str]:
        """把账号 user_id（数字 id 或 uniqueId）解析为完整 secUid。

        TikTok 账号注册时 user_id 可能是数字 id（如 7314926308239590401），
        而 fetch_user_post 需要完整 secUid（MS4wLjAB... 格式）。
        """
        user_id = (user_id or "").strip().lstrip("@")
        if not user_id:
            return None
        try:
            profile = await self.fetch_tiktok_user_profile(secUid=user_id if user_id.isdigit() else None, unique_id=None if user_id.isdigit() else user_id)
        except Exception:
            profile = await self.fetch_tiktok_user_profile(secUid=user_id, unique_id=None)
        user = ((profile or {}).get("data") or {}).get("userInfo", {}).get("user") or {}
        sec_uid = user.get("secUid") or user.get("sec_uid")
        return str(sec_uid) if sec_uid else None

    async def collect_tiktok_posts(self, user_id: str, max_pages: Optional[int] = None, since_ts: Optional[int] = None) -> Tuple[List[Dict[str, Any]], int]:
        """通过 TikHub 拉取 TikTok 用户作品列表（自动解析 secUid + 翻页）。"""
        sec_uid = await self.resolve_tiktok_sec_uid(user_id)
        if not sec_uid:
            return [], 0
        cursor: Optional[str] = None
        videos: List[Dict[str, Any]] = []
        pages = 0
        while max_pages is None or pages < max_pages:
            payload = await self.fetch_tiktok_user_posts(secUid=sec_uid, cursor=cursor, count=15)
            batch, next_cursor = self.parse_tiktok_posts(payload)
            if not batch:
                break
            older = False
            for item in batch:
                if _ts_older_than(item.get("publish_time"), since_ts):
                    older = True
                else:
                    videos.append(item)
            pages += 1
            if older or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        return videos, pages

    async def resolve_youtube_channel_id(self, channel: str) -> Optional[str]:
        """把 YouTube 频道（channel_id / handle / URL / 频道名）解析为 channel_id。

        解析策略（免费端点优先）：
        - 输入已是 channel_id（UCxxx）→ 直接返回；
        - handle（@xxx）→ 拼接为频道 URL 走 get_channel_id_v2（免费）；
        - URL → get_channel_id_v2（免费）；
        - 其余（频道名等）→ 旧版 get_channel_id（付费，可能 402，失败返回 None）。
        """
        channel = (channel or "").strip()
        if not channel:
            return None
        try:
            if re.match(r"^UC[\w-]{16,}$", channel):
                return channel
            url = channel
            if not url.startswith("http"):
                # handle 形如 @xxx；频道名无 @ 时也尝试拼 handle URL
                url = f"https://www.youtube.com/@{channel.lstrip('@')}"
            payload = await self.fetch_youtube_channel_id_v2(channel_url=url)
            cid = self.parse_youtube_channel_id(payload)
            if cid:
                return cid
            # v2 拿不到（如纯频道名），回退旧版按名称查询（付费端点，可能失败）
            payload = await self.fetch_youtube_channel_id(channel_name=channel)
            return self.parse_youtube_channel_id(payload)
        except Exception:
            return None

    async def fetch_account_profile(self, platform: str, user_id: str) -> Dict[str, Any]:
        """按平台拉取账号资料（用于登录后自动回填账号名/昵称/头像）。

        - tiktok: fetch_user_profile(secUid/uniqueId)
        - youtube: get_channel_id → get_channel_info
        - 其他平台返回空 dict（不依赖 TikHub）
        """
        user_id = (user_id or "").strip().lstrip("@")
        if not user_id:
            return {}
        try:
            if platform == "tiktok":
                profile = await self.fetch_tiktok_user_profile(
                    secUid=user_id if user_id.isdigit() else None,
                    unique_id=None if user_id.isdigit() else user_id,
                )
                data = (profile or {}).get("data") or {}
                user = (data.get("userInfo") or {}).get("user") or {}
                stats = (data.get("userInfo") or {}).get("stats") or {}
                if user.get("uniqueId") or user.get("nickname"):
                    return {
                        "user_id": str(user.get("id") or user_id),
                        "name": _choose(user.get("nickname"), user.get("uniqueId")) or "",
                        "original_name": user.get("uniqueId") or user.get("nickname") or "",
                        "avatar": _choose(user.get("avatarLarger"), user.get("avatarMedium"), user.get("avatarThumb")) or "",
                        "follower_count": _to_int(stats.get("followerCount")),
                        "video_count": _to_int(stats.get("videoCount")),
                    }
            elif platform == "youtube":
                channel_id = await self.resolve_youtube_channel_id(user_id)
                if not channel_id:
                    return {}
                info = await self.fetch_youtube_channel_info(channel_id=channel_id)
                channel = self.parse_youtube_channel_info(info)
                if channel:
                    channel["user_id"] = channel_id
                    return channel
        except Exception:
            return {}
        return {}

    def parse_youtube_channel_info(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """解析 YouTube get_channel_info 响应，返回 {name, original_name, avatar, ...}。"""
        data = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(data, dict):
            return {}
        # 常见的频道信息结构
        channel: Dict[str, Any] = {}
        for key in ("channel", "channel_info", "info", "header", "content"):
            nested = data.get(key)
            if isinstance(nested, dict):
                channel = nested
                break
        else:
            channel = data

        # 名称：可能嵌套在 metadata / title / basicInfo
        name = ""
        for key in ("name", "title", "channel_name", "channelName"):
            val = channel.get(key)
            if val:
                if isinstance(val, dict):
                    val = val.get("simpleText") or val.get("runs") or val.get("text") or ""
                    if isinstance(val, list):
                        val = "".join(r.get("text", "") if isinstance(r, dict) else str(r) for r in val)
                name = str(val)
                break
        if not name:
            metadata = channel.get("metadata") or channel.get("meta") or {}
            for key in ("title", "name", "channel_name"):
                val = metadata.get(key)
                if val:
                    if isinstance(val, dict):
                        val = val.get("simpleText") or val.get("content") or ""
                    name = str(val)
                    break

        # 头像
        avatar = ""
        for key in ("avatar", "avatar_url", "avatarUrl", "thumbnail", "thumbnails"):
            val = channel.get(key)
            if val:
                avatar = _extract_url(val) if isinstance(val, (dict, list)) else str(val)
                break
        if not avatar:
            meta = channel.get("metadata") or {}
            avatar = _extract_url(meta.get("avatar") or meta.get("thumbnail") or {})

        if not name and not avatar:
            return {}
        return {"name": name, "original_name": name, "avatar": avatar}

    async def collect_youtube_videos(self, channel: str, max_pages: Optional[int] = None, since_ts: Optional[int] = None) -> Tuple[List[Dict[str, Any]], int]:
        """通过 TikHub 拉取 YouTube 频道视频列表（自动解析 channel_id + 翻页）。"""
        channel_id = await self.resolve_youtube_channel_id(channel)
        if not channel_id:
            return [], 0
        next_token: Optional[str] = None
        videos: List[Dict[str, Any]] = []
        pages = 0
        while max_pages is None or pages < max_pages:
            payload = await self.fetch_youtube_channel_videos(channel_id=channel_id, next_token=next_token)
            batch, next_cursor = self.parse_youtube_channel_videos(payload)
            if not batch:
                break
            older = False
            for item in batch:
                if _ts_older_than(item.get("publish_time"), since_ts):
                    older = True
                else:
                    videos.append(item)
            pages += 1
            if older or not next_cursor or next_cursor == next_token:
                break
            next_token = next_cursor
        return videos, pages

    # ── 微博解析 / 回收 ──────────────────────────────────────────────
    @staticmethod
    def _weibo_item(raw: Any) -> Dict[str, Any]:
        """从 cards/statuses 条目中取出真正承载字段的 mblog 对象。"""
        if not isinstance(raw, dict):
            return {}
        for key in ("mblog", "status", "blog", "post", "video"):
            nested = raw.get(key)
            if isinstance(nested, dict):
                return nested
        card = raw.get("card")
        if isinstance(card, dict):
            for key in ("mblog", "status"):
                nested = card.get(key)
                if isinstance(nested, dict):
                    return nested
        return raw

    def parse_weibo_posts(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """解析微博用户微博/视频列表响应，返回 (视频列表, 下一页游标)。

        真实响应字段不固定：列表尝试 data.statuses / data.list / data.cards /
        data.videos / data.data 等；单条尝试 mblog / text_raw / attitudes_count /
        created_at / page_info.media_info / pic_infos 等。取不到给空串/0，不抛异常。
        """
        data = _payload_data(payload)
        items = _find_first_list(
            data,
            ("statuses", "list", "cards", "videos", "video_list", "posts", "mblogs", "items"),
        )

        next_cursor: Optional[str] = None
        if isinstance(data, dict):
            cardlist_info = data.get("cardlistInfo") or data.get("cardlist_info") or {}
            if not isinstance(cardlist_info, dict):
                cardlist_info = {}
            next_cursor = _choose(
                data.get("since_id"),
                data.get("next_since_id"),
                data.get("next_cursor"),
                data.get("nextCursor"),
                data.get("cursor"),
                data.get("max_id"),
                data.get("next_max_id"),
                cardlist_info.get("since_id"),
            )
            if next_cursor is not None:
                next_cursor = str(next_cursor)

        videos: List[Dict[str, Any]] = []
        for raw in items:
            item = self._weibo_item(raw)
            if not isinstance(item, dict) or not item:
                continue
            page_info = item.get("page_info") or {}
            if not isinstance(page_info, dict):
                page_info = {}
            media_info = page_info.get("media_info") or {}
            if not isinstance(media_info, dict):
                media_info = {}
            video_block = item.get("video") or {}
            if not isinstance(video_block, dict):
                video_block = {}

            cover_url = _choose(
                _extract_media_url(media_info.get("page_pic")),
                _extract_media_url(media_info.get("cover")),
                _extract_media_url(item.get("pic_infos")),
                _extract_media_url(item.get("original_pic")),
                _extract_media_url(item.get("bmiddle_pic")),
                _extract_media_url(item.get("thumbnail_pic")),
                _extract_media_url(video_block.get("cover")),
                _extract_media_url(video_block.get("cover_url")),
                _extract_media_url(video_block.get("pic")),
            )
            title = _choose(
                item.get("text_raw"),
                _strip_html(item.get("text")),
                _strip_html(item.get("title")),
                _strip_html(media_info.get("title")),
                _strip_html(video_block.get("title")),
            ) or ""
            video_id = _choose(
                item.get("id"),
                item.get("idstr"),
                item.get("mid"),
                item.get("mblogid"),
                media_info.get("id"),
                video_block.get("id"),
            )
            videos.append(
                {
                    "video_id": str(video_id) if video_id not in (None, "") else None,
                    "title": str(title),
                    "cover_url": cover_url,
                    "play_count": _to_int(
                        _choose(
                            media_info.get("play_count"),
                            media_info.get("play_count_str"),
                            item.get("play_count"),
                            video_block.get("play_count"),
                            page_info.get("play_count"),
                        )
                    ),
                    "like_count": _to_int(_choose(item.get("attitudes_count"), item.get("like_count"))),
                    "comment_count": _to_int(_choose(item.get("comments_count"), item.get("comment_count"))),
                    "share_count": _to_int(_choose(item.get("reposts_count"), item.get("share_count"))),
                    "collect_count": _to_int(_choose(item.get("collect_count"), item.get("fav_count"))),
                    "publish_time": _normalize_timestamp(
                        _choose(item.get("created_at"), item.get("publish_time"), media_info.get("create_time"))
                    ),
                }
            )
        return videos, next_cursor

    def parse_weibo_user_info(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """解析微博用户资料；容错：缺失字段给空串/0。"""
        data = _payload_data(payload)
        user = _find_nested_dict(data, ("user", "user_info", "userInfo", "profile", "info"))
        if not user and isinstance(data, dict):
            user = data
        nickname = _choose(user.get("screen_name"), user.get("nickname"), user.get("name"))
        avatar = _choose(
            _extract_media_url(user.get("avatar_hd")),
            _extract_media_url(user.get("avatar_large")),
            _extract_media_url(user.get("avatar")),
            _extract_media_url(user.get("profile_image_url")),
        )
        uid = _choose(user.get("id"), user.get("idstr"), user.get("uid"), user.get("user_id"))
        description = _choose(user.get("description"), user.get("desc"), user.get("signature"))
        return {
            "uid": str(uid) if uid not in (None, "") else "",
            "nickname": str(nickname) if nickname else "",
            "avatar": avatar or "",
            "followers": _to_int(_choose(user.get("followers_count"), user.get("followers"))),
            "following": _to_int(
                _choose(user.get("friends_count"), user.get("following"), user.get("follow_count"))
            ),
            "description": str(description) if description else "",
        }

    async def _collect_weibo_pages(
        self,
        uid: str,
        max_pages: Optional[int],
        fetch_page,
        since_ts: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """通用微博翻页：按游标去重、空页/游标不推进即停止。"""
        cursor: Optional[str] = None
        seen: set = set()
        videos: List[Dict[str, Any]] = []
        pages = 0
        page_index = 0
        while max_pages is None or pages < max_pages:
            payload = await fetch_page(cursor, page_index)
            batch, next_cursor = self.parse_weibo_posts(payload)
            fresh: List[Dict[str, Any]] = []
            older = False
            for item in batch:
                if _ts_older_than(item.get("publish_time"), since_ts):
                    older = True
                    continue
                video_id = str(item.get("video_id") or "").strip()
                if video_id and video_id in seen:
                    continue
                if video_id:
                    seen.add(video_id)
                fresh.append(item)
            if not fresh:
                break
            videos.extend(fresh)
            pages += 1
            page_index += 1
            if older or next_cursor in (None, "") or next_cursor == cursor:
                break
            cursor = next_cursor
        return videos, pages

    async def collect_weibo_posts(self, uid: str, max_pages: Optional[int] = None, since_ts: Optional[int] = None) -> Tuple[List[Dict[str, Any]], int]:
        """通过 TikHub 拉取微博用户视频/微博列表（视频接口优先，失败回退微博列表）。"""
        uid = (uid or "").strip().lstrip("@")
        if not uid:
            return [], 0

        async def _fetch_videos(cursor: Optional[str], _page_index: int) -> Dict[str, Any]:
            return await self.fetch_weibo_user_videos(uid=uid, cursor=cursor)

        try:
            return await self._collect_weibo_pages(uid, max_pages, _fetch_videos, since_ts=since_ts)
        except Exception:
            # 视频列表端点不可用（接口版本/套餐差异）时回退到 fetch_user_posts（page/since_id 翻页）
            pass

        async def _fetch_posts(cursor: Optional[str], page_index: int) -> Dict[str, Any]:
            # 微博 web_v2 page 从 1 开始；feature=3 取 20 条完整字段（含媒体信息）
            return await self.fetch_weibo_user_posts(
                uid=uid, page=page_index + 1, feature=3, since_id=cursor
            )

        return await self._collect_weibo_pages(uid, max_pages, _fetch_posts, since_ts=since_ts)

    # ── 微信公众号解析 ──────────────────────────────────────────────
    def parse_wechat_mp_profile(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """解析公众号资料；容错：缺失字段给空串。"""
        data = _payload_data(payload)
        profile = _find_nested_dict(
            data,
            ("account", "profile", "account_info", "user_info", "userInfo", "info", "data"),
        )
        if not profile and isinstance(data, dict):
            profile = data
        username = _choose(
            profile.get("username"),
            profile.get("user_name"),
            profile.get("userName"),
            profile.get("wx_username"),
            profile.get("gh_id"),
        )
        nickname = _choose(
            profile.get("nickname"),
            profile.get("nick_name"),
            profile.get("name"),
            profile.get("title"),
        )
        avatar = _choose(
            _extract_media_url(profile.get("avatar")),
            _extract_media_url(profile.get("avatar_url")),
            _extract_media_url(profile.get("head_img")),
            _extract_media_url(profile.get("round_head_img")),
        )
        description = _choose(
            profile.get("description"),
            profile.get("desc"),
            profile.get("signature"),
            profile.get("intro"),
        )
        return {
            "username": str(username) if username else "",
            "nickname": str(nickname) if nickname else "",
            "avatar": avatar or "",
            "description": str(description) if description else "",
        }

    def parse_wechat_mp_articles(self, payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """解析公众号文章列表，返回 (文章列表, 下一页 offset)。

        列表字段容错：data.articles / data.article_list / data.list / data.content 里的数组；
        文章字段容错：article / info / appmsg / content 包裹层，互动指标取不到给 0。
        """
        data = _payload_data(payload)
        items = _find_first_list(
            data,
            ("articles", "article_list", "list", "content", "items", "news"),
        )

        next_offset: Optional[str] = None
        if isinstance(data, dict):
            next_offset = _choose(
                data.get("next_offset"),
                data.get("nextOffset"),
                data.get("offset"),
                data.get("next"),
            )
            if data.get("is_end") in (True, 1, "1"):
                next_offset = None
            if next_offset is not None:
                next_offset = str(next_offset)

        articles: List[Dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict) or not raw:
                continue
            info = raw
            for key in ("article", "info", "appmsg", "content", "item"):
                nested = raw.get(key)
                if isinstance(nested, dict):
                    info = nested
                    break

            url = _choose(
                info.get("url"),
                info.get("link"),
                info.get("content_url"),
                info.get("source_url"),
            ) or ""
            article_id = _choose(
                info.get("article_id"),
                info.get("aid"),
                info.get("appmsgid"),
                info.get("app_msg_id"),
                info.get("msgid"),
                info.get("id"),
            )
            if article_id in (None, "") and isinstance(url, str) and url:
                match = re.search(r"/s/([\w-]+)", url)
                if match:
                    article_id = match.group(1)

            metrics = _extract_mp_metrics(info)
            for key in ("statistics", "stats", "metrics"):
                nested = info.get(key)
                if isinstance(nested, dict):
                    for metric_key, metric_value in _extract_mp_metrics(nested).items():
                        metrics.setdefault(metric_key, metric_value)

            cover_url = _choose(
                _extract_media_url(info.get("cover")),
                _extract_media_url(info.get("cover_url")),
                _extract_media_url(info.get("cover_img")),
                _extract_media_url(info.get("pic_url")),
                _extract_media_url(info.get("thumb_url")),
                _extract_media_url(info.get("thumbnail")),
            )
            title = _choose(
                _strip_html(info.get("title")),
                _strip_html(info.get("name")),
                _strip_html(info.get("digest")),
            ) or ""

            articles.append(
                {
                    "article_id": str(article_id) if article_id not in (None, "") else None,
                    "url": str(url),
                    "title": str(title),
                    "cover_url": cover_url,
                    "publish_time": _normalize_timestamp(
                        _choose(
                            info.get("publish_time"),
                            info.get("create_time"),
                            info.get("update_time"),
                            info.get("date_time"),
                            info.get("publish_date"),
                        )
                    ),
                    "read_num": metrics.get("read_num", 0),
                    "like_count": metrics.get("like_count", 0),
                    "comment_count": metrics.get("comment_count", 0),
                    "share_count": metrics.get("share_count", 0),
                    "collect_count": metrics.get("collect_count", 0),
                    # 列表页拿不到的指标（真实互动数据需逐篇 fetch_article_stats）
                    "metrics_unavailable": [key for key in MP_METRIC_KEYS if key not in metrics],
                }
            )
        return articles, next_offset

    def parse_wechat_mp_article_stats(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """解析公众号文章统计（阅读/点赞/在看/分享/收藏/评论）。

        只有 ``fetch_article_stats`` 能给出完整指标；其 h5 兜底接口会让
        阅读/在看/分享/收藏为 null 并列入 ``data.unavailable[]``——这里原样
        保留为 ``unavailable`` 列表，不写 0 冒充。
        """
        data = _payload_data(payload)
        stats: Dict[str, Any] = {}
        declared_unavailable: List[str] = []
        if isinstance(data, dict):
            stats.update(_extract_mp_metrics(data))
            for key in ("statistics", "stats", "metrics", "detail", "info", "article"):
                nested = data.get(key)
                if isinstance(nested, dict):
                    stats.update(_extract_mp_metrics(nested))
                    for extra_key in ("old_like_count", "star_num"):
                        if nested.get(extra_key) is not None:
                            stats[extra_key] = _to_int(nested.get(extra_key))
                    break
            for extra_key in ("old_like_count", "star_num"):
                if stats.get(extra_key) is None and data.get(extra_key) is not None:
                    stats[extra_key] = _to_int(data.get(extra_key))
            unavailable = data.get("unavailable")
            if isinstance(unavailable, list):
                declared_unavailable = [str(item) for item in unavailable]
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            stats = _extract_mp_metrics(data[0])

        for key in MP_METRIC_KEYS:
            if stats.get(key) is None and key not in declared_unavailable:
                declared_unavailable.append(key)
        stats["unavailable"] = declared_unavailable
        return stats

    # ── 视频号 profile 解析 ──────────────────────────────────────────
    def parse_channels_user_profile(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """解析视频号用户主页资料；容错：缺失字段给空串/0。"""
        data = _payload_data(payload)
        profile = _find_nested_dict(
            data,
            ("user_info", "userInfo", "profile", "account", "channel_info", "info", "data"),
        )
        if not profile and isinstance(data, dict):
            profile = data
        username = _choose(
            profile.get("username"),
            profile.get("user_name"),
            profile.get("wx_username"),
            profile.get("finder_username"),
        )
        nickname = _choose(
            profile.get("nickname"),
            profile.get("nick_name"),
            profile.get("name"),
        )
        avatar = _choose(
            _extract_media_url(profile.get("avatar")),
            _extract_media_url(profile.get("avatar_url")),
            _extract_media_url(profile.get("head_img")),
            _extract_media_url(profile.get("head_url")),
        )
        description = _choose(
            profile.get("description"),
            profile.get("desc"),
            profile.get("signature"),
        )
        return {
            "username": str(username) if username else "",
            "nickname": str(nickname) if nickname else "",
            "avatar": avatar or "",
            "description": str(description) if description else "",
            "followers": _to_int(
                _choose(
                    profile.get("followers"),
                    profile.get("follower_count"),
                    profile.get("fans_count"),
                    profile.get("fans"),
                )
            ),
        }
