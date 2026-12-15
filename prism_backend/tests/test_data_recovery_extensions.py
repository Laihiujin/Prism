"""WS2 数据回收扩展测试（微博 / 微信公众号 / 视频号 profile）。

覆盖 tmp/spec/implementation-spec.md §4：
- TikHub 语义键三处一致（DEFAULT_ENDPOINTS / ENDPOINT_RULES / tikhub_endpoints.json）
- 微博 / 公众号 / 视频号解析器 fixture 字段映射与缺字段容错（不崩）
- collect_weibo_data_tikhub 与 collect_all_accounts 的 weibo 派发
- collect_wechat_mp_articles（stats 合并、来源记录、URL 输入解析）
- wechat_mp_store 独立 SQLite 的 upsert/list/get/delete
- recovery / analytics 路由：无 key → 400 中文；成功路径契约

全部 mock，无真实网络、无真实 TikHub key。
"""
import asyncio
import importlib
import importlib.util
import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from myUtils import wechat_mp_store  # noqa: E402
from myUtils import tikhub_client as tc  # noqa: E402
from myUtils.tikhub_client import TikHubClient  # noqa: E402

# 测试临时目录放在仓库内（Windows 沙箱下系统 temp 的 ACL 会让 sqlite 建库失败）
TMP_ROOT = ROOT / "tests" / ".tmp_data_recovery_extensions"

NEW_SEMANTIC_KEYS = {
    "weibo_user_info": ("/api/v1/weibo/web_v2/fetch_user_info", "GET"),
    "weibo_user_posts": ("/api/v1/weibo/web_v2/fetch_user_posts", "GET"),
    "weibo_user_videos": ("/api/v1/weibo/web_v2/fetch_user_video_list", "GET"),
    "wechat_mp_account_profile": ("/api/v1/wechat_mp/v2/fetch_account_profile", "POST"),
    "wechat_mp_account_articles": ("/api/v1/wechat_mp/v2/fetch_account_articles", "POST"),
    "wechat_mp_article_detail": ("/api/v1/wechat_mp/v2/fetch_article_detail_h5", "POST"),
    "wechat_mp_article_stats": ("/api/v1/wechat_mp/v2/fetch_article_stats", "POST"),
    "wechat_channels_user_profile": ("/api/v1/wechat_channels/v2/fetch_user_profile", "POST"),
}

NO_KEY_HINT = "TikHub API Key 未配置"


