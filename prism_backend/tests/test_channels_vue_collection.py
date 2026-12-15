"""视频号采集：后台作品列表接口、字段映射、翻页、首次全量/增量窗口。

锁住 2026-12 实测出来的真实链路，别再改回旧路径：
- 接口在 ``/micro/content/cgi-bin/mmfinderassistant-bin/post/post_list``
  （旧的 ``/cgi-bin/...`` 恒返回空 —— 那正是「已登录但采不到作品」的原因）；
- 请求体必须带 pageSize/currentPage/userpageType/stickyOrder/timestamp/scene...；
- 翻页靠 ``currentPage`` 递增，不是把 lastBuff 塞回 rawKeyBuff；
- 终止看 ``continueFlag``；作品播放量在 ``readCount``。
"""
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi_app.services import channels_collector as cc  # noqa: E402


class EndpointTests(unittest.TestCase):
    def test_api_path_is_the_working_micro_content_one(self):
        self.assertEqual(
            cc.CHANNELS_POST_LIST_API,
            "/micro/content/cgi-bin/mmfinderassistant-bin/post/post_list",
        )

    def test_legacy_path_is_kept_only_as_reference(self):
        self.assertNotEqual(cc.CHANNELS_POST_LIST_API, cc.CHANNELS_POST_LIST_LEGACY)

    def test_page_size_capped_at_api_max(self):
        self.assertEqual(cc.CHANNELS_PAGE_SIZE, 50)


class MapBackendPostTests(unittest.TestCase):
    """后台条目 → video_analytics 字段。"""

    def _raw(self):
        return {
            "objectId": "export/UzFfBgAAxPeHMEkNUg6Rk8zT4DCaszT527uN4Du8nZX8ILfXRQ",
            "desc": {
                "description": "示例品牌登陆纽约时代广场",
                "media": [{
                    "url": "https://finder.video.qq.com/xxx",
                    "coverUrl": "https://cdn/cover",
                    "coverUrlToken": "&token=abc",
                    "duration": 14,
                }],
            },
            "createTime": 1794535318,
            "readCount": 56954,
            "likeCount": 463,
            "commentCount": 7,
            "forwardCount": 5,
            "forwardAggregationCount": 9,
            "favCount": 3,
            "fullPlayRate": 0.06598191554736195,
            "avgPlayTimeSec": 10.295847598981652,
            "followCount": 12,
            "fastFlipRate": 0.25,
        }

    def test_maps_play_count_and_deep_metrics(self):
        video = cc._map_backend_post(self._raw())
        self.assertEqual(video["play_count"], 56954)  # 关键：真实播放量
        self.assertEqual(video["like_count"], 463)
        self.assertEqual(video["comment_count"], 7)
        self.assertEqual(video["share_count"], 5)
        self.assertEqual(video["collect_count"], 3)
        self.assertEqual(video["title"], "示例品牌登陆纽约时代广场")
        self.assertEqual(video["duration"], 14)
        self.assertTrue(video["publish_time"].startswith("2026"))
        self.assertTrue(video["video_url"].startswith("https://channels.weixin.qq.com/feed/"))
        # 0~1 小数换算成百分比
        self.assertEqual(video["extraMetrics"]["fullPlayRate"], 6.6)
        self.assertEqual(video["extraMetrics"]["avgPlayTimeSec"], 10.3)
        self.assertEqual(video["extraMetrics"]["followCount"], 12)

    def test_cover_token_appended_only_when_relative(self):
        raw = self._raw()
        raw["desc"]["media"][0]["coverUrlToken"] = "?x=1"
        self.assertEqual(cc._map_backend_post(raw)["cover_url"], "https://cdn/cover?x=1")

    def test_string_desc_is_accepted(self):
        raw = self._raw()
        raw["desc"] = "纯文本标题"
        video = cc._map_backend_post(raw)
        self.assertEqual(video["title"], "纯文本标题")
        self.assertEqual(video["play_count"], 56954)

    def test_zero_play_count_is_kept(self):
        raw = self._raw()
        raw["readCount"] = 0
        self.assertEqual(cc._map_backend_post(raw)["play_count"], 0)

    def test_missing_id_returns_empty(self):
        self.assertEqual(cc._map_backend_post({"desc": {"description": "无 ID"}}), {})


class StatTableTests(unittest.TestCase):
    """统计页表格 → 日级指标（中文表头）。"""

    def test_merges_views_and_followers(self):
        day_map = {}
        payload = {
            "headers": ["日期", "播放次数", "新增关注", "取消关注", "净增关注", "累计关注"],
            "rows": [
                ["2026/12/01", "1,234", "12", "3", "9", "5,000"],
                ["2026-12-02", "2万", "-", "-", "-", "5,009"],
            ],
        }
        cc._merge_daily(payload, day_map)
        self.assertEqual(day_map["2026-12-01"]["views"], 1234)
        self.assertEqual(day_map["2026-12-01"]["netFollowers"], 9)
        self.assertEqual(day_map["2026-12-01"]["followersTotal"], 5000)
        self.assertEqual(day_map["2026-12-02"]["views"], 20000)


class WindowTests(unittest.TestCase):
    def test_incremental_cutoff_is_about_half_a_year(self):
        delta = datetime.now().timestamp() - cc.incremental_cutoff_ts()
        self.assertAlmostEqual(delta / 86400, cc.DEFAULT_INCREMENTAL_DAYS, delta=1)

    def test_default_incremental_window_is_180_days(self):
        self.assertEqual(cc.DEFAULT_INCREMENTAL_DAYS, 180)


