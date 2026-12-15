"""
Analytics database schema and helper functions
"""
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import json
import logging

logger = logging.getLogger(__name__)
UNIQUE_KEY_INDEX = "uq_video_analytics_owner_key"
UNIQUE_KEY_SQL = "platform, video_id, IFNULL(account_id, '')"

try:
    from fastapi_app.core.timezone_utils import now_beijing_naive
except ImportError:
    # Fallback for standalone usage
    def now_beijing_naive():
        return datetime.now()

def ensure_analytics_schema(db_path: Path):
    """Create analytics tables if they don't exist"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        # Video analytics table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS video_analytics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER,
                account_id INTEGER,
                platform VARCHAR(20) NOT NULL,
                video_id VARCHAR(100),
                video_url TEXT,
                title VARCHAR(500),
                thumbnail TEXT,
                publish_date DATE,
                collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                play_count INTEGER DEFAULT 0,
                like_count INTEGER DEFAULT 0,
                comment_count INTEGER DEFAULT 0,
                collect_count INTEGER DEFAULT 0,
                share_count INTEGER DEFAULT 0,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                match_confidence FLOAT,
                raw_data TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id),
                FOREIGN KEY (account_id) REFERENCES accounts(id)
            )
        """)
        
        # Analytics history for trend tracking
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS analytics_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_analytics_id INTEGER NOT NULL,
                play_count INTEGER DEFAULT 0,
                like_count INTEGER DEFAULT 0,
                comment_count INTEGER DEFAULT 0,
                collect_count INTEGER DEFAULT 0,
                share_count INTEGER DEFAULT 0,
                recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (video_analytics_id) REFERENCES video_analytics(id)
            )
        """)

        def ensure_columns(table_name: str, columns: Dict[str, str]) -> None:
            existing = {
                row[1]
                for row in cursor.execute(f"PRAGMA table_info({table_name})").fetchall()
            }
            for column_name, column_sql in columns.items():
                if column_name not in existing:
                    cursor.execute(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_sql}"
                    )

        ensure_columns(
            "video_analytics",
            {
                "task_id": "INTEGER",
                "account_id": "INTEGER",
                "platform": "VARCHAR(20) NOT NULL DEFAULT ''",
                "video_id": "VARCHAR(100)",
                "video_url": "TEXT",
                "title": "VARCHAR(500)",
                "thumbnail": "TEXT",
                "publish_date": "DATE",
                "collected_at": "TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP",
                "play_count": "INTEGER DEFAULT 0",
                "like_count": "INTEGER DEFAULT 0",
                "comment_count": "INTEGER DEFAULT 0",
                "collect_count": "INTEGER DEFAULT 0",
                "share_count": "INTEGER DEFAULT 0",
                "last_updated": "TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
                "match_confidence": "FLOAT",
                "raw_data": "TEXT",
                "duration": "INTEGER",
            },
        )
        ensure_columns(
            "analytics_history",
            {
                "video_analytics_id": "INTEGER",
                "play_count": "INTEGER DEFAULT 0",
                "like_count": "INTEGER DEFAULT 0",
                "comment_count": "INTEGER DEFAULT 0",
                "collect_count": "INTEGER DEFAULT 0",
                "share_count": "INTEGER DEFAULT 0",
                "recorded_at": "TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            },
        )

        # Create indexes after schema migration.
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_video_analytics_platform ON video_analytics(platform)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_video_analytics_publish_date ON video_analytics(publish_date)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_analytics_history_video_id ON analytics_history(video_analytics_id)")
        
        conn.commit()

    _ensure_unique_key_index(db_path)

def find_duplicate_analytics_keys(db_path: Path, limit: int = 50) -> List[Dict]:
    """Read-only: (platform, video_id, account) keys that occur more than once."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT platform, video_id, account_id, COUNT(*) AS n, GROUP_CONCAT(id) AS ids
            FROM video_analytics
            WHERE video_id IS NOT NULL
            GROUP BY {UNIQUE_KEY_SQL}
            HAVING COUNT(*) > 1
            ORDER BY n DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [{"platform": r[0], "video_id": r[1], "account_id": r[2], "count": r[3], "ids": r[4]} for r in rows]