def _load_update_script():
    path = ROOT / "scripts" / "update_tikhub_api.py"
    spec = importlib.util.spec_from_file_location("update_tikhub_api_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EndpointConfigTests(unittest.TestCase):
    """语义键必须在三处保持一致（spec §4.1）。"""

    def test_default_endpoints_include_new_keys(self):
        for key, (path, method) in NEW_SEMANTIC_KEYS.items():
            entry = tc.DEFAULT_ENDPOINTS.get(key)
            self.assertIsNotNone(entry, f"DEFAULT_ENDPOINTS missing {key}")
            self.assertEqual(entry["path"], path)
            self.assertEqual(entry["method"], method)

    def test_json_config_matches_defaults(self):
        config = tc._reload_endpoint_config()
        for key, (path, method) in NEW_SEMANTIC_KEYS.items():
            self.assertIn(key, config, f"tikhub_endpoints.json missing {key}")
            self.assertEqual(config[key]["path"], path)
            self.assertEqual(config[key]["method"], method)

    def test_update_script_rules_include_new_keys(self):
        script = _load_update_script()
        for key, (path, _method) in NEW_SEMANTIC_KEYS.items():
            self.assertIn(key, script.ENDPOINT_RULES, f"ENDPOINT_RULES missing {key}")
            # 规则里的匹配关键词必须能命中官方路径（防止规则写歪导致自动更新丢失端点）
            path_l = path.lower()
            matched = all(
                any(keyword.lower() in path_l for keyword in group)
                for group in script.ENDPOINT_RULES[key]["match"]
            )
            self.assertTrue(matched, f"ENDPOINT_RULES[{key}] 匹配不到官方路径 {path}")

    def test_raw_request_path_untouched(self):
        """Lead 的通用 request_path 必须保留可用（不能被语义键改造覆盖）。"""
        self.assertTrue(hasattr(TikHubClient, "request_path"))
        client = TikHubClient("fixture-key", "https://api.tikhub.io")
        captured = {}

        async def fake_post(url, json=None, params=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers

            class _Resp:
                def raise_for_status(self):
                    return None

                def json(self):
                    return {"code": 200, "data": {"ok": True}}

            return _Resp()

        client._client = type("Fake", (), {"post": staticmethod(fake_post)})()

        async def run():
            return await client.request_path(
                "/api/v1/weibo/web_v2/fetch_user_info",
                "POST",
                json_body={"uid": "42"},
            )

        result = asyncio.run(run())
        self.assertEqual(result["data"]["ok"], True)
        self.assertTrue(captured["url"].endswith("/weibo/web_v2/fetch_user_info"))
        self.assertEqual(captured["json"], {"uid": "42"})


class EndpointRequestMappingTests(unittest.TestCase):
    """验证语义键请求的参数映射（官方参数原名、GET query / POST JSON body）。"""

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 200, "data": {}}

    def setUp(self):
        self.client = TikHubClient("fixture-key", "https://api.tikhub.io")
        self.calls = []

    def _install_fake_http(self):
        calls = self.calls

        class _FakeHttp:
            async def get(self, url, params=None, headers=None):
                calls.append(("GET", url, params))
                return EndpointRequestMappingTests._Resp()

            async def post(self, url, json=None, params=None, headers=None):
                calls.append(("POST", url, json))
                return EndpointRequestMappingTests._Resp()

        self.client._client = _FakeHttp()

    def _run(self, coro):
        self._install_fake_http()
        return asyncio.run(coro)

    def test_weibo_get_query_params(self):
        self._run(self.client.fetch_weibo_user_info(uid="42"))
        self._run(self.client.fetch_weibo_user_posts(uid="42", page=1, feature=3, since_id="sid"))
        self._run(self.client.fetch_weibo_user_videos(uid="42", cursor="c1"))
        method, url, params = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/weibo/web_v2/fetch_user_info"))
        self.assertEqual(params, {"uid": "42"})
        method, url, params = self.calls[1]
        self.assertTrue(url.endswith("/weibo/web_v2/fetch_user_posts"))
        self.assertEqual(params, {"uid": "42", "page": 1, "feature": 3, "since_id": "sid"})
        method, url, params = self.calls[2]
        self.assertTrue(url.endswith("/weibo/web_v2/fetch_user_video_list"))
        self.assertEqual(params, {"uid": "42", "cursor": "c1"})

    def test_wechat_mp_post_json_body(self):
        self._run(self.client.fetch_wechat_mp_account_profile("gh_x"))
        self._run(self.client.fetch_wechat_mp_account_articles("gh_x", offset="OFF1"))
        self._run(self.client.fetch_wechat_mp_article_detail("https://mp.weixin.qq.com/s/a"))
        self._run(self.client.fetch_wechat_mp_article_stats("https://mp.weixin.qq.com/s/a"))
        expectations = [
            ("/wechat_mp/v2/fetch_account_profile", {"username": "gh_x", "raw": False}),
            (
                "/wechat_mp/v2/fetch_account_articles",
                {"username": "gh_x", "offset": "OFF1", "raw": False},
            ),
            ("/wechat_mp/v2/fetch_article_detail_h5", {"url": "https://mp.weixin.qq.com/s/a", "raw": False}),
            ("/wechat_mp/v2/fetch_article_stats", {"url": "https://mp.weixin.qq.com/s/a", "raw": False}),
        ]
        for call, (suffix, body) in zip(self.calls, expectations):
            method, url, sent = call
            self.assertEqual(method, "POST")
            self.assertTrue(url.endswith(suffix), url)
            self.assertEqual(sent, body)

    def test_channels_profile_request_mapping(self):
        self._run(self.client.fetch_channels_user_profile("finder_x"))
        self._run(self.client.fetch_channels_channel_info("finder_x"))
        method, url, body = self.calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/wechat_channels/v2/fetch_user_profile"))
        self.assertEqual(body, {"username": "finder_x", "raw": False})
        method, url, body = self.calls[1]
        self.assertTrue(url.endswith("/wechat_channels/v2/fetch_channel_info"))
        # raw=True 才会返回 sections[] 里的「Channels ID」，用于核对解析结果
        self.assertEqual(body, {"username": "finder_x", "raw": True})

    def test_channels_user_videos_uses_slim_structure(self):
        self._run(self.client.fetch_channels_home("finder_x"))
        method, url, body = self.calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/wechat_channels/v2/fetch_user_videos"))
        # raw=False：精简结构带 media(url/url_token/decode_key) 与全部互动数
        self.assertEqual(body, {"username": "finder_x", "raw": False})

    def test_channels_channel_id_to_username_mapping(self):
        self._run(self.client.fetch_channels_channel_id_to_username("sphn3RUOobCwYvv"))
        method, url, body = self.calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/wechat_channels/v2/fetch_channel_id_to_username"))
        self.assertEqual(body, {"channel_id": "sphn3RUOobCwYvv", "raw": False})


class WeiboParserTests(unittest.TestCase):
    def setUp(self):
        self.client = TikHubClient("fixture", "https://api.tikhub.io")

    def test_maps_statuses_fixture(self):
        payload = {
            "code": 200,
            "message": "ok",
            "data": {
                "since_id": "500",
                "statuses": [
                    {
                        "mblog": {
                            "id": 4900000000000000,
                            "idstr": "4900000000000000",
                            "text_raw": "微博视频标题",
                            "text": "<span>微博视频标题</span>",
                            "attitudes_count": 12,
                            "comments_count": 3,
                            "reposts_count": 4,
                            "created_at": "Wed Nov 12 10:00:00 +0800 2025",
                            "page_info": {
                                "media_info": {
                                    "play_count": 900,
                                    "page_pic": {"url": "https://img.example/cover.jpg"},
                                }
                            },
                        }
                    },
                    {"mblog": {"idstr": "2"}},  # 缺所有互动字段，不得崩
                ],
            },
        }
        videos, cursor = self.client.parse_weibo_posts(payload)
        self.assertEqual(len(videos), 2)
        first = videos[0]
        self.assertEqual(first["video_id"], "4900000000000000")
        self.assertEqual(first["title"], "微博视频标题")
        self.assertEqual(first["play_count"], 900)
        self.assertEqual(first["like_count"], 12)
        self.assertEqual(first["comment_count"], 3)
        self.assertEqual(first["share_count"], 4)
        self.assertEqual(first["collect_count"], 0)
        self.assertIn("cover.jpg", first["cover_url"])
        self.assertIn("Wed Nov 12", first["publish_time"])
        second = videos[1]
        self.assertEqual(second["video_id"], "2")
        self.assertEqual(second["title"], "")
        self.assertEqual(second["like_count"], 0)
        self.assertEqual(cursor, "500")

    def test_tolerates_bare_data_and_list_shapes(self):
        list_payload = {"list": [{"mblog": {"id": 1}}]}
        videos, _ = self.client.parse_weibo_posts(list_payload)
        self.assertEqual(videos[0]["video_id"], "1")

        bare_list = [{"mblog": {"id": 2}}]
        videos, _ = self.client.parse_weibo_posts(bare_list)
        self.assertEqual(videos[0]["video_id"], "2")

        # cards 形态 + pic_infos 多尺寸封面
        cards = {
            "data": {
                "cards": [
                    {
                        "mblog": {
                            "mblogid": "Pabc",
                            "text": "卡片微博",
                            "pic_infos": {"p1": {"largest": {"url": "https://img/pic.jpg"}}},
                        }
                    }
                ]
            }
        }
        videos, _ = self.client.parse_weibo_posts(cards)
        self.assertEqual(videos[0]["video_id"], "Pabc")
        self.assertEqual(videos[0]["cover_url"], "https://img/pic.jpg")

    def test_empty_and_unknown_payload_never_raise(self):
        for payload in ({}, {"data": {}}, {"data": {"statuses": []}}, {"code": 400, "data": None}, None):
            videos, cursor = self.client.parse_weibo_posts(payload)
            self.assertEqual(videos, [])
            self.assertIsNone(cursor)

    def test_parse_weibo_user_info(self):
        payload = {
            "data": {
                "user": {
                    "id": 42,
                    "screen_name": "微博昵称",
                    "avatar_hd": {"url": "https://avatar/1.jpg"},
                    "followers_count": "12万",
                    "friends_count": 7,
                    "description": "简介",
                }
            }
        }
        info = self.client.parse_weibo_user_info(payload)
        self.assertEqual(info["uid"], "42")
        self.assertEqual(info["nickname"], "微博昵称")
        self.assertEqual(info["avatar"], "https://avatar/1.jpg")
        self.assertEqual(info["followers"], 12)
        self.assertEqual(info["following"], 7)
        self.assertEqual(info["description"], "简介")
        empty = self.client.parse_weibo_user_info({})
        self.assertEqual(empty["uid"], "")
        self.assertEqual(empty["followers"], 0)


class WechatMpParserTests(unittest.TestCase):
    def setUp(self):
        self.client = TikHubClient("fixture", "https://api.tikhub.io")

    def test_parse_articles_and_next_offset(self):
        payload = {
            "code": 200,
            "data": {
                "next_offset": "T0ZGU0VU",
                "articles": [
                    {
                        "aid": "1001",
                        "title": "文章一",
                        "url": "https://mp.weixin.qq.com/s/aaa",
                        "cover": "https://img/1.jpg",
                        "create_time": 1700000000,
                        "read_num": 120,
                        "like_count": 8,
                        "comment_count": 2,
                        "share_count": 3,
                        "collect_count": 4,
                    },
                    {"info": {"appmsgid": 1002, "title": "文章二", "link": "https://mp.weixin.qq.com/s/bbb"}},
                    {"title": "无 id 无链接"},  # 不得崩
                ],
            },
        }
        articles, next_offset = self.client.parse_wechat_mp_articles(payload)
        self.assertEqual(len(articles), 3)
        self.assertEqual(next_offset, "T0ZGU0VU")
        first = articles[0]
        self.assertEqual(first["article_id"], "1001")
        self.assertEqual(first["title"], "文章一")
        self.assertEqual(first["url"], "https://mp.weixin.qq.com/s/aaa")
        self.assertEqual(first["read_num"], 120)
        self.assertEqual(first["like_count"], 8)
        self.assertEqual(first["collect_count"], 4)
        self.assertIsNotNone(first["publish_time"])
        self.assertEqual(articles[1]["article_id"], "1002")
        self.assertEqual(articles[1]["title"], "文章二")
        self.assertIsNone(articles[2]["article_id"])
        self.assertEqual(articles[2]["read_num"], 0)

    def test_parse_articles_content_variant_and_url_id(self):
        payload = {"data": {"content": [{"appmsgid": 7, "title": "t", "url": "https://mp.weixin.qq.com/s/xyz123"}]}}
        articles, next_offset = self.client.parse_wechat_mp_articles(payload)
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["article_id"], "7")
        self.assertIsNone(next_offset)

        payload = {"data": {"content": [{"title": "无id", "url": "https://mp.weixin.qq.com/s/xyz123"}]}}
        articles, _ = self.client.parse_wechat_mp_articles(payload)
        self.assertEqual(articles[0]["article_id"], "xyz123")

    def test_parse_articles_empty_never_raises(self):
        for payload in ({}, {"data": []}, {"data": {"articles": []}}, None):
            articles, next_offset = self.client.parse_wechat_mp_articles(payload)
            self.assertEqual(articles, [])
            self.assertIsNone(next_offset)

    def test_articles_mark_unavailable_metrics_and_app_msg_id(self):
        payload = {
            "data": {
                "articles": [
                    {"app_msg_id": "9001", "title": "无互动数据", "url": "https://mp.weixin.qq.com/s/aaa"}
                ],
                "is_end": True,
                "next_offset": "SHOULD_BE_IGNORED",
            }
        }
        articles, next_offset = self.client.parse_wechat_mp_articles(payload)
        self.assertEqual(articles[0]["article_id"], "9001")
        self.assertEqual(
            sorted(articles[0]["metrics_unavailable"]),
            ["collect_count", "comment_count", "like_count", "read_num", "share_count"],
        )
        self.assertIsNone(next_offset)  # is_end=True 时忽略 next_offset

    def test_parse_profile_and_stats(self):
        profile = self.client.parse_wechat_mp_profile(
            {"data": {"nickname": "公众号", "username": "gh_abc", "avatar": "https://a", "description": "简介"}}
        )
        self.assertEqual(profile["nickname"], "公众号")
        self.assertEqual(profile["username"], "gh_abc")
        self.assertEqual(profile["avatar"], "https://a")
        self.assertEqual(profile["description"], "简介")
        empty = self.client.parse_wechat_mp_profile({})
        self.assertEqual(empty["nickname"], "")

        stats = self.client.parse_wechat_mp_article_stats(
            {
                "data": {
                    "read_num": 100,
                    "like_count": 5,
                    "old_like_count": 6,
                    "share_count": 2,
                    "collect_count": 1,
                    "comment_count": 3,
                }
            }
        )
        self.assertEqual(stats["read_num"], 100)
        self.assertEqual(stats["like_count"], 5)
        self.assertEqual(stats["share_count"], 2)
        self.assertEqual(stats["collect_count"], 1)
        self.assertEqual(stats["comment_count"], 3)
        self.assertEqual(stats["unavailable"], [])

        # h5 兜底：只有评论数，其余指标 null 且 unavailable[]，不得写 0 冒充
        h5_stats = self.client.parse_wechat_mp_article_stats(
            {
                "data": {
                    "comment_count": 4,
                    "read_num": None,
                    "like_count": None,
                    "share_count": None,
                    "collect_count": None,
                    "unavailable": ["read_num", "like_count", "share_count", "collect_count"],
                }
            }
        )
        self.assertEqual(h5_stats["comment_count"], 4)
        self.assertNotIn("read_num", h5_stats)
        self.assertIn("read_num", h5_stats["unavailable"])
        self.assertIn("like_count", h5_stats["unavailable"])

        missing_stats = self.client.parse_wechat_mp_article_stats({})
        self.assertNotIn("read_num", missing_stats)
        self.assertIn("read_num", missing_stats["unavailable"])


