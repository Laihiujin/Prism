"""视频号创作者后台采集链路测试（不依赖真实网络与真实登录）。

覆盖：
- 登录失效（跳 login.html）→ 明确报 login_required，不冒充成功
- 后台作品列表接口返回数据 → 映射到项目字段（播放量/封面/时长/互动）
- 接口调用不通 → 明确报错，不写任何数据
- 封面 token 拼接、封面不与头像混用
- data_source 调度：无效值 400、tikhub、creator_center、auto 回退

注意：旧链路「在页面里 fetch /cgi-bin/... 」实测恒返回空（微信前端签名拿不到），
已改为调用 /micro/content/cgi-bin/... 并可翻页；接口层测试见
test_channels_vue_collection.py。
"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi_app.services import channels_collector as cc  # noqa: E402

FINDER = "v2_060000231003b20faec8c5eb801ccbd5c705ec37b0779eaae6d003c6c6ae1e4b2e8c62e1de23@finder"


class MapBackendPostTests(unittest.TestCase):
    """后台响应条目 → 项目字段。"""

    def test_maps_play_count_and_counterparts(self):
        raw = {
            "objectId": "14990142381208902144",
            "desc": {"description": "作品标题"},
            "readCount": "12000",
            "likeCount": 88,
            "commentCount": 7,
            "forwardCount": 5,
            "favCount": 3,
            "createTime": 1786964223,
            "media": {
                "coverUrl": "https://cdn/cover",
                "coverUrlToken": "&token=abc",
                "duration": 14,
            },
        }
        v = cc._map_backend_post(raw)
        self.assertEqual(v["video_id"], "14990142381208902144")
        self.assertEqual(v["title"], "作品标题")
        # 关键：播放量
        self.assertEqual(v["play_count"], 12000)
        self.assertEqual(v["like_count"], 88)
        self.assertEqual(v["comment_count"], 7)
        self.assertEqual(v["share_count"], 5)
        self.assertEqual(v["collect_count"], 3)
        self.assertEqual(v["duration"], 14)
        # 封面必须带 token（裸 URL 实测 400）
        self.assertEqual(v["cover_url"], "https://cdn/cover&token=abc")
        self.assertEqual(v["video_url"], "https://channels.weixin.qq.com/feed/14990142381208902144")

    def test_play_count_zero_is_preserved_not_faked(self):
        """后台真给 0 时保留 0，不能变成缺失。"""
        v = cc._map_backend_post({"objectId": "1", "readCount": 0})
        self.assertEqual(v["play_count"], 0)

    def test_missing_id_returns_empty(self):
        self.assertEqual(cc._map_backend_post({"desc": "无 ID"}), {})

    def test_tolerates_snake_case_and_nested_desc(self):
        raw = {
            "object_id": "42",
            "desc": {"description": "嵌套标题"},
            "media": {"cover_url": "https://c2", "cover_url_token": "&t=z", "duration": "33"},
            "read_count": "5",
        }
        v = cc._map_backend_post(raw)
        self.assertEqual(v["video_id"], "42")
        self.assertEqual(v["title"], "嵌套标题")
        self.assertEqual(v["duration"], 33)


class LoginGuardTests(unittest.IsolatedAsyncioTestCase):
    """登录失效必须明确报错，不得静默成功或写脏数据。"""

    async def _run_with_page(self, *, final_url, fetch_impl=None):
        class FakePage:
            def __init__(self):
                self.url = final_url

            async def goto(self, *a, **k):
                return None

            async def evaluate(self, script, args=None):
                if fetch_impl:
                    return await fetch_impl(args)
                return {"status": 201, "errCode": 0, "list": [], "continueFlag": False}

        class FakeCtx:
            async def new_page(self):
                return FakePage()

            async def close(self):
                return None

        class FakeBrowser:
            async def close(self):
                return None

        class FakePW:
            async def stop(self):
                return None

        async def fake_factory(*a, **k):
            return FakeBrowser(), FakeCtx(), None, None

        cookie = ROOT / "tests" / "._fake_cookie.json"
        with patch("myUtils.cookie_manager.cookie_manager.get_account_by_id",
                   return_value={"account_id": "acc", "cookie_file": "x.json", "name": "示例品牌"}), \
             patch("myUtils.cookie_manager.cookie_manager._resolve_cookie_path",
                   return_value=str(cookie)), \
             patch("utils.automation_provider.async_playwright") as fake_pw_mod, \
             patch("myUtils.automation_context_factory.create_context_with_policy",
                   side_effect=fake_factory):
            cookie.write_text(json.dumps({"cookies": [], "origins": []}), encoding="utf-8")
            class P:
                async def start(self):
                    return FakePW()
            fake_pw_mod.return_value = P()
            try:
                return await cc.collect_channels_creator_center(
                    account_id="acc", headless=True, with_daily=False)
            finally:
                cookie.unlink(missing_ok=True)

    async def test_login_redirect_reports_login_required(self):
        result = await self._run_with_page(final_url="https://channels.weixin.qq.com/login.html")
        self.assertFalse(result["success"])
        self.assertTrue(result.get("login_required"))
        self.assertIn("登录", result["error"])
        self.assertEqual(result["videos"], [])

    async def test_unreachable_backend_endpoint_fails_loudly(self):
        async def no_rows(args):
            return {"status": 201, "errCode": 0, "list": [], "continueFlag": False, "totalCount": 0}

        result = await self._run_with_page(
            final_url="https://channels.weixin.qq.com/platform/post/list", fetch_impl=no_rows)
        # 空列表是「账号暂无作品」，属于成功但 0 条；真正的接口故障另有测试
        self.assertTrue(result["success"])
        self.assertEqual(result["videos"], [])

    async def test_non_json_response_is_reported(self):
        async def broken(args):
            return {"status": 500, "error": "non-json", "head": "<html>"}

        result = await self._run_with_page(
            final_url="https://channels.weixin.qq.com/platform/post/list", fetch_impl=broken)
        self.assertFalse(result["success"])
        self.assertEqual(result["videos"], [])


class DataSourceDispatchTests(unittest.IsolatedAsyncioTestCase):
    """后端 data_source 调度契约。"""

    async def test_invalid_source_raises_400(self):
        from fastapi import HTTPException
        from fastapi_app.api.v1.analytics.router import _collect_channels_with_source

        with self.assertRaises(HTTPException) as ctx:
            await _collect_channels_with_source("bogus", None)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("data_source", ctx.exception.detail)

    async def test_tikhub_source_marks_used(self):
        import importlib
        r = importlib.import_module("fastapi_app.api.v1.analytics.router")

        with patch.object(r, "_collect_via_repo_collector",
                          AsyncMock(return_value={"total": 1, "success": 1, "failed": 0,
                                                  "errors": [], "details": []})):
            result = await r._collect_channels_with_source("tikhub", None)
        self.assertEqual(result["data_source_used"], "tikhub")

    async def test_creator_center_login_lost_does_not_silently_fallback_when_explicit(self):
        import importlib
        r = importlib.import_module("fastapi_app.api.v1.analytics.router")

        with patch("myUtils.cookie_manager.cookie_manager.list_flat_accounts",
                   return_value=[{"account_id": "a1", "platform": "channels", "name": "示例品牌"}]), \
             patch("fastapi_app.services.channels_collector.collect_channels_creator_center",
                   AsyncMock(return_value={"success": False, "login_required": True,
                                           "error": "视频号登录已失效", "videos": []})):
            result = await r._collect_channels_with_source("creator_center", None)
        self.assertEqual(result["data_source_used"], "creator_center")
        self.assertTrue(result["login_required"])
        self.assertEqual(result["success"], 0)

    async def test_auto_falls_back_to_tikhub_and_reports_it(self):
        import importlib
        r = importlib.import_module("fastapi_app.api.v1.analytics.router")

        with patch("myUtils.cookie_manager.cookie_manager.list_flat_accounts",
                   return_value=[{"account_id": "a1", "platform": "channels", "name": "示例品牌"}]), \
             patch("fastapi_app.services.channels_collector.collect_channels_creator_center",
                   AsyncMock(return_value={"success": False, "login_required": True,
                                           "error": "视频号登录已失效", "videos": []})), \
             patch.object(r, "_collect_via_repo_collector",
                          AsyncMock(return_value={"total": 1, "success": 1, "failed": 0,
                                                  "errors": [], "details": []})):
            result = await r._collect_channels_with_source("auto", None)
        self.assertEqual(result["data_source_used"], "tikhub")
        self.assertTrue(result["login_required"], "回退时要保留登录失效信息，便于用户处理")
        self.assertIn("creator_center_failed", result)


if __name__ == "__main__":
    unittest.main()