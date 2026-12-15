"""Creator-center failures map to clear messages; Bilibili never spawns interactive biliup login."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi_app.api.v1.accounts import router as r
from fastapi_app.core.exceptions import BadRequestException
from automation_worker import worker


class CreatorCenterErrorTests(unittest.TestCase):
    def test_profile_lock_is_409_with_clear_message(self):
        status, message = r._creator_center_error_message(
            "launch_persistent_context: Failed to create a ProcessSingleton for your profile directory"
        )
        self.assertEqual(status, 409)
        self.assertIn("浏览器配置目录", message)

    def test_stale_singleton_lock_points_at_worker_restart(self):
        """Docker 重建后锁来自另一台「机器」：文案要指向重启 Worker，而不是让用户找窗口。"""
        status, message = r._creator_center_error_message(
            "浏览器启动失败（Google Chrome，engine=chromium，profile=/x）："
            "Error: BrowserType.launch_persistent_context: Target page, context or browser has been closed"
            "；profile 仍被占用（SingletonLock -> b1aa261d7bb6-2119）"
        )
        self.assertEqual(status, 409)
        self.assertIn("Worker", message)

    def test_unwritable_tmpdir_is_not_reported_as_profile_in_use(self):
        """降权后 TMPDIR 不可写：Chrome 只报 socket 目录建不出来 + ProcessSingleton。
        曾按「profile 被占用」提示，把用户引去找一个根本不存在的窗口。"""
        status, message = r._creator_center_error_message(
            "浏览器启动失败（Google Chrome，engine=chromium，profile=/p）："
            "Error: BrowserType.launch_persistent_context: Failed to create a ProcessSingleton for your profile directory.\n"
            "  - [pid=6261][err] ERROR:chrome/browser/process_singleton_posix.cc:1046] Failed to create socket directory."
        )
        self.assertEqual(status, 409)
        self.assertIn("临时", message)
        self.assertIn("Worker", message)
        self.assertNotIn("结束该账号已打开的窗口", message)

    def test_launch_failure_is_not_swallowed_as_500(self):
        status, message = r._creator_center_error_message(
            "浏览器启动失败（Google Chrome，engine=chromium，profile=/x）：Error: boom"
        )
        self.assertEqual(status, 502)
        self.assertIn("profile=/x", message)

    def test_persona_unreachable_is_503(self):
        status, message = r._creator_center_error_message(
            "Automation Worker error (500): Persona Studio 服务不可达: http://127.0.0.1:8787"
        )
        self.assertEqual(status, 503)
        self.assertIn("8787", message)

    def test_unknown_error_is_not_mapped(self):
        self.assertIsNone(r._creator_center_error_message("boom"))

    def test_login_required_is_401_not_500(self):
        """登录态失效曾被映射成 500「启动 Chromium 失败」，把用户引到浏览器设置上。"""
        status, message = r._creator_center_error_message(
            "Automation Worker error (401): Login required: cookies may be expired or invalid"
        )
        self.assertEqual(status, 401)
        self.assertIn("扫码", message)
        self.assertIn("登录态", message)

    def test_login_required_keeps_worker_detail(self):
        status, message = r._creator_center_error_message(
            "Automation Worker error (401): Login required: cookies may be expired or invalid"
            "（Redirected to login entry: https://channels.weixin.qq.com/login.html）"
        )
        self.assertEqual(status, 401)
        self.assertIn("login.html", message)

    def test_dns_failure_is_502_with_actionable_message(self):
        status, message = r._creator_center_error_message(
            "Automation Worker error (500): Page.goto: net::ERR_NAME_NOT_RESOLVED at "
            "https://channels.weixin.qq.com/platform"
        )
        self.assertEqual(status, 502)
        self.assertIn("DNS", message)
        self.assertIn("重试", message)

    def test_bilibili_fallback_never_runs_biliup(self):
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run:
            with self.assertRaises(BadRequestException):
                asyncio.run(r._open_bilibili_creator_center_with_biliup("acc", Path(tmp) / "missing.json"))
            run.assert_not_called()


class TransientNavigationTests(unittest.IsolatedAsyncioTestCase):
    """Chromium 偶发 DNS 瞬断（ERR_NAME_NOT_RESOLVED）应自动重试。"""

    class _Page:
        def __init__(self, failures, error):
            self.calls = 0
            self.failures = failures
            self.error = error

        async def goto(self, url, **kwargs):
            self.calls += 1
            if self.calls <= self.failures:
                raise RuntimeError(self.error)
            return "loaded"

    async def test_dns_failure_is_retried_until_success(self):
        page = self._Page(2, "Page.goto: net::ERR_NAME_NOT_RESOLVED at https://channels.weixin.qq.com/platform")
        result = await worker._goto_with_retry(page, "https://channels.weixin.qq.com/platform", backoff=0)
        self.assertEqual(result, "loaded")
        self.assertEqual(page.calls, 3)

    async def test_non_network_error_is_not_retried(self):
        page = self._Page(9, "Page.goto: Target page, context or browser has been closed")
        with self.assertRaises(RuntimeError):
            await worker._goto_with_retry(page, "https://example.com", backoff=0)
        self.assertEqual(page.calls, 1)

    async def test_page_load_timeout_is_not_retried(self):
        page = self._Page(9, "Page.goto: Timeout 60000ms exceeded.")
        with self.assertRaises(RuntimeError):
            await worker._goto_with_retry(page, "https://example.com", backoff=0)
        self.assertEqual(page.calls, 1)

    async def test_gives_up_after_configured_attempts(self):
        page = self._Page(9, "Page.goto: net::ERR_NAME_NOT_RESOLVED")
        with self.assertRaises(RuntimeError):
            await worker._goto_with_retry(page, "https://example.com", attempts=3, backoff=0)
        self.assertEqual(page.calls, 3)


class CreatorLoginGateTests(unittest.IsolatedAsyncioTestCase):
    """打开/复用创作者中心必须判定登录态；重构时每个平台的检查都不能漏。"""

    class _Page:
        def __init__(self, url, text=""):
            self.url = url
            self._text = text
            self.closed = False

        async def wait_for_timeout(self, ms):
            return None

        async def evaluate(self, script, *args):
            return self._text

        async def locator(self, selector):
            class _Loc:
                async def count(_self):
                    return 0
            return _Loc()

        async def title(self):
            return "视频号助手"

    async def test_bilibili_passport_is_reported_expired(self):
        """B 站被 passport 接走 = 掉线。重构时这条检查被漏掉过一次。"""
        page = self._Page("https://passport.bilibili.com/login")
        state, reason = await worker._creator_login_problem("bilibili", page)
        self.assertEqual(state, "session_expired")
        self.assertIn("passport", reason)

    async def test_bilibili_creator_page_is_not_flagged(self):
        page = self._Page("https://member.bilibili.com/platform/home")
        self.assertIsNone(await worker._creator_login_problem("bilibili", page))

    async def test_channels_login_redirect_is_reported_expired(self):
        page = self._Page("https://channels.weixin.qq.com/login.html")
        state, _ = await worker._creator_login_problem("channels", page)
        self.assertEqual(state, "session_expired")

    async def test_channels_reaching_platform_path_needs_stability(self):
        """URL 层已到 /platform 但没看到控制台元素：不能立刻判成 logged_in。"""
        page = self._Page("https://channels.weixin.qq.com/platform", text="")
        state, _ = await worker._wait_for_login_state(
            page, "channels", stable_seconds=0.01, max_seconds=0.05, interval=0.01
        )
        self.assertIn(state, {"logged_in", "error"})

    async def test_unknown_platform_is_not_flagged(self):
        page = self._Page("https://example.com/")
        self.assertIsNone(await worker._creator_login_problem("unknown_platform", page))

    async def test_weibo_visitor_redirect_is_reported_expired(self):
        page = self._Page("https://passport.weibo.com/visitor/visitor?entry=miniblog")
        state, _ = await worker._creator_login_problem("weibo", page)
        self.assertEqual(state, "session_expired")

    async def test_weibo_newlogin_with_visitor_sub_is_reported_expired(self):
        page = self._Page("https://weibo.com/newlogin?tabtype=weibo&openLoginLayer=0")
        ctx = type("_Ctx", (), {"cookies": AsyncMock(return_value=[{"name": "SUB", "value": "_2AkM_visitor"}])})()
        page.context = ctx
        state, _ = await worker._creator_login_problem("weibo", page)
        self.assertEqual(state, "session_expired")

    async def test_weibo_logged_in_with_real_sub_is_not_flagged(self):
        page = self._Page("https://weibo.com/newlogin?tabtype=weibo&openLoginLayer=0")
        ctx = type("_Ctx", (), {"cookies": AsyncMock(return_value=[{"name": "SUB", "value": "_2A25_real_user"}])})()
        page.context = ctx
        self.assertIsNone(await worker._creator_login_problem("weibo", page))


if __name__ == "__main__":
    unittest.main(verbosity=2)