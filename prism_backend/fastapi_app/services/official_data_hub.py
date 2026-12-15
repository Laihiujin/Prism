"""官方数据中台服务：抖音巨量 / 星图 / 小红书蒲公英 / B站花火。

统一走 TikHub「官方数据回收」：按官方原始路径调用（``TikHubClient.request_path``），
把响应归一化成 ``items``，并按需把原始快照持久化到 SQLite（``official_data_snapshots``），
供「官方数据中台」页面查询与回收记录使用。

约定：
- 本模块不缓存 TikHub 客户端；每次查询通过 ``get_tikhub_client()`` 取最新配置
  （无 key 时返回 ``None`` → 抛 ``TikHubNotConfiguredError``，由 API 层转 400 中文）。
- 数据库路径默认取 ``settings.DATABASE_PATH``，构造时可传 ``db_path`` 便于测试。
- 测试可注入 fake client（构造参数 ``client``），全部网络调用可 mock。
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi_app.core.config import settings

NO_KEY_MESSAGE = (
    "TikHub API Key 未配置，请在 系统设置 → TikHub 数据接口 配置后重试"
)

# items 归一化时的优先列表字段名（按优先级从高到低查找）
_PRIORITY_LIST_KEYS: Tuple[str, ...] = (
    "list",
    "items",
    "data",
    "authors",
    "users",
    "bloggers",
    "videos",
    "result",
    "rows",
)

_MAX_ITEMS = 200
_DEFAULT_HISTORY_LIMIT = 50
_MAX_HISTORY_LIMIT = 200

_SNAPSHOT_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS official_data_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    action TEXT NOT NULL,
    params TEXT,
    item_count INTEGER DEFAULT 0,
    payload TEXT,
    created_at TEXT
)
"""


# ---------------------------------------------------------------------------
# 错误类型（API 层据此转中文 HTTP 错误，绝不裸 500）
# ---------------------------------------------------------------------------


class OfficialDataError(Exception):
    """官方数据中台业务错误基类：message 为可直接展示给用户的中文。"""

    status_code = 400


class TikHubNotConfiguredError(OfficialDataError):
    status_code = 400


class UnknownPlatformError(OfficialDataError):
    status_code = 400


class UnknownActionError(OfficialDataError):
    status_code = 400


class InvalidParamsError(OfficialDataError):
    status_code = 400


class TikHubRequestError(OfficialDataError):
    status_code = 502


class SnapshotNotFoundError(OfficialDataError):
    status_code = 404


# ---------------------------------------------------------------------------
# 端点目录（spec §2.4；全部走 request_path 的官方原始路径）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OfficialAction:
    key: str
    label: str
    method: str
    path: str
    required_params: Tuple[str, ...] = ()
    # POST 参数位置：query = 走 query string；json = 走 JSON body。
    # 巨量算数（douyin/index/*）的 POST 官方要求 query string；
    # 蒲公英 / 花火 的 POST 走 JSON body。GET 恒走 query string。
    body_mode: str = "query"

    def describe_required(self) -> List[str]:
        return list(self.required_params)


@dataclass(frozen=True)
class OfficialPlatform:
    key: str
    label: str
    description: str
    actions: Tuple[OfficialAction, ...]

    def action(self, key: str) -> Optional[OfficialAction]:
        for action in self.actions:
            if action.key == key:
                return action
        return None