class WeiboCollectPostsPaginationTests(unittest.TestCase):
    def setUp(self):
        self.client = TikHubClient("fixture", "https://api.tikhub.io")

    def test_video_endpoint_first_with_cursor_and_dedupe(self):
        calls = []

        async def fake_videos(uid, cursor=None):
            calls.append(cursor)
            if cursor is None:
                return {"data": {"list": [{"mblog": {"id": 1}}, {"mblog": {"id": 2}}], "cursor": "c2"}}
            return {"data": {"list": [{"mblog": {"id": 2}}, {"mblog": {"id": 3}}]}}

        self.client.fetch_weibo_user_videos = fake_videos
        videos, pages = asyncio.run(self.client.collect_weibo_posts("42", max_pages=5))
        self.assertEqual([video["video_id"] for video in videos], ["1", "2", "3"])
        self.assertEqual(pages, 2)
        self.assertEqual(calls, [None, "c2"])

    def test_falls_back_to_posts_with_page_one_and_feature(self):
        self.client.fetch_weibo_user_videos = AsyncMock(side_effect=RuntimeError("video endpoint unavailable"))
        self.client.fetch_weibo_user_posts = AsyncMock(
            return_value={"data": {"list": [{"mblog": {"id": 77}}]}}
        )
        videos, pages = asyncio.run(self.client.collect_weibo_posts("42", max_pages=3))
        self.assertEqual([video["video_id"] for video in videos], ["77"])
        self.assertEqual(pages, 1)
        self.client.fetch_weibo_user_posts.assert_awaited_once_with(
            uid="42", page=1, feature=3, since_id=None
        )


