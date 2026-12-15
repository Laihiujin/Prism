"""Atomic owner-keyed writes ported from the legacy repair onto current main.

Synthetic temp SQLite files and fixture transports only.
"""
import asyncio
import importlib
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
api = importlib.import_module("fastapi_app.api.v1.analytics.router")
adb = importlib.import_module("myUtils.analytics_db")
from fastapi_app.core.config import settings  # noqa: E402


def fetch_rows(db):
    with sqlite3.connect(db) as conn:
        return conn.execute("select platform, video_id, account_id, play_count, like_count, comment_count, share_count, collect_count "
                            "from video_analytics order by id").fetchall()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "db" / "database.db"
        self.db.parent.mkdir(parents=True)


class UpsertTests(Base):
    def test_unique_index_created_on_clean_db(self):
        adb.ensure_analytics_schema(self.db)
        with sqlite3.connect(self.db) as conn:
            self.assertTrue(adb.has_unique_key_index(conn))

    def test_concurrent_upserts_same_key_make_one_row(self):
        adb.ensure_analytics_schema(self.db)
        barrier = threading.Barrier(16)
        errors = []

        def worker(n):
            try:
                barrier.wait()
                adb.upsert_video_analytics_by_key(self.db, platform="douyin", video_id="same",
                                                  data={"account_id": "acc", "play_count": n})
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(exc)
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(fetch_rows(self.db)), 1)

    def test_ownership_never_reassigned_and_unowned_row_claimed(self):
        adb.ensure_analytics_schema(self.db)
        a = adb.upsert_video_analytics_by_key(self.db, platform="bilibili", video_id="BV", data={"account_id": "A", "play_count": 1})
        b = adb.upsert_video_analytics_by_key(self.db, platform="bilibili", video_id="BV", data={"account_id": "B", "play_count": 2})
        self.assertNotEqual(a, b)
        self.assertEqual(adb.upsert_video_analytics_by_key(self.db, platform="bilibili", video_id="BV", data={"account_id": "A", "play_count": 3}), a)
        self.assertEqual([(r[2], r[3]) for r in fetch_rows(self.db)], [("A", 3), ("B", 2)])
        legacy = adb.upsert_video_analytics_by_key(self.db, platform="douyin", video_id="old", data={"play_count": 4})
        claimed = adb.upsert_video_analytics_by_key(self.db, platform="douyin", video_id="old", data={"account_id": "C"})
        self.assertEqual(legacy, claimed)
        self.assertEqual(fetch_rows(self.db)[-1], ("douyin", "old", "C", 4, 0, 0, 0, 0))

    def test_legacy_duplicates_detected_not_dropped_and_no_new_duplicates(self):
        # Simulate an existing DB created before the unique key, with real duplicate rows.
        with sqlite3.connect(self.db) as conn:
            conn.execute("create table video_analytics (id integer primary key autoincrement, account_id integer, platform varchar(20) not null, video_id varchar(100), collected_at text not null default current_timestamp, last_updated timestamp default current_timestamp)")
            conn.executemany("insert into video_analytics(account_id, platform, video_id) values (?,?,?)",
                             [("acc", "douyin", "dup"), ("acc", "douyin", "dup"), ("acc", "douyin", "uniq")])
        adb.ensure_analytics_schema(self.db)
        self.assertEqual(len(fetch_rows(self.db)), 3)
        with sqlite3.connect(self.db) as conn:
            self.assertFalse(adb.has_unique_key_index(conn))
        dups = adb.find_duplicate_analytics_keys(self.db)
        self.assertEqual([(d["video_id"], d["count"]) for d in dups], [("dup", 2)])
        barrier = threading.Barrier(8)

        def worker(n):
            barrier.wait()
            adb.upsert_video_analytics_by_key(self.db, platform="douyin", video_id="fresh", data={"account_id": "acc", "play_count": n})
            adb.upsert_video_analytics_by_key(self.db, platform="douyin", video_id="dup", data={"account_id": "acc", "play_count": 99})
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        rows = fetch_rows(self.db)
        self.assertEqual(sum(r[1] == "fresh" for r in rows), 1)
        self.assertEqual(sum(r[1] == "dup" for r in rows), 2)  # still reported, never auto-merged
        self.assertEqual(len(rows), 4)