PLATFORMS: Tuple[OfficialPlatform, ...] = (
    OfficialPlatform(
        key="douyin_juliang",
        label="抖音巨量（巨量算数）",
        description="巨量算数：热点词、实时热点、多关键词热度趋势、达人推荐搜索（不含巨量引擎/千川广告数据）",
        actions=(
            OfficialAction(
                key="hot_words",
                label="热点词",
                method="GET",
                path="/api/v1/douyin/index/fetch_hot_words",
            ),
            OfficialAction(
                key="hot_topic",
                label="实时热点",
                method="GET",
                path="/api/v1/douyin/index/fetch_current_hot_topic",
            ),
            OfficialAction(
                key="keyword_trend",
                label="多关键词热度趋势",
                method="POST",
                path="/api/v1/douyin/index/fetch_multi_keyword_hot_trend",
                required_params=("keyword_list", "start_date", "end_date"),
            ),
            OfficialAction(
                key="daren_search",
                label="达人推荐搜索",
                method="POST",
                path="/api/v1/douyin/index/fetch_daren_sug_great_user_list",
                required_params=("keyword",),
            ),
        ),
    ),
    OfficialPlatform(
        key="xingtu",
        label="星图",
        description="抖音星图：达人搜索、达人详情、达人商业榜、KOL ID 查询",
        actions=(
            OfficialAction(
                key="search_creator",
                label="达人搜索",
                method="GET",
                path="/api/v1/douyin/xingtu_v2/search_creator",
            ),
            OfficialAction(
                key="creator_detail",
                label="达人详情",
                method="GET",
                path="/api/v1/douyin/xingtu_v2/get_author_base_info",
                required_params=("o_author_id",),
            ),
            OfficialAction(
                key="ranking",
                label="达人商业榜",
                method="GET",
                path="/api/v1/douyin/xingtu_v2/get_ranking_list_data",
                required_params=("code", "qualifier", "version", "period", "date"),
            ),
            OfficialAction(
                key="kolid",
                label="KOL ID 查询",
                method="GET",
                path="/api/v1/douyin/xingtu_v2/get_xingtu_kolid_by_uid",
                required_params=("uid",),
            ),
        ),
    ),
    OfficialPlatform(
        key="xiaohongshu_pgy",
        label="小红书蒲公英",
        description="小红书蒲公英：博主广场、博主详情、内容广场、关键词概览",
        actions=(
            OfficialAction(
                key="bloggers",
                label="博主广场",
                method="POST",
                path="/api/v1/xiaohongshu/pgy/get_blogger_list",
                required_params=(
                    "page_num",
                    "page_size",
                    "keyword",
                    "column",
                    "sort",
                    "search_type",
                ),
                body_mode="json",
            ),
            OfficialAction(
                key="blogger_detail",
                label="博主详情",
                method="POST",
                path="/api/v1/xiaohongshu/pgy/get_blogger_detail",
                required_params=("user_id",),
                body_mode="json",
            ),
            OfficialAction(
                key="content_square",
                label="内容广场",
                method="POST",
                path="/api/v1/xiaohongshu/pgy/get_content_square",
                required_params=("biz_type", "page_num", "page_size"),
                body_mode="json",
            ),
            OfficialAction(
                key="keyword_stat",
                label="关键词概览",
                method="POST",
                path="/api/v1/xiaohongshu/pgy/get_keyword_stat",
                required_params=("search_word",),
                body_mode="json",
            ),
        ),
    ),
    OfficialPlatform(
        key="bilibili_huahuo",
        label="B站花火",
        description="B站花火：UP主搜索、UP主详情/基础信息、热门UP主榜、热门视频榜",
        actions=(
            OfficialAction(
                key="search_upper",
                label="搜索UP主",
                method="POST",
                path="/api/v1/bilibili/huahuo/search_upper",
                # 官方要求 nickname_or_mids 或 main_search 二选一，见 _validate_params
                required_params=("nickname_or_mids 或 main_search",),
                body_mode="json",
            ),
            OfficialAction(
                key="upper_detail",
                label="UP主详情",
                method="GET",
                path="/api/v1/bilibili/huahuo/upper_detail",
                required_params=("upper_mid",),
            ),
            OfficialAction(
                key="upper_base_info",
                label="UP主基础信息",
                method="GET",
                path="/api/v1/bilibili/huahuo/upper_base_info",
                required_params=("mid",),
            ),
            OfficialAction(
                key="popular_up_list",
                label="热门UP主榜",
                method="GET",
                path="/api/v1/bilibili/huahuo/popular_up_list",
            ),
            OfficialAction(
                key="popular_avid_list",
                label="热门视频榜",
                method="GET",
                path="/api/v1/bilibili/huahuo/popular_avid_list",
            ),
        ),
    ),
)