class ChannelsProfileParserTests(unittest.TestCase):
    def test_parse_channels_user_profile(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        profile = client.parse_channels_user_profile(
            {"data": {"nickname": "视频号", "username": "finder_x", "head_img": "https://h", "follower_count": 9}}
        )
        self.assertEqual(profile["nickname"], "视频号")
        self.assertEqual(profile["username"], "finder_x")
        self.assertEqual(profile["avatar"], "https://h")
        self.assertEqual(profile["followers"], 9)
        self.assertEqual(client.parse_channels_user_profile({})["nickname"], "")


class CollectWeiboDataTests(unittest.TestCase):
    def setUp(self):
        import myUtils.video_collector as vc

        self.vc = vc
        self.collector = vc.collector
        self.fake = TikHubClient("fixture", "https://api.tikhub.io")

    def _fake_client(self):
        return self.fake

    def test_saves_videos_and_success_semantics(self):
        self.fake.collect_weibo_posts = AsyncMock(
            return_value=([{"video_id": "111", "title": "a"}, {"video_id": "222"}], 2)
        )
        saved = []
        with patch.object(self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)):
            result = asyncio.run(
                self.collector.collect_weibo_data_tikhub(
                    {"account_id": "acc-weibo", "user_id": "42"}, self.fake, 5
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["source"], "tikhub")
        self.assertEqual([call[0] for call in saved], ["acc-weibo", "acc-weibo"])
        self.assertEqual([call[1] for call in saved], ["weibo", "weibo"])
        self.assertEqual(saved[0][2]["video_url"], "https://weibo.com/42/111")

    def test_zero_videos_is_not_failure(self):
        self.fake.collect_weibo_posts = AsyncMock(return_value=([], 0))
        saved = []
        with patch.object(self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)):
            result = asyncio.run(
                self.collector.collect_weibo_data_tikhub(
                    {"account_id": "acc-weibo", "user_id": "42"}, self.fake, 5
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 0)
        self.assertEqual(saved, [])

    def test_missing_uid_is_explicit_error(self):
        result = asyncio.run(
            self.collector.collect_weibo_data_tikhub({"account_id": "acc-weibo"}, self.fake, 5)
        )
        self.assertFalse(result["success"])
        self.assertIn("uid", result["error"])


class CollectAllAccountsWeiboDispatchTests(unittest.TestCase):
    def setUp(self):
        import myUtils.video_collector as vc

        self.vc = vc
        self.collector = vc.collector
        self.accounts = [
            {
                "account_id": "acc-weibo",
                "platform": "weibo",
                "name": "微博号",
                "status": "valid",
                "cookie_file": "fixture.json",
                "user_id": "42",
            }
        ]

    def test_dispatch_calls_weibo_tikhub_and_saves(self):
        fake = TikHubClient("fixture", "https://api.tikhub.io")
        fake.collect_weibo_posts = AsyncMock(return_value=([{"video_id": "111"}], 1))
        saved = []
        with patch.object(self.vc, "get_tikhub_client", return_value=fake), patch.object(
            self.vc.cookie_manager, "list_flat_accounts", return_value=self.accounts
        ), patch.object(self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)):
            result = asyncio.run(self.collector.collect_all_accounts(platform_filter="weibo"))
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["success"], 1)
        self.assertEqual(result["failed"], 0)
        detail = result["details"][0]
        self.assertEqual(detail["platform"], "weibo")
        self.assertEqual(detail["count"], 1)
        self.assertEqual(saved[0][:2], ("acc-weibo", "weibo"))

    def test_no_key_is_explicit_failure_not_silent_skip(self):
        with patch.object(self.vc, "get_tikhub_client", return_value=None), patch.object(
            self.vc.cookie_manager, "list_flat_accounts", return_value=self.accounts
        ):
            result = asyncio.run(self.collector.collect_all_accounts(platform_filter="weibo"))
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertFalse(result["details"][0]["success"])
        self.assertIn(NO_KEY_HINT, result["details"][0]["error"])