def has_unique_key_index(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (UNIQUE_KEY_INDEX,)
    ).fetchone() is not None

def _ensure_unique_key_index(db_path: Path) -> bool:
    """Add the unique key only when it is safe. Never deletes or merges rows.

    Existing DBs that already hold duplicate keys keep working (upsert falls back
    to a write-locked transaction, which creates no new duplicates); the
    duplicates are logged for a manual, reviewed merge.
    """
    with sqlite3.connect(db_path) as conn:
        if has_unique_key_index(conn):
            return True
    duplicates = find_duplicate_analytics_keys(db_path, limit=5)
    if duplicates:
        logger.warning(
            "video_analytics has duplicate (platform, video_id, account) keys; unique index %s NOT created, "
            "no rows changed. Sample: %s", UNIQUE_KEY_INDEX, duplicates,
        )
        return False
    with sqlite3.connect(db_path) as conn:
        try:
            conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {UNIQUE_KEY_INDEX} ON video_analytics({UNIQUE_KEY_SQL})")
            conn.commit()
        except sqlite3.IntegrityError as exc:  # a duplicate raced in: still never drop rows
            logger.warning("unique index %s not created: %s", UNIQUE_KEY_INDEX, exc)
            return False
    return True


def find_analytics_key_for_published(
    db_path: Path,
    *,
    platform: str,
    account_id: Optional[str],
    publish_date: Optional[str],
    title: Optional[str] = None,
) -> Optional[str]:
    """按「同平台 + 同账号 + 同发布时间」找已存在的 video_id。

    视频号有两条取数链路，同一条作品会拿到两种 ID：
    - TikHub 公开接口给数字 objectId（如 ``14990142381208902144``）；
    - 创作者后台给 ``export/…`` 形式的 objectId。
    同一作品被两条链路各写一行就会重复计数。这里用发布时间（精确到秒）
    作为跨链路的稳定锚点，让后到的链路复用已有的行，而不是新建。
    发布时间缺失时返回 None（不猜，宁可各写各的也不误合并两条不同作品）。
    """
    publish_date = (publish_date or "").strip()
    if not platform or not publish_date:
        return None
    if len(publish_date) < 19:
        # 只到日期粒度的，同一天多条作品无法区分，不参与合并
        return None
    conditions = ["platform = ?", "publish_date = ?"]
    params: list = [platform.lower(), publish_date]
    if account_id:
        conditions.append("IFNULL(account_id, '') = IFNULL(?, '')")
        params.append(account_id)
    if title:
        conditions.append("TRIM(IFNULL(title, '')) = ?")
        params.append(title.strip())
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            f"SELECT video_id FROM video_analytics WHERE {' AND '.join(conditions)} "
            "ORDER BY last_updated DESC, id DESC LIMIT 1",
            params,
        ).fetchone()
    return str(row[0]) if row and row[0] else None