_PLATFORM_MAP: Dict[str, OfficialPlatform] = {p.key: p for p in PLATFORMS}


def get_platform(platform: str) -> OfficialPlatform:
    """按 key 取平台目录，未知时抛中文错误并列出可用值。"""
    item = _PLATFORM_MAP.get((platform or "").strip())
    if item is None:
        available = ", ".join(p.key for p in PLATFORMS)
        raise UnknownPlatformError(
            f"未知平台：{platform or '（空）'}；可用平台：{available}"
        )
    return item


def get_action(platform: str, action: str) -> OfficialAction:
    """按 platform + action 取端点定义，未知时抛中文错误并列出可用动作。"""
    item = get_platform(platform)
    found = item.action((action or "").strip())
    if found is None:
        available = ", ".join(a.key for a in item.actions)
        raise UnknownActionError(
            f"未知动作：{action or '（空）'}；平台 {item.key} 可用动作：{available}"
        )
    return found


def build_catalog() -> Dict[str, Any]:
    """GET /catalog 的数据体（静态目录，不依赖 TikHub 配置）。"""
    return {
        "platforms": [
            {
                "key": p.key,
                "label": p.label,
                "description": p.description,
                "actions": [
                    {
                        "key": a.key,
                        "label": a.label,
                        "method": a.method,
                        "path": a.path,
                        "required_params": a.describe_required(),
                    }
                    for a in p.actions
                ],
            }
            for p in PLATFORMS
        ]
    }


# ---------------------------------------------------------------------------
# 响应归一化
# ---------------------------------------------------------------------------


def _iter_lists(node: Any, depth: int = 0):
    """深度优先遍历，产出 (key, list) —— 用于按优先键名/首次出现找列表字段。"""
    if depth > 12:
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, list):
                yield key, value
        for value in node.values():
            if isinstance(value, dict):
                yield from _iter_lists(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            if isinstance(value, dict):
                yield from _iter_lists(value, depth + 1)


def extract_items(data: Any) -> Tuple[List[Any], bool]:
    """从 data 中递归找第一个「列表字段」。

    优先键名 ``list/items/data/authors/users/bloggers/videos/result/rows``（按该顺序
    全树搜索），找不到时退化为「任意第一个列表字段」。返回 ``(items, found)``。
    """
    if isinstance(data, list):
        return data, True
    if not isinstance(data, dict):
        return [], False

    for preferred in _PRIORITY_LIST_KEYS:
        for key, value in _iter_lists(data):
            if key == preferred:
                return value, True
    for _key, value in _iter_lists(data):
        return value, True
    return [], False


def _extract_total(data: Any, depth: int = 0) -> int:
    """尽量从 data.total / data.count 取总条数（容错，取不到返回 0）。

    蒲公英等平台响应会多包一层信封（``data.data``），因此对常见信封字段
    （data/result/response/resp）递归下钻。
    """
    if not isinstance(data, dict) or depth > 4:
        return 0
    for key in ("total", "total_count", "totalCount", "count"):
        value = data.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    # 常见分页信封：pagination.total / page.total
    for nested_key in ("pagination", "page", "page_info", "pageInfo"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            total = _extract_total(nested, depth + 1)
            if total:
                return total
    # 蒲公英等双层信封：data.data / data.result / data.response
    for envelope_key in ("data", "result", "response", "resp"):
        nested = data.get(envelope_key)
        if isinstance(nested, dict):
            total = _extract_total(nested, depth + 1)
            if total:
                return total
    return 0


def normalize_payload(payload: Any) -> Dict[str, Any]:
    """把 TikHub 响应归一化为 {items, count, raw, data}。"""
    raw = payload if isinstance(payload, dict) else {"data": payload}
    if isinstance(raw, dict) and "data" in raw:
        data = raw.get("data")
    else:
        # 兼容「payload 本身就是数据对象」的情况（无 code/data 信封）
        data = raw
    items, found = extract_items(data)
    count = len(items) if found else _extract_total(data)
    return {
        "items": items[:_MAX_ITEMS],
        "count": count,
        "raw": raw,
        "data": data,
    }


# ---------------------------------------------------------------------------
# 服务实现
# ---------------------------------------------------------------------------


_UNSET = object()


def _default_client_factory():
    """延迟取 TikHub 客户端（便于测试注入/替换）。"""
    from myUtils.tikhub_client import get_tikhub_client

    return get_tikhub_client()


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, dict, tuple)) and not value:
        return True
    return False


