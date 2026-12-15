"""微信公众号/服务号多号选择、类型头像、在线复检与微博校验/头像兜底回归测试。"""
import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_new.platforms.wechat_mp import LoginStatus, WechatMPAdapter, account_type_label
from automation_worker.worker import _platform_login_state_for_url
from fastapi_app.api.v1.platforms import weibo_qrcode
from myUtils import fast_cookie_validator as fcv


class _FakeResp:
    def __init__(self, status_code=200, text="", json_data=None, url="", headers=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data
        self.url = url
        self.headers = headers or {}
        self.ok = 200 <= status_code < 400

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


class WechatMpAndWeiboFixTests(unittest.TestCase):
    def test_account_type_label_mapping(self):
        self.assertEqual(account_type_label("service_account"), "微信服务号")
        self.assertEqual(account_type_label("subscription_account"), "微信订阅号")
        self.assertEqual(account_type_label("unknown"), "微信公众号")

    def test_worker_wechat_mp_url_login_state(self):
        self.assertEqual(
            _platform_login_state_for_url("wechat_mp", "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=12345"),
            "logged_in",
        )
        self.assertEqual(
            _platform_login_state_for_url("wechat_mp", "https://mp.weixin.qq.com/"),
            "session_expired",
        )

    def test_fast_validator_wechat_mp_valid_and_expired(self):
        valid_resp = _FakeResp(
            200,
            url="https://mp.weixin.qq.com/cgi-bin/home?t=home/index&lang=zh_CN&token=987654",
        )
        res_ok = fcv._wechat_mp_validation_result(valid_resp, 120)
        self.assertEqual(res_ok["status"], "valid")
        self.assertTrue(res_ok["ok"])

        expired_resp = _FakeResp(200, url="https://mp.weixin.qq.com/")
        res_exp = fcv._wechat_mp_validation_result(expired_resp, 110)
        self.assertEqual(res_exp["status"], "expired")
        self.assertFalse(res_exp["ok"])

    def test_fast_validator_weibo_ok_minus_100_is_expired(self):
        resp = _FakeResp(
            200,
            text='{"ok":-100,"url":"https://passport.weibo.com/sso/signin"}',
            json_data={"ok": -100, "url": "https://passport.weibo.com/sso/signin"},
        )
        res = fcv._weibo_validation_result(resp, 80)
        self.assertEqual(res["status"], "expired")
        self.assertFalse(res["ok"])

    def test_wechat_mp_select_account_sets_needs_interaction(self):
        adapter = WechatMPAdapter()
        page = SimpleNamespace(
            url="https://mp.weixin.qq.com/cgi-bin/bizlogin?action=validate",
            frames=[],
            evaluate=AsyncMock(return_value=True),
            is_closed=lambda: False,
        )
        ctx = SimpleNamespace(cookies=AsyncMock(return_value=[]))
        from app_new.platforms.wechat_mp import _Session

        adapter._sessions["sid-1"] = _Session(deadline=adapter._clock() + 300, resources={"page": page, "context": ctx})
        with patch("app_new.platforms.wechat_mp.risk_control_detected", new=AsyncMock(return_value=False)):
            result = asyncio.run(adapter.poll_status("sid-1"))
        self.assertEqual(result.status, LoginStatus.SCANNED)
        self.assertTrue((result.verification or {}).get("needs_interaction"))
        self.assertEqual((result.verification or {}).get("reason"), "select_account")

    def test_wechat_mp_confirmed_persists_service_account_and_avatar(self):
        stored = []

        class _FakeStore:
            def list_flat_accounts(self):
                return list(stored)

            def add_account(self, platform, data):
                stored.append(
                    {
                        "platform": platform,
                        "account_id": data["id"],
                        "user_id": data["user_id"],
                        "name": data["name"],
                        "avatar": data.get("avatar"),
                        "note": data.get("note"),
                        "status": data.get("status"),
                    }
                )

        adapter = WechatMPAdapter(cookie_store=_FakeStore())
        page = SimpleNamespace(
            url="https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=9999",
            frames=[],
            evaluate=AsyncMock(
                return_value={
                    "original_id": "gh_service_001",
                    "name": "测试服务号",
                    "avatar": "https://mmbiz.qpic.cn/avatar.png",
                    "account_type": "service_account",
                    "backend": True,
                }
            ),
            is_closed=lambda: False,
        )
        ctx = SimpleNamespace(
            cookies=AsyncMock(
                return_value=[{"name": "slave_sid", "value": "tok", "domain": ".mp.weixin.qq.com", "path": "/"}]
            ),
            close=AsyncMock(),
        )
        from app_new.platforms.wechat_mp import _Session

        adapter._sessions["sid-2"] = _Session(deadline=adapter._clock() + 300, resources={"page": page, "context": ctx})
        with patch("app_new.platforms.wechat_mp.risk_control_detected", new=AsyncMock(return_value=False)):
            result = asyncio.run(adapter.poll_status("sid-2"))

        self.assertEqual(result.status, LoginStatus.CONFIRMED)
        self.assertEqual(result.user_info.avatar, "https://mmbiz.qpic.cn/avatar.png")
        self.assertEqual(result.user_info.extra["account_type"], "service_account")
        self.assertEqual(result.user_info.extra["account_type_label"], "微信服务号")
        self.assertEqual(stored[0]["note"], "微信服务号")
        self.assertEqual(stored[0]["avatar"], "https://mmbiz.qpic.cn/avatar.png")

    def test_weibo_fetch_profile_mobile_avatar_fallback(self):
        session = MagicMock()
        session.cookies = [SimpleNamespace(name="XSRF-TOKEN", value="xsrf-123")]
        session.get.return_value = _FakeResp(200, json_data={"ok": -100, "url": "https://passport.weibo.com"})

        mobile_resp = _FakeResp(
            200,
            json_data={
                "ok": 1,
                "data": {
                    "userInfo": {
                        "id": 7852115291,
                        "screen_name": "测试微博",
                        "avatar_hd": "https://tvax1.sinaimg.cn/avatar_hd.jpg",
                    }
                },
            },
        )
        with patch.object(weibo_qrcode.requests, "get", return_value=mobile_resp):
            profile = weibo_qrcode.weibo_fetch_profile(session, known_uid="7852115291")

        self.assertEqual(profile["uid"], "7852115291")
        self.assertEqual(profile["screen_name"], "测试微博")
        self.assertEqual(profile["avatar"], "https://tvax1.sinaimg.cn/avatar_hd.jpg")

    def test_wechat_mp_real_cookie_manager_persist_and_schema(self):
        """使用真实 CookieManager（临时 SQLite）验证 wechat_mp 落盘、Cookie 文件与 AccountResponse 序列化。"""
        import tempfile
        import threading
        from fastapi_app.schemas.account import AccountResponse
        from myUtils.cookie_manager import CookieManager

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            mgr = CookieManager.__new__(CookieManager)
            mgr.db_path = root / "cookie_store.db"
            mgr.cookies_dir = root / "cookiesFile"
            mgr.cookies_dir.mkdir(parents=True, exist_ok=True)
            mgr.frontend_snapshot_path = root / "frontend_accounts_snapshot.json"
            mgr.lock = threading.Lock()
            mgr._ensure_database()

            adapter = WechatMPAdapter(cookie_store=mgr)
            cookies = [{"name": "slave_sid", "value": "dummy_sid", "domain": ".mp.weixin.qq.com", "path": "/"}]
            account_id = asyncio.run(
                adapter._persist(
                    "gh_real_test_001",
                    "测试服务号真实落盘",
                    cookies,
                    avatar="data:image/png;base64,iVBORw0KGgo=",
                    account_type="service_account",
                )
            )
            rows = mgr.list_flat_accounts()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["account_id"], account_id)
            self.assertEqual(row["platform"], "wechat_mp")
            self.assertEqual(row["platform_code"], 11)
            self.assertEqual(row["note"], "微信服务号")
            self.assertTrue((mgr.cookies_dir / row["cookie_file"]).is_file())
            resp = AccountResponse.model_validate(row)
            self.assertEqual(resp.platform, "wechat_mp")
            self.assertEqual(resp.platform_code, 11)


if __name__ == "__main__":
    unittest.main(verbosity=2)
