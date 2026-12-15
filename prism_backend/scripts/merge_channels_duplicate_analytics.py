"""合并视频号「同一作品被两条链路各写一行」的历史重复。

背景：视频号有两条取数链路，同一条作品 ID 形式不同：
- TikHub 公开接口 → 数字 objectId（如 14990142381208902144），**没有播放量**；
- 创作者后台 → ``export/…`` 形式的 objectId，**有播放量**。
两条链路各写一行，导致同一条作品被统计两次、播放量看着翻倍。

策略（保守，不误删）：
1. 只在同一个 platform + account_id 内合并；
2. 锚点是「发布时间精确到秒 + 标题完全一致」，两者都相同才认定同一作品；
3. 每条重复组保留 **有真实播放量** 的那一行（通常就是 export/… 那行），
   把另一行的缺失指标补进来（NULL 不覆盖已有值）；
4. 被合并掉的行先写入备份表 ``video_analytics_dup_backup``，可回滚；
5. 默认 dry-run，只打印将要做什么；加 ``--apply`` 才真正写库。

用法::

    python -m scripts.merge_channels_duplicate_analytics            # 预览
    python -m scripts.merge_channels_duplicate_analytics --apply     # 执行
    python -m scripts.merge_channels_duplicate_analytics --apply --platform channels
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

METRIC_COLUMNS = ("play_count", "like_count", "comment_count", "collect_count", "share_count")


def _resolve_db() -> Path:
    from myUtils.video_collector import DB_PATH  # noqa: PLC0415

    return Path(DB_PATH)


def _group_key(row: Dict[str, Any]) -> Optional[Tuple[str, str, str, str]]:
    published = str(row.get("publish_date") or "").strip()
    title = str(row.get("title") or "").strip()
    # 只合并「精确到秒」的发布时间；只到日期的无法区分同日多条作品，跳过
    if len(published) < 19 or not title:
        return None
    return (
        str(row.get("platform") or ""),
        str(row.get("account_id") or ""),
        published,
        title,
    )


def find_groups(conn: sqlite3.Connection, platform: str) -> Dict[Tuple[str, str, str, str], List[Dict[str, Any]]]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, account_id, platform, video_id, title, publish_date, video_url, thumbnail, "
        "       duration, collected_at, last_updated, raw_data, "
        + ", ".join(METRIC_COLUMNS)
        + " FROM video_analytics WHERE platform = ?",
        (platform,),
    ).fetchall()
    grouped: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for raw in rows:
        row = dict(raw)
        key = _group_key(row)
        if key is None:
            continue
        grouped[key].append(row)
    return {key: items for key, items in grouped.items() if len(items) > 1}


def _score(row: Dict[str, Any]) -> Tuple[int, int, str]:
    """挑保留行：先看有多少真实指标，再看是否带播放量，最后取最近采集的。"""
    filled = sum(1 for column in METRIC_COLUMNS if row.get(column) not in (None, 0))
    has_play = 1 if (row.get("play_count") or 0) > 0 else 0
    return (filled, has_play, str(row.get("collected_at") or ""))


def plan_group(items: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """返回 (保留行, 待删除行, 需要补进保留行的字段)。"""
    ordered = sorted(items, key=_score, reverse=True)
    keeper, losers = ordered[0], ordered[1:]
    patch: Dict[str, Any] = {}
    for column in METRIC_COLUMNS:
        if keeper.get(column) not in (None, 0):
            continue
        for loser in losers:
            value = loser.get(column)
            if value not in (None, 0):
                patch[column] = value
                break
    for column in ("video_url", "thumbnail", "duration"):
        if keeper.get(column):
            continue
        for loser in losers:
            if loser.get(column):
                patch[column] = loser[column]
                break
    return keeper, losers, patch


def _ensure_backup_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS video_analytics_dup_backup (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            merged_at TEXT NOT NULL,
            keeper_id INTEGER,
            payload TEXT NOT NULL
        )
        """
    )


def run(platform: str = "channels", apply: bool = False) -> Dict[str, Any]:
    db_path = _resolve_db()
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        groups = find_groups(conn, platform)
        merged = 0
        deleted_rows = 0
        patched = 0
        samples: List[Dict[str, Any]] = []
        if apply:
            _ensure_backup_table(conn)

        for key, items in groups.items():
            keeper, losers, patch = plan_group(items)
            if not losers:
                continue
            merged += 1
            deleted_rows += len(losers)
            if patch:
                patched += 1
            if len(samples) < 5:
                samples.append({
                    "title": key[3][:30],
                    "published": key[2],
                    "keep": keeper["video_id"][:28],
                    "drop": [loser["video_id"][:28] for loser in losers],
                    "patch": patch,
                })
            if not apply:
                continue
            now = datetime.now().isoformat(timespec="seconds")
            for loser in losers:
                conn.execute(
                    "INSERT INTO video_analytics_dup_backup (merged_at, keeper_id, payload) VALUES (?, ?, ?)",
                    (now, keeper["id"], json.dumps(loser, ensure_ascii=False, default=str)),
                )
            if patch:
                assignments = ", ".join(f"{column} = ?" for column in patch)
                conn.execute(
                    f"UPDATE video_analytics SET {assignments} WHERE id = ?",
                    list(patch.values()) + [keeper["id"]],
                )
            loser_ids = [loser["id"] for loser in losers]
            placeholders = ",".join("?" for _ in loser_ids)
            # 趋势快照跟着保留行走，否则历史会丢
            conn.execute(
                f"UPDATE analytics_history SET video_analytics_id = ? WHERE video_analytics_id IN ({placeholders})",
                [keeper["id"], *loser_ids],
            )
            conn.execute(f"DELETE FROM video_analytics WHERE id IN ({placeholders})", loser_ids)

        if apply:
            conn.commit()
        return {
            "platform": platform,
            "db": str(db_path),
            "applied": apply,
            "groups": len(groups),
            "merged_groups": merged,
            "rows_removed": deleted_rows,
            "groups_with_patch": patched,
            "samples": samples,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="合并视频号跨链路重复的 analytics 行")
    parser.add_argument("--platform", default="channels")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只预览）")
    args = parser.parse_args()
    result = run(platform=args.platform, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
