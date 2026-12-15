"""微信公众号（wechat_mp）数据回收来源存储。

公众号不是账号平台（无 cookie/登录），按公众号 username 采集；本模块只记录
「采集过哪些公众号」这一来源配置，文章数据本身落 analytics 的 video_analytics
（platform=wechat_mp）。删除来源配置不会删除 analytics 数据。

表结构（spec §4.3）::

    wechat_mp_sources(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        nickname TEXT, avatar TEXT, description TEXT,
        last_collected_at TEXT, article_count INTEGER DEFAULT 0, raw_data TEXT
    )

默认使用 ``settings.DATABASE_PATH``；测试/调用方可显式传 ``db_path``（独立 sqlite）。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi_app.core.config import settings
from fastapi_app.core.timezone_utils import now_beijing_naive

_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS wechat_mp_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    nickname TEXT,
    avatar TEXT,
    description TEXT,
    last_collected_at TEXT,
    article_count INTEGER DEFAULT 0,
    raw_data TEXT
)
"""


def _db_path(db_path: Optional[Any] = None) -> Path:
    return Path(db_path) if db_path is not None else Path(settings.DATABASE_PATH)


def ensure_wechat_mp_schema(db_path: Optional[Any] = None) -> Path:
    """确保来源表存在（幂等）。返回实际使用的 DB 路径。"""
    path = _db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(_TABLE_SQL)
        conn.commit()
    return path


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "id": row["id"],
        "username": row["username"],
        "nickname": row["nickname"] or "",
        "avatar": row["avatar"] or "",
        "description": row["description"] or "",
        "last_collected_at": row["last_collected_at"] or "",
        "article_count": int(row["article_count"] or 0),
    }
    raw_data = row["raw_data"]
    if raw_data:
        try:
            item["raw_data"] = json.loads(raw_data)
        except (TypeError, ValueError):
            item["raw_data"] = raw_data
    else:
        item["raw_data"] = {}
    return item


def upsert_source(
    username: str,
    *,
    nickname: Optional[str] = None,
    avatar: Optional[str] = None,
    description: Optional[str] = None,
    article_count: Optional[int] = None,
    last_collected_at: Optional[str] = None,
    raw_data: Any = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """插入或更新一个公众号来源，返回落库后的记录。"""
    username = (username or "").strip()
    if not username:
        raise ValueError("username is required for wechat_mp source")

    path = ensure_wechat_mp_schema(db_path)
    collected_at = last_collected_at or now_beijing_naive().isoformat(timespec="seconds")
    raw_json = None
    if raw_data is not None:
        try:
            raw_json = json.dumps(raw_data, ensure_ascii=False)
        except (TypeError, ValueError):
            raw_json = json.dumps({"value": str(raw_data)}, ensure_ascii=False)

    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM wechat_mp_sources WHERE username = ?", (username,))
        existing = cursor.fetchone()
        if existing:
            cursor.execute(
                """
                UPDATE wechat_mp_sources
                SET nickname = COALESCE(?, nickname),
                    avatar = COALESCE(?, avatar),
                    description = COALESCE(?, description),
                    last_collected_at = ?,
                    article_count = COALESCE(?, article_count),
                    raw_data = COALESCE(?, raw_data)
                WHERE username = ?
                """,
                (
                    nickname,
                    avatar,
                    description,
                    collected_at,
                    article_count,
                    raw_json,
                    username,
                ),
            )
        else:
            cursor.execute(
                """
                INSERT INTO wechat_mp_sources (
                    username, nickname, avatar, description,
                    last_collected_at, article_count, raw_data
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    nickname or "",
                    avatar or "",
                    description or "",
                    collected_at,
                    int(article_count or 0),
                    raw_json,
                ),
            )
        conn.commit()
        cursor.execute("SELECT * FROM wechat_mp_sources WHERE username = ?", (username,))
        row = cursor.fetchone()
    return _row_to_dict(row) if row else {}


def list_sources(db_path: Optional[Any] = None) -> List[Dict[str, Any]]:
    """列出全部来源，最近采集的在前。"""
    path = ensure_wechat_mp_schema(db_path)
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM wechat_mp_sources ORDER BY last_collected_at DESC, id DESC"
        ).fetchall()
    return [_row_to_dict(row) for row in rows]


def get_source(username: str, db_path: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """按 username 取来源，不存在返回 None。"""
    username = (username or "").strip()
    if not username:
        return None
    path = ensure_wechat_mp_schema(db_path)
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM wechat_mp_sources WHERE username = ?", (username,)
        ).fetchone()
    return _row_to_dict(row) if row else None


def delete_source(username: str, db_path: Optional[Any] = None) -> bool:
    """删除来源配置（不删 analytics 文章数据）；返回是否真的删除了记录。"""
    username = (username or "").strip()
    if not username:
        return False
    path = ensure_wechat_mp_schema(db_path)
    with closing(sqlite3.connect(path)) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM wechat_mp_sources WHERE username = ?", (username,))
        deleted = cursor.rowcount > 0
        conn.commit()
    return bool(deleted)