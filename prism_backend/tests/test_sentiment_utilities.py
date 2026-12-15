import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_app.api.v1.sentiment import router as routes
from fastapi_app.services import tool_catalog
from fastapi_app.services.sentiment_utilities import expand_monitoring_keywords, normalize_share_links


class SentimentUtilitiesTests(unittest.TestCase):
    def test_content_platforms_and_sensitive_query_params(self):
        rows = normalize_share_links(
            "https://www.douyin.com/video/123?share_code=private "
            "https://www.xiaohongshu.com/discovery/item/0123456789abcdef01234567?xsec_token=private "
            "https://www.kuaishou.com/short-video/sample "
            "https://www.bilibili.com/video/BV123?tracking=private "
            "https://www.tiktok.com/@sample/video/123"
        )
        self.assertEqual([row["platform"] for row in rows],
                         ["douyin", "xiaohongshu", "kuaishou", "bilibili", "tiktok"])
        self.assertTrue(all(row["kind"] == "content" for row in rows))
        self.assertNotIn("private", repr(rows))
        self.assertEqual(rows[1]["url"], "https://www.xiaohongshu.com/explore/0123456789abcdef01234567")

    def test_platform_boundaries_and_unexpanded_short_links(self):
        rows = normalize_share_links(
            "https://www.xingtu.cn/?session=private https://pgy.xiaohongshu.com/solar "
            "https://v.douyin.com/sample https://www.douyin.com.untrusted.example/video/123 "
            "https://user:pass@www.douyin.com/video/123"
        )
        self.assertEqual([r["kind"] for r in rows], ["commercial", "commercial", "short", "unsupported", "unsupported"])
        self.assertEqual([r["platform"] for r in rows[:2]], ["xingtu", "xiaohongshu_pgy"])
        self.assertIsNone(rows[2]["url"])
        self.assertNotIn("private", repr(rows))

    def test_keyword_suggestions_are_labeled_and_only_suggestions(self):
        rows = expand_monitoring_keywords("  Example  X1 ")
        self.assertEqual({r["group"] for r in rows}, {"口碑", "售后", "购买"})
        self.assertTrue(all(r["source"] == "rule" and r["keyword"].startswith("Example X1 ") for r in rows))
        self.assertEqual(len(rows), len({r["keyword"] for r in rows}))

    def test_api_and_tools_are_registered(self):
        app = FastAPI()
        app.include_router(routes.router)
        with TestClient(app) as client:
            result = client.post("/sentiment/utilities/links", json={"text": "https://b23.tv/sample"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["data"]["items"][0]["kind"], "short")
            suggestion = client.post("/sentiment/utilities/keywords", json={"seed": "Example"})
            self.assertGreater(len(suggestion.json()["data"]["items"]), 0)
            self.assertEqual(client.post("/sentiment/utilities/links", json={"text": "file:///tmp/x"}).status_code, 422)
        self.assertIsNotNone(tool_catalog.get("sentiment_normalize_links"))
        self.assertIsNotNone(tool_catalog.get("sentiment_keyword_suggestions"))
