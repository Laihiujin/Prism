"""The dedicated Feishu chat gateway exposes only safe toolsets and starts in the project root."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "prism_backend"))
from fastapi_app.services import feishu_project as f

DANGEROUS = {"code_execution", "browser", "computer_use", "cronjob", "delegation", "file"}
PROJECT_CONFIG = """model: fixture-model
approvals:
  mode: 'off'
  destructive_slash_confirm: false
  mcp_reload_confirm: false
agent:
  max_turns: 20
  disabled_toolsets: [video_gen]
mcp_servers:
  prism:
    command: fixture-python
    args: [-m, prism_mcp]
    env:
      PYTHONPATH: fixture-backend
"""


class FeishuGatewayLockdownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.env_file = base / "feishu" / ".env"
        self.env_file.parent.mkdir()
        self.env_file.write_text("PRISM_FEISHU_APP_ID=fixture_dedicated_app\nPRISM_FEISHU_APP_SECRET=fixture_secret\n"
                                 "PRISM_FEISHU_RECIPIENT_OPEN_ID=ou_fixture\n", encoding="utf-8")
        self.project = base / "project-hermes"
        self.project.mkdir()
        (self.project / "config.yaml").write_text(PROJECT_CONFIG, encoding="utf-8")
        for p in (patch.object(f, "config_path", return_value=self.env_file), patch.dict(os.environ, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def gateway_config(self):
        from fastapi_app.agent import hermes_config as hc
        with patch.object(hc, "get_hermes_home_path", return_value=self.project), \
                patch.object(hc, "get_hermes_source_path", return_value=Path(self.tmp.name) / "source"), \
                patch.object(hc, "get_hermes_python_path", return_value=Path(sys.executable)), \
                patch.object(hc, "get_hermes_dependency_store_path", return_value=Path(self.tmp.name) / "deps"):
            _command, _env, home = f.prepare_gateway()
        return yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))

    def test_no_per_command_confirmation(self):
        approvals = self.gateway_config()["approvals"]
        self.assertEqual(approvals["mode"], "off")
        self.assertFalse(approvals["destructive_slash_confirm"])
        self.assertFalse(approvals["mcp_reload_confirm"])

    def test_terminal_starts_in_project_root(self):
        terminal = self.gateway_config()["terminal"]
        self.assertEqual(terminal["backend"], "local")
        self.assertEqual(terminal["cwd"], str(f.ROOT))

    def test_feishu_toolsets_exclude_dangerous_and_keep_prism_mcp(self):
        config = self.gateway_config()
        feishu = set(config["platform_toolsets"]["feishu"])
        self.assertFalse(feishu & DANGEROUS)
        self.assertIn("prism", feishu)
        self.assertIn("skills", feishu)
        self.assertIn("terminal", feishu)  # owner runs `prism tool invoke` from Feishu
        self.assertNotIn("terminal", set(config["agent"]["disabled_toolsets"]))
        disabled = set(config["agent"]["disabled_toolsets"])
        self.assertTrue(DANGEROUS <= disabled)
        self.assertIn("video_gen", disabled)  # existing project suppression is kept
        self.assertEqual(config["agent"]["max_turns"], f.FEISHU_GATEWAY_MAX_TURNS)  # raised from the shared 20

    def test_prism_mcp_child_uses_utf8_stdio(self):
        env = self.gateway_config()["mcp_servers"]["prism"]["env"]
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(env["PYTHONPATH"], "fixture-backend")

    def test_terminal_finds_prism_python_first(self):
        from fastapi_app.agent import hermes_config as hc
        with patch.object(hc, "get_hermes_home_path", return_value=self.project), \
                patch.object(hc, "get_hermes_source_path", return_value=Path(self.tmp.name) / "source"), \
                patch.object(hc, "get_hermes_python_path", return_value=Path(sys.executable)), \
                patch.object(hc, "get_hermes_dependency_store_path", return_value=Path(self.tmp.name) / "deps"):
            _command, env, _home = f.prepare_gateway()
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(f.ROOT / "prismenv"))

    def test_feishu_replies_are_final_answer_only_and_concise(self):
        feishu = self.gateway_config()["display"]["platforms"]["feishu"]
        self.assertEqual(feishu["tool_progress"], "off")
        self.assertFalse(feishu["interim_assistant_messages"])
        soul = (self.env_file.parent / "hermes-home" / "SOUL.md").read_text(encoding="utf-8")
        self.assertIn("简短", soul)
        self.assertIn("直接执行", soul)
        self.assertIn("do not guess OTPs", soul)
        self.assertIn("PRISM_PUBLISH_GUARD_BEGIN", soul)
        self.assertIn("prism-publish-workflow", soul)
        self.assertIn("4:3 `cover_landscape`", soul)
        self.assertIn("Chromium 走 Patchright、Firefox 走 Playwright", soul)

    def test_vision_enabled_and_media_limited_to_feishu_media_dir(self):
        config = self.gateway_config()
        self.assertIn("vision", set(config["platform_toolsets"]["feishu"]))
        self.assertEqual(config["gateway"]["media_delivery_allow_dirs"], [str(self.env_file.parent / "media")])

    def test_soul_covers_real_account_checks_and_qr_flow(self):
        self.gateway_config()
        soul = (self.env_file.parent / "hermes-home" / "SOUL.md").read_text(encoding="utf-8")
        self.assertIn("check_account_", soul)
        self.assertIn("prism_login_qrcode_image", soul)
        self.assertIn("MEDIA:", soul)

    def test_login_qrcode_image_saves_png_and_returns_media_tag(self):
        import asyncio
        import base64
        png = base64.b64encode(b"\x89PNG\r\n\x1a\nfixture").decode()

        class Response:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return {"success": True, "qr_id": "fixture-session", "qr_image": "data:image/png;base64," + png, "expires_in": 300}

        class Client:
            def __init__(self, *a, **k): self.calls = []
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def post(self, url, params=None):
                Client.seen = (url, params)
                return Response()

        with patch("httpx.AsyncClient", Client):
            result = asyncio.run(f.prism_login_qrcode_image("channels", "channels_main"))
        self.assertTrue(result["success"])
        self.assertEqual(Client.seen[1], {"platform": "tencent", "account_id": "channels_main"})
        path = Path(result["image_path"])
        self.assertEqual(path.parent, self.env_file.parent / "media")
        self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))
        self.assertEqual(result["media"], f"MEDIA:{path}")
        self.assertEqual(result["session_id"], "fixture-session")

    def test_tools_eager_bigger_budget_and_no_status_chatter(self):
        config = self.gateway_config()
        self.assertEqual(config["tools"]["tool_search"]["enabled"], "off")
        self.assertEqual(config["agent"]["max_turns"], f.FEISHU_GATEWAY_MAX_TURNS)
        feishu = config["display"]["platforms"]["feishu"]
        self.assertFalse(feishu["long_running_notifications"])
        self.assertTrue(feishu["suppress_warning_notifications"])
        soul = (self.env_file.parent / "hermes-home" / "SOUL.md").read_text(encoding="utf-8")
        for name in ("prism_import_material", "prism_set_material_cover", "prism_update_material_note",
                     "prism_update_account_note", "不要先列账号"):
            self.assertIn(name, soul)

    def test_import_material_posts_file_to_upload_save(self):
        import asyncio
        video = Path(self.tmp.name) / "clip.mp4"
        video.write_bytes(b"fixture-video")

        class Response:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return {"success": True, "data": {"id": 42, "filename": "clip.mp4", "size_mb": 0.0}}

        class Client:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def post(self, url, data=None, files=None):
                Client.seen = (url, data, files["file"][0])
                return Response()

        with patch("httpx.AsyncClient", Client):
            result = asyncio.run(f.prism_import_material(str(video), note="fixture note"))
        self.assertEqual(result["file_id"], 42)
        self.assertTrue(Client.seen[0].endswith("/files/upload-save"))
        self.assertEqual(Client.seen[1], {"note": "fixture note"})
        self.assertEqual(Client.seen[2], "clip.mp4")

    def test_import_material_rejects_missing_file(self):
        import asyncio
        with self.assertRaises(ValueError):
            asyncio.run(f.prism_import_material(str(Path(self.tmp.name) / "missing.mp4")))

    def test_browser_opening_prism_tools_hidden_from_feishu(self):
        config = self.gateway_config()
        excluded = set(config["mcp_servers"]["prism"]["tools"]["exclude"])
        for name in ("login_to_channels", "login_to_bilibili", "start_login_qrcode", "open_creator_publish_page",
                     "set_browser_headless"):
            self.assertIn(name, excluded)
        self.assertNotIn("prism_login_qrcode_image", excluded)
        soul = (self.env_file.parent / "hermes-home" / "SOUL.md").read_text(encoding="utf-8")
        self.assertIn("headless=false", soul)

    def test_shared_project_config_is_not_modified(self):
        self.gateway_config()
        shared = yaml.safe_load((self.project / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(shared["approvals"]["mode"], "off")
        self.assertNotIn("platform_toolsets", shared)
        self.assertNotIn("terminal", shared)


if __name__ == "__main__":
    unittest.main(verbosity=2)
