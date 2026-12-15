"""Regression coverage for public search and recoverable sentiment cleanup."""

import asyncio
import csv
import io
import json
import sqlite3
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from fastapi_app.api.v1.sentiment import router as routes
from fastapi_app.services import sentiment_hub as sentiment
from fastapi_app.services import sentiment_jobs


class _MemoryConnection(sqlite3.Connection):
    def close(self):
        if self.in_transaction:
            self.rollback()


def _memory_hub():
    connection = sqlite3.connect(
        ":memory:", factory=_MemoryConnection, check_same_thread=False
    )
    connection.row_factory = sqlite3.Row
    connection.executescript(sentiment._SENTIMENT_SCHEMA_SQL)
    hub = sentiment.SentimentHub()
    hub._connect = lambda: connection
    return hub, connection


class SentimentTrashTests(unittest.TestCase):
    def test_settings_bulk_trash_checks_count_and_preserves_comments(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        hub.upsert_items([
            {"platform": platform, "item_id": "fixture", "keyword": "fixture"}
            for platform in ("douyin", "xiaohongshu")
        ], topic_id=None)
        item_id = hub.list_items(platform="douyin")["items"][0]["id"]
        conn.execute(
            """INSERT INTO sentiment_comments
               (sentiment_item_id, platform, item_id, comment_id, collected_at)
               VALUES (?, 'douyin', 'fixture', 'c1', '2026-12-06')""",
            (item_id,),
        )
        conn.commit()
        app = FastAPI()
        app.include_router(routes.router)
        with TestClient(app) as client, patch.object(routes, "_hub", return_value=hub):
            path = "/sentiment/items/trash-platform"
            self.assertEqual(client.post(path, params={"platform": "all", "expected_count": 1}).status_code, 422)
            self.assertEqual(client.post(path, params={"platform": "douyin", "expected_count": 2}).status_code, 409)
            self.assertEqual(hub.list_items()["total"], 2)
            response = client.post(path, params={"platform": "douyin", "expected_count": 1})
            self.assertEqual(response.json()["data"], {"trashed": 1})
            self.assertEqual(hub.list_items(platform="xiaohongshu")["total"], 1)
            self.assertEqual(hub.list_items(status="trashed")["total"], 1)
            self.assertEqual(client.post(f"/sentiment/items/{item_id}/restore").status_code, 200)
            self.assertEqual(hub.list_item_comments(item_id)["total"], 1)

    def test_trash_restore_and_recrawl_are_workspace_local(self):
        hub, conn = _memory_hub()
        other, other_conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        self.addCleanup(sqlite3.Connection.close, other_conn)
        item = {"platform": "douyin", "keyword": "fixture", "item_id": "p1", "title": "original"}
        for space in (hub, other):
            space.upsert_items([item], topic_id=None)
        item_id = hub.list_items()["items"][0]["id"]
        self.assertTrue(hub.update_item(item_id, status="reviewed"))
        conn.execute(
            """INSERT INTO sentiment_comments
               (sentiment_item_id, platform, item_id, comment_id, collected_at)
               VALUES (?, 'douyin', 'p1', 'c1', '2026-12-06')""",
            (item_id,),
        )
        conn.commit()
        def source_rows():
            return [
                [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
                for table in ("sentiment_items", "sentiment_comments")
            ]
        pristine = source_rows()

        app = FastAPI()
        app.include_router(routes.router)
        with TestClient(app) as client, patch.object(routes, "_hub", return_value=hub):
            path = f"/sentiment/items/{item_id}"
            self.assertEqual(client.delete(path).status_code, 200)
            self.assertEqual(client.delete(path).status_code, 200)
            self.assertEqual(client.delete("/sentiment/items/99999").status_code, 404)
            self.assertEqual(source_rows(), pristine)
            self.assertEqual(hub.list_items()["total"], 0)
            self.assertEqual(hub.list_items(status="trashed")["total"], 1)
            self.assertEqual(hub.overview()["summary"]["total"], 0)
            self.assertNotIn(b"original", hub.export_csv())
            self.assertEqual(hub.upsert_items([item], topic_id=None)["updated"], 1)
            self.assertEqual(hub.list_items()["total"], 0)
            self.assertEqual(other.list_items()["total"], 1)
            self.assertEqual(other.list_items(status="trashed")["total"], 0)
            after_recrawl = source_rows()
            self.assertEqual(client.post(path + "/restore").status_code, 200)
            self.assertEqual(source_rows(), after_recrawl)
            self.assertEqual(source_rows()[1], pristine[1])
            self.assertEqual(hub.list_items(status="trashed")["total"], 0)
            self.assertEqual(hub.list_items()["items"][0]["status"], "reviewed")
            self.assertEqual(client.get(path + "/comments").json()["data"]["total"], 1)

    def test_export_reads_all_batches_in_sort_order_without_trash_or_link_tokens(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        rows = [
            {"platform": "douyin", "keyword": "fixture", "item_id": str(i),
             "title": f"title-{i}", "comments": i}
            for i in range(263)
        ]
        rows.extend([
            {"platform": "douyin", "keyword": "fixture", "item_id": "escape",
             "title": "=1+1", "comments": 300, "url": "https://www.douyin.com/video/123?token=test#fragment"},
            {"platform": "xiaohongshu", "keyword": "fixture", "item_id": "other",
             "title": "other-platform", "comments": 500},
        ])
        hub.upsert_items(rows, topic_id=None)
        deleted = hub.list_items(platform="douyin", keyword="title-262")["items"][0]["id"]
        self.assertTrue(hub.set_item_trashed(deleted, trashed=True))
        self.assertEqual(hub.list_items(platform="douyin", page_size=500)["page_size"], 100)

        app = FastAPI()
        app.include_router(routes.router)
        with TestClient(app) as client, patch.object(routes, "_hub", return_value=hub):
            response = client.get("/sentiment/export", params={"platform": "douyin", "sort": "comments"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(int(response.headers["Content-Length"]), len(response.content))
            self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))
            downloaded = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
            self.assertEqual(len(downloaded), 263)
            self.assertEqual(downloaded[0]["标题"], "'=1+1")
            self.assertEqual(downloaded[0]["链接"], "https://www.douyin.com/video/123")
            self.assertEqual(downloaded[1]["标题"], "title-261")
            self.assertEqual(downloaded[-1]["标题"], "title-0")
            self.assertNotIn("other-platform", response.text)
            self.assertNotIn("title-262", response.text)
            trash = client.get("/sentiment/export", params={"status": "trashed"})
            self.assertEqual(len(list(csv.DictReader(io.StringIO(trash.content.decode("utf-8-sig"))))), 0)


class SentimentSearchTests(unittest.IsolatedAsyncioTestCase):
    def test_douyin_reads_framed_and_normal_json(self):
        one = {"data": [{"aweme_info": {"aweme_id": "a"}}]}
        two = {"data": [{"aweme_info": {"aweme_id": "b"}}], "has_more": 0}
        stream = b"1a\n" + json.dumps(one).encode() + b'\n{"ack":1}\n' + json.dumps(two).encode()
        frames = list(sentiment._douyin_search_frames(stream))
        self.assertEqual(
            [
                item["item_id"]
                for frame in frames
                for item in sentiment._extract_douyin_items_from_payload(frame, "fixture", "browser")
            ],
            ["a", "b"],
        )
        self.assertEqual(list(sentiment._douyin_search_frames(json.dumps(one).encode())), [one])

    async def test_collects_past_50_and_stops_on_platform_end(self):
        results = sentiment.SearchResults([0])
        outcomes = set()

        class Page:
            def __init__(self):
                self.first = self.mouse = self
                self.scrolls = 0

            def get_by_text(self, _):
                return self

            async def is_visible(self):
                return False

            async def wheel(self, *_):
                begin = len(results)
                results.extend(range(begin, begin + 10))
                self.scrolls += 1
                if self.scrolls == 10:
                    sentiment._note_pagination(outcomes, {"has_more": 0})

        page = Page()
        await sentiment._collect_search_pages(page, results, outcomes)
        self.assertEqual((len(results), page.scrolls), (101, 10))
        self.assertIsNone(results.stop_reason)
        self.assertIsNone(routes.CrawlSentimentRequest().max_items_per_pair)

    async def test_quantity_limits_unique_results_across_jobs_and_sync(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        app = FastAPI()
        app.include_router(routes.router)

        async def search(word, platform, mode):
            return (
                [{"keyword": word, "platform": platform, "item_id": str(i)} for i in (0, 0, 1, 2, 3)],
                {"source": "browser", "error": None, "stop_reason": None, "retryable": True},
            )

        with patch.object(routes, "_hub", return_value=hub), patch.object(hub, "crawl_pair", side_effect=search) as crawl:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                params = {"keyword": "fixture", "source_mode": "browser_only"}
                for invalid in (0, -1, 1.5, True, "2"):
                    for endpoint in ("/sentiment/crawl", "/sentiment/crawl/jobs"):
                        response = await client.post(endpoint, json={**params, "max_items_per_pair": invalid})
                        self.assertEqual(response.status_code, 422)
                crawl.assert_not_awaited()
                response = await client.post("/sentiment/crawl/jobs", json={**params, "max_items_per_pair": 2})
                self.assertEqual(response.status_code, 202)
                job = sentiment_jobs.get_job(hub, response.json()["data"]["id"])
                self.addCleanup(sentiment_jobs._jobs.pop, job.id, None)
                await asyncio.wait_for(job.task, 2)
                result = (await client.get(f"/sentiment/crawl/jobs/{job.id}")).json()["data"]
                self.assertEqual((result["status"], result["max_items_per_pair"], result["saved"]), ("done", 2, 4))
                self.assertEqual([(r["count"], r["rounds"], r["stop_reason"]) for r in result["runs"]],
                                 [(2, 1, "已达到目标条数")] * 2)
                self.assertEqual(crawl.await_count, 2)
                res = await client.post("/sentiment/crawl", json={**params, "max_items_per_pair": 3})
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.json()["data"]["fetched"], 6)
                self.assertEqual([r["count"] for r in res.json()["data"]["runs"]], [3, 3])
                self.assertEqual(hub.list_items()["total"], 6)

    async def test_bot_catalog_quantity_is_browser_only(self):
        from fastapi_app.services import tool_catalog

        tool = tool_catalog.get("sentiment_collect")
        self.assertEqual(tool.parameters["properties"]["max_items_per_pair"]["minimum"], 1)
        with patch.object(sentiment, "SentimentHub") as hub_class:
            hub_class.return_value.crawl = AsyncMock(return_value={"fetched": 2})
            result = await tool_catalog.invoke("sentiment_collect", keyword="fixture",
                                               platforms=["douyin"], max_items_per_pair=2)
            self.assertEqual(result, {"success": True, "data": {"fetched": 2}})
            hub_class.return_value.crawl.assert_awaited_once_with(
                keyword="fixture", platforms=["douyin"], max_items_per_pair=2, source_mode="browser_only")

    async def test_replies_per_platform_without_paid_fallback(self):
        hub, connection = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, connection)
        records = sentiment.SearchResults([
            {"platform": "xiaohongshu", "keyword": "fixture", "item_id": "p1"},
        ])
        records.stop_reason = "no new results"
        with (
            patch.object(sentiment, "_crawl_douyin_keyword_browser", AsyncMock(
                side_effect=sentiment.BrowserSearchError("login required")
            )),
            patch.object(sentiment, "_crawl_xhs_keyword_browser", AsyncMock(return_value=records)),
            patch.object(sentiment, "_crawl_douyin_keyword_tikhub", AsyncMock()) as fallback,
        ):
            first = await hub.crawl(keyword="fixture", source_mode="browser_only")
            second = await hub.crawl(keyword="fixture", source_mode="browser_only")
        self.assertEqual((first["inserted"], first["updated"]), (1, 0))
        self.assertEqual((second["inserted"], second["updated"]), (0, 1))
        self.assertEqual(first["runs"][0]["error"], "login required")
        self.assertEqual(first["runs"][1]["stop_reason"], "no new results")
        fallback.assert_not_awaited()

    async def test_background_jobs_fetch_in_parallel_and_save_multiple_rounds(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        entered = set()
        latch = asyncio.Event()
        calls = {}
        recorded_batches = []
        original_save = hub.upsert_items

        def save(rows, **options):
            recorded_batches.append(len(rows))
            return original_save(rows, **options)

        async def search(word, platform, mode):
            self.assertEqual(mode, "browser_only")
            entered.add(platform)
            if len(entered) == 2:
                latch.set()
            await asyncio.wait_for(latch.wait(), 1)
            n = calls[platform] = calls.get(platform, 0) + 1
            if n == 2 and platform == "douyin":
                # Prove the first batch was already written before the entire job finished.
                self.assertGreater(hub.list_items(platform="douyin")["total"], 0)
            count = {1: 40, 2: 65}.get(n, 65)
            rows = [{"keyword": word, "platform": platform, "item_id": str(i)} for i in range(count)]
            return rows, {"source": "browser", "error": None, "stop_reason": "idle", "retryable": True}

        app = FastAPI()
        app.include_router(routes.router)
        with (
            patch.object(routes, "_hub", return_value=hub),
            patch.object(hub, "crawl_pair", side_effect=search),
            patch.object(hub, "upsert_items", side_effect=save),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/sentiment/crawl/jobs", json={
                    "keyword": "fixture", "source_mode": "browser_only",
                })
                self.assertEqual(response.status_code, 202)
                info = response.json()["data"]
                self.assertEqual(info["status"], "queued")
                job = sentiment_jobs.get_job(hub, info["id"])
                self.addCleanup(sentiment_jobs._jobs.pop, job.id, None)
                await asyncio.wait_for(job.task, 6)
                result = (await client.get(f"/sentiment/crawl/jobs/{job.id}")).json()["data"]
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["inserted"], 130)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["batches"], 6)
        self.assertTrue(all(0 < size <= 25 for size in recorded_batches))
        for row in result["runs"]:
            self.assertEqual((row["count"], row["rounds"]), (65, 4))
            self.assertIn("连续两轮", row["stop_reason"])

    async def test_sort_applies_before_pagination(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        fixtures = [
            ("a", "2026-04-01", 1, 1),
            ("b", "2026-05-01", 300, 2),
            ("c", "2026-03-01", 1, 100),
        ]
        hub.upsert_items([
            {"platform": "douyin", "keyword": "fixture", "item_id": ident,
             "publish_time": published, "likes": likes, "comments": comments}
            for ident, published, likes, comments in fixtures
        ], topic_id=None)
        app = FastAPI()
        app.include_router(routes.router)
        with patch.object(routes, "_hub", return_value=hub):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                for sort, expected in (("published", "b"), ("engagement", "b"), ("comments", "c")):
                    res = await client.get("/sentiment/items", params={"sort": sort, "page_size": 1})
                    self.assertEqual(res.json()["data"]["items"][0]["item_id"], expected)
                self.assertEqual((await client.get("/sentiment/items?sort=invalid")).status_code, 422)

    async def test_cancel_retains_committed_batches_and_isolates_job_lookup(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        second_round = asyncio.Event()
        calls = 0

        async def search(word, platform, _mode):
            nonlocal calls
            calls += 1
            if calls == 2:
                second_round.set()
                await asyncio.Future()
            return (
                [{"keyword": word, "platform": platform, "item_id": str(i)} for i in range(30)],
                {"source": "browser", "error": None, "stop_reason": None, "retryable": True},
            )

        with patch.object(hub, "crawl_pair", side_effect=search):
            job = sentiment_jobs.start_job(hub, keyword="fixture", platforms=["douyin"], source_mode="browser_only")
            self.addCleanup(sentiment_jobs._jobs.pop, job.id, None)
            await asyncio.wait_for(second_round.wait(), 4)
            other = sentiment.SentimentHub(db_path="other-workspace-fixture")
            self.assertIsNone(sentiment_jobs.get_job(other, job.id))
            sentiment_jobs.cancel_job(job)
            await asyncio.wait_for(job.task, 4)
        self.assertEqual(job.snapshot()["status"], "cancelled")
        self.assertEqual(job.snapshot()["batches"], 2)
        self.assertEqual(hub.list_items()["total"], 30)

    async def test_monitoring_lease_runs_repeatedly_and_prevents_duplicate_jobs(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        topic = hub.create_topic(name="fixture", keywords=["fixture"])["id"]
        self.assertIsNone(hub.claim_watch(100, "first", 90))
        app = FastAPI()
        app.include_router(routes.router)
        with patch.object(routes, "_hub", return_value=hub), patch.object(routes.time, "time", return_value=100):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                path = f"/sentiment/topics/{topic}/watch"
                response = await client.patch(path, json={"enabled": True, "interval_seconds": 60})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["data"]["watch_enabled"])
                self.assertEqual(hub.claim_watch(100, "first", 90), topic)
                self.assertIsNone(hub.claim_watch(101, "second", 90))
                self.assertTrue(hub.renew_watch(topic, "first", 210))
                hub.finish_watch(topic, "first", 120, "done")
                self.assertIsNone(hub.claim_watch(179, "second", 90))
                self.assertEqual(hub.claim_watch(180, "second", 90), topic)
                hub.finish_watch(topic, "first", 181, "done")
                self.assertIsNone(hub.claim_watch(182, "stale", 90))
                response = await client.patch(path, json={"enabled": False, "interval_seconds": 60})
                self.assertFalse(response.json()["data"]["watch_enabled"])
                self.assertFalse(hub.renew_watch(topic, "second", 300))
                self.assertIsNone(hub.claim_watch(400, "third", 90))

    async def test_watcher_schedules_the_next_round_and_never_uses_paid_mode(self):
        hub, conn = _memory_hub()
        self.addCleanup(sqlite3.Connection.close, conn)
        topic = hub.create_topic(
            name="scheduled-fixture", keywords=["fixture"], platforms=["douyin"], source_mode="tikhub_backup"
        )["id"]
        now = [100]
        self.assertTrue(hub.set_watch(topic, enabled=True, interval=60, now=now[0]))
        calls = []

        async def collect(word, platform, mode):
            calls.append((word, platform, mode))
            return ([{"keyword": word, "platform": platform, "item_id": str(len(calls))}],
                    {"source": "browser", "error": None, "stop_reason": None, "retryable": False})

        async def wait_until(check):
            for _ in range(200):
                if check():
                    return
                await asyncio.sleep(0.01)
            self.fail("scheduled fixture did not reach the expected state")

        previous_ids = set(sentiment_jobs._jobs)
        with (
            patch.object(sentiment_jobs, "SentimentHub", return_value=hub),
            patch.object(sentiment_jobs, "WATCH_TICK", 0.02),
            patch.object(sentiment_jobs, "time", SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic)),
            patch.object(hub, "crawl_pair", side_effect=collect),
        ):
            watcher = asyncio.create_task(sentiment_jobs.watch_topics())
            try:
                await wait_until(lambda: hub.get_topic(topic)["watch_next_at"] == 160)
                self.assertEqual(hub.list_items(topic_id=topic)["total"], 1)
                now[0] = 159
                await asyncio.sleep(0.05)
                self.assertEqual(len(calls), 1)
                now[0] = 160
                await wait_until(lambda: hub.get_topic(topic)["watch_next_at"] == 220)
                self.assertEqual(hub.list_items(topic_id=topic)["total"], 2)
                self.assertEqual(calls, [("fixture", "douyin", "browser_only")] * 2)
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
                for job_id in set(sentiment_jobs._jobs) - previous_ids:
                    sentiment_jobs._jobs.pop(job_id, None)
