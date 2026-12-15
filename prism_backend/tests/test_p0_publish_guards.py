"""P0 发布守卫（全部 mock，不开浏览器、不连平台）。

覆盖：抖音定稿标题不截断、视频号「发表」有界点击与真实结果、任务结果不把 None 当成功、
AI 声明在专用 / 批量 / 预设入口不可绕过、Hermes 手写工具不丢字段、同名工具以统一规格为准。
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TITLE_30 = "一" * 30
TITLE_31 = "一" * 31


# ---------------------------------------------------------------- 抖音标题
class DouyinTitleRuleTests(unittest.TestCase):
    def test_boundary_and_rejections(self):
        from myUtils.douyin_title import DouyinTitleError, validate_douyin_title
        self.assertEqual(validate_douyin_title(f"  {TITLE_30}  "), TITLE_30)
        for bad in (TITLE_31, "第一行\n第二行", "标题 #话题", ""):
            with self.assertRaises(DouyinTitleError, msg=bad):
                validate_douyin_title(bad)

    def test_emoji_counted_per_codepoint_not_guessed(self):
        from myUtils.douyin_title import DouyinTitleError, validate_douyin_title
        self.assertEqual(validate_douyin_title("😀" * 30), "😀" * 30)
        with self.assertRaises(DouyinTitleError):
            validate_douyin_title("😀" * 31)


class DouyinPlatformUploadTitleTests(unittest.IsolatedAsyncioTestCase):
    async def test_overlong_title_rejected_before_browser(self):
        from myUtils.douyin_title import DouyinTitleError
        from platforms.douyin.upload import DouyinUpload
        launcher = Mock(side_effect=AssertionError("browser must not start"))
        with patch("platforms.douyin.upload.async_playwright", launcher):
            with self.assertRaises(DouyinTitleError):
                await DouyinUpload().upload(account_file="a.json", title=TITLE_31, file_path="v.mp4", tags=[])
        launcher.assert_not_called()

    async def test_hashtag_title_not_cut(self):
        from myUtils.douyin_title import DouyinTitleError
        from platforms.douyin.upload import DouyinUpload
        with patch("platforms.douyin.upload.async_playwright", Mock(side_effect=AssertionError)):
            with self.assertRaises(DouyinTitleError):
                await DouyinUpload().upload(account_file="a.json", title="好标题 #话题", file_path="v.mp4", tags=[])

    async def test_fill_uses_full_title_and_requires_exact_readback(self):
        from platforms.douyin.upload import DouyinUpload
        loc = SimpleNamespace(count=AsyncMock(return_value=1), is_visible=AsyncMock(return_value=True),
                              click=AsyncMock(), fill=AsyncMock(), input_value=AsyncMock(return_value=TITLE_30[:29]))
        page = SimpleNamespace(locator=Mock(return_value=SimpleNamespace(first=loc)), wait_for_timeout=AsyncMock())
        ok = await DouyinUpload()._fill_title_best_effort(page, TITLE_30)
        self.assertFalse(ok)  # 页面值被截掉 1 字 → 不算填好
        loc.fill.assert_awaited_with(TITLE_30)


class DouyinRefactoredTitleTests(unittest.TestCase):
    def test_constructor_rejects_overlong(self):
        from myUtils.douyin_title import DouyinTitleError
        from uploader.douyin_uploader.main_refactored import DouYinVideo
        with self.assertRaises(DouyinTitleError):
            DouYinVideo(TITLE_31, "v.mp4", [], 0, "a.json")


# ---------------------------------------------------------------- 视频号发表
def _channels_page(click_side_effect=None, url_after_click=None):
    state = {"url": "https://channels.weixin.qq.com/platform/post/create"}
    button = SimpleNamespace(count=AsyncMock(return_value=1))

    async def click(timeout=None):
        if click_side_effect:
            raise click_side_effect
        if url_after_click:
            state["url"] = url_after_click

    button.first = SimpleNamespace(click=AsyncMock(side_effect=click))
    page = MagicMock()
    page.locator = Mock(return_value=button)
    type(page).url = property(lambda self: state["url"])
    return page, button


def _tencent_video():
    from uploader.tencent_uploader.main import TencentVideo
    return TencentVideo("标题", "v.mp4", [], 0, "a.json")


class ChannelsClickPublishTests(unittest.IsolatedAsyncioTestCase):
    async def test_unconfirmed_click_is_unknown_and_clicked_once(self):
        app = _tencent_video()
        page, button = _channels_page()
        result = await asyncio.wait_for(
            app.click_publish(page, confirm_timeout=0.05, poll_interval=0.01), timeout=2)
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "unknown")
        self.assertTrue(result["needs_verification"])
        self.assertEqual(button.first.click.await_count, 1)  # 不重复点击

    async def test_not_actionable_retries_are_bounded(self):
        class TimeoutError(Exception):  # 与 Playwright 同名
            pass
        app = _tencent_video()
        page, button = _channels_page(click_side_effect=TimeoutError("not actionable"))
        result = await asyncio.wait_for(
            app.click_publish(page, max_attempts=3, confirm_timeout=5, poll_interval=0.001), timeout=2)
        self.assertEqual(result["status"], "not_clicked")
        self.assertFalse(result["needs_verification"])
        self.assertEqual(button.first.click.await_count, 3)

    async def test_ambiguous_exception_never_clicks_again(self):
        app = _tencent_video()
        page, button = _channels_page(click_side_effect=RuntimeError("target closed"))
        result = await asyncio.wait_for(
            app.click_publish(page, confirm_timeout=0.05, poll_interval=0.01), timeout=2)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(button.first.click.await_count, 1)

    async def test_redirect_to_post_list_is_submitted(self):
        app = _tencent_video()
        page, _ = _channels_page(url_after_click="https://channels.weixin.qq.com/platform/post/list")
        result = await app.click_publish(page, confirm_timeout=1, poll_interval=0.001)
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["platform_readback"], "not_performed")


class TencentUploadOutcomeTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, outcome):
        from platforms.tencent.upload import TencentUpload

        class FakeVideo:
            def __init__(self, *a, **k):
                self.publish_result = None
                self.draft_result = None

            async def main(self):
                self.publish_result = outcome

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            video = fh.name
        with patch("uploader.tencent_uploader.main.TencentVideo", FakeVideo), \
                patch("platforms.tencent.upload.resolve_cookie_file", lambda p: p), \
                patch("platforms.tencent.upload.resolve_video_file", lambda p: p):
            return await TencentUpload().upload(account_file="a.json", title="标题", file_path=video, tags=[])

    async def test_missing_outcome_is_not_success(self):
        result = await self._run(None)
        self.assertFalse(result["success"])
        self.assertTrue(result["needs_verification"])

    async def test_unknown_outcome_stays_unknown(self):
        result = await self._run({"success": False, "status": "unknown", "needs_verification": True, "message": "m"})
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "unknown")

    async def test_submitted_outcome_is_success(self):
        result = await self._run({"success": True, "status": "submitted", "url": "u"})
        self.assertTrue(result["success"])


class ChannelsToolOutcomeTests(unittest.IsolatedAsyncioTestCase):
    async def test_dedicated_tool_does_not_claim_success_without_evidence(self):
        from fastapi_app.services.publish_tools import channels

        class FakeVideo:
            def __init__(self, *a, **k):
                self.publish_result = {"success": False, "status": "unknown", "needs_verification": True, "message": "m"}

            async def main(self):
                return None

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            video = fh.name
        with patch("uploader.tencent_uploader.main.TencentVideo", FakeVideo), \
                patch("fastapi_app.services.material_labels.resolve_platform_declaration",
                      return_value={"source": "x", "labels": [], "declaration": None}):
            result = await channels._video_handler()(account_file="a.json", file_path=video, title="标题")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "unknown")


# ---------------------------------------------------------------- 任务结果
class TaskResultClassificationTests(unittest.TestCase):
    def test_none_and_failures_never_success(self):
        from fastapi_app.api.v1.platforms.task_manager import TaskStatus, classify_task_result
        self.assertEqual(classify_task_result("upload", None)[0], TaskStatus.UNKNOWN)
        self.assertEqual(classify_task_result("upload", "ok")[0], TaskStatus.UNKNOWN)
        self.assertEqual(classify_task_result("upload", {"success": False, "message": "x"})[0], TaskStatus.FAILED)
        self.assertEqual(classify_task_result("upload", {"success": False, "needs_verification": True})[0],
                         TaskStatus.UNKNOWN)
        self.assertEqual(classify_task_result("upload", {"success": "yes"})[0], TaskStatus.FAILED)
        self.assertEqual(classify_task_result("upload", {"success": True})[0], TaskStatus.SUCCESS)

    def test_execute_upload_no_longer_fabricates_success(self):
        from fastapi_app.api.v1.platforms import task_manager as tm
        uploader = SimpleNamespace(upload=AsyncMock(return_value=None))
        manager = tm.PlatformTaskManager.__new__(tm.PlatformTaskManager)
        manager.update_task_progress = Mock()
        task = SimpleNamespace(task_id="t", platform="tencent", params={"account_file": "a", "title": "t", "file_path": "v"})
        with patch.object(tm, "_load_platform_uploader", return_value=uploader):
            self.assertIsNone(manager._execute_upload(task))


class BatchServiceNoneResultTests(unittest.IsolatedAsyncioTestCase):
    async def test_none_result_raises_unverified(self):
        from myUtils import batch_publish_service as bps
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            video = fh.name
        uploader = SimpleNamespace(upload=AsyncMock(return_value=None))
        with patch.object(bps, "get_uploader_by_platform_code", return_value=uploader), \
                patch.object(bps, "resolve_cookie_file", lambda p: p), \
                patch.object(bps, "resolve_video_file", lambda p: p), \
                patch.object(bps.cookie_manager, "update_account", Mock()):
            with self.assertRaisesRegex(Exception, "PUBLISH_UNVERIFIED"):
                await bps.BatchPublishService().handle_single_publish(
                    {"platform": 4, "account_id": "acc", "cookie_file": "c.json", "video_path": video, "title": "标题"})


# ---------------------------------------------------------------- AI 声明
class ResolveDeclarationTests(unittest.TestCase):
    def _resolve(self, platform, **kwargs):
        from fastapi_app.services.publish_tools._base import resolve_declaration
        explicit = kwargs.pop("explicit", "")
        return resolve_declaration(platform, kwargs, explicit)

    def test_auto_off_cannot_skip_ai(self):
        with self.assertRaisesRegex(ValueError, "AI"):
            self._resolve("douyin", content_labels=["ai_generated"], auto_declaration=False)
        with self.assertRaisesRegex(ValueError, "AI"):
            self._resolve("bilibili", content_labels=["ai_generated"], auto_declaration="false")

    def test_explicit_non_ai_conflicts(self):
        with self.assertRaisesRegex(ValueError, "冲突"):
            self._resolve("douyin", content_labels=["ai_generated"], explicit="内容含营销推广信息")
        with self.assertRaisesRegex(ValueError, "冲突"):
            self._resolve("bilibili", content_labels=["ai_generated"], explicit="内容无需标注")

    def test_explicit_ai_and_multi_labels(self):
        value, info = self._resolve("douyin", content_labels=["marketing", "ai_generated"])
        self.assertEqual(value, "内容由AI生成")
        self.assertEqual(info["unrepresented_labels"], ["marketing"])
        value, _ = self._resolve("channels", content_labels=["ai_generated"], explicit="含AI生成内容")
        self.assertEqual(value, "含AI生成内容")

    def test_non_ai_explicit_kept(self):
        value, info = self._resolve("douyin", content_labels=["fiction"], explicit="内容含营销推广信息")
        self.assertEqual(value, "内容含营销推广信息")
        self.assertEqual(info["unrepresented_labels"], ["fiction"])

    def test_material_label_lookup_by_file_id(self):
        from fastapi_app.services import material_labels
        with patch.object(material_labels, "read_content_labels", return_value=["ai_generated"]) as read:
            with self.assertRaises(ValueError):
                self._resolve("douyin", file_id=7, auto_declaration=False)
        read.assert_called_with(7)

    def test_channels_marketing_mark_cannot_replace_ai(self):
        from fastapi_app.services.publish_tools.channels import _video_params, channels_inputs
        with self.assertRaisesRegex(ValueError, "冲突"):
            channels_inputs({"content_labels": ["ai_generated"], "marketing_mark": True}, _video_params()["properties"])


class UnsupportedDeclarationPlatformTests(unittest.IsolatedAsyncioTestCase):
    async def test_xhs_publish_blocked_for_ai(self):
        from fastapi_app.services.publish_tools import xiaohongshu
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            video = fh.name
        with self.assertRaisesRegex(ValueError, "小红书"):
            await xiaohongshu._video_handler()(account_file="a.json", file_path=video, title="标题",
                                                content_labels=["ai_generated"])

    async def test_kuaishou_blocked_for_ai(self):
        from fastapi_app.services.publish_tools import kuaishou
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            video = fh.name
        with self.assertRaisesRegex(ValueError, "AI"):
            await kuaishou._video_handler()(account_file="a.json", file_path=video, title="标题",
                                             content_labels=["ai_generated"])


class BatchDeclarationGuardTests(unittest.TestCase):
    def _guard(self, code, declaration=None, settings=None, labels=("ai_generated",)):
        from fastapi_app.services.publish_declaration_guard import enforce_batch_ai_declaration
        return enforce_batch_ai_declaration(code, 1, declaration, settings, labels=list(labels))

    def test_douyin_auto_fill_and_conflict(self):
        decl, _, info = self._guard(3)
        self.assertEqual(decl, "内容由AI生成")
        self.assertEqual(info["source"], "material_labels_auto")
        with self.assertRaises(ValueError):
            self._guard(3, declaration="虚构演绎，仅供娱乐")

    def test_channels_marketing_conflict_and_fill(self):
        with self.assertRaises(ValueError):
            self._guard(2, settings={"channels": {"marketing_mark": True}})
        _, settings, _ = self._guard(2, settings={"channels": {"short_title": "短标题六个字"}})
        self.assertEqual(settings["channels"], {"short_title": "短标题六个字", "video_mark": "含AI生成内容"})

    def test_bilibili_conflict_reprint_and_fill(self):
        with self.assertRaises(ValueError):
            self._guard(5, settings={"bilibili": {"creation_statement": "内容无需标注"}})
        with self.assertRaises(ValueError):
            self._guard(5, settings={"bilibili": {"copyright": 2}})
        _, settings, _ = self._guard(5, settings={"bilibili": {"tid": 21}})
        self.assertEqual(settings["bilibili"]["creation_statement"], "含AI生成内容")

    def test_unsupported_platforms_rejected(self):
        for code in (1, 4, 6, 7):
            with self.assertRaises(ValueError, msg=code):
                self._guard(code)

    def test_no_label_passes_through_unchanged(self):
        decl, settings, _ = self._guard(4, declaration=None, settings={"kuaishou": {"x": False}}, labels=())
        self.assertIsNone(decl)
        self.assertEqual(settings, {"kuaishou": {"x": False}})


# ---------------------------------------------------------------- 预设入口
class UsePresetFailClosedTests(unittest.IsolatedAsyncioTestCase):
    def _service(self, preset):
        from concurrent.futures import ThreadPoolExecutor
        from fastapi_app.api.v1.publish.services import PublishService
        service = PublishService.__new__(PublishService)
        service.executor = ThreadPoolExecutor(max_workers=1)
        service.preset_manager = Mock(get_all_presets=Mock(return_value=[preset]), increment_usage=Mock())
        service.publish_batch = AsyncMock(return_value={"batch_id": "b"})
        return service

    async def test_multi_platform_preset_rejected(self):
        from fastapi_app.core.exceptions import BadRequestException
        service = self._service({"id": 1, "platform": [3, 2], "accounts": ["a"], "title": "t"})
        with self.assertRaises(BadRequestException):
            await service.use_preset(None, 1, [9])
        service.publish_batch.assert_not_awaited()
        service.preset_manager.increment_usage.assert_not_called()

    async def test_scheduled_preset_rejected(self):
        from fastapi_app.core.exceptions import BadRequestException
        service = self._service({"id": 1, "platform": [3], "accounts": ["a"], "schedule_enabled": 1,
                                 "schedule_date": "2026-11-12", "time_point": "10:00"})
        with self.assertRaises(BadRequestException):
            await service.use_preset(None, 1, [9])
        service.publish_batch.assert_not_awaited()

    async def test_single_platform_preset_forwards_saved_fields(self):
        service = self._service({"id": 1, "platform": [3], "accounts": ["a"], "default_title": "定稿",
                                 "description": "正文", "tags": ["x", "y"], "schedule_enabled": 0})
        await service.use_preset(None, 1, [9], {"title": "覆盖"})
        kwargs = service.publish_batch.await_args.kwargs
        self.assertEqual((kwargs["platform"], kwargs["title"], kwargs["description"], kwargs["topics"]),
                         (3, "覆盖", "正文", ["x", "y"]))


# ---------------------------------------------------------------- Hermes 手写工具
class _FakeClient:
    def __init__(self, sink, payload):
        self.sink, self.payload = sink, payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, params=None):
        self.sink.append({"url": url, "json": json, "params": params})
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: self.payload)


class HermesHandwrittenToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_batch_forwards_finalized_fields_and_false_values(self):
        from fastapi_app.agent import hermes_tools
        sink = []
        with patch.object(hermes_tools.httpx, "AsyncClient", lambda **k: _FakeClient(sink, {"data": {}})):
            result = await hermes_tools.PublishBatchVideosTool().execute(
                file_ids=[1], accounts=["a"], title="定稿", topics=["只有两个", "话题"], description="",
                cover_path="c.png", random_cover=False, allow_duplicate_publish=False, interval_seconds=0,
                platform_settings={"channels": {"short_title": "短标题六个字"}}, scheduled_time="2026-11-12 10:00")
        self.assertIsNone(result.get("error"))
        body = sink[0]["json"]
        self.assertEqual(body["topics"], ["只有两个", "话题"])
        self.assertEqual(body["description"], "")
        self.assertIs(body["random_cover"], False)
        self.assertIs(body["allow_duplicate_publish"], False)
        self.assertEqual(body["interval_seconds"], 0)
        self.assertEqual(body["cover_path"], "c.png")
        self.assertEqual(body["platform_settings"]["channels"]["short_title"], "短标题六个字")

    async def test_batch_rejects_unknown_fields_without_calling_api(self):
        from fastapi_app.agent import hermes_tools
        sink = []
        with patch.object(hermes_tools.httpx, "AsyncClient", lambda **k: _FakeClient(sink, {"data": {}})):
            result = await hermes_tools.PublishBatchVideosTool().execute(
                file_ids=[1], accounts=["a"], title="t", short_title="x")
        self.assertIn("short_title", result.get("error") or "")
        self.assertEqual(sink, [])

    async def test_create_preset_uses_keys_the_store_reads(self):
        from fastapi_app.agent import hermes_tools
        sink = []
        with patch.object(hermes_tools, "_resolve_account_ids", AsyncMock(return_value=["acc"])), \
                patch.object(hermes_tools.httpx, "AsyncClient", lambda **k: _FakeClient(sink, {"data": {"id": 5}})):
            await hermes_tools.CreatePublishPlanTool().execute(
                name="n", platform=3, accounts=["a"], default_title_template="定稿", default_topics=["x"])
        body = sink[0]["json"]
        self.assertEqual((body["platforms"], body["default_title"], body["default_tags"]), ([3], "定稿", ["x"]))

    async def test_use_preset_rejects_unknown_fields(self):
        from fastapi_app.agent import hermes_tools
        result = await hermes_tools.UsePresetToPublishTool().execute(preset_id=1, file_ids=[1], cover_path="c")
        self.assertIn("cover_path", result.get("error") or "")


class ToolCollisionTests(unittest.TestCase):
    def test_catalog_spec_wins_over_same_named_handwritten_tool(self):
        from fastapi_app.agent import mcp_server
        from fastapi_app.services import tool_catalog
        from fastapi_app.services.tool_spec import ToolSpec
        from fastapi_app.agent import hermes_tools
        hand = hermes_tools.PublishBatchVideosTool.parameters["properties"]
        rich = {"type": "object", "properties": {**hand, "canonical_only": {"type": "string"}}}
        spec = ToolSpec(name="publish_batch_videos", description="canonical", parameters=rich, handler=AsyncMock())
        with patch.object(tool_catalog, "all_tools", return_value=[spec]):
            tools = mcp_server._collect_tools()
        self.assertIn("canonical_only", tools["publish_batch_videos"]["inputSchema"]["properties"])
        self.assertIn("publish_batch_videos", mcp_server.SHADOWED_HANDWRITTEN_TOOLS)

    def test_poorer_catalog_spec_does_not_drop_handwritten_params(self):
        from fastapi_app.agent import mcp_server
        from fastapi_app.services import tool_catalog
        from fastapi_app.services.tool_spec import ToolSpec
        poor = {"type": "object", "properties": {"count": {"type": "integer"}}}
        spec = ToolSpec(name="list_accounts", description="poor", parameters=poor, handler=AsyncMock())
        with patch.object(tool_catalog, "all_tools", return_value=[spec]):
            tools = mcp_server._collect_tools()
        self.assertIn("platform", tools["list_accounts"]["inputSchema"]["properties"])
        self.assertIn("platform", mcp_server.TOOL_NAME_COLLISIONS["list_accounts"]["handwritten_only"])

    def test_live_list_accounts_catalog_covers_handwritten_filters(self):
        from fastapi_app.agent import mcp_server
        tools = mcp_server._collect_tools()
        props = tools["list_accounts"]["inputSchema"]["properties"]
        self.assertIn("platform", props)
        self.assertIn("status", props)
        self.assertIn("count", props)
        self.assertEqual(mcp_server.TOOL_NAME_COLLISIONS["list_accounts"]["handwritten_only"], [])
        self.assertIn("count", mcp_server.TOOL_NAME_COLLISIONS["list_accounts"]["catalog_only"])


if __name__ == "__main__":
    unittest.main()
