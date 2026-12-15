import asyncio
from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "douyin_tiktok_api"))
from fastapi import FastAPI
from fastapi.testclient import TestClient
from douyin_tiktok_api import __version__, UPSTREAM_COMMIT
from douyin_tiktok_api.app.main import app as vendor_app
from crawlers.douyin.web import web_crawler


class VendorTests(unittest.TestCase):
    def test_v4_and_v5_sources_are_retained_separately(self):
        import tomllib
        root = BACKEND.parent
        v5 = root / "tools/douyin-tiktok-api-v5"
        manifest = json.loads((root / "tools/douyin-tiktok-api-v5.PRISM.json").read_text())
        project = tomllib.loads((v5 / "pyproject.toml").read_text())
        self.assertEqual(project["project"]["version"], manifest["version"])
        self.assertEqual(manifest["line"], "v5")
        self.assertEqual(manifest["commit"], "5aa03528d2e974a0de23faf86597b5af3420df55")
        for name in ("src/dtk/__init__.py", "web/package.json", "uv.lock", "docker/compose.yml", "LICENSE", "NOTICE"):
            self.assertTrue((v5 / name).is_file(), name)
        self.assertNotEqual(v5.resolve(), (BACKEND / "douyin_tiktok_api").resolve())
        self.assertTrue((BACKEND / "douyin_tiktok_api/app/main.py").is_file())
        self.assertFalse((v5 / ".env").exists())

    def test_version_and_upstream_pin(self):
        manifest = json.loads((BACKEND / "douyin_tiktok_api/UPSTREAM.json").read_text())
        self.assertEqual(manifest["commit"], UPSTREAM_COMMIT)
        self.assertEqual(UPSTREAM_COMMIT, "5be483808f3d23fda6ae1d204aa857854a174cb9")
        self.assertEqual(manifest["line"], "v4")
        self.assertEqual(manifest["integration_version"], __version__)
        self.assertEqual(len(manifest["upstream_python_sha256"]["crawlers/hybrid/hybrid_crawler.py"]), 64)

    def test_mounted_docs_and_openapi(self):
        host = FastAPI()
        host.mount("/api/v1/douyin-tiktok", vendor_app)
        with TestClient(host) as client:
            response = client.get("/api/v1/douyin-tiktok/openapi.json")
            self.assertEqual(response.status_code, 200)
            schema = response.json()
            self.assertEqual(schema["info"]["version"], __version__)
            for path in ("/api/download", "/api/hybrid/update_cookie", "/api/douyin/web/fetch_one_video", "/api/tiktok/web/fetch_one_video", "/api/bilibili/web/fetch_one_video"):
                self.assertIn(path, schema["paths"])
            examples = schema["paths"]["/api/douyin/web/fetch_one_video"]["get"]["parameters"][0]["examples"]
            self.assertIn("value", examples["example"])
            self.assertEqual(client.get("/api/v1/douyin-tiktok/docs").status_code, 200)

    def test_cookie_update_is_persisted_without_leaking_or_overriding_accounts(self):
        async def run():
            with tempfile.TemporaryDirectory() as tmp:
                config = copy.deepcopy(web_crawler.config)
                output = io.StringIO()
                with patch.object(web_crawler, "config", config), patch.object(web_crawler, "path", tmp), redirect_stdout(output):
                    shared, account = web_crawler.DouyinWebCrawler(), web_crawler.DouyinWebCrawler()
                    await account.set_account_cookie("sessionid=fixture-account")
                    await shared.update_cookie("sessionid=fixture-updated")
                    self.assertEqual((await shared.get_douyin_headers())["headers"]["Cookie"], "sessionid=fixture-updated")
                    self.assertEqual((await account.get_douyin_headers())["headers"]["Cookie"], "sessionid=fixture-account")
                    import yaml
                    saved = yaml.safe_load((Path(tmp) / "config.yaml").read_text())
                    self.assertEqual(saved["TokenManager"]["douyin"]["headers"]["Cookie"], "sessionid=fixture-updated")
                    self.assertEqual(output.getvalue(), "")
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