def _build_filter_clause(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    platform: Optional[str] = None,
    platforms: Optional[List[str]] = None,
    account_ids: Optional[List[str]] = None,
) -> tuple[str, list]:
    conditions = ["1=1"]
    params = []

    # Platform filter
    search_platforms = []
    if platforms:
        search_platforms.extend(platforms)
    if platform and platform.lower() != "all":
        search_platforms.append(platform)
    
    # Remove duplicates and empty strings
    search_platforms = list(set([p for p in search_platforms if p]))
    
    if search_platforms:
        placeholders = ','.join(['?'] * len(search_platforms))
        conditions.append(f"platform IN ({placeholders})")
        params.extend(search_platforms)

    # Account filter
    if account_ids:
        # Filter out empty strings
        valid_ids = [aid for aid in account_ids if aid]
        if valid_ids:
            placeholders = ','.join(['?'] * len(valid_ids))
            conditions.append(f"account_id IN ({placeholders})")
            params.extend(valid_ids)

    # Date filter
    if start_date:
        conditions.append("publish_date >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("publish_date <= ?")
        params.append(end_date)

    return "WHERE " + " AND ".join(conditions), params


def get_analytics_summary(
    db_path: Path,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    platform: Optional[str] = None,
    platforms: Optional[List[str]] = None,
    account_ids: Optional[List[str]] = None,
) -> Dict:
    """Get analytics summary statistics"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        where_clause, params = _build_filter_clause(
            start_date, end_date, platform, platforms, account_ids
        )
        
        cursor.execute(f"""
            SELECT 
                COUNT(*) as total_videos,
                COALESCE(SUM(play_count), 0) as total_plays,
                COALESCE(SUM(like_count), 0) as total_likes,
                COALESCE(SUM(comment_count), 0) as total_comments,
                COALESCE(SUM(collect_count), 0) as total_collects,
                COALESCE(AVG(play_count), 0) as avg_play_count
            FROM video_analytics
            {where_clause}
        """, params)
        
        row = cursor.fetchone()
        
        return {
            "totalVideos": row[0],
            "totalPlays": row[1],
            "totalLikes": row[2],
            "totalComments": row[3],
            "totalCollects": row[4],
            "avgPlayCount": round(row[5], 2)
        }


def get_analytics_videos(
    db_path: Path,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 100,
    platform: Optional[str] = None,
    platforms: Optional[List[str]] = None,
    account_ids: Optional[List[str]] = None,
    offset: int = 0,
) -> List[Dict]:
    """Get video analytics data"""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        where_clause, params = _build_filter_clause(
            start_date, end_date, platform, platforms, account_ids
        )
        
        cursor.execute(f"""
            SELECT
                id,
                account_id as accountId,
                video_id as videoId,
                title,
                platform,
                thumbnail,
                video_url as videoUrl,
                publish_date as publishDate,
                duration as duration,
                play_count as playCount,
                like_count as likeCount,
                comment_count as commentCount,
                collect_count as collectCount,
                share_count as shareCount,
                raw_data as rawData,
                last_updated as lastUpdated
            FROM video_analytics
            {where_clause}
            ORDER BY publish_date DESC, id DESC
            LIMIT ? OFFSET ?
        """, params + [limit, offset])
        
        return [dict(row) for row in cursor.fetchall()]


def get_chart_data(
    db_path: Path,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    days: int = 7,
    platforms: Optional[List[str]] = None,
    account_ids: Optional[List[str]] = None,
) -> List[Dict]:
    """Get chart data for trend visualization"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()

        # Build filter clause
        # Note: we pass None for platform single arg, but pass the lists
        where_clause, params = _build_filter_clause(
            start_date, end_date, None, platforms, account_ids
        )
        
        cursor.execute(f"""
            SELECT 
                publish_date as date,
                SUM(play_count) as playCount,
                SUM(like_count) as likeCount,
                SUM(comment_count) as commentCount,
                SUM(collect_count) as collectCount
            FROM video_analytics
            {where_clause}
            GROUP BY publish_date
            ORDER BY publish_date ASC
        """, params)
        
        rows = cursor.fetchall()
        return [{
            "date": row[0], 
            "playCount": row[1],
            "likeCount": row[2],
            "commentCount": row[3],
            "collectCount": row[4]
        } for row in rows]


def insert_video_analytics(db_path: Path, data: Dict) -> int:
    """Insert new video analytics record"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO video_analytics (
                task_id, account_id, platform, video_id, video_url,
                title, thumbnail, publish_date, collected_at, play_count, like_count,
                comment_count, collect_count, share_count, match_confidence, raw_data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data.get('task_id'),
            data.get('account_id'),
            data['platform'],
            data.get('video_id'),
            data.get('video_url'),
            data.get('title'),
            data.get('thumbnail'),
            data.get('publish_date'),
            data.get('collected_at') or now_beijing_naive().isoformat(sep=' ', timespec='seconds'),
            data.get('play_count', 0),
            data.get('like_count', 0),
            data.get('comment_count', 0),
            data.get('collect_count', 0),
            data.get('share_count', 0),
            data.get('match_confidence'),
            json.dumps(data.get('raw_data', {}))
        ))
        
        conn.commit()
        return cursor.lastrowid


def update_video_analytics(db_path: Path, video_id: int, data: Dict):
    """Update existing video analytics record"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        cursor.execute("""
            UPDATE video_analytics
            SET play_count = ?,
                like_count = ?,
                comment_count = ?,
                collect_count = ?,
                share_count = ?,
                last_updated = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            data.get('play_count', 0),
            data.get('like_count', 0),
            data.get('comment_count', 0),
            data.get('collect_count', 0),
            data.get('share_count', 0),
            video_id
        ))