def _clean_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """剔除空值，避免把 None/空串当业务参数传给 TikHub。"""
    return {key: value for key, value in params.items() if not _is_missing(value)}


def _validate_params(action: OfficialAction, platform_key: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """按目录里的 required_params 校验参数，返回剔除空值后的参数。"""
    cleaned = _clean_params(params)
    missing: List[str] = []
    for required in action.required_params:
        if " 或 " in required:
            candidates = [part.strip() for part in required.split(" 或 ") if part.strip()]
            if not any(candidate in cleaned for candidate in candidates):
                missing.append(required)
        elif required not in cleaned:
            missing.append(required)
    if missing:
        raise InvalidParamsError(
            f"缺少必填参数：{'、'.join(missing)}（动作 {platform_key}.{action.key}）"
        )
    return cleaned


def _short_error(exc: BaseException) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text if len(text) <= 300 else text[:300] + "…"


class OfficialDataHub:
    """官方数据中台：查询 + 快照持久化 + 历史。"""

    def __init__(self, db_path: Optional[str] = None, client: Any = _UNSET) -> None:
        self._db_path = str(db_path or settings.DATABASE_PATH)
        self._client = client

    # ------------------------------------------------------------------ 配置
    def _resolve_client(self) -> Any:
        if self._client is not _UNSET:
            return self._client
        return _default_client_factory()

    # ------------------------------------------------------------------ 目录
    def health(self) -> Dict[str, Any]:
        """GET /health：是否已配置 TikHub + 支持的平台 key（绝不返回 key 内容）。"""
        try:
            configured = self._resolve_client() is not None
        except Exception:
            configured = False
        return {
            "configured": configured,
            "platforms": [p.key for p in PLATFORMS],
        }

    def catalog(self) -> Dict[str, Any]:
        return build_catalog()

    # ------------------------------------------------------------------ 查询
    async def query(
        self,
        platform: str,
        action: str,
        params: Optional[Dict[str, Any]] = None,
        persist: bool = True,
    ) -> Dict[str, Any]:
        """调用 TikHub 官方接口并归一化；persist=True（默认）时写入快照。"""
        started = time.perf_counter()
        platform_spec = get_platform(platform)
        action_spec = get_action(platform_spec.key, action)
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise InvalidParamsError("查询参数 params 必须是对象（JSON Object）")
        final_params = _validate_params(action_spec, platform_spec.key, params)

        client = self._resolve_client()
        if client is None:
            raise TikHubNotConfiguredError(NO_KEY_MESSAGE)

        fallback_specs: Dict[Tuple[str, str], Tuple[str, str, Dict[str, Any]]] = {
            ("douyin_juliang", "hot_words"): ("GET", "/api/v1/douyin/billboard/fetch_hot_total_list", {}),
            ("douyin_juliang", "hot_topic"): ("GET", "/api/v1/douyin/billboard/fetch_hot_rise_list", {}),
            ("xingtu", "search_creator"): ("GET", "/api/v1/douyin/xingtu/search_kol_v1", final_params),
            ("xingtu", "creator_detail"): ("GET", "/api/v1/douyin/xingtu/kol_base_info_v1", {"kolId": final_params.get("o_author_id", "")}),
            ("xingtu", "kolid"): ("GET", "/api/v1/douyin/xingtu/get_xingtu_kolid_by_uid", final_params),
        }

        try:
            if action_spec.method.upper() == "POST" and action_spec.body_mode == "json":
                payload = await client.request_path(
                    action_spec.path,
                    method="POST",
                    json_body=final_params,
                )
            elif action_spec.method.upper() == "POST":
                # 巨量算数（douyin/index/*）的 POST 参数官方要求走 query string
                payload = await client.request_path(
                    action_spec.path,
                    method="POST",
                    params=final_params or None,
                )
            else:
                payload = await client.request_path(
                    action_spec.path,
                    method="GET",
                    params=final_params or None,
                )
        except OfficialDataError:
            raise
        except Exception as exc:  # httpx / JSON / 网络异常统一转中文
            err_msg = _short_error(exc)
            fb = fallback_specs.get((platform_spec.key, action_spec.key))
            if "403" in err_msg and fb is not None:
                fb_method, fb_path, fb_params = fb
                try:
                    payload = await client.request_path(
                        fb_path,
                        method=fb_method,
                        params=fb_params or None,
                    )
                except Exception as fb_exc:
                    raise TikHubRequestError(
                        f"TikHub 请求失败（主接口 403 且备用接口也失败）：{_short_error(fb_exc)}"
                    ) from fb_exc
            elif "403" in err_msg:
                raise TikHubRequestError(
                    f"当前 TikHub API Key 未勾选该接口权限（{action_spec.path} 返回 403）。请在 TikHub 后台为 Key 补充对应 Scope，或改用「自有浏览器登录态直采」。"
                ) from exc
            else:
                raise TikHubRequestError(f"TikHub 请求失败：{err_msg}") from exc

        if not isinstance(payload, dict):
            payload = {"data": payload}
        envelope_code = payload.get("code")
        if envelope_code not in (None, 0, 200, "200"):
            message = payload.get("message_zh") or payload.get("message") or "未知错误"
            raise TikHubRequestError(f"TikHub 接口返回错误：{message}")

        normalized = normalize_payload(payload)
        snapshot_id: Optional[int] = None
        persisted = False
        if persist:
            snapshot_id = self._save_snapshot(
                platform=platform_spec.key,
                action=action_spec.key,
                params=final_params,
                item_count=normalized["count"],
                payload=payload,
            )
            persisted = True

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return {
            "platform": platform_spec.key,
            "action": action_spec.key,
            "items": normalized["items"],
            "count": normalized["count"],
            "raw": normalized["raw"],
            "snapshot_id": snapshot_id,
            "persisted": persisted,
            "elapsed_ms": elapsed_ms,
        }

    # ------------------------------------------------------------------ 快照
    def _connect(self) -> sqlite3.Connection:
        path = Path(self._db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute(_SNAPSHOT_TABLE_SQL)

    def _save_snapshot(
        self,
        *,
        platform: str,
        action: str,
        params: Dict[str, Any],
        item_count: int,
        payload: Any,
    ) -> int:
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with closing(self._connect()) as conn:
            self._ensure_schema(conn)
            cursor = conn.execute(
                "INSERT INTO official_data_snapshots"
                " (platform, action, params, item_count, payload, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    platform,
                    action,
                    json.dumps(params, ensure_ascii=False),
                    int(item_count or 0),
                    json.dumps(payload, ensure_ascii=False),
                    created_at,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid or 0)

    def history(self, platform: Optional[str] = None, limit: int = _DEFAULT_HISTORY_LIMIT) -> Dict[str, Any]:
        """GET /history：回收记录列表（按时间倒序）。"""
        platform_key: Optional[str] = None
        if platform:
            platform_key = get_platform(platform).key
        try:
            limit_int = int(limit)
        except (TypeError, ValueError):
            limit_int = _DEFAULT_HISTORY_LIMIT
        limit_int = max(1, min(limit_int, _MAX_HISTORY_LIMIT))

        sql = (
            "SELECT id, platform, action, params, item_count, created_at"
            " FROM official_data_snapshots"
        )
        args: List[Any] = []
        if platform_key:
            sql += " WHERE platform = ?"
            args.append(platform_key)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit_int)

        rows: List[Dict[str, Any]] = []
        with closing(self._connect()) as conn:
            self._ensure_schema(conn)
            for row in conn.execute(sql, args).fetchall():
                params_obj = _loads_or_none(row["params"])
                rows.append(
                    {
                        "id": row["id"],
                        "platform": row["platform"],
                        "action": row["action"],
                        "params_summary": _params_summary(params_obj),
                        "item_count": int(row["item_count"] or 0),
                        "created_at": row["created_at"] or "",
                    }
                )
        return {"items": rows}

    def snapshot(self, snapshot_id: int) -> Dict[str, Any]:
        """GET /history/{id}：单条快照详情 + 解析后的 payload。"""
        try:
            wanted = int(snapshot_id)
        except (TypeError, ValueError):
            raise SnapshotNotFoundError(f"快照不存在：{snapshot_id}")
        with closing(self._connect()) as conn:
            self._ensure_schema(conn)
            row = conn.execute(
                "SELECT * FROM official_data_snapshots WHERE id = ?", (wanted,)
            ).fetchone()
        if row is None:
            raise SnapshotNotFoundError(f"快照不存在：{wanted}")
        params_obj = _loads_or_none(row["params"])
        payload_obj = _loads_or_none(row["payload"])
        return {
            "id": row["id"],
            "platform": row["platform"],
            "action": row["action"],
            "params": params_obj,
            "params_summary": _params_summary(params_obj),
            "item_count": int(row["item_count"] or 0),
            "created_at": row["created_at"] or "",
            "payload": payload_obj,
        }

    def delete_snapshot(self, snapshot_id: int) -> bool:
        with closing(self._connect()) as conn:
            self._ensure_schema(conn)
            cur = conn.execute("DELETE FROM official_data_snapshots WHERE id = ?", (int(snapshot_id),))
            conn.commit()
            return cur.rowcount > 0

    def count_snapshots(self, platform: str) -> int:
        with closing(self._connect()) as conn:
            self._ensure_schema(conn)
            return int(conn.execute(
                "SELECT COUNT(*) FROM official_data_snapshots WHERE platform = ?", (platform,),
            ).fetchone()[0])

    def clear_snapshots(self, platform: Optional[str] = None, *, expected_count: Optional[int] = None) -> int:
        with closing(self._connect()) as conn:
            self._ensure_schema(conn)
            if expected_count is not None:
                if not platform or platform == "all":
                    raise ValueError("请指定具体平台")
                conn.execute("BEGIN IMMEDIATE")
                count = conn.execute(
                    "SELECT COUNT(*) FROM official_data_snapshots WHERE platform = ?", (platform,),
                ).fetchone()[0]
                if count != expected_count:
                    raise ValueError("条数已变动，请重新预览")
            if platform and platform != "all":
                cur = conn.execute("DELETE FROM official_data_snapshots WHERE platform = ?", (platform,))
            else:
                cur = conn.execute("DELETE FROM official_data_snapshots")
            conn.commit()
            return int(cur.rowcount or 0)


def _loads_or_none(value: Any) -> Any:
    if value is None or value == "":
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _params_summary(params: Any, max_len: int = 160) -> str:
    """把参数对象压成一行摘要，供回收记录列表展示。"""
    if not params:
        return ""
    if isinstance(params, dict):
        parts = [f"{key}={value}" for key, value in params.items()]
        text = ", ".join(parts)
    else:
        text = str(params)
    return text if len(text) <= max_len else text[:max_len] + "…"


__all__ = [
    "NO_KEY_MESSAGE",
    "OfficialAction",
    "OfficialDataError",
    "OfficialDataHub",
    "OfficialPlatform",
    "PLATFORMS",
    "SnapshotNotFoundError",
    "TikHubNotConfiguredError",
    "TikHubRequestError",
    "UnknownActionError",
    "UnknownPlatformError",
    "build_catalog",
    "extract_items",
    "get_action",
    "get_platform",
    "normalize_payload",
]