class CollectorBehaviourTests(unittest.IsolatedAsyncioTestCase):
    """主链路：页面里调接口 + currentPage 翻页 + continueFlag 终止。"""

    PAGES = [
        {
            "status": 201, "errCode": 0, "continueFlag": True, "totalCount": 3,
            "list": [
                {"objectId": "a", "desc": {"description": "p1a"}, "createTime": 1794535318, "readCount": 111},
                {"objectId": "b", "desc": {"description": "p1b"}, "createTime": 1794535200, "readCount": 222},
            ],
        },
        {
            "status": 201, "errCode": 0, "continueFlag": False, "totalCount": 3,
            "list": [
                {"objectId": "c", "desc": {"description": "p2a"}, "createTime": 1680000000, "readCount": 333},
            ],
        },
    ]

    async def _run(self, *, pages=None, final_url="https://channels.weixin.qq.com/platform/post/list",
                   since_ts=None, max_pages=None, with_daily=False):
        pages = self.PAGES if pages is None else pages
        calls = []
        start_url = final_url
        stat_urls = []

        class FakePage:
            def __init__(self):
                self.url = start_url
                self.frames = [self]

            async def goto(self, target, **kwargs):
                if "login" in self.url:
                    return None  # 登录失效时页面停在 login.html
                self.url = target
                if "/statistic/" in target:
                    stat_urls.append(target)
                return None

            async def evaluate(self, script, *args):
                if args:
                    # 作品列表接口调用：[apiPath, pageSize, currentPage]
                    api_path, page_size, current_page = args[0]
                    calls.append({"path": api_path, "page": current_page, "page_size": page_size})
                    index = min(current_page - 1, len(pages) - 1)
                    return pages[index]
                if "近30天" in script:
                    return 1
                if "thead th" in script or "role=\"row\"" in script:
                    return {"headers": ["时间", "播放"], "rows": [["2026/12/09", "556"]]}
                return {"id": "sphABC12345", "name": "示例品牌", "fans": 36511}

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

        class P:
            async def start(self):
                return FakePW()

        cookie = ROOT / "tests" / "._fake_channels_cookie.json"
        with patch("myUtils.cookie_manager.cookie_manager.get_account_by_id",
                   return_value={"account_id": "acc", "cookie_file": "x.json", "name": "示例品牌"}), \
             patch("myUtils.cookie_manager.cookie_manager._resolve_cookie_path",
                   return_value=str(cookie)), \
             patch("utils.automation_provider.async_playwright") as fake_pw_mod, \
             patch("myUtils.automation_context_factory.create_context_with_policy", side_effect=fake_factory):
            cookie.write_text(json.dumps({"cookies": [], "origins": []}), encoding="utf-8")
            fake_pw_mod.return_value = P()
            try:
                result = await cc.collect_channels_creator_center(
                    account_id="acc", headless=True, since_ts=since_ts,
                    max_pages=max_pages, with_daily=with_daily)
            finally:
                cookie.unlink(missing_ok=True)
        return result, calls, stat_urls

    async def test_paginates_by_current_page_and_reads_play_count(self):
        result, calls, _ = await self._run()
        self.assertTrue(result["success"], result.get("error"))
        self.assertEqual({v["video_id"] for v in result["videos"]}, {"a", "b", "c"})
        self.assertEqual(result["with_play_count"], 3)
        self.assertEqual([c["page"] for c in calls], [1, 2])
        self.assertTrue(all(c["path"] == cc.CHANNELS_POST_LIST_API for c in calls))
        self.assertEqual(result["window"], "full")

    async def test_stops_on_continue_flag_false(self):
        result, calls, _ = await self._run()
        self.assertEqual(len(calls), 2, "continueFlag 为 false 后不应继续翻页")
        self.assertEqual(result["stop_reason"], "no_more")

    async def test_incremental_window_stops_early_and_filters(self):
        since = int(datetime.now().timestamp()) - 180 * 86400
        result, calls, _ = await self._run(since_ts=since)
        self.assertTrue(result["success"], result.get("error"))
        # 第二页最老的那条（2023 年）应被窗口过滤掉
        self.assertEqual({v["video_id"] for v in result["videos"]}, {"a", "b"})
        self.assertEqual(result["window"], "incremental")

    async def test_max_pages_still_honored(self):
        result, calls, _ = await self._run(max_pages=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["stop_reason"], "max_pages")
        self.assertEqual({v["video_id"] for v in result["videos"]}, {"a", "b"})

    async def test_login_redirect_reports_login_required(self):
        result, calls, _ = await self._run(
            final_url="https://channels.weixin.qq.com/login.html")
        self.assertFalse(result["success"])
        self.assertTrue(result.get("login_required"))
        self.assertEqual(calls, [], "登录失效时不应调用后台接口")

    async def test_api_auth_loss_is_reported_not_silently_empty(self):
        result, _, _ = await self._run(pages=[{"status": 201, "error": "non-json", "head": "<html>"}])
        self.assertFalse(result["success"])
        self.assertTrue(result.get("login_required"))

    async def test_daily_table_is_read_and_merged(self):
        result, _, stat_urls = await self._run(with_daily=True)
        self.assertIn(cc.CHANNELS_STAT_POST_PAGE, stat_urls)
        # 统计页读回来的「时间|播放」要落成日趋势
        self.assertEqual([row["statDate"] for row in result["daily"]], ["2026-12-09"])
        self.assertEqual(result["daily"][0]["views"], 556)

    async def test_daily_skipped_when_not_requested(self):
        _, _, stat_urls = await self._run(with_daily=False)
        self.assertEqual(stat_urls, [])


if __name__ == "__main__":
    unittest.main()