class CollectWechatMpArticlesTests(unittest.TestCase):
    def setUp(self):
        import myUtils.video_collector as vc

        self.vc = vc
        self.collector = vc.collector

    def _client(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.fetch_wechat_mp_account_profile = AsyncMock(
            return_value={"data": {"nickname": "公众号", "username": "gh_x", "avatar": "https://a", "description": "d"}}
        )
        client.fetch_wechat_mp_account_articles = AsyncMock(
            return_value={
                "data": {
                    "articles": [
                        {"aid": "1", "title": "文章一", "url": "https://mp.weixin.qq.com/s/aaa", "read_num": 3},
                        {"aid": "2", "title": "文章二", "url": "https://mp.weixin.qq.com/s/bbb"},
                    ]
                }
            }
        )
        client.fetch_wechat_mp_article_stats = AsyncMock(
            side_effect=[
                {"data": {"read_num": 100, "like_count": 5, "old_like_count": 6, "share_count": 2, "collect_count": 1, "comment_count": 3}},
                {"data": {"read_num": 200}},
            ]
        )
        return client

    def test_collect_merges_stats_and_records_source(self):
        client = self._client()
        saved = []
        store_calls = []
        with patch.object(self.vc, "get_tikhub_client", return_value=client), patch.object(
            self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)
        ), patch.object(
            self.vc,
            "wechat_mp_store",
            create=True,
        ) if False else patch(
            "myUtils.wechat_mp_store.upsert_source",
            side_effect=lambda *a, **kw: store_calls.append((a, kw)) or {},
        ):
            result = asyncio.run(self.collector.collect_wechat_mp_articles("gh_x", max_articles=5))

        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 2)
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0][0], "wechat_mp:gh_x")
        self.assertEqual(saved[0][1], "wechat_mp")
        row = saved[0][2]
        self.assertEqual(row["video_id"], "1")
        self.assertEqual(row["video_url"], "https://mp.weixin.qq.com/s/aaa")
        self.assertEqual(row["play_count"], 100)  # stats.read_num 覆盖列表 read_num
        self.assertEqual(row["like_count"], 5)
        self.assertEqual(row["comment_count"], 3)
        self.assertEqual(row["share_count"], 2)
        self.assertEqual(row["collect_count"], 1)
        self.assertEqual(row["stats"]["data"]["read_num"], 100)
        self.assertEqual(result["profile"]["nickname"], "公众号")
        self.assertEqual(len(result["articles"]), 2)
        self.assertEqual(store_calls[0][0][0], "gh_x")
        self.assertEqual(store_calls[0][1]["article_count"], 2)

    def test_caps_article_count(self):
        client = self._client()
        saved = []
        with patch.object(self.vc, "get_tikhub_client", return_value=client), patch.object(
            self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)
        ), patch("myUtils.wechat_mp_store.upsert_source", return_value={}):
            result = asyncio.run(self.collector.collect_wechat_mp_articles("gh_x", max_articles=1))
        self.assertEqual(result["count"], 1)
        self.assertEqual(len(saved), 1)
        self.assertEqual(client.fetch_wechat_mp_article_stats.await_count, 1)

    def test_article_url_input_resolves_username_from_detail(self):
        client = self._client()
        client.fetch_wechat_mp_article_detail = AsyncMock(
            return_value={"data": {"content": {"user_name": "gh_resolved", "title": "链接文章"}}}
        )
        client.fetch_wechat_mp_account_articles = AsyncMock(return_value={"data": {"articles": []}})
        client.fetch_wechat_mp_article_stats = AsyncMock(return_value={"data": {"read_num": 9}})
        saved = []
        store_calls = []
        with patch.object(self.vc, "get_tikhub_client", return_value=client), patch.object(
            self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)
        ), patch(
            "myUtils.wechat_mp_store.upsert_source",
            side_effect=lambda *a, **kw: store_calls.append((a, kw)) or {},
        ):
            result = asyncio.run(
                self.collector.collect_wechat_mp_articles(
                    "https://mp.weixin.qq.com/s/input-link", max_articles=5
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["username"], "gh_resolved")
        self.assertEqual(result["count"], 1)
        self.assertEqual(saved[0][0], "wechat_mp:gh_resolved")
        self.assertEqual(saved[0][2]["play_count"], 9)
        client.fetch_wechat_mp_account_profile.assert_awaited_once_with("gh_resolved")
        self.assertEqual(store_calls[0][0][0], "gh_resolved")

    def test_no_key_returns_explicit_error(self):
        with patch.object(self.vc, "get_tikhub_client", return_value=None):
            result = asyncio.run(self.collector.collect_wechat_mp_articles("gh_x"))
        self.assertFalse(result["success"])
        self.assertIn(NO_KEY_HINT, result["error"])

    def test_stats_failure_is_recorded_but_articles_still_saved(self):
        client = self._client()
        client.fetch_wechat_mp_article_stats = AsyncMock(side_effect=RuntimeError("fixture stats down"))
        client.fetch_wechat_mp_article_stats_h5 = AsyncMock(
            side_effect=RuntimeError("fixture h5 down")
        )
        saved = []
        with patch.object(self.vc, "get_tikhub_client", return_value=client), patch.object(
            self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)
        ), patch("myUtils.wechat_mp_store.upsert_source", return_value={}):
            result = asyncio.run(self.collector.collect_wechat_mp_articles("gh_x", max_articles=5))
        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 2)
        self.assertTrue(any("文章统计获取失败" in error for error in result["errors"]))
        self.assertTrue(any("H5 统计兜底也失败" in error for error in result["errors"]))

    def test_h5_fallback_keeps_unavailable_metrics_as_null(self):
        client = self._client()
        client.fetch_wechat_mp_account_articles = AsyncMock(
            return_value={
                "data": {
                    "articles": [
                        {"app_msg_id": "9", "title": "h5 文章", "url": "https://mp.weixin.qq.com/s/ccc"}
                    ]
                }
            }
        )
        client.fetch_wechat_mp_article_stats = AsyncMock(side_effect=RuntimeError("stats endpoint down"))
        client.fetch_wechat_mp_article_stats_h5 = AsyncMock(
            return_value={
                "data": {
                    "comment_count": 7,
                    "read_num": None,
                    "like_count": None,
                    "share_count": None,
                    "collect_count": None,
                    "unavailable": ["read_num", "like_count", "share_count", "collect_count"],
                }
            }
        )
        saved = []
        with patch.object(self.vc, "get_tikhub_client", return_value=client), patch.object(
            self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)
        ), patch("myUtils.wechat_mp_store.upsert_source", return_value={}):
            result = asyncio.run(self.collector.collect_wechat_mp_articles("gh_x", max_articles=5))

        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 1)
        row = saved[0][2]
        self.assertEqual(row["stats_source"], "fetch_article_stats_h5")
        self.assertEqual(row["comment_count"], 7)
        self.assertIsNone(row["play_count"])
        self.assertIsNone(row["like_count"])
        self.assertIn("play_count", row["metrics_unavailable"])
        summary = result["articles"][0]
        self.assertEqual(summary["comment_count"], 7)
        self.assertIsNone(summary["read_num"])


