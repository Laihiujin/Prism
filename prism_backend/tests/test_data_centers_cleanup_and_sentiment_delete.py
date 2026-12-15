"""Isolated regression tests for three-center cleanup endpoints and sentiment multi/filtered deletion."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_app.api.v1.sentiment import router as sentiment_router
from fastapi_app.api.v1.system import router as system_router
from fastapi_app.core.config import settings
from fastapi_app.services import sentiment_hub as sentiment_mod


def _file_hub(tmp_path: Path) -> sentiment_mod.SentimentHub:
    db_path = tmp_path / "sentiment_test.db"
    hub = sentiment_mod.SentimentHub(db_path=str(db_path))
    return hub


def test_sentiment_batch_delete_and_filtered_delete_and_risk_filter(tmp_path: Path):
    hub = _file_hub(tmp_path)
    app = FastAPI()
    app.include_router(sentiment_router.router)

    hub.upsert_items(
        [
            {
                "platform": "douyin",
                "item_id": "d1",
                "keyword": "brandA",
                "title": "严重投诉",
                "content": "退款维权差评",
                "sentiment": "negative",
                "risk_level": "high",
            },
            {
                "platform": "douyin",
                "item_id": "d2",
                "keyword": "brandA",
                "title": "一般反馈",
                "content": "普通使用感受",
                "sentiment": "neutral",
                "risk_level": "medium",
            },
            {
                "platform": "xiaohongshu",
                "item_id": "x1",
                "keyword": "brandB",
                "title": "种草好评",
                "content": "很好用",
                "sentiment": "positive",
                "risk_level": "low",
            },
            {
                "platform": "xiaohongshu",
                "item_id": "x2",
                "keyword": "brandB",
                "title": "售后避雷",
                "content": "踩坑投诉",
                "sentiment": "negative",
                "risk_level": "high",
            },
        ],
        topic_id=None,
    )

    with sqlite3.connect(hub._db_path) as conn:
        rows = conn.execute("SELECT id, item_id FROM sentiment_items ORDER BY id ASC").fetchall()
        id_by_item = {row[1]: row[0] for row in rows}
        conn.execute(
            """
            INSERT INTO sentiment_comments
            (sentiment_item_id, platform, item_id, comment_id, collected_at)
            VALUES (?, 'douyin', 'd1', 'c-d1', '2026-12-06')
            """,
            (id_by_item["d1"],),
        )
        conn.commit()

    with TestClient(app) as client, patch.object(sentiment_router, "_hub", return_value=hub):
        # 1. risk_level filter on GET /sentiment/items
        r_high = client.get("/sentiment/items", params={"risk_level": "high", "hide_ads": "false"})
        assert r_high.status_code == 200
        high_ids = {it["item_id"] for it in r_high.json()["data"]["items"]}
        assert high_ids == {"d1", "x2"}

        # 2. Default DELETE /sentiment/items/{id} soft-trashes without permanent delete
        r_trash = client.delete(f"/sentiment/items/{id_by_item['d2']}")
        assert r_trash.status_code == 200
        assert r_trash.json()["data"]["trashed"] is True

        # 3. Permanent DELETE /sentiment/items/{id}?permanent=true removes item & comments
        r_perm = client.delete(f"/sentiment/items/{id_by_item['d1']}", params={"permanent": "true"})
        assert r_perm.status_code == 200
        assert r_perm.json()["data"]["deleted"] is True

        # 4. Batch delete selected items
        r_batch = client.post("/sentiment/items/batch-delete", json={"ids": [id_by_item["x1"], id_by_item["d2"]]})
        assert r_batch.status_code == 200
        assert r_batch.json()["data"]["deleted"] == 2

        # Only x2 should remain
        r_left = client.get("/sentiment/items", params={"hide_ads": "false"})
        assert r_left.status_code == 200
        assert [it["item_id"] for it in r_left.json()["data"]["items"]] == ["x2"]

        # 5. Filtered delete (platform + risk_level + keyword) deletes matching remainder
        r_clear = client.delete(
            "/sentiment/items",
            params={"platform": "xiaohongshu", "risk_level": "high", "keyword": "brandB"},
        )
        assert r_clear.status_code == 200
        assert r_clear.json()["data"]["deleted"] == 1

    with sqlite3.connect(hub._db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sentiment_items").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sentiment_comments").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sentiment_item_trash").fetchone()[0] == 0


def test_clear_three_data_centers_isolated_per_domain(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "isolated_centers.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))

    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE user_info (id INTEGER PRIMARY KEY, userName TEXT);
            CREATE TABLE file_records (id INTEGER PRIMARY KEY, filename TEXT);

            CREATE TABLE video_analytics (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE analytics_history (id INTEGER PRIMARY KEY, snap TEXT);
            CREATE TABLE wechat_mp_sources (id INTEGER PRIMARY KEY, account_name TEXT);

            CREATE TABLE official_media_works (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE official_media_daily (id INTEGER PRIMARY KEY, stat_date TEXT);
            CREATE TABLE official_media_accounts (id INTEGER PRIMARY KEY, nickname TEXT);
            CREATE TABLE official_media_runs (id INTEGER PRIMARY KEY, status TEXT);
            CREATE TABLE official_data_snapshots (id INTEGER PRIMARY KEY, platform TEXT);

            CREATE TABLE sentiment_topics (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE sentiment_topic_watch (id INTEGER PRIMARY KEY, topic_id INTEGER);
            CREATE TABLE sentiment_items (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE sentiment_item_trash (item_id INTEGER PRIMARY KEY);
            CREATE TABLE sentiment_comments (id INTEGER PRIMARY KEY, sentiment_item_id INTEGER);
            """
        )
        conn.execute("INSERT INTO user_info (id, userName) VALUES (1, 'acc1')")
        conn.execute("INSERT INTO file_records (id, filename) VALUES (1, 'video.mp4')")
        conn.execute("INSERT INTO video_analytics (id, title) VALUES (1, 'va1')")
        conn.execute("INSERT INTO analytics_history (id, snap) VALUES (1, 'ah1')")
        conn.execute("INSERT INTO wechat_mp_sources (id, account_name) VALUES (1, 'mp1')")
        conn.execute("INSERT INTO official_media_works (id, title) VALUES (1, 'ow1')")
        conn.execute("INSERT INTO official_media_daily (id, stat_date) VALUES (1, '2026-12-06')")
        conn.execute("INSERT INTO official_media_accounts (id, nickname) VALUES (1, 'oa1')")
        conn.execute("INSERT INTO official_media_runs (id, status) VALUES (1, 'ok')")
        conn.execute("INSERT INTO official_data_snapshots (id, platform) VALUES (1, 'douyin')")
        conn.execute("INSERT INTO sentiment_topics (id, name) VALUES (1, 't1')")
        conn.execute("INSERT INTO sentiment_topic_watch (id, topic_id) VALUES (1, 1)")
        conn.execute("INSERT INTO sentiment_items (id, title) VALUES (1, 'si1')")
        conn.execute("INSERT INTO sentiment_item_trash (item_id) VALUES (1)")
        conn.execute("INSERT INTO sentiment_comments (id, sentiment_item_id) VALUES (1, 1)")
        conn.commit()

    app = FastAPI()
    app.include_router(system_router.router)

    with TestClient(app) as client:
        # 1. Clear analytics only
        r1 = client.post("/system/clear-analytics-data")
        assert r1.status_code == 200
        assert r1.json()["total"] == 3

        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM video_analytics").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM analytics_history").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM wechat_mp_sources").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM official_media_works").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM sentiment_items").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM user_info").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM file_records").fetchone()[0] == 1

        # 2. Clear official center only
        r2 = client.post("/system/clear-official-data")
        assert r2.status_code == 200
        assert r2.json()["total"] == 5

        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM official_media_works").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM official_media_daily").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM official_media_accounts").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM official_media_runs").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM official_data_snapshots").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM sentiment_items").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM user_info").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM file_records").fetchone()[0] == 1

        # 3. Clear sentiment center only
        r3 = client.post("/system/clear-sentiment-data")
        assert r3.status_code == 200
        assert r3.json()["total"] == 5

        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM sentiment_topics").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM sentiment_topic_watch").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM sentiment_items").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM sentiment_item_trash").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM sentiment_comments").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM user_info").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM file_records").fetchone()[0] == 1
