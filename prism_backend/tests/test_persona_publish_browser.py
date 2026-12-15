"""发布链路接入 Persona：入口选择、profile 复用、登录态写入和关闭顺序。"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi_app.services import persona_client as pc
from myUtils import browser_context, persona_publish_browser as ppb
from platforms.publish_verification import publishing


class FakePage:
    def __init__(self):
        self.closed = False
        self.goto_url = None
        self.stored = None

    async def route(self, *_):
        return None

    async def goto(self, url, **_):
        self.goto_url = url

    async def evaluate(self, _script, items):
        self.stored = items

    async def close(self):
        self.closed = True


class FakeContext:
    def __init__(self):
        self.initial = FakePage()
        self.pages = [self.initial]
        self.cookies = []
        self.saved_to = None
        self.real_close_called = False

    async def new_page(self):
        page = FakePage()
        self.pages.append(page)
        return page

    async def add_cookies(self, cookies):
        self.cookies.extend(cookies)

    async def storage_state(self, path=None, **_):
        self.saved_to = path

    async def close(self):
        self.real_close_called = True


class FakeBackend:
    def __init__(self):
        self.stopped = []

    async def stop(self, session):
        self.stopped.append(session)


def make_browser():
    context = FakeContext()
    session = SimpleNamespace(context=context, page=context.initial, browser=None)
    backend = FakeBackend()
    return ppb.PersonaPublishBrowser(backend, session), backend, context


class PublishBrowserTest(unittest.IsolatedAsyncioTestCase):
    async def test_context_is_the_profile_and_overrides_are_ignored(self):
        browser, _, context = make_browser()
        got = await browser.new_context(user_agent="Chrome/120", viewport={"width": 1, "height": 1})
        self.assertIs(got, context)

    async def test_uploader_context_close_keeps_the_browser_alive(self):
        browser, backend, context = make_browser()
        got = await browser.new_context()
        opened = await got.new_page()
        await got.close()
        self.assertTrue(opened.closed)
        self.assertFalse(context.initial.closed)
        self.assertFalse(context.real_close_called)
        self.assertEqual(backend.stopped, [])

    async def test_close_saves_state_and_stops_once(self):
        browser, backend, context = make_browser()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "account.json"
            path.write_text(json.dumps({"cookies": [{"name": "sid", "value": "1"}]}), encoding="utf-8")
            await browser.new_context(storage_state=str(path))
            await browser.close()
            await browser.close()
        self.assertEqual(context.saved_to, str(path))
        self.assertEqual(len(backend.stopped), 1)

    async def test_accounts_open_in_parallel(self):
        started = []

        class Backend(FakeBackend):
            async def start(self, account_id, **_):
                started.append(account_id)
                await asyncio.sleep(0.05)
                context = FakeContext()
                return SimpleNamespace(context=context, page=context.initial, browser=None)

        with mock.patch("fastapi_app.services.browser_backend.get_browser_backend", return_value=Backend()):
            loop = asyncio.get_running_loop()
            began = loop.time()
            await asyncio.gather(*(
                ppb.open_persona_browser(f"a{i}", platform="douyin", headless=True) for i in range(5)
            ))
            elapsed = loop.time() - began
        self.assertEqual(sorted(started), [f"a{i}" for i in range(5)])
        self.assertLess(elapsed, 0.2)

    async def test_restore_writes_cookies_and_local_storage(self):
        context = FakeContext()
        state = {
            "cookies": [{"name": "sid", "value": "1"}],
            "origins": [{"origin": "https://creator.example", "localStorage": [{"name": "k", "value": "v"}]}],
        }
        await ppb.restore_storage_state(context, state)
        self.assertEqual(context.cookies, state["cookies"])
        restored = context.pages[-1]
        self.assertEqual(restored.goto_url, "https://creator.example")
        self.assertEqual(restored.stored, {"k": "v"})
        self.assertTrue(restored.closed)

    async def test_fallback_close_covers_browsers_left_open(self):
        browser, backend, _ = make_browser()
        metadata = {ppb._BROWSERS_KEY: [browser]}
        await ppb.close_publish_browsers(metadata)
        self.assertEqual(len(backend.stopped), 1)
        self.assertNotIn(ppb._BROWSERS_KEY, metadata)


class EntryPointTest(unittest.IsolatedAsyncioTestCase):
    def binding(self, backend):
        return {"account_id": "a1", "browser_backend": backend}

    def test_only_persona_accounts_during_publish_are_routed(self):
        cm = mock.Mock()
        with mock.patch("myUtils.cookie_manager.cookie_manager", cm):
            self.assertIsNone(ppb.persona_account_for_publish())
            token = publishing.set({"platform": 3, "account": "a1"})
            try:
                cm.get_account_binding.return_value = self.binding("persona")
                self.assertEqual(ppb.persona_account_for_publish(), "a1")
                cm.get_account_binding.return_value = self.binding("patchright")
                self.assertIsNone(ppb.persona_account_for_publish())
            finally:
                publishing.reset(token)

    def test_cli_cookie_path_resolves_to_account_id(self):
        cm = mock.Mock()
        cm.get_account_binding.side_effect = lambda value: self.binding("persona") if value == "a1" else None
        with mock.patch("myUtils.cookie_manager.cookie_manager", cm):
            token = publishing.set({"platform": 3, "account": "/data/cookies/a1.json"})
            try:
                self.assertEqual(ppb.persona_account_for_publish(), "a1")
            finally:
                publishing.reset(token)

    async def test_persona_failure_does_not_fall_back_to_local_browser(self):
        playwright = mock.Mock()
        with mock.patch.object(ppb, "persona_account_for_publish", return_value="a1"), \
                mock.patch.object(ppb, "open_persona_browser", mock.AsyncMock(side_effect=RuntimeError("no key"))):
            with self.assertRaises(RuntimeError):
                await browser_context.launch_optional_browser(playwright, platform="douyin")
        playwright.chromium.launch.assert_not_called()


class ClientPayloadTest(unittest.IsolatedAsyncioTestCase):
    def test_proxy_shape_matches_persona(self):
        payload = pc.persona_proxy_payload({"server": "socks5://u%40x:p@1.2.3.4:1080"})
        self.assertEqual(
            payload,
            {"type": "SOCKS5", "host": "1.2.3.4", "port": "1080", "user": "u@x", "pass": "p", "country": ""},
        )
        self.assertFalse(pc.persona_proxy_changed(payload, {"server": "socks5://u%40x:p@1.2.3.4:1080"}))
        self.assertTrue(pc.persona_proxy_changed(payload, {"server": "socks5://u%40x:p@1.2.3.5:1080"}))

    async def _capture(self, call):
        sent = {}

        class Response:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return sent["json"]

        class Client:
            def __init__(self, **_):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

            async def post(self, _url, json):
                sent["json"] = json
                return Response()

            async def put(self, _url, json):
                sent["json"] = json
                return Response()

        with mock.patch.object(pc.httpx, "AsyncClient", Client):
            await call()
        return sent["json"]

    async def test_new_profile_pins_seed_and_leaves_ua_to_persona(self):
        client = pc.PersonaClient(base_url="http://persona")
        posted = {}

        async def create():
            # Profiles are created through Persona's importer; check the payload it received.
            with mock.patch.object(client, "get_profile_required", mock.AsyncMock(return_value={"id": "p1"})):
                await client.create_profile("douyin_a1")

        real_dumps = pc.json.dumps

        def capture_dumps(obj, *args, **kwargs):
            posted.update(obj)
            return real_dumps(obj, *args, **kwargs)

        with mock.patch.object(pc.json, "dumps", capture_dumps):
            await self._capture(create)
        body = posted
        self.assertEqual(body["engine"], "patchright")
        self.assertEqual(body["locale"], "zh-CN")
        self.assertEqual(body["timezone"], "Asia/Shanghai")
        self.assertGreater(body["seed"], 0)
        self.assertNotIn("userAgent", body)

    async def test_update_keeps_the_rest_of_the_profile(self):
        client = pc.PersonaClient(base_url="http://persona")
        existing = {"id": "p1", "name": "douyin_a1", "seed": 7, "engine": "patchright"}
        with mock.patch.object(client, "get_profile_required", mock.AsyncMock(return_value=existing)):
            body = await self._capture(lambda: client.update_profile("douyin_a1", timezone_id="Asia/Tokyo"))
        self.assertEqual(body["seed"], 7)
        self.assertEqual(body["timezone"], "Asia/Tokyo")

    async def test_import_cookies_uses_the_field_persona_reads(self):
        client = pc.PersonaClient(base_url="http://persona")
        with mock.patch.object(client, "get_profile", mock.AsyncMock(return_value={"id": "p1"})):
            body = await self._capture(
                lambda: client.import_cookies("douyin_a1", {"cookies": [{"name": "sid"}]})
            )
        self.assertEqual(body["cookies"], [{"name": "sid"}])


if __name__ == "__main__":
    unittest.main()
