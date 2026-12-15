"""创作者中心官媒直连数据存储与分析服务（兼容 Chrome 采集插件协议）。

面向本项目核心四平台（抖音、小红书、B站、视频号）并兼容微博、公众号，
完整沉淀来自创作者中心（Creator Center）的两类深度数据：
1. 作品级深度指标（``official_media_works``）：
   - 通用：views / likes / comments / shares / favorites / cover_url / duration / visibility / publish_status
   - 视频号创作者后台：真实播放量 readCount、完播率 fullPlayRate、均播时长 avgPlayTimeSec、作品涨粉 followCount
   - B站创作中心：硬币 coin、弹幕 danmaku
   - 抖音创作者中心：官方 aweme_id、播放/点赞/评论/收藏/分享、可见性、均播/完播（若接口返回）
   - 小红书创作者中心：曝光/阅读、点赞/评论/收藏/分享、可见性
2. 账号 30 天日级运营指标（``official_media_daily``）：
   - 流量与互动：views / likes / comments / shares / favorites
   - 粉丝增长：followers_total / net_followers / new_followers / unfollows
   - 扩展：profile_visits / published_count / recommendations / coin_count / danmaku_count

入库时采用幂等 Upsert，并自动将视频平台作品同步回写至 ``video_analytics``，
使「数据中心（/analytics）」同步获得视频号真实播放量等创作者中心字段。
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi_app.core.config import settings

SUPPORTED_PLATFORMS: Tuple[str, ...] = (
    "douyin",
    "xiaohongshu",
    "bilibili",
    "channels",
    "weibo",
    "wechat",
)

CORE_PLATFORMS: Tuple[str, ...] = (
    "douyin",
    "xiaohongshu",
    "bilibili",
    "channels",
)

PLATFORM_META: Dict[str, Dict[str, Any]] = {
    "douyin": {
        "key": "douyin",
        "label": "抖音",
        "core": True,
        "creator_url": "https://creator.douyin.com/creator-micro/home",
        "work_fields": ["播放量", "5秒完播/跳出率", "2秒跳出率", "完播率", "平均播放时长", "点赞/评论/收藏/分享", "作品涨粉", "封面/可见性"],
        "daily_fields": ["日播放", "日点赞", "日评论", "日分享", "总粉丝", "净增/新增/取关", "主页访问", "当日发文"],
    },
    "xiaohongshu": {
        "key": "xiaohongshu",
        "label": "小红书",
        "core": True,
        "creator_url": "https://creator.xiaohongshu.com/new/note-manager",
        "work_fields": ["曝光量", "封面点击率(CTR)", "观看/阅读", "平均观看时长", "点赞/评论/收藏/分享", "笔记涨粉", "可见性"],
        "daily_fields": ["日阅读", "日点赞", "日评论", "日收藏", "日分享", "总粉丝", "净增/新增/取关", "主页访问"],
    },
    "bilibili": {
        "key": "bilibili",
        "label": "B站",
        "core": True,
        "creator_url": "https://member.bilibili.com/platform/home",
        "work_fields": ["播放量", "硬币", "弹幕", "点赞/评论/收藏/分享", "封面点击率", "完播率/均播时长", "作品涨粉"],
        "daily_fields": ["日播放", "日点赞", "日评论", "日收藏", "日分享", "日硬币", "日弹幕", "净增/总粉丝"],
    },
    "channels": {
        "key": "channels",
        "label": "视频号",
        "core": True,
        "creator_url": "https://channels.weixin.qq.com/platform/post/list",
        "work_fields": ["真实播放量", "完播率", "平均播放时长", "5秒留存/跳出", "作品涨粉", "推荐数", "赞/评/藏/转"],
        "daily_fields": ["日播放", "日点赞", "日评论", "日转发", "日推荐", "总粉丝", "净增/新增/取关"],
    },
    "weibo": {
        "key": "weibo",
        "label": "微博",
        "core": False,
        "creator_url": "https://e.weibo.com/v1/eps/manage/home",
        "work_fields": ["阅读数", "点赞", "评论", "转发"],
        "daily_fields": ["日阅读", "日点赞", "日评论", "日转发", "净增/新增/取关", "当日发博"],
    },
    "wechat": {
        "key": "wechat",
        "label": "公众号/服务号",
        "core": False,
        "creator_url": "https://mp.weixin.qq.com/",
        "work_fields": ["阅读数", "点赞", "评论", "分享", "在看/推荐", "划线数"],
        "daily_fields": ["日阅读人数", "日分享人数", "日收藏人数", "来源点击"],
    },
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS official_media_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    public_account_id TEXT NOT NULL,
    account_name TEXT NOT NULL,
    source_page TEXT,
    followers_total INTEGER,
    last_synced_at TEXT,
    last_window_label TEXT,
    collector_version TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(platform, public_account_id)
);

CREATE TABLE IF NOT EXISTS official_media_works (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    public_account_id TEXT NOT NULL,
    account_name TEXT NOT NULL,
    work_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    work_url TEXT,
    cover_url TEXT,
    duration INTEGER,
    published_at TEXT,
    publish_status TEXT DEFAULT '已发布',
    visibility TEXT DEFAULT '公开',
    views INTEGER,
    likes INTEGER,
    comments INTEGER,
    shares INTEGER,
    favorites INTEGER,
    full_play_rate REAL,
    avg_play_time_sec REAL,
    bounce_rate_5s REAL,
    completion_rate_5s REAL,
    bounce_rate_2s REAL,
    cover_ctr REAL,
    follow_count INTEGER,
    coin_count INTEGER,
    danmaku_count INTEGER,
    exposure_count INTEGER,
    extra_metrics TEXT,
    last_run_id TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(platform, public_account_id, work_id)
);

CREATE INDEX IF NOT EXISTS idx_om_works_platform_pub
    ON official_media_works(platform, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_om_works_account
    ON official_media_works(platform, public_account_id);

CREATE TABLE IF NOT EXISTS official_media_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    public_account_id TEXT NOT NULL,
    account_name TEXT NOT NULL,
    stat_date TEXT NOT NULL,
    views INTEGER,
    likes INTEGER,
    comments INTEGER,
    shares INTEGER,
    favorites INTEGER,
    followers_total INTEGER,
    net_followers INTEGER,
    new_followers INTEGER,
    unfollows INTEGER,
    profile_visits INTEGER,
    published_count INTEGER,
    recommendations INTEGER,
    coin_count INTEGER,
    danmaku_count INTEGER,
    extra_metrics TEXT,
    last_run_id TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(platform, public_account_id, stat_date)
);

CREATE INDEX IF NOT EXISTS idx_om_daily_platform_date
    ON official_media_daily(platform, stat_date DESC);

CREATE TABLE IF NOT EXISTS official_media_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    public_account_id TEXT NOT NULL,
    account_name TEXT NOT NULL,
    source_page TEXT,
    window_label TEXT,
    collector_version TEXT,
    source_type TEXT DEFAULT 'chrome_extension',
    works_total INTEGER DEFAULT 0,
    works_inserted INTEGER DEFAULT 0,
    works_updated INTEGER DEFAULT 0,
    daily_total INTEGER DEFAULT 0,
    daily_inserted INTEGER DEFAULT 0,
    daily_updated INTEGER DEFAULT 0,
    synced_analytics INTEGER DEFAULT 0,
    started_at TEXT,
    finished_at TEXT NOT NULL,
    status TEXT DEFAULT 'ok'
);

CREATE INDEX IF NOT EXISTS idx_om_runs_finished
    ON official_media_runs(finished_at DESC);
"""


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(round(val))
    if isinstance(val, str):
        s = val.strip().replace(",", "")
        if not s:
            return None
        try:
            return int(round(float(s)))
        except ValueError:
            return None
    return None


def _opt_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip().replace("%", "").replace(",", "")
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _normalize_date(raw: Any) -> Optional[str]:
    if not raw:
        return None
    text = str(raw).strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return None


