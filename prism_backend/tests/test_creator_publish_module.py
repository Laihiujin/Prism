import ast
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Literal
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi import HTTPException, Query
from fastapi_app.services.creator_publish_targets import creator_publish_url

class CreatorPublishTests(unittest.IsolatedAsyncioTestCase):
    async def run_route(self, platform="bilibili", view="publish", fail=False):
        source = (ROOT / "fastapi_app/api/v1/accounts/router.py").read_text(encoding="utf8")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.AsyncFunctionDef) and n.name == "open_creator_center")
        node.decorator_list = []
        worker = types.ModuleType("automation_worker.client")
        client = types.SimpleNamespace(open_creator_center=AsyncMock(side_effect=RuntimeError("fixture failure") if fail else None, return_value={"session_id": "fixture", "url": creator_publish_url(platform) if platform in ("bilibili", "douyin") else "home"}))
        worker.get_worker_client = lambda: client
        with tempfile.TemporaryDirectory() as tmp:
            cookie = Path(tmp) / "own.json"
            cookie.write_text(json.dumps({"cookies": [{"name": "fixture", "value": "own-account", "domain": ".bilibili.com"}], "origins": []}))
            manager = types.SimpleNamespace(get_account_by_id=lambda aid: {"account_id": aid, "platform": platform, "cookie_file": str(cookie)})
            fallback = AsyncMock()
            ns = {"Literal": Literal, "Query": Query, "cookie_manager": manager, "NotFoundException": type("NotFound", (Exception,), {}), "BadRequestException": type("BadRequest", (Exception,), {}), "resolve_cookie_file": lambda x: x, "Path": Path, "json": json, "Response": lambda **kw: kw, "HTTPException": HTTPException, "logger": types.SimpleNamespace(error=lambda *a: None, warning=lambda *a: None), "_open_bilibili_creator_center_with_biliup": fallback}
            exec(compile(ast.Module(body=[node], type_ignores=[]), "<creator-route>", "exec"), ns)
            with patch.dict(sys.modules, {"automation_worker.client": worker}):
                try:
                    result = await ns["open_creator_center"]("selected-account", view=view)
                except HTTPException as exc:
                    result = {"status": exc.status_code}
            return result, client, fallback

    async def test_bilibili_native_form_uses_selected_identity(self):
        result, client, _ = await self.run_route()
        self.assertTrue(result["success"])
        kw = client.open_creator_center.call_args.kwargs
        self.assertEqual(kw["url"], "https://member.bilibili.com/platform/upload/video/frame")
        self.assertEqual(kw["account_id"], "selected-account")
        self.assertEqual(kw["storage_state"]["cookies"][0]["value"], "own-account")
        self.assertTrue(kw["apply_fingerprint"])

    async def test_douyin_native_form(self):
        _, client, _ = await self.run_route(platform="douyin")
        self.assertEqual(client.open_creator_center.call_args.kwargs["url"], creator_publish_url("douyin"))

    async def test_default_home_preserved(self):
        _, client, _ = await self.run_route(view="home")
        self.assertIsNone(client.open_creator_center.call_args.kwargs["url"])

    async def test_unsupported_platform_does_not_open_browser(self):
        result, client, _ = await self.run_route(platform="xiaohongshu")
        self.assertEqual(result["status"], 400)
        client.open_creator_center.assert_not_called()

    async def test_native_failure_does_not_relogin_or_submit(self):
        result, _, fallback = await self.run_route(fail=True)
        self.assertEqual(result["status"], 500)
        fallback.assert_not_called()

    async def test_tool_discovery_and_execution_share_route(self):
        from fastapi_app.services import tool_catalog
        spec = tool_catalog.get("open_creator_publish_page")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.parameters["required"], ["account_id"])
        with patch("fastapi_app.services.creator_publish_targets.open_creator_publish_page", new=AsyncMock(return_value={"success": True, "data": {"session_id": "fixture"}})) as handler:
            result = await spec.handler(account_id="selected-account")
        handler.assert_awaited_once_with("selected-account")
        self.assertTrue(result["success"])

if __name__ == "__main__":
    unittest.main()