_METRICS = ("play_count", "like_count", "comment_count", "collect_count", "share_count")


def upsert_video_analytics_by_key(db_path: Path, *, platform: str, video_id: str, data: Dict) -> int:
    """
    Atomically insert or update one row keyed by (platform, video_id, account_id).
    Returns row id.

    - Ownership: a row owned by another account is never reassigned; the same
      video under a different account is its own row. An unowned legacy row
      (account_id NULL) is claimed by the first account that collects it.
    - Metrics: None / missing keeps the stored value; explicit 0 writes 0;
      a brand-new row stores 0 for missing metrics.
    """
    platform = (platform or "").lower()
    video_id = str(video_id or "").strip()
    if not platform or not video_id:
        raise ValueError("platform and video_id are required for upsert")
    account_id = data.get("account_id")
    if account_id is not None and str(account_id).strip() == "":
        account_id = None

    params = {
        "task_id": data.get("task_id"),
        "account_id": account_id,
        "platform": platform,
        "video_id": video_id,
        "video_url": data.get("video_url"),
        "title": data.get("title"),
        "thumbnail": data.get("thumbnail"),
        "publish_date": data.get("publish_date"),
        "collected_at": data.get("collected_at") or now_beijing_naive().isoformat(sep=" ", timespec="seconds"),
        "match_confidence": data.get("match_confidence"),
        "raw_data": json.dumps(data.get("raw_data", {})),
        "duration": data.get("duration"),
        **{metric: data.get(metric) for metric in _METRICS},
    }
    key_where = "platform = :platform AND video_id = :video_id AND IFNULL(account_id, '') = IFNULL(:account_id, '')"
    update_sql = """
                    task_id = COALESCE(:task_id, task_id),
                    video_url = COALESCE(:video_url, video_url),
                    title = COALESCE(:title, title),
                    thumbnail = COALESCE(:thumbnail, thumbnail),
                    publish_date = COALESCE(:publish_date, publish_date),
                    collected_at = :collected_at,
                    play_count = COALESCE(:play_count, play_count),
                    like_count = COALESCE(:like_count, like_count),
                    comment_count = COALESCE(:comment_count, comment_count),
                    collect_count = COALESCE(:collect_count, collect_count),
                    share_count = COALESCE(:share_count, share_count),
                    match_confidence = COALESCE(:match_confidence, match_confidence),
                    raw_data = :raw_data,
                    duration = COALESCE(:duration, duration),
                    last_updated = CURRENT_TIMESTAMP"""
    insert_sql = """
            INSERT INTO video_analytics (
                task_id, account_id, platform, video_id, video_url,
                title, thumbnail, publish_date, collected_at, play_count, like_count,
                comment_count, collect_count, share_count, match_confidence, raw_data, duration
            ) VALUES (
                :task_id, :account_id, :platform, :video_id, :video_url,
                :title, :thumbnail, :publish_date, :collected_at,
                COALESCE(:play_count, 0), COALESCE(:like_count, 0), COALESCE(:comment_count, 0),
                COALESCE(:collect_count, 0), COALESCE(:share_count, 0), :match_confidence, :raw_data, :duration
            )"""

    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    try:
        # Write lock for the whole read-modify-write: concurrent writers serialize.
        conn.execute("BEGIN IMMEDIATE")
        try:
            if account_id is not None:
                owned = conn.execute(f"SELECT 1 FROM video_analytics WHERE {key_where} LIMIT 1", params).fetchone()
                if not owned:
                    conn.execute(
                        """
                        UPDATE video_analytics SET account_id = :account_id
                        WHERE id = (SELECT id FROM video_analytics
                                    WHERE platform = :platform AND video_id = :video_id AND account_id IS NULL
                                    ORDER BY last_updated DESC, id DESC LIMIT 1)
                        """,
                        params,
                    )
            if has_unique_key_index(conn):
                conn.execute(
                    insert_sql + f"\n            ON CONFLICT({UNIQUE_KEY_SQL}) DO UPDATE SET" + update_sql.replace(
                        " task_id)", " video_analytics.task_id)"),
                    params,
                )
            else:
                # Legacy DB with unresolved duplicate keys: same semantics under the write lock.
                updated = conn.execute(
                    f"UPDATE video_analytics SET {update_sql} WHERE id = (SELECT id FROM video_analytics WHERE {key_where} "
                    "ORDER BY last_updated DESC, id DESC LIMIT 1)",
                    params,
                ).rowcount
                if not updated:
                    conn.execute(insert_sql, params)
            row = conn.execute(
                f"SELECT id FROM video_analytics WHERE {key_where} ORDER BY last_updated DESC, id DESC LIMIT 1", params
            ).fetchone()
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return int(row[0])
    finally:
        conn.close()