def _normalize_published_date_for_analytics(raw: Any) -> Optional[str]:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    # Keep ISO timestamp up to seconds if present (matches existing analytics_db format)
    if "T" in text:
        base = text.replace("Z", "").split("+")[0].split(".")[0]
        return base[:19]
    return text[:19]


def _parse_json(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# Collector Key 管理（存放在运行数据目录，绝不入库到 Git）
# ---------------------------------------------------------------------------


def _collector_config_path() -> Path:
    return Path(settings.DATA_DIR) / "official_media_collector_config.json"


def _load_or_init_collector_config() -> Dict[str, Any]:
    env_key = (os.getenv("PRISM_COLLECTOR_KEY") or "").strip()
    path = _collector_config_path()
    data: Dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    if env_key:
        return {
            "collector_key": env_key,
            "key_label": data.get("key_label") or "环境变量 PRISM_COLLECTOR_KEY",
            "source": "env",
            "updated_at": data.get("updated_at") or _now_iso(),
        }
    if not data.get("collector_key"):
        data = {
            "collector_key": f"prism_col_{secrets.token_hex(16)}",
            "key_label": f"Prism 工作区直连密钥 ({settings.WORKSPACE_ID})",
            "source": "runtime_file",
            "updated_at": _now_iso(),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def get_collector_config() -> Dict[str, Any]:
    cfg = _load_or_init_collector_config()
    key = str(cfg.get("collector_key") or "")
    masked = f"{key[:10]}...{key[-4:]}" if len(key) > 16 else "***"
    return {
        "workspace_id": settings.WORKSPACE_ID,
        "key_label": cfg.get("key_label") or "Prism 采集密钥",
        "collector_key": key,
        "masked_key": masked,
        "source": cfg.get("source") or "runtime_file",
        "updated_at": cfg.get("updated_at") or "",
        "ingest_path": "/api/v1/official-data/collector/ingest",
        "compat_ingest_path": "/openapi/brand/official-media/ingest",
        "compat_health_path": "/openapi/brand/official-media/health",
        "platforms": [PLATFORM_META[p] for p in SUPPORTED_PLATFORMS],
    }


def rotate_collector_key() -> Dict[str, Any]:
    path = _collector_config_path()
    data = {
        "collector_key": f"prism_col_{secrets.token_hex(16)}",
        "key_label": f"Prism 工作区直连密钥 ({settings.WORKSPACE_ID})",
        "source": "runtime_file",
        "updated_at": _now_iso(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return get_collector_config()


def _miaoda_config_path() -> Path:
    return Path(settings.DATA_DIR) / "miaoda_config.json"


def get_miaoda_config() -> Dict[str, Any]:
    """飞书妙搭推送配置（地址 + 采集密钥）。

    优先级：环境变量 > runtime-data 配置文件 > 空。密钥只落运行目录，不进 Git。
    """
    data: Dict[str, Any] = {}
    path = _miaoda_config_path()
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:  # noqa: BLE001
            data = {}
    env_url = (os.getenv("PRISM_MIAODA_URL") or "").strip()
    env_key = (os.getenv("PRISM_MIAODA_COLLECTOR_KEY") or "").strip()
    url = env_url or str(data.get("miaoda_url") or "").strip()
    key = env_key or str(data.get("collector_key") or "").strip()
    return {
        "miaoda_url": url,
        "collector_key": key,
        "masked_key": f"{key[:12]}...{key[-6:]}" if len(key) > 20 else ("***" if key else ""),
        "source": "env" if (env_url or env_key) else ("runtime_file" if data else "unset"),
        "updated_at": data.get("updated_at") or "",
        "configured": bool(url),
    }


def save_miaoda_config(*, miaoda_url: str, collector_key: str) -> Dict[str, Any]:
    """写入妙搭推送配置（地址做了基本校验，密钥原样存运行目录）。"""
    url = (miaoda_url or "").strip().rstrip("/")
    if url and not url.startswith("http"):
        raise ValueError("飞书妙搭地址必须以 http:// 或 https:// 开头")
    path = _miaoda_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "miaoda_url": url,
        "collector_key": (collector_key or "").strip(),
        "key_label": "飞书妙搭官媒直连",
        "source": "runtime_file",
        "updated_at": _now_iso(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return get_miaoda_config()


def verify_collector_key(
    provided_key: Optional[str],
    auth_header: Optional[str] = None,
    *,
    is_local_trusted: bool = False,
) -> Tuple[bool, str]:
    """验证 Chrome 插件传入的 X-Collector-Key 或 Authorization。

    - 若提供了密钥，则与当前工作区密钥（或环境变量）比对；
    - 兼容原插件 `gatewayKey::userKey` 拆包后的双头形式；
    - 本机回环 / 容器内网在未强制开启 `PRISM_COLLECTOR_STRICT_AUTH=1` 时也允许平滑接入。
    """
    cfg = _load_or_init_collector_config()
    expected = str(cfg.get("collector_key") or "").strip()
    label = str(cfg.get("key_label") or "Prism 直连采集")

    candidates: List[str] = []
    if provided_key and provided_key.strip():
        candidates.append(provided_key.strip())
    if auth_header and auth_header.strip():
        raw = auth_header.strip()
        if raw.lower().startswith("bearer "):
            candidates.append(raw[7:].strip())
        else:
            candidates.append(raw)

    if expected and any(secrets.compare_digest(c, expected) for c in candidates):
        return True, label

    strict = (os.getenv("PRISM_COLLECTOR_STRICT_AUTH") or "").strip() == "1"
    if not strict and is_local_trusted:
        return True, f"{label}（本机信任通道）"

    return False, "采集密钥无效，请在 Prism 官方数据中台 → 插件接入 复制最新密钥"


# ---------------------------------------------------------------------------
# 核心存储与分析服务
# ---------------------------------------------------------------------------


class OfficialMediaStore:
    """创作者中心官媒数据 SQLite 存储（按当前工作区隔离）。"""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        self._db_path = Path(db_path or settings.DATABASE_PATH)

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def ensure_schema(self, conn: Optional[sqlite3.Connection] = None) -> None:
        def _apply(c: sqlite3.Connection) -> None:
            c.executescript(_SCHEMA_SQL)
            existing = {
                row[1]
                for row in c.execute("PRAGMA table_info(official_media_works)").fetchall()
            }
            migrations = {
                "bounce_rate_5s": "REAL",
                "completion_rate_5s": "REAL",
                "bounce_rate_2s": "REAL",
                "cover_ctr": "REAL",
            }
            for col, col_type in migrations.items():
                if col not in existing:
                    c.execute(f"ALTER TABLE official_media_works ADD COLUMN {col} {col_type}")

        if conn is not None:
            _apply(conn)
            return
        with closing(self._connect()) as c:
            _apply(c)
            c.commit()

    def counts(self) -> Dict[str, int]:
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            accounts = conn.execute("SELECT COUNT(*) FROM official_media_accounts").fetchone()[0]
            works = conn.execute("SELECT COUNT(*) FROM official_media_works").fetchone()[0]
            daily = conn.execute("SELECT COUNT(*) FROM official_media_daily").fetchone()[0]
            runs = conn.execute("SELECT COUNT(*) FROM official_media_runs").fetchone()[0]
        return {
            "accounts": int(accounts),
            "works": int(works),
            "daily": int(daily),
            "runs": int(runs),
        }

    # ------------------------------------------------------------------ 入库
    def ingest(
        self,
        payload: Dict[str, Any],
        *,
        sync_to_analytics: bool = True,
        source_type: str = "chrome_extension",
    ) -> Dict[str, Any]:
        platform = str(payload.get("platform") or "").strip().lower()
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(
                f"不支持的平台：{platform or '（空）'}；支持：{', '.join(SUPPORTED_PLATFORMS)}"
            )

        public_account_id = str(payload.get("publicAccountId") or payload.get("public_account_id") or "").strip()
        account_name = str(payload.get("accountName") or payload.get("account_name") or "").strip()
        if not public_account_id or not account_name:
            raise ValueError("缺少账号稳定标识 publicAccountId 或账号名称 accountName")

        run_id = str(payload.get("runId") or payload.get("run_id") or f"run_{secrets.token_hex(8)}").strip()
        source_page = str(payload.get("sourcePage") or payload.get("source_page") or "").strip() or None
        window_label = str(payload.get("windowLabel") or payload.get("window_label") or "").strip() or None
        collector_version = str(payload.get("collectorVersion") or payload.get("collector_version") or "").strip() or "1.3.0"
        started_at = str(payload.get("startedAt") or payload.get("started_at") or _now_iso()).strip()
        finished_at = _now_iso()

        raw_works = payload.get("works") if isinstance(payload.get("works"), list) else []
        raw_daily = payload.get("daily") if isinstance(payload.get("daily"), list) else []

        # 从日报或顶层提取最新总粉丝数
        latest_followers = _opt_int(payload.get("followersTotal") or payload.get("followers_total"))
        if latest_followers is None:
            for d in sorted(raw_daily, key=lambda x: str((x or {}).get("statDate") or ""), reverse=True):
                if isinstance(d, dict):
                    ft = _opt_int(d.get("followersTotal") or d.get("followers_total"))
                    if ft is not None:
                        latest_followers = ft
                        break

        works_inserted = 0
        works_updated = 0
        daily_inserted = 0
        daily_updated = 0
        normalized_works_for_analytics: List[Dict[str, Any]] = []

        with closing(self._connect()) as conn:
            self.ensure_schema(conn)

            # 1. Upsert account
            conn.execute(
                """
                INSERT INTO official_media_accounts (
                    platform, public_account_id, account_name, source_page,
                    followers_total, last_synced_at, last_window_label,
                    collector_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform, public_account_id) DO UPDATE SET
                    account_name = excluded.account_name,
                    source_page = COALESCE(excluded.source_page, official_media_accounts.source_page),
                    followers_total = COALESCE(excluded.followers_total, official_media_accounts.followers_total),
                    last_synced_at = excluded.last_synced_at,
                    last_window_label = COALESCE(excluded.last_window_label, official_media_accounts.last_window_label),
                    collector_version = COALESCE(excluded.collector_version, official_media_accounts.collector_version),
                    updated_at = excluded.updated_at
                """,
                (
                    platform,
                    public_account_id,
                    account_name,
                    source_page,
                    latest_followers,
                    finished_at,
                    window_label,
                    collector_version,
                    finished_at,
                    finished_at,
                ),
            )

            # 2. Upsert works
            for item in raw_works:
                if not isinstance(item, dict):
                    continue
                work_id = str(item.get("workId") or item.get("work_id") or "").strip()
                if not work_id:
                    continue

                extra = _parse_json(item.get("extraMetrics") or item.get("extra_metrics"))
                full_play_rate = _opt_float(
                    item.get("fullPlayRate")
                    if item.get("fullPlayRate") is not None
                    else extra.get("fullPlayRate")
                )
                avg_play_time_sec = _opt_float(
                    item.get("avgPlayTimeSec")
                    if item.get("avgPlayTimeSec") is not None
                    else extra.get("avgPlayTimeSec")
                )
                bounce_rate_5s = _opt_float(
                    item.get("bounceRate5s")
                    if item.get("bounceRate5s") is not None
                    else extra.get("bounceRate5s")
                )
                completion_rate_5s = _opt_float(
                    item.get("completionRate5s")
                    if item.get("completionRate5s") is not None
                    else extra.get("completionRate5s")
                )
                # 5秒跳出率与5秒完播率互为补数（仅在另一方已真实采集时推导）
                if bounce_rate_5s is None and completion_rate_5s is not None and 0.0 <= completion_rate_5s <= 100.0:
                    bounce_rate_5s = round(100.0 - completion_rate_5s, 2)
                elif completion_rate_5s is None and bounce_rate_5s is not None and 0.0 <= bounce_rate_5s <= 100.0:
                    completion_rate_5s = round(100.0 - bounce_rate_5s, 2)
                bounce_rate_2s = _opt_float(
                    item.get("bounceRate2s")
                    if item.get("bounceRate2s") is not None
                    else extra.get("bounceRate2s")
                )
                cover_ctr = _opt_float(
                    item.get("coverCtr")
                    if item.get("coverCtr") is not None
                    else extra.get("coverCtr")
                    if extra.get("coverCtr") is not None
                    else extra.get("clickRate")
                )
                follow_count = _opt_int(
                    item.get("followCount")
                    if item.get("followCount") is not None
                    else extra.get("followCount")
                )
                coin_count = _opt_int(
                    item.get("coin")
                    if item.get("coin") is not None
                    else extra.get("coin")
                )
                danmaku_count = _opt_int(
                    item.get("danmaku")
                    if item.get("danmaku") is not None
                    else extra.get("danmaku")
                )
                exposure_count = _opt_int(
                    item.get("exposureCount")
                    if item.get("exposureCount") is not None
                    else extra.get("exposureCount")
                )

                title = str(item.get("title") or "").strip()
                work_url = str(item.get("workUrl") or item.get("work_url") or "").strip() or None
                cover_url = str(item.get("coverUrl") or item.get("cover_url") or "").strip() or None
                duration = _opt_int(item.get("duration"))
                published_at = str(item.get("publishedAt") or item.get("published_at") or "").strip() or None
                publish_status = str(item.get("publishStatus") or item.get("publish_status") or "已发布").strip()
                visibility = str(item.get("visibility") or "公开").strip()
                views = _opt_int(item.get("views"))
                likes = _opt_int(item.get("likes"))
                comments = _opt_int(item.get("comments"))
                shares = _opt_int(item.get("shares"))
                favorites = _opt_int(item.get("favorites"))

                existed = conn.execute(
                    "SELECT 1 FROM official_media_works WHERE platform=? AND public_account_id=? AND work_id=?",
                    (platform, public_account_id, work_id),
                ).fetchone()

                conn.execute(
                    """
                    INSERT INTO official_media_works (
                        platform, public_account_id, account_name, work_id, title,
                        work_url, cover_url, duration, published_at, publish_status, visibility,
                        views, likes, comments, shares, favorites,
                        full_play_rate, avg_play_time_sec, bounce_rate_5s, completion_rate_5s,
                        bounce_rate_2s, cover_ctr, follow_count,
                        coin_count, danmaku_count, exposure_count,
                        extra_metrics, last_run_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(platform, public_account_id, work_id) DO UPDATE SET
                        account_name = excluded.account_name,
                        title = CASE WHEN excluded.title != '' THEN excluded.title ELSE official_media_works.title END,
                        work_url = COALESCE(excluded.work_url, official_media_works.work_url),
                        cover_url = COALESCE(excluded.cover_url, official_media_works.cover_url),
                        duration = COALESCE(excluded.duration, official_media_works.duration),
                        published_at = COALESCE(excluded.published_at, official_media_works.published_at),
                        publish_status = COALESCE(excluded.publish_status, official_media_works.publish_status),
                        visibility = COALESCE(excluded.visibility, official_media_works.visibility),
                        views = COALESCE(excluded.views, official_media_works.views),
                        likes = COALESCE(excluded.likes, official_media_works.likes),
                        comments = COALESCE(excluded.comments, official_media_works.comments),
                        shares = COALESCE(excluded.shares, official_media_works.shares),
                        favorites = COALESCE(excluded.favorites, official_media_works.favorites),
                        full_play_rate = COALESCE(excluded.full_play_rate, official_media_works.full_play_rate),
                        avg_play_time_sec = COALESCE(excluded.avg_play_time_sec, official_media_works.avg_play_time_sec),
                        bounce_rate_5s = COALESCE(excluded.bounce_rate_5s, official_media_works.bounce_rate_5s),
                        completion_rate_5s = COALESCE(excluded.completion_rate_5s, official_media_works.completion_rate_5s),
                        bounce_rate_2s = COALESCE(excluded.bounce_rate_2s, official_media_works.bounce_rate_2s),
                        cover_ctr = COALESCE(excluded.cover_ctr, official_media_works.cover_ctr),
                        follow_count = COALESCE(excluded.follow_count, official_media_works.follow_count),
                        coin_count = COALESCE(excluded.coin_count, official_media_works.coin_count),
                        danmaku_count = COALESCE(excluded.danmaku_count, official_media_works.danmaku_count),
                        exposure_count = COALESCE(excluded.exposure_count, official_media_works.exposure_count),
                        extra_metrics = excluded.extra_metrics,
                        last_run_id = excluded.last_run_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        platform,
                        public_account_id,
                        account_name,
                        work_id,
                        title,
                        work_url,
                        cover_url,
                        duration,
                        published_at,
                        publish_status,
                        visibility,
                        views,
                        likes,
                        comments,
                        shares,
                        favorites,
                        full_play_rate,
                        avg_play_time_sec,
                        bounce_rate_5s,
                        completion_rate_5s,
                        bounce_rate_2s,
                        cover_ctr,
                        follow_count,
                        coin_count,
                        danmaku_count,
                        exposure_count,
                        json.dumps(extra, ensure_ascii=False),
                        run_id,
                        finished_at,
                    ),
                )
                if existed:
                    works_updated += 1
                else:
                    works_inserted += 1

                if sync_to_analytics and platform in ("douyin", "xiaohongshu", "bilibili", "channels", "weibo", "wechat"):
                    normalized_works_for_analytics.append(
                        {
                            "work_id": work_id,
                            "title": title,
                            "work_url": work_url,
                            "cover_url": cover_url,
                            "duration": duration,
                            "published_at": published_at,
                            "views": views,
                            "likes": likes,
                            "comments": comments,
                            "shares": shares,
                            "favorites": favorites,
                            "creator_center": {
                                "publicAccountId": public_account_id,
                                "accountName": account_name,
                                "publishStatus": publish_status,
                                "visibility": visibility,
                                "fullPlayRate": full_play_rate,
                                "avgPlayTimeSec": avg_play_time_sec,
                                "bounceRate5s": bounce_rate_5s,
                                "completionRate5s": completion_rate_5s,
                                "bounceRate2s": bounce_rate_2s,
                                "coverCtr": cover_ctr,
                                "followCount": follow_count,
                                "coin": coin_count,
                                "danmaku": danmaku_count,
                                "exposureCount": exposure_count,
                                **extra,
                            },
                        }
                    )

            # 3. Upsert daily rows
            for row in raw_daily:
                if not isinstance(row, dict):
                    continue
                stat_date = _normalize_date(row.get("statDate") or row.get("stat_date"))
                if not stat_date:
                    continue
                extra = _parse_json(row.get("extraMetrics") or row.get("extra_metrics"))

                views = _opt_int(row.get("views"))
                likes = _opt_int(row.get("likes"))
                comments = _opt_int(row.get("comments"))
                shares = _opt_int(row.get("shares"))
                favorites = _opt_int(row.get("favorites"))
                followers_total = _opt_int(row.get("followersTotal") or row.get("followers_total"))
                net_followers = _opt_int(row.get("netFollowers") or row.get("net_followers"))
                new_followers = _opt_int(extra.get("newFollowers") if extra.get("newFollowers") is not None else row.get("newFollowers"))
                unfollows = _opt_int(extra.get("unfollows") if extra.get("unfollows") is not None else row.get("unfollows"))
                profile_visits = _opt_int(extra.get("profileVisits") if extra.get("profileVisits") is not None else row.get("profileVisits"))
                published_count = _opt_int(
                    extra.get("publishedVideos")
                    if extra.get("publishedVideos") is not None
                    else extra.get("publishedPosts")
                    if extra.get("publishedPosts") is not None
                    else row.get("publishedCount")
                )
                recommendations = _opt_int(extra.get("recommendations") if extra.get("recommendations") is not None else row.get("recommendations"))
                coin_count = _opt_int(extra.get("coins") if extra.get("coins") is not None else extra.get("coin"))
                danmaku_count = _opt_int(extra.get("danmaku"))

                existed_day = conn.execute(
                    "SELECT 1 FROM official_media_daily WHERE platform=? AND public_account_id=? AND stat_date=?",
                    (platform, public_account_id, stat_date),
                ).fetchone()

                conn.execute(
                    """
                    INSERT INTO official_media_daily (
                        platform, public_account_id, account_name, stat_date,
                        views, likes, comments, shares, favorites,
                        followers_total, net_followers, new_followers, unfollows,
                        profile_visits, published_count, recommendations,
                        coin_count, danmaku_count, extra_metrics, last_run_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(platform, public_account_id, stat_date) DO UPDATE SET
                        account_name = excluded.account_name,
                        views = COALESCE(excluded.views, official_media_daily.views),
                        likes = COALESCE(excluded.likes, official_media_daily.likes),
                        comments = COALESCE(excluded.comments, official_media_daily.comments),
                        shares = COALESCE(excluded.shares, official_media_daily.shares),
                        favorites = COALESCE(excluded.favorites, official_media_daily.favorites),
                        followers_total = COALESCE(excluded.followers_total, official_media_daily.followers_total),
                        net_followers = COALESCE(excluded.net_followers, official_media_daily.net_followers),
                        new_followers = COALESCE(excluded.new_followers, official_media_daily.new_followers),
                        unfollows = COALESCE(excluded.unfollows, official_media_daily.unfollows),
                        profile_visits = COALESCE(excluded.profile_visits, official_media_daily.profile_visits),
                        published_count = COALESCE(excluded.published_count, official_media_daily.published_count),
                        recommendations = COALESCE(excluded.recommendations, official_media_daily.recommendations),
                        coin_count = COALESCE(excluded.coin_count, official_media_daily.coin_count),
                        danmaku_count = COALESCE(excluded.danmaku_count, official_media_daily.danmaku_count),
                        extra_metrics = excluded.extra_metrics,
                        last_run_id = excluded.last_run_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        platform,
                        public_account_id,
                        account_name,
                        stat_date,
                        views,
                        likes,
                        comments,
                        shares,
                        favorites,
                        followers_total,
                        net_followers,
                        new_followers,
                        unfollows,
                        profile_visits,
                        published_count,
                        recommendations,
                        coin_count,
                        danmaku_count,
                        json.dumps(extra, ensure_ascii=False),
                        run_id,
                        finished_at,
                    ),
                )
                if existed_day:
                    daily_updated += 1
                else:
                    daily_inserted += 1

            conn.commit()

        # 4. Sync works back to video_analytics so /analytics Data Center gets real creator metrics too
        synced_analytics = 0
        if sync_to_analytics and normalized_works_for_analytics:
            synced_analytics = self._sync_works_to_video_analytics(
                platform=platform,
                public_account_id=public_account_id,
                account_name=account_name,
                works=normalized_works_for_analytics,
                collected_at=finished_at,
            )

        # 5. Record run audit
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            conn.execute(
                """
                INSERT INTO official_media_runs (
                    run_id, platform, public_account_id, account_name,
                    source_page, window_label, collector_version, source_type,
                    works_total, works_inserted, works_updated,
                    daily_total, daily_inserted, daily_updated,
                    synced_analytics, started_at, finished_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    platform,
                    public_account_id,
                    account_name,
                    source_page,
                    window_label,
                    collector_version,
                    source_type,
                    works_inserted + works_updated,
                    works_inserted,
                    works_updated,
                    daily_inserted + daily_updated,
                    daily_inserted,
                    daily_updated,
                    synced_analytics,
                    started_at,
                    finished_at,
                    "ok",
                ),
            )
            conn.commit()

        return {
            "runId": run_id,
            "platform": platform,
            "publicAccountId": public_account_id,
            "accountName": account_name,
            "works": {
                "total": works_inserted + works_updated,
                "inserted": works_inserted,
                "updated": works_updated,
            },
            "daily": {
                "total": daily_inserted + daily_updated,
                "inserted": daily_inserted,
                "updated": daily_updated,
            },
            "syncedAnalytics": synced_analytics,
            "finishedAt": finished_at,
        }

    def _resolve_prism_account_id(self, platform: str, public_account_id: str, account_name: str) -> str:
        """尽量匹配当前工作区已有账号 ID，避免在 /analytics 中产生重复归属。"""
        try:
            from myUtils.cookie_manager import cookie_manager  # noqa: PLC0415

            aliases = {
                "channels": ("channels", "tencent"),
                "wechat": ("wechat_mp", "wechat"),
                "wechat_mp": ("wechat_mp", "wechat"),
            }.get(platform, (platform,))
            candidates = [
                acc for acc in cookie_manager.list_flat_accounts()
                if str(acc.get("platform") or "").lower() in aliases
            ]
            target_id = public_account_id.lower()
            target_name = account_name.lower()
            for acc in candidates:
                for field in ("user_id", "account_id", "id", "sec_uid"):
                    if str(acc.get(field) or "").strip().lower() == target_id:
                        return str(acc.get("account_id") or acc.get("id") or public_account_id)
            for acc in candidates:
                for field in ("name", "original_name"):
                    if str(acc.get(field) or "").strip().lower() == target_name:
                        return str(acc.get("account_id") or acc.get("id") or public_account_id)
            if len(candidates) == 1:
                return str(candidates[0].get("account_id") or candidates[0].get("id") or public_account_id)
        except Exception:
            pass
        return public_account_id

    def _sync_works_to_video_analytics(
        self,
        *,
        platform: str,
        public_account_id: str,
        account_name: str,
        works: List[Dict[str, Any]],
        collected_at: str,
    ) -> int:
        try:
            from myUtils.analytics_db import ensure_analytics_schema, upsert_video_analytics_by_key  # noqa: PLC0415
        except Exception:
            return 0

        ensure_analytics_schema(self._db_path)
        analytics_platform = "wechat_mp" if platform == "wechat" else platform
        account_id = self._resolve_prism_account_id(platform, public_account_id, account_name)
        synced = 0
        for item in works:
            try:
                upsert_video_analytics_by_key(
                    self._db_path,
                    platform=analytics_platform,
                    video_id=item["work_id"],
                    data={
                        "account_id": account_id,
                        "video_url": item["work_url"],
                        "title": item["title"],
                        "thumbnail": item["cover_url"],
                        "publish_date": _normalize_published_date_for_analytics(item["published_at"]),
                        "collected_at": collected_at,
                        "duration": item["duration"],
                        "play_count": item["views"],
                        "like_count": item["likes"],
                        "comment_count": item["comments"],
                        "collect_count": item["favorites"],
                        "share_count": item["shares"],
                        "raw_data": item["creator_center"],
                    },
                )
                synced += 1
            except Exception:
                continue
        return synced

    # ------------------------------------------------------------------ 查询
    @staticmethod
    def _resolve_daily_window_start(
        conn: sqlite3.Connection,
        *,
        days: int,
        platform: Optional[str] = None,
        public_account_id: Optional[str] = None,
    ) -> str:
        """按当前筛选范围内的最新日报日期回推 N 天（闭区间 N 天）；无数据时回退到今天。"""
        conds: List[str] = []
        args: List[Any] = []
        if platform:
            conds.append("platform = ?")
            args.append(platform)
        if public_account_id:
            conds.append("public_account_id = ?")
            args.append(public_account_id)
        where = ("WHERE " + " AND ".join(conds)) if conds else ""
        row = conn.execute(
            f"SELECT MAX(stat_date) AS latest_date FROM official_media_daily {where}",
            args,
        ).fetchone()
        latest_raw = row["latest_date"] if row else None
        anchor = datetime.now().date()
        if latest_raw:
            try:
                anchor = datetime.strptime(str(latest_raw)[:10], "%Y-%m-%d").date()
            except ValueError:
                pass
        return (anchor - timedelta(days=max(0, days - 1))).strftime("%Y-%m-%d")

    def overview(self, days: int = 30, platform: Optional[str] = None) -> Dict[str, Any]:
        days = max(1, min(int(days or 30), 365))
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")

        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            since_date = self._resolve_daily_window_start(conn, days=days, platform=platform)

            acc_where = "WHERE platform = ?" if platform else ""
            acc_args: List[Any] = [platform] if platform else []

            accounts_rows = conn.execute(
                f"""
                SELECT platform, public_account_id, account_name, followers_total,
                       last_synced_at, last_window_label, collector_version
                FROM official_media_accounts
                {acc_where}
                ORDER BY last_synced_at DESC
                """,
                acc_args,
            ).fetchall()

            works_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_works,
                    COALESCE(SUM(COALESCE(views, 0)), 0) AS total_views,
                    COALESCE(SUM(COALESCE(likes, 0)), 0) AS total_likes,
                    COALESCE(SUM(COALESCE(comments, 0)), 0) AS total_comments,
                    COALESCE(SUM(COALESCE(shares, 0)), 0) AS total_shares,
                    COALESCE(SUM(COALESCE(favorites, 0)), 0) AS total_favorites,
                    SUM(CASE WHEN views IS NOT NULL THEN 1 ELSE 0 END) AS views_covered,
                    SUM(CASE WHEN full_play_rate IS NOT NULL THEN 1 ELSE 0 END) AS full_play_covered,
                    SUM(CASE WHEN avg_play_time_sec IS NOT NULL THEN 1 ELSE 0 END) AS avg_time_covered,
                    SUM(CASE WHEN bounce_rate_5s IS NOT NULL THEN 1 ELSE 0 END) AS bounce_5s_covered,
                    SUM(CASE WHEN cover_ctr IS NOT NULL THEN 1 ELSE 0 END) AS ctr_covered,
                    AVG(full_play_rate) AS avg_full_play_rate,
                    AVG(bounce_rate_5s) AS avg_bounce_rate_5s,
                    AVG(avg_play_time_sec) AS avg_play_time_sec,
                    AVG(cover_ctr) AS avg_cover_ctr,
                    SUM(CASE WHEN coin_count IS NOT NULL THEN 1 ELSE 0 END) AS coin_covered,
                    SUM(CASE WHEN follow_count IS NOT NULL THEN 1 ELSE 0 END) AS follow_covered,
                    MAX(updated_at) AS last_updated
                FROM official_media_works
                {acc_where}
                """,
                acc_args,
            ).fetchone()

            daily_where = "WHERE stat_date >= ?"
            daily_args: List[Any] = [since_date]
            if platform:
                daily_where += " AND platform = ?"
                daily_args.append(platform)

            daily_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS daily_rows,
                    COUNT(DISTINCT stat_date) AS daily_days,
                    COALESCE(SUM(COALESCE(views, 0)), 0) AS daily_views,
                    COALESCE(SUM(COALESCE(likes, 0)), 0) AS daily_likes,
                    COALESCE(SUM(COALESCE(comments, 0)), 0) AS daily_comments,
                    COALESCE(SUM(COALESCE(shares, 0)), 0) AS daily_shares,
                    COALESCE(SUM(COALESCE(favorites, 0)), 0) AS daily_favorites,
                    COALESCE(SUM(COALESCE(net_followers, 0)), 0) AS net_followers,
                    COALESCE(SUM(COALESCE(new_followers, 0)), 0) AS new_followers,
                    COALESCE(SUM(COALESCE(profile_visits, 0)), 0) AS profile_visits,
                    MAX(stat_date) AS latest_stat_date
                FROM official_media_daily
                {daily_where}
                """,
                daily_args,
            ).fetchone()

            # Platform breakdown across all 6 supported platforms
            by_plat_works = {
                r["platform"]: dict(r)
                for r in conn.execute(
                    """
                    SELECT platform,
                           COUNT(*) AS works_count,
                           COALESCE(SUM(COALESCE(views, 0)), 0) AS total_views,
                           COALESCE(SUM(COALESCE(likes, 0)), 0) AS total_likes,
                           COALESCE(SUM(COALESCE(comments, 0)), 0) AS total_comments,
                           COALESCE(SUM(COALESCE(shares, 0)), 0) AS total_shares,
                           COALESCE(SUM(COALESCE(favorites, 0)), 0) AS total_favorites,
                           SUM(CASE WHEN views IS NOT NULL THEN 1 ELSE 0 END) AS views_covered,
                           AVG(full_play_rate) AS avg_full_play_rate,
                           AVG(avg_play_time_sec) AS avg_play_time_sec,
                           AVG(bounce_rate_5s) AS avg_bounce_rate_5s,
                           AVG(completion_rate_5s) AS avg_completion_rate_5s,
                           AVG(cover_ctr) AS avg_cover_ctr,
                           COALESCE(SUM(COALESCE(coin_count, 0)), 0) AS total_coins,
                           COALESCE(SUM(COALESCE(danmaku_count, 0)), 0) AS total_danmaku,
                           COALESCE(SUM(COALESCE(follow_count, 0)), 0) AS total_work_follows,
                           MAX(updated_at) AS last_updated
                    FROM official_media_works
                    GROUP BY platform
                    """
                ).fetchall()
            }

            by_plat_daily = {
                r["platform"]: dict(r)
                for r in conn.execute(
                    """
                    SELECT d.platform,
                           COUNT(*) AS daily_rows,
                           COALESCE(SUM(COALESCE(d.views, 0)), 0) AS daily_views,
                           COALESCE(SUM(COALESCE(d.net_followers, 0)), 0) AS net_followers,
                           MAX(d.stat_date) AS latest_stat_date
                    FROM official_media_daily d
                    JOIN (
                        SELECT platform, MAX(stat_date) AS max_date
                        FROM official_media_daily
                        GROUP BY platform
                    ) m ON d.platform = m.platform
                    WHERE d.stat_date >= date(m.max_date, ?)
                    GROUP BY d.platform
                    """,
                    (f"-{max(0, days - 1)} days",),
                ).fetchall()
            }

            by_plat_accounts: Dict[str, List[Dict[str, Any]]] = {}
            for row in accounts_rows:
                by_plat_accounts.setdefault(row["platform"], []).append(dict(row))

            # Existing video_analytics counts for transparent comparison
            va_counts: Dict[str, Dict[str, Any]] = {}
            has_va = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_analytics'"
            ).fetchone()
            if has_va:
                for r in conn.execute(
                    """
                    SELECT platform,
                           COUNT(*) AS count,
                           SUM(CASE WHEN play_count IS NOT NULL THEN 1 ELSE 0 END) AS plays_covered
                    FROM video_analytics
                    GROUP BY platform
                    """
                ).fetchall():
                    va_counts[str(r["platform"] or "").lower()] = {
                        "count": int(r["count"]),
                        "plays_covered": int(r["plays_covered"] or 0),
                    }

            # TikHub snapshots overview
            snap_count = 0
            snap_items = 0
            snap_last = None
            has_snap = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='official_data_snapshots'"
            ).fetchone()
            if has_snap:
                srow = conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(item_count), 0), MAX(created_at) FROM official_data_snapshots"
                ).fetchone()
                snap_count = int(srow[0] or 0)
                snap_items = int(srow[1] or 0)
                snap_last = srow[2]

        followers_total = sum(
            int(r["followers_total"])
            for r in accounts_rows
            if r["followers_total"] is not None
        )
        followers_known_accounts = sum(
            1 for r in accounts_rows if r["followers_total"] is not None
        )

        platforms_summary = []
        for pkey in SUPPORTED_PLATFORMS:
            meta = PLATFORM_META[pkey]
            pw = by_plat_works.get(pkey, {})
            pd = by_plat_daily.get(pkey, {})
            pa = by_plat_accounts.get(pkey, [])
            va = va_counts.get(pkey, {"count": 0, "plays_covered": 0})
            platforms_summary.append(
                {
                    **meta,
                    "accounts_count": len(pa),
                    "followers_total": sum(int(a["followers_total"]) for a in pa if a.get("followers_total") is not None),
                    "last_synced_at": pa[0]["last_synced_at"] if pa else None,
                    "works_count": int(pw.get("works_count") or 0),
                    "views_covered": int(pw.get("views_covered") or 0),
                    "total_views": int(pw.get("total_views") or 0),
                    "total_likes": int(pw.get("total_likes") or 0),
                    "total_comments": int(pw.get("total_comments") or 0),
                    "total_shares": int(pw.get("total_shares") or 0),
                    "total_favorites": int(pw.get("total_favorites") or 0),
                    "avg_full_play_rate": round(float(pw["avg_full_play_rate"]), 2) if pw.get("avg_full_play_rate") is not None else None,
                    "avg_play_time_sec": round(float(pw["avg_play_time_sec"]), 1) if pw.get("avg_play_time_sec") is not None else None,
                    "avg_bounce_rate_5s": round(float(pw["avg_bounce_rate_5s"]), 2) if pw.get("avg_bounce_rate_5s") is not None else None,
                    "avg_completion_rate_5s": round(float(pw["avg_completion_rate_5s"]), 2) if pw.get("avg_completion_rate_5s") is not None else None,
                    "avg_cover_ctr": round(float(pw["avg_cover_ctr"]), 2) if pw.get("avg_cover_ctr") is not None else None,
                    "total_coins": int(pw.get("total_coins") or 0),
                    "total_danmaku": int(pw.get("total_danmaku") or 0),
                    "total_work_follows": int(pw.get("total_work_follows") or 0),
                    "daily_rows": int(pd.get("daily_rows") or 0),
                    "daily_views": int(pd.get("daily_views") or 0),
                    "net_followers": int(pd.get("net_followers") or 0),
                    "latest_stat_date": pd.get("latest_stat_date"),
                    "analytics_videos_count": va["count"],
                    "analytics_plays_covered": va["plays_covered"],
                }
            )

        return {
            "workspace_id": settings.WORKSPACE_ID,
            "days": days,
            "platform": platform,
            "creator_center": {
                "accounts_count": len(accounts_rows),
                "followers_total": followers_total,
                "followers_known_accounts": followers_known_accounts,
                "works_count": int(works_row["total_works"] or 0),
                "total_views": int(works_row["total_views"] or 0),
                "total_likes": int(works_row["total_likes"] or 0),
                "total_comments": int(works_row["total_comments"] or 0),
                "total_shares": int(works_row["total_shares"] or 0),
                "total_favorites": int(works_row["total_favorites"] or 0),
                "views_covered": int(works_row["views_covered"] or 0),
                "full_play_covered": int(works_row["full_play_covered"] or 0),
                "avg_time_covered": int(works_row["avg_time_covered"] or 0),
                "bounce_5s_covered": int(works_row["bounce_5s_covered"] or 0),
                "ctr_covered": int(works_row["ctr_covered"] or 0),
                "avg_full_play_rate": round(float(works_row["avg_full_play_rate"]), 2) if works_row["avg_full_play_rate"] is not None else None,
                "avg_bounce_rate_5s": round(float(works_row["avg_bounce_rate_5s"]), 2) if works_row["avg_bounce_rate_5s"] is not None else None,
                "avg_play_time_sec": round(float(works_row["avg_play_time_sec"]), 1) if works_row["avg_play_time_sec"] is not None else None,
                "avg_cover_ctr": round(float(works_row["avg_cover_ctr"]), 2) if works_row["avg_cover_ctr"] is not None else None,
                "coin_covered": int(works_row["coin_covered"] or 0),
                "follow_covered": int(works_row["follow_covered"] or 0),
                "last_updated": works_row["last_updated"],
                "daily_rows": int(daily_row["daily_rows"] or 0),
                "daily_days": int(daily_row["daily_days"] or 0),
                "daily_views": int(daily_row["daily_views"] or 0),
                "daily_likes": int(daily_row["daily_likes"] or 0),
                "daily_comments": int(daily_row["daily_comments"] or 0),
                "daily_shares": int(daily_row["daily_shares"] or 0),
                "daily_favorites": int(daily_row["daily_favorites"] or 0),
                "net_followers": int(daily_row["net_followers"] or 0),
                "new_followers": int(daily_row["new_followers"] or 0),
                "profile_visits": int(daily_row["profile_visits"] or 0),
                "latest_stat_date": daily_row["latest_stat_date"],
            },
            "tikhub_hub": {
                "snapshot_count": snap_count,
                "item_count": snap_items,
                "last_success": snap_last,
            },
            "platforms": platforms_summary,
        }

    def works_count_for(self, *, platform: str, public_account_id: str) -> int:
        """该平台+公开账号已入库的作品数；用来判断「首次全量」还是「增量补采」。"""
        if not platform or not public_account_id:
            return 0
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            row = conn.execute(
                "SELECT COUNT(*) FROM official_media_works WHERE platform = ? AND public_account_id = ?",
                (platform, str(public_account_id)),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_accounts(self, platform: Optional[str] = None) -> List[Dict[str, Any]]:
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")
        where = "WHERE a.platform = ?" if platform else ""
        args: List[Any] = [platform] if platform else []
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            rows = conn.execute(
                f"""
                SELECT
                    a.id,
                    a.platform,
                    a.public_account_id,
                    a.account_name,
                    a.source_page,
                    a.followers_total,
                    a.last_synced_at,
                    a.last_window_label,
                    a.collector_version,
                    (SELECT COUNT(*) FROM official_media_works w
                      WHERE w.platform = a.platform AND w.public_account_id = a.public_account_id) AS works_count,
                    (SELECT COUNT(*) FROM official_media_daily d
                      WHERE d.platform = a.platform AND d.public_account_id = a.public_account_id) AS daily_count,
                    (SELECT COALESCE(SUM(COALESCE(w.views, 0)), 0) FROM official_media_works w
                      WHERE w.platform = a.platform AND w.public_account_id = a.public_account_id) AS total_views,
                    (SELECT COALESCE(SUM(COALESCE(w.likes, 0) + COALESCE(w.comments, 0) + COALESCE(w.shares, 0) + COALESCE(w.favorites, 0)), 0)
                      FROM official_media_works w
                      WHERE w.platform = a.platform AND w.public_account_id = a.public_account_id) AS total_interactions
                FROM official_media_accounts a
                {where}
                ORDER BY a.last_synced_at DESC, a.id DESC
                """,
                args,
            ).fetchall()
        return [
            {
                **dict(r),
                "platform_label": PLATFORM_META.get(r["platform"], {}).get("label", r["platform"]),
            }
            for r in rows
        ]

    def delete_works(self, work_ids: List[int]) -> int:
        clean_ids = [int(i) for i in work_ids if isinstance(i, (int, str)) and str(i).isdigit()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            cur = conn.execute(f"DELETE FROM official_media_works WHERE id IN ({placeholders})", clean_ids)
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_works(self, platform: Optional[str] = None) -> int:
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            if platform and platform != "all":
                cur = conn.execute("DELETE FROM official_media_works WHERE platform = ?", (platform,))
            else:
                cur = conn.execute("DELETE FROM official_media_works")
            conn.commit()
            return int(cur.rowcount or 0)

    def delete_runs(self, run_ids: List[int]) -> int:
        clean_ids = [int(i) for i in run_ids if isinstance(i, (int, str)) and str(i).isdigit()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            cur = conn.execute(f"DELETE FROM official_media_runs WHERE id IN ({placeholders})", clean_ids)
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_runs(self, platform: Optional[str] = None) -> int:
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            if platform and platform != "all":
                cur = conn.execute("DELETE FROM official_media_runs WHERE platform = ?", (platform,))
            else:
                cur = conn.execute("DELETE FROM official_media_runs")
            conn.commit()
            return int(cur.rowcount or 0)

    def daily_series(
        self,
        *,
        days: int = 30,
        platform: Optional[str] = None,
        public_account_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        days = max(1, min(int(days or 30), 365))
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")

        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            since_date = self._resolve_daily_window_start(
                conn,
                days=days,
                platform=platform,
                public_account_id=public_account_id,
            )

            conds = ["stat_date >= ?"]
            args: List[Any] = [since_date]
            if platform:
                conds.append("platform = ?")
                args.append(platform)
            if public_account_id:
                conds.append("public_account_id = ?")
                args.append(public_account_id)

            where = "WHERE " + " AND ".join(conds)
            rows = conn.execute(
                f"""
                SELECT
                    stat_date,
                    SUM(COALESCE(views, 0)) AS views,
                    SUM(COALESCE(likes, 0)) AS likes,
                    SUM(COALESCE(comments, 0)) AS comments,
                    SUM(COALESCE(shares, 0)) AS shares,
                    SUM(COALESCE(favorites, 0)) AS favorites,
                    SUM(COALESCE(followers_total, 0)) AS followers_total,
                    SUM(CASE WHEN followers_total IS NOT NULL THEN 1 ELSE 0 END) AS followers_covered,
                    SUM(COALESCE(net_followers, 0)) AS net_followers,
                    SUM(COALESCE(new_followers, 0)) AS new_followers,
                    SUM(COALESCE(unfollows, 0)) AS unfollows,
                    SUM(COALESCE(profile_visits, 0)) AS profile_visits,
                    SUM(COALESCE(published_count, 0)) AS published_count,
                    SUM(COALESCE(recommendations, 0)) AS recommendations,
                    SUM(COALESCE(coin_count, 0)) AS coin_count,
                    SUM(COALESCE(danmaku_count, 0)) AS danmaku_count,
                    COUNT(DISTINCT platform || ':' || public_account_id) AS accounts_reporting
                FROM official_media_daily
                {where}
                GROUP BY stat_date
                ORDER BY stat_date ASC
                """,
                args,
            ).fetchall()

        return [
            {
                "statDate": r["stat_date"],
                "views": int(r["views"] or 0),
                "likes": int(r["likes"] or 0),
                "comments": int(r["comments"] or 0),
                "shares": int(r["shares"] or 0),
                "favorites": int(r["favorites"] or 0),
                "followersTotal": int(r["followers_total"]) if r["followers_covered"] else None,
                "netFollowers": int(r["net_followers"] or 0),
                "newFollowers": int(r["new_followers"] or 0),
                "unfollows": int(r["unfollows"] or 0),
                "profileVisits": int(r["profile_visits"] or 0),
                "publishedCount": int(r["published_count"] or 0),
                "recommendations": int(r["recommendations"] or 0),
                "coinCount": int(r["coin_count"] or 0),
                "danmakuCount": int(r["danmaku_count"] or 0),
                "accountsReporting": int(r["accounts_reporting"] or 0),
            }
            for r in rows
        ]

    def list_works(
        self,
        *,
        platform: Optional[str] = None,
        public_account_id: Optional[str] = None,
        q: Optional[str] = None,
        sort: str = "published_at",
        limit: int = 200,
        offset: int = 0,
    ) -> Dict[str, Any]:
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")
        limit = max(1, min(int(limit or 200), 1000))
        offset = max(0, int(offset or 0))

        sort_map = {
            "published_at": "published_at DESC, id DESC",
            "views": "COALESCE(views, -1) DESC, id DESC",
            "likes": "COALESCE(likes, -1) DESC, id DESC",
            "favorites": "COALESCE(favorites, -1) DESC, id DESC",
            "full_play_rate": "COALESCE(full_play_rate, -1) DESC, id DESC",
            "bounce_rate_5s": "CASE WHEN bounce_rate_5s IS NULL THEN 1 ELSE 0 END, bounce_rate_5s ASC, id DESC",
            "cover_ctr": "COALESCE(cover_ctr, -1) DESC, id DESC",
            "avg_play_time_sec": "COALESCE(avg_play_time_sec, -1) DESC, id DESC",
            "follow_count": "COALESCE(follow_count, -1) DESC, id DESC",
            "coin_count": "COALESCE(coin_count, -1) DESC, id DESC",
            "interactions": "(COALESCE(likes,0)+COALESCE(comments,0)+COALESCE(shares,0)+COALESCE(favorites,0)) DESC, id DESC",
        }
        order_sql = sort_map.get(sort, sort_map["published_at"])

        conds = ["1=1"]
        args: List[Any] = []
        if platform:
            conds.append("platform = ?")
            args.append(platform)
        if public_account_id:
            conds.append("public_account_id = ?")
            args.append(public_account_id)
        if q and q.strip():
            like_q = f"%{q.strip()}%"
            conds.append("(title LIKE ? OR work_id LIKE ? OR account_name LIKE ?)")
            args.extend([like_q, like_q, like_q])

        where = "WHERE " + " AND ".join(conds)
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            total = conn.execute(
                f"SELECT COUNT(*) FROM official_media_works {where}",
                args,
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT *
                FROM official_media_works
                {where}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                args + [limit, offset],
            ).fetchall()

        items = []
        for r in rows:
            extra = _parse_json(r["extra_metrics"])
            interactions = (
                (r["likes"] or 0)
                + (r["comments"] or 0)
                + (r["shares"] or 0)
                + (r["favorites"] or 0)
            )
            items.append(
                {
                    "id": r["id"],
                    "platform": r["platform"],
                    "platformLabel": PLATFORM_META.get(r["platform"], {}).get("label", r["platform"]),
                    "publicAccountId": r["public_account_id"],
                    "accountName": r["account_name"],
                    "workId": r["work_id"],
                    "title": r["title"],
                    "workUrl": r["work_url"],
                    "coverUrl": r["cover_url"],
                    "duration": r["duration"],
                    "publishedAt": r["published_at"],
                    "publishStatus": r["publish_status"],
                    "visibility": r["visibility"],
                    "views": r["views"],
                    "likes": r["likes"],
                    "comments": r["comments"],
                    "shares": r["shares"],
                    "favorites": r["favorites"],
                    "interactions": interactions,
                    "fullPlayRate": r["full_play_rate"],
                    "avgPlayTimeSec": r["avg_play_time_sec"],
                    "bounceRate5s": r["bounce_rate_5s"],
                    "completionRate5s": r["completion_rate_5s"],
                    "bounceRate2s": r["bounce_rate_2s"],
                    "coverCtr": r["cover_ctr"],
                    "followCount": r["follow_count"],
                    "coinCount": r["coin_count"],
                    "danmakuCount": r["danmaku_count"],
                    "exposureCount": r["exposure_count"],
                    "extraMetrics": extra,
                    "updatedAt": r["updated_at"],
                }
            )
        return {"total": int(total), "items": items}

    def get_work_detail(self, platform: str, work_id: str) -> Optional[Dict[str, Any]]:
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            r = conn.execute(
                """
                SELECT * FROM official_media_works
                WHERE platform = ? AND work_id = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT 1
                """,
                (platform, work_id),
            ).fetchone()
            if r is None:
                return None
            # Also compute platform benchmarks from synced works of the same platform
            bench = conn.execute(
                """
                SELECT
                    COUNT(*) AS sample_size,
                    AVG(views) AS avg_views,
                    AVG(full_play_rate) AS avg_full_play_rate,
                    AVG(bounce_rate_5s) AS avg_bounce_rate_5s,
                    AVG(avg_play_time_sec) AS avg_play_time_sec,
                    AVG(cover_ctr) AS avg_cover_ctr
                FROM official_media_works
                WHERE platform = ?
                """,
                (platform,),
            ).fetchone()
        extra = _parse_json(r["extra_metrics"])
        interactions = (
            (r["likes"] or 0)
            + (r["comments"] or 0)
            + (r["shares"] or 0)
            + (r["favorites"] or 0)
        )
        views = r["views"]
        engagement_rate = round((interactions / views) * 100, 2) if views and views > 0 else None
        follow_rate = round(((r["follow_count"] or 0) / views) * 100, 3) if views and views > 0 and r["follow_count"] is not None else None
        return {
            "id": r["id"],
            "platform": r["platform"],
            "platformLabel": PLATFORM_META.get(r["platform"], {}).get("label", r["platform"]),
            "publicAccountId": r["public_account_id"],
            "accountName": r["account_name"],
            "workId": r["work_id"],
            "title": r["title"],
            "workUrl": r["work_url"],
            "coverUrl": r["cover_url"],
            "duration": r["duration"],
            "publishedAt": r["published_at"],
            "publishStatus": r["publish_status"],
            "visibility": r["visibility"],
            "views": views,
            "likes": r["likes"],
            "comments": r["comments"],
            "shares": r["shares"],
            "favorites": r["favorites"],
            "interactions": interactions,
            "engagementRate": engagement_rate,
            "followRate": follow_rate,
            "fullPlayRate": r["full_play_rate"],
            "avgPlayTimeSec": r["avg_play_time_sec"],
            "bounceRate5s": r["bounce_rate_5s"],
            "completionRate5s": r["completion_rate_5s"],
            "bounceRate2s": r["bounce_rate_2s"],
            "coverCtr": r["cover_ctr"],
            "followCount": r["follow_count"],
            "coinCount": r["coin_count"],
            "danmakuCount": r["danmaku_count"],
            "exposureCount": r["exposure_count"],
            "extraMetrics": extra,
            "updatedAt": r["updated_at"],
            "benchmarks": {
                "sampleSize": int(bench["sample_size"] or 0),
                "avgViews": round(float(bench["avg_views"]), 1) if bench["avg_views"] is not None else None,
                "avgFullPlayRate": round(float(bench["avg_full_play_rate"]), 2) if bench["avg_full_play_rate"] is not None else None,
                "avgBounceRate5s": round(float(bench["avg_bounce_rate_5s"]), 2) if bench["avg_bounce_rate_5s"] is not None else None,
                "avgPlayTimeSec": round(float(bench["avg_play_time_sec"]), 1) if bench["avg_play_time_sec"] is not None else None,
                "avgCoverCtr": round(float(bench["avg_cover_ctr"]), 2) if bench["avg_cover_ctr"] is not None else None,
            },
        }

    def list_runs(self, platform: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit or 30), 200))
        where = "WHERE platform = ?" if platform else ""
        args: List[Any] = [platform] if platform else []
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            rows = conn.execute(
                f"""
                SELECT * FROM official_media_runs
                {where}
                ORDER BY id DESC
                LIMIT ?
                """,
                args + [limit],
            ).fetchall()
        return [
            {
                **dict(r),
                "platform_label": PLATFORM_META.get(r["platform"], {}).get("label", r["platform"]),
            }
            for r in rows
        ]

    def delete_works(self, work_ids: List[int]) -> int:
        clean_ids = [int(i) for i in work_ids if isinstance(i, (int, str)) and str(i).isdigit()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            cur = conn.execute(f"DELETE FROM official_media_works WHERE id IN ({placeholders})", clean_ids)
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_works(self, platform: Optional[str] = None) -> int:
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            if platform and platform != "all":
                cur = conn.execute("DELETE FROM official_media_works WHERE platform = ?", (platform,))
            else:
                cur = conn.execute("DELETE FROM official_media_works")
            conn.commit()
            return int(cur.rowcount or 0)

    def delete_runs(self, run_ids: List[int]) -> int:
        clean_ids = [int(i) for i in run_ids if isinstance(i, (int, str)) and str(i).isdigit()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            cur = conn.execute(f"DELETE FROM official_media_runs WHERE id IN ({placeholders})", clean_ids)
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_runs(self, platform: Optional[str] = None) -> int:
        with closing(self._connect()) as conn:
            self.ensure_schema(conn)
            if platform and platform != "all":
                cur = conn.execute("DELETE FROM official_media_runs WHERE platform = ?", (platform,))
            else:
                cur = conn.execute("DELETE FROM official_media_runs")
            conn.commit()
            return int(cur.rowcount or 0)
