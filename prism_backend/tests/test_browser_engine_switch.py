"""按账号切换浏览器引擎：本机 / Persona patchright / Persona camoufox。"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi_app.services import browser_backend as bb
from fastapi_app.services import browser_engine as be
from fastapi_app.services import camoufox_runtime as cr


class FakeCookieManager:
    def __init__(self, binding):
        self.binding = binding

    def get_account_binding(self, account_id):
        return dict(self.binding) if self.binding and account_id == self.binding["account_id"] else None

    def set_account_binding(self, account_id, **changes):
        self.binding.update({k: v for k, v in changes.items() if v is not None})
        return True


class FakePersona:
    def __init__(self, profiles=None):
        self.profiles = profiles or {}

    async def get_profile(self, profile_id):
        return self.profiles.get(profile_id)

    async def update_profile(self, profile_id, **changes):
        self.profiles[profile_id].update({k: v for k, v in changes.items() if v is not None})
        return self.profiles[profile_id]

    async def ensure_profile(self, profile_id, engine=None, **_):
        self.profiles.setdefault(profile_id, {"id": "p-" + profile_id, "name": profile_id, "engine": engine})
        return self.profiles[profile_id]


class EngineSwitchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cm = FakeCookieManager({"account_id": "a1", "platform": "douyin", "browser_backend": "patchright"})
        self.persona = FakePersona()
        for target, value in (("myUtils.cookie_manager.cookie_manager", self.cm),
                              ("fastapi_app.services.persona_client.get_persona_client", lambda: self.persona)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_switch_to_camoufox_creates_profile_and_routes_to_persona(self):
        result = await be.account_browser_engine("a1", "camoufox")
        self.assertEqual(result["engine"], "camoufox")
        self.assertEqual(result["browser_backend"], "persona")
        self.assertEqual(result["previous_engine"], "local")
        self.assertIn("note", result)
        self.assertEqual(self.persona.profiles["douyin_a1"]["engine"], "camoufox")

    async def test_switch_between_engines_keeps_the_same_profile(self):
        await be.account_browser_engine("a1", "camoufox")
        result = await be.account_browser_engine("a1", "patchright")
        self.assertEqual(result["engine"], "patchright")
        self.assertEqual(list(self.persona.profiles), ["douyin_a1"])

    async def test_back_to_local_and_read_without_changing(self):
        await be.account_browser_engine("a1", "camoufox")
        await be.account_browser_engine("a1", "local")
        result = await be.account_browser_engine("a1")
        self.assertEqual(result["engine"], "local")
        self.assertEqual(self.cm.binding["browser_backend"], "patchright")

    async def test_rejects_unknown_engine_and_account(self):
        with self.assertRaises(ValueError):
            await be.account_browser_engine("a1", "cloak")
        with self.assertRaises(ValueError):
            await be.account_browser_engine("missing", "camoufox")

    def test_platform_default_overrides_global(self):
        with mock.patch.object(bb, "default_persona_engine", wraps=bb.default_persona_engine):
            from fastapi_app.core.config import settings
            with mock.patch.object(settings, "PERSONA_ENGINE_BY_PLATFORM", {"douyin": "camoufox"}):
                self.assertEqual(bb.default_persona_engine("douyin"), "camoufox")
                self.assertEqual(bb.default_persona_engine("kuaishou"), "patchright")
            with mock.patch.object(settings, "PERSONA_ENGINE_BY_PLATFORM", {"douyin": "cloak"}):
                self.assertEqual(bb.default_persona_engine("douyin"), "patchright")


class CamoufoxIdentityTest(unittest.TestCase):
    def test_identity_is_generated_once_and_reused(self):
        calls = []

        def fake_generate(os=None):
            calls.append(os)
            return {"navigator": {"userAgent": f"Firefox-{len(calls)}"}}

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("camoufox.fingerprints.generate_fingerprint", fake_generate, create=True):
            first = cr.load_or_create_identity(Path(tmp), "macos")
            second = cr.load_or_create_identity(Path(tmp), "macos")
        self.assertEqual(first, second)
        self.assertEqual(calls, ["macos"])
        self.assertTrue(first["canvas_noise"])

    def test_profiles_get_separate_engine_directories(self):
        with mock.patch.dict("os.environ", {"PERSONA_DATA_DIR": "/data/persona"}):
            self.assertEqual(cr.profile_dir({"id": "p1"}), Path("/data/persona/user-data/p1/camoufox"))

    def test_proxy_conversion(self):
        profile = {"proxy": {"type": "SOCKS5", "host": "1.2.3.4", "port": "1080", "user": "u", "pass": "p"}}
        self.assertEqual(cr.playwright_proxy(profile),
                         {"server": "socks5://1.2.3.4:1080", "username": "u", "password": "p"})
        self.assertIsNone(cr.playwright_proxy({"proxy": None}))


class CamoufoxBackendTest(unittest.IsolatedAsyncioTestCase):
    async def test_camoufox_profile_launches_in_process_not_through_attach(self):
        context = SimpleNamespace(pages=["page"])
        launch = mock.AsyncMock(return_value=("pw", context))
        client = mock.Mock()
        client.get_profile = mock.AsyncMock(return_value={"id": "p1", "name": "douyin_a1", "engine": "camoufox"})
        client.attach = mock.AsyncMock()
        client.require_online = mock.AsyncMock()
        cm = FakeCookieManager({"account_id": "a1", "platform": "douyin", "persona_profile_id": "douyin_a1"})
        backend = bb.PersonaBackend()
        with mock.patch.object(backend, "_client", return_value=client), \
                mock.patch("myUtils.cookie_manager.cookie_manager", cm), \
                mock.patch.object(cr, "launch", launch):
            session = await backend.start("a1", headless=True)
        client.attach.assert_not_called()
        launch.assert_awaited_once()
        self.assertEqual(session.extra["engine"], "camoufox")
        self.assertIsNone(session.extra.get("client"))
        self.assertEqual(session.page, "page")


class ToolDiscoveryTest(unittest.TestCase):
    def test_engine_tool_is_registered_for_catalog_and_mcp(self):
        from fastapi_app.services import tool_catalog
        from fastapi_app.agent import mcp_server

        self.assertIsNotNone(tool_catalog.get("account_browser_engine"))
        self.assertIn("account_browser_engine", mcp_server._collect_tools())


if __name__ == "__main__":
    unittest.main()