class SaveVideoDataUnavailableMetricsTests(unittest.TestCase):
    """未取得指标写 NULL，不写 0 冒充；既有平台（不传标记）行为不变。"""

    def setUp(self):
        import myUtils.video_collector as vc

        self.vc = vc
        self.collector = vc.collector

    def _save(self, video):
        captured = {}

        def fake_upsert(db_path, *, platform, video_id, data):
            captured.update(data)
            return 1

        with patch.object(self.vc, "upsert_video_analytics_by_key", side_effect=fake_upsert), patch.object(
            self.collector, "_proximity_match_and_recover"
        ):
            self.collector.save_video_data("acc", "wechat_mp", video)
        return captured

    def test_unavailable_metrics_saved_as_null(self):
        captured = self._save(
            {
                "video_id": "x1",
                "title": "t",
                "play_count": None,
                "like_count": 5,
                "comment_count": None,
                "share_count": None,
                "collect_count": None,
                "metrics_unavailable": ["play_count", "comment_count", "share_count", "collect_count"],
            }
        )
        self.assertIsNone(captured["play_count"])
        self.assertEqual(captured["like_count"], 5)
        self.assertIsNone(captured["comment_count"])
        self.assertEqual(captured["raw_data"]["metrics_unavailable"][0], "play_count")

    def test_legacy_video_without_flag_still_uses_zero(self):
        captured = self._save({"video_id": "x2", "title": "t"})
        self.assertEqual(captured["play_count"], 0)
        self.assertEqual(captured["like_count"], 0)