def delete_video_analytics(
    db_path: Path,
    *,
    ids: Optional[List[int]] = None,
    platform: Optional[str] = None,
    video_ids: Optional[List[str]] = None,
    account_id: Optional[str] = None,
    before_date: Optional[str] = None,
    after_date: Optional[str] = None,
) -> Dict[str, int]:
    """按条件删除 video_analytics 记录，并连带删除 analytics_history 快照。

    过滤条件可任意组合（全部为 AND 关系）；一个条件都不给则拒绝执行，
    避免误触发全表清理（全清请走 /system/clear-video-data）。
    返回 {"videos": 删除条数, "history": 删除的历史快照条数}。
    """
    filters: List[tuple] = []
    params: List[object] = []
    if ids:
        placeholders = ",".join("?" for _ in ids)
        filters.append(f"id IN ({placeholders})")
        params.extend(ids)
    if platform:
        filters.append("platform = ?")
        params.append(platform.lower())
    if video_ids:
        placeholders = ",".join("?" for _ in video_ids)
        filters.append(f"video_id IN ({placeholders})")
        params.extend(str(v) for v in video_ids)
    if account_id:
        filters.append("account_id = ?")
        params.append(account_id)
    if before_date:
        filters.append("date(collected_at) < ?")
        params.append(before_date)
    if after_date:
        filters.append("date(collected_at) > ?")
        params.append(after_date)

    if not filters:
        raise ValueError("refusing to delete all analytics rows without any filter")

    where = " AND ".join(filters)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        # 先删历史快照（引用 video_analytics.id）
        cursor.execute(
            f"""
            DELETE FROM analytics_history
            WHERE video_analytics_id IN (
                SELECT id FROM video_analytics WHERE {where}
            )
            """,
            params,
        )
        history_deleted = cursor.rowcount or 0
        cursor.execute(f"DELETE FROM video_analytics WHERE {where}", params)
        videos_deleted = cursor.rowcount or 0
        conn.commit()
    return {"videos": videos_deleted, "history": history_deleted}


def record_analytics_history(db_path: Path, video_analytics_id: int):
    """Record current analytics state to history for trend tracking"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        # Get current stats
        cursor.execute("""
            SELECT play_count, like_count, comment_count, collect_count, share_count
            FROM video_analytics
            WHERE id = ?
        """, (video_analytics_id,))
        
        row = cursor.fetchone()
        if row:
            cursor.execute("""
                INSERT INTO analytics_history (
                    video_analytics_id, play_count, like_count, 
                    comment_count, collect_count, share_count
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, (video_analytics_id,) + row)
            
            conn.commit()
