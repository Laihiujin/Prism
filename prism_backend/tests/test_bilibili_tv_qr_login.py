"""Bilibili login uses the TV passport QR API and saves a biliup-compatible cookie file."""
import asyncio
import hashlib
import json
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uploader.bilibili_uploader import tv_qr_login as tv

CONFIRMED = {
    "mid": 123, "access_token": "fixture-access", "refresh_token": "fixture-refresh", "expires_in": 15552000,
    "token_info": {"mid": 123, "access_token": "fixture-access", "refresh_token": "fixture-refresh", "expires_in": 15552000},
    "cookie_info": {"cookies": [{"name": "SESSDATA", "value": "fixture-sess"}, {"name": "bili_jct", "value": "fixture-jct"}],
                    "domains": [".bilibili.com"]},
    "sso": ["https://passport.bilibili.com/api/v2/sso"], "platform": "BiliTV",
}


class Response:
    def __init__(self, payload): self.payload = payload
    def raise_for_status(self): pass
    def json(self): return self.payload


# 2026-11-11：旧 TV APPKEY 被 passport 以 -404 拒绝；无 UA 的请求被 412 拦截。
OLD_APPKEY = "4409e2ce8ffefe0e"
NEW_APPKEY = "4409e2ce8ffd12b8"
TV_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 PrismLogin/1.0"


class Client:
    def __init__(self, payloads): self.payloads = list(payloads); self.calls = []
    async def post(self, url, data=None, headers=None):
        self.calls.append((url, data, headers))
        return Response(self.payloads.pop(0))


class TvQrLoginTests(unittest.TestCase):
    def test_sign_matches_md5_of_sorted_query_plus_secret(self):
        signed = tv.sign({"local_id": 0, "ts": "1700000000"})
        query = urllib.parse.urlencode(sorted({k: v for k, v in signed.items() if k != "sign"}.items()))
        self.assertEqual(signed["sign"], hashlib.md5((query + tv.APPSEC).encode()).hexdigest())
        self.assertEqual(tv.APPKEY, NEW_APPKEY)
        self.assertNotEqual(tv.APPKEY, OLD_APPKEY)
        self.assertEqual(signed["appkey"], NEW_APPKEY)
        self.assertNotIn(OLD_APPKEY, signed.values())

    def test_request_auth_code_and_poll_status_mapping(self):
        client = Client([{"code": 0, "data": {"url": "https://example/qr", "auth_code": "abc"}},
                         {"code": 86039, "message": "not scanned"}, {"code": 86090}, {"code": 86038}, {"code": 0, "data": CONFIRMED}])
        url, code = asyncio.run(tv.request_auth_code(client))
        self.assertEqual((url, code), ("https://example/qr", "abc"))
        statuses = [asyncio.run(tv.poll(client, code))[0] for _ in range(4)]
        self.assertEqual(statuses, ["waiting", "scanned", "expired", "confirmed"])
        self.assertTrue(client.calls[0][0].endswith("/qrcode/auth_code"))
        self.assertEqual(client.calls[1][1]["auth_code"], "abc")
        for url, data, headers in client.calls:
            self.assertIn(url, {tv.AUTH_CODE_URL, tv.POLL_URL})
            self.assertEqual(data["appkey"], NEW_APPKEY)
            self.assertNotIn(OLD_APPKEY, data.values())
            self.assertNotIn(OLD_APPKEY, urllib.parse.urlencode(data))
            self.assertEqual(headers, {"User-Agent": TV_USER_AGENT})

    def test_confirmed_payload_has_biliup_cookie_file_shape(self):
        result = tv.to_biliup_cookie_file(CONFIRMED)
        self.assertEqual(set(result), {"cookie_info", "token_info", "sso", "platform"})
        self.assertEqual(result["token_info"]["access_token"], "fixture-access")
        self.assertEqual(result["token_info"]["refresh_token"], "fixture-refresh")
        self.assertEqual(result["cookie_info"]["cookies"][0]["name"], "SESSDATA")

    def test_qr_data_url_is_png(self):
        self.assertTrue(tv.qr_data_url("https://example/qr").startswith("data:image/png;base64,"))

    def test_save_writes_biliup_file_with_tokens(self):
        from fastapi_app.api.v1.auth import router as r
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(r.settings, "COOKIE_FILES_DIR", tmp), \
                patch.object(r, "_ensure_account_persisted"), \
                patch("myUtils.cookie_manager.cookie_manager.add_account"):
            asyncio.run(r._save_bilibili_login({"account_id": "acc"},
                                               {"biliup_login": tv.to_biliup_cookie_file(CONFIRMED), "user_info": {"user_id": "123"}}))
            saved = json.loads((Path(tmp) / "bilibili_123.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["token_info"]["access_token"], "fixture-access")
        self.assertEqual(saved["token_info"]["refresh_token"], "fixture-refresh")
        self.assertEqual(saved["cookie_info"]["cookies"][1]["name"], "bili_jct")
        self.assertEqual(saved["user_info"]["user_id"], "123")


if __name__ == "__main__":
    unittest.main(verbosity=2)