class ChannelsProfileCollectTests(unittest.TestCase):
    def setUp(self):
        import myUtils.video_collector as vc

        self.vc = vc
        self.collector = vc.collector
        # 真实格式的 finder username：TikHub 只接受 ^v2_[0-9a-fA-F]+@finder$
        self.finder = "v2_060000231003b20faec8c5eb801ccbd5c705ec37b0779eaae6d003c6c6ae1e4b2e8c62e1de23@finder"

    def test_profile_only_does_not_write_analytics(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.fetch_channels_user_profile = AsyncMock(return_value={"data": {"nickname": "视频号"}})
        saved = []
        with patch.object(self.collector, "save_video_data", side_effect=lambda *a: saved.append(a)):
            result = asyncio.run(
                self.collector.collect_channels_profile_tikhub(
                    {"account_id": "c1", "user_id": self.finder}, client
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["profile"]["nickname"], "视频号")
        self.assertEqual(saved, [])

    def test_falls_back_to_channel_info(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.fetch_channels_user_profile = AsyncMock(side_effect=RuntimeError("profile unavailable"))
        client.fetch_channels_channel_info = AsyncMock(return_value={"data": {"nickname": "频道"}})
        with patch.object(self.collector, "save_video_data"):
            result = asyncio.run(
                self.collector.collect_channels_profile_tikhub(
                    {"account_id": "c1", "user_id": self.finder}, client
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["profile"]["nickname"], "频道")

    def test_sph_short_id_is_resolved_and_verified(self):
        """账号存 sph… 短号时：先解析成 finder username，再核对，最后才拉资料。"""
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.resolve_channels_username = AsyncMock(return_value=self.finder)
        client.verify_channels_username = AsyncMock(return_value=True)
        client.fetch_channels_user_profile = AsyncMock(return_value={"data": {"nickname": "示例品牌"}})
        result = asyncio.run(
            self.collector.collect_channels_profile_tikhub(
                {"account_id": "c-sph", "user_id": "sphn3RUOobCwYvv"}, client
            )
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["username"], self.finder)
        client.fetch_channels_user_profile.assert_awaited_with(username=self.finder)

    def test_mismatched_resolution_aborts(self):
        """解析到别的账号必须中止，不能拉资料也不能写库。"""
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.resolve_channels_username = AsyncMock(return_value=self.finder)
        client.verify_channels_username = AsyncMock(return_value=False)
        client.fetch_channels_user_profile = AsyncMock(return_value={"data": {"nickname": "别人"}})
        result = asyncio.run(
            self.collector.collect_channels_profile_tikhub(
                {"account_id": "c-bad", "user_id": "sphWRONG0000"}, client
            )
        )
        self.assertFalse(result["success"])
        self.assertIn("核对不通过", result["error"])
        client.fetch_channels_user_profile.assert_not_awaited()


class ChannelsCollectTests(unittest.TestCase):
    """视频号作品采集：短号解析、错号拦截、字段补全、翻页。"""

    FINDER = "v2_060000231003b20faec8c5eb801ccbd5c705ec37b0779eaae6d003c6c6ae1e4b2e8c62e1de23@finder"

    def setUp(self):
        import myUtils.video_collector as vc

        self.collector = vc.collector
        vc._CHANNELS_USERNAME_CACHE.clear()
        self.saved = []

    def _run(self, client, account):
        with patch.object(self.collector, "save_video_data",
                          side_effect=lambda a, p, v: self.saved.append(v)):
            return asyncio.run(
                self.collector.collect_channels_data_tikhub(account, client, 1)
            )

    def test_short_id_resolved_then_collected(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.resolve_channels_username = AsyncMock(return_value=self.FINDER)
        client.verify_channels_username = AsyncMock(return_value=True)
        client.collect_channels_home = AsyncMock(return_value=(
            [{"video_id": "1", "title": "标题", "cover_url": "https://c/1.jpg",
              "video_url": "https://channels.weixin.qq.com/feed/1", "duration": 14,
              "like_count": 10}], 1))
        result = self._run(client, {"account_id": "c1", "user_id": "sphn3RUOobCwYvv"})
        self.assertTrue(result["success"])
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["username"], self.FINDER)
        self.assertEqual(self.saved[0]["title"], "标题")
        self.assertEqual(self.saved[0]["cover_url"], "https://c/1.jpg")
        self.assertEqual(self.saved[0]["duration"], 14)

    def test_mismatched_resolution_aborts_without_collecting(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.resolve_channels_username = AsyncMock(return_value=self.FINDER)
        client.verify_channels_username = AsyncMock(return_value=False)
        client.collect_channels_home = AsyncMock()
        result = self._run(client, {"account_id": "c2", "user_id": "sphNOTEXIST000"})
        self.assertFalse(result["success"])
        self.assertIn("核对不通过", result["error"])
        client.collect_channels_home.assert_not_awaited()
        self.assertEqual(self.saved, [])

    def test_unresolvable_id_reports_chinese_error(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.resolve_channels_username = AsyncMock(return_value=None)
        client.collect_channels_home = AsyncMock()
        result = self._run(client, {"account_id": "c3", "user_id": "sphjV9pMUoMDuNN"})
        self.assertFalse(result["success"])
        self.assertIn("解析失败", result["error"])
        client.collect_channels_home.assert_not_awaited()

    def test_username_cache_skips_second_resolve(self):
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.resolve_channels_username = AsyncMock(return_value=self.FINDER)
        client.verify_channels_username = AsyncMock(return_value=True)
        client.collect_channels_home = AsyncMock(return_value=([], 0))
        account = {"account_id": "c4", "user_id": "sphn3RUOobCwYvv"}
        self._run(client, account)
        self._run(client, account)
        self.assertEqual(client.resolve_channels_username.await_count, 1,
                         "第二次应命中缓存，不再付解析费")


class ChannelsParserTests(unittest.TestCase):
    """真实 raw=false 结构：data.videos[] + 顶层 last_buffer。"""

    def setUp(self):
        self.client = TikHubClient("fixture", "https://api.tikhub.io")

    def _payload(self, videos, last_buffer="", up_continue=0):
        return {"code": 200, "data": {
            "username": "v2_x@finder", "count": len(videos),
            "up_continue": up_continue, "last_buffer": last_buffer,
            "videos": videos,
        }}

    def test_reads_videos_and_top_level_cursor(self):
        videos, cursor = self.client.parse_channels_home(self._payload(
            [{"id": "14990142381208902144", "title": "标题", "description": "描述",
              "cover_img_url": "http://mmsns/avatar", "read_count": "0", "like_count": "11602",
              "fav_count": "5946", "forward_count": "2134", "comment_count": "167",
              "create_time": "1786964223",
              "media": {"duration": "14", "width": "1080", "height": "1920",
                        "url": "http://cdn/v", "url_token": "&token=t", "decode_key": "k",
                        "cover_url": "http://cdn/cover", "cover_url_token": "&ctoken=c"}}],
            last_buffer="CURSOR1", up_continue=0))
        self.assertEqual(len(videos), 1)
        self.assertEqual(cursor, "CURSOR1", "游标在顶层，不依赖 up_continue")
        v = videos[0]
        self.assertEqual(v["video_id"], "14990142381208902144")
        self.assertEqual(v["title"], "标题")
        # 封面必须取 media.cover_url 并拼 token（裸 url 实测 400）
        self.assertEqual(v["cover_url"], "http://cdn/cover&ctoken=c")
        self.assertNotEqual(v["cover_url"], "http://mmsns/avatar")
        self.assertEqual(v["like_count"], 11602)
        self.assertEqual(v["comment_count"], 167)
        self.assertEqual(v["share_count"], 2134)
        self.assertEqual(v["collect_count"], 5946)
        self.assertEqual(v["duration"], 14)
        # 链接与媒体直链
        self.assertEqual(v["video_url"], "https://channels.weixin.qq.com/feed/14990142381208902144")
        self.assertEqual(v["media_url"], "http://cdn/v")
        self.assertEqual(v["media_url_token"], "&token=t")
        self.assertEqual(v["media_decode_key"], "k")
        self.assertEqual(v["media_width"], 1080)

    def test_avatar_is_never_used_as_cover(self):
        """cover_img_url 是账号头像（整列表共用一张），不得当作品封面。"""
        videos, _ = self.client.parse_channels_home(self._payload(
            [{"id": "1", "cover_img_url": "http://mmsns/avatar"},
             {"id": "2", "cover_img_url": "http://mmsns/avatar"}]))
        self.assertEqual(len(videos), 2)
        self.assertIsNone(videos[0]["cover_url"])
        self.assertIsNone(videos[1]["cover_url"])

    def test_cover_without_token_is_dropped(self):
        """有 cover_url 但缺 token（早期作品）：该地址实测 400，宁可留空不冒充。"""
        videos, _ = self.client.parse_channels_home(self._payload(
            [{"id": "1", "media": {"cover_url": "http://cdn/cover-no-token"}}]))
        self.assertIsNone(videos[0]["cover_url"])

    def test_covers_are_unique_across_items(self):
        """每条作品的封面必须不同，不能退化成同一张。"""
        items = [{"id": str(i), "media": {"cover_url": f"http://cdn/c{i}", "cover_url_token": f"&t={i}"}}
                 for i in range(5)]
        videos, _ = self.client.parse_channels_home(self._payload(items))
        covers = [v["cover_url"] for v in videos]
        self.assertEqual(len(set(covers)), 5)

    def test_prefers_share_url_when_present(self):
        videos, _ = self.client.parse_channels_home(self._payload(
            [{"id": "1", "share_url": "https://weixin.qq.com/sph/abc"}]))
        self.assertEqual(videos[0]["video_url"], "https://weixin.qq.com/sph/abc")

    def test_empty_and_legacy_shapes_never_raise(self):
        for payload in ({}, {"data": {}}, {"data": {"videos": []}}, None):
            videos, cursor = self.client.parse_channels_home(payload)
            self.assertEqual(videos, [])
            self.assertIsNone(cursor)

    def test_resolve_username_passes_through_valid_finder_format(self):
        """已是 v2_…@finder 时不得再调解析接口（每次 0.01$）。"""
        client = TikHubClient("fixture", "https://api.tikhub.io")
        client.fetch_channels_channel_id_to_username = AsyncMock()
        got = asyncio.run(client.resolve_channels_username(ChannelsParserTests.FINDER_ID))
        self.assertEqual(got, ChannelsParserTests.FINDER_ID)
        client.fetch_channels_channel_id_to_username.assert_not_awaited()

    def test_parse_channel_id_from_sections(self):
        payload = {"data": {"sections": [
            {"title": "基础信息", "items": [
                {"title": "IP归属地", "content": "Hong Kong"},
                {"title": "Channels ID", "content": "sphn3RUOobCwYvv"}]}]}}
        self.assertEqual(self.client.parse_channels_channel_id(payload), "sphn3RUOobCwYvv")
        self.assertIsNone(self.client.parse_channels_channel_id({"data": {}}))

    FINDER_ID = "v2_060000231003b20faec8c5eb801ccbd5c705ec37b0779eaae6d003c6c6ae1e4b2e8c62e1de23@finder"


class WechatMpStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP_ROOT, ignore_errors=True)

    def setUp(self):
        self.db_path = TMP_ROOT / f"wechat_mp_{uuid.uuid4().hex}.db"

    def tearDown(self):
        try:
            self.db_path.unlink(missing_ok=True)
        except PermissionError:
            pass

    def test_upsert_get_list_delete_round_trip(self):
        created = wechat_mp_store.upsert_source(
            "gh_abc",
            nickname="昵称",
            avatar="https://a",
            description="简介",
            article_count=3,
            raw_data={"profile": {"nickname": "昵称"}},
            db_path=self.db_path,
        )
        self.assertEqual(created["username"], "gh_abc")
        self.assertEqual(created["article_count"], 3)
        self.assertEqual(created["raw_data"], {"profile": {"nickname": "昵称"}})
        self.assertEqual(len(wechat_mp_store.list_sources(db_path=self.db_path)), 1)

        updated = wechat_mp_store.upsert_source(
            "gh_abc", nickname="新昵称", article_count=5, db_path=self.db_path
        )
        self.assertEqual(updated["nickname"], "新昵称")
        self.assertEqual(updated["article_count"], 5)
        self.assertEqual(updated["avatar"], "https://a")  # COALESCE 保留原值
        self.assertEqual(wechat_mp_store.get_source("gh_abc", db_path=self.db_path)["nickname"], "新昵称")

        self.assertTrue(wechat_mp_store.delete_source("gh_abc", db_path=self.db_path))
        self.assertFalse(wechat_mp_store.delete_source("gh_abc", db_path=self.db_path))
        self.assertIsNone(wechat_mp_store.get_source("gh_abc", db_path=self.db_path))
        self.assertEqual(wechat_mp_store.list_sources(db_path=self.db_path), [])

    def test_unique_username_and_schema_idempotent(self):
        wechat_mp_store.upsert_source("gh_same", nickname="a", db_path=self.db_path)
        wechat_mp_store.upsert_source("gh_same", nickname="b", db_path=self.db_path)
        items = wechat_mp_store.list_sources(db_path=self.db_path)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["nickname"], "b")


class RecoveryRouterTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module("fastapi_app.api.v1.recovery.router")
        app = FastAPI()
        app.include_router(self.module.router, prefix="/api/v1")
        self.client = TestClient(app)

    def test_no_key_routes_return_chinese_400(self):
        with patch.object(self.module, "get_tikhub_client", return_value=None):
            paths = [
                "/api/v1/recovery/weibo/user-info?uid=42",
                "/api/v1/recovery/weibo/user-posts?uid=42",
                "/api/v1/recovery/weibo/user-videos?uid=42",
                "/api/v1/recovery/wechat_mp/account?username=gh_x",
                "/api/v1/recovery/channels/user-profile?username=finder_x",
                "/api/v1/recovery/channels/channel-info?username=finder_x",
            ]
            for path in paths:
                response = self.client.get(path)
                self.assertEqual(response.status_code, 400, path)
                self.assertIn(NO_KEY_HINT, response.json()["detail"], path)

            response = self.client.post(
                "/api/v1/recovery/wechat_mp/collect", json={"username": "gh_x"}
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn(NO_KEY_HINT, response.json()["detail"])

    def test_weibo_routes_passthrough_client(self):
        fake = type("FakeClient", (), {})()
        fake.fetch_weibo_user_info = AsyncMock(return_value={"code": 200, "data": {"user": {"id": 42}}})
        fake.fetch_weibo_user_posts = AsyncMock(return_value={"code": 200, "data": {"statuses": []}})
        fake.fetch_weibo_user_videos = AsyncMock(return_value={"code": 200, "data": {"list": []}})
        with patch.object(self.module, "get_tikhub_client", return_value=fake):
            response = self.client.get("/api/v1/recovery/weibo/user-info?uid=42")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["data"]["user"]["id"], 42)
            response = self.client.get("/api/v1/recovery/weibo/user-posts?uid=42&page=2")
            self.assertEqual(response.status_code, 200)
            fake.fetch_weibo_user_posts.assert_awaited_once_with(
                uid="42", page=2, feature=None, since_id=None
            )
            response = self.client.get("/api/v1/recovery/weibo/user-videos?uid=42&cursor=abc")
            self.assertEqual(response.status_code, 200)
            fake.fetch_weibo_user_videos.assert_awaited_once_with(uid="42", cursor="abc")

    def test_sources_list_and_delete_contract(self):
        # 本地来源管理不依赖 TikHub key：get_tikhub_client 返回 None 时仍应可用
        with patch.object(self.module, "get_tikhub_client", return_value=None), patch.object(
            self.module.wechat_mp_store, "list_sources", return_value=[{"username": "gh_a"}]
        ):
            response = self.client.get("/api/v1/recovery/wechat_mp/sources")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"success": True, "data": {"items": [{"username": "gh_a"}], "total": 1}})

        with patch.object(self.module, "get_tikhub_client", return_value=None), patch.object(
            self.module.wechat_mp_store, "delete_source", return_value=True
        ) as delete:
            response = self.client.delete("/api/v1/recovery/wechat_mp/sources/gh_a")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], {"username": "gh_a", "deleted": True})
        delete.assert_called_once_with("gh_a")


class AnalyticsRouterTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module("fastapi_app.api.v1.analytics.router")
        app = FastAPI()
        app.include_router(self.module.router, prefix="/api/v1")
        self.client = TestClient(app)

    def test_collect_wechat_mp_no_key(self):
        with patch.object(tc, "get_tikhub_client", return_value=None):
            response = self.client.post("/api/v1/analytics/collect/wechat_mp", json={"username": "gh_x"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(NO_KEY_HINT, response.json()["detail"])

    def test_collect_weibo_no_key(self):
        with patch.object(tc, "get_tikhub_client", return_value=None):
            response = self.client.post("/api/v1/analytics/collect/weibo", json={})
        self.assertEqual(response.status_code, 400)
        self.assertIn(NO_KEY_HINT, response.json()["detail"])

    def test_collect_weibo_not_501_with_key(self):
        fake = object()
        with patch.object(tc, "get_tikhub_client", return_value=fake), patch.object(
            self.module,
            "_collect_via_repo_collector",
            new=AsyncMock(return_value={"total": 1, "success": 1, "failed": 0, "errors": [], "details": []}),
        ):
            response = self.client.post("/api/v1/analytics/collect/weibo", json={})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["total"], 1)

    def test_collect_wechat_mp_success_contract(self):
        fake = object()
        collector = importlib.import_module("myUtils.video_collector").collector
        collected = {
            "success": True,
            "count": 1,
            "articles": [{"article_id": "1", "title": "文"}],
            "profile": {"nickname": "公众号"},
            "errors": [],
            "username": "gh_x",
        }
        with patch.object(tc, "get_tikhub_client", return_value=fake), patch.object(
            collector, "collect_wechat_mp_articles", new=AsyncMock(return_value=collected)
        ):
            response = self.client.post(
                "/api/v1/analytics/collect/wechat_mp",
                json={"username": "gh_x", "max_articles": 5},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["username"], "gh_x")
        self.assertEqual(body["data"]["profile"]["nickname"], "公众号")
        self.assertEqual(body["data"]["count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)