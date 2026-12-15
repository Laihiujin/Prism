"""微博扫码登录：离线单测（不访问微博、不写真实账号库）。

覆盖：
  * /api/v1/platforms/weibo/qrcode/* 四个接口的挂载与状态流转；
  * Cookie 序列化 → cookie_manager.add_account → weibo_<uid>.json 落盘、账号入库；
  * uid 取不到时的可读报错（不再写临时 pending 文件）；
  * tool_catalog 暴露 login_to_weibo / weibo_qrcode_status / check_account_weibo。
"""
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_app.api.v1.platforms import weibo_qrcode

_BACKEND_ROOT = Path(__file__).resolve().parents[2]

_TEMP_ROOT = _BACKEND_ROOT / '.pytest_tmp'   # prism_backend/.pytest_tmp（仓库 .gitignore 内）
_TEMP_ROOT.mkdir(parents=True, exist_ok=True)


class _Cookie:
    def __init__(self, name, value, domain=".weibo.com", path="/", expires=None, secure=True):
        self.name = name
        self.value = value
        self.domain = domain
        self.path = path
        self.expires = expires
        self.secure = secure

    def has_nonstandard_attr(self, flag):
        return False


class _CookiesJar(list):
    """模拟 requests 的 CookieJar：同名多域 Cookie 时 get() 抛 CookieConflictError。"""

    def get(self, name, default=None, domain=None, path=None):
        hits = [c for c in self if c.name == name]
        if len(hits) > 1:
            from requests.cookies import CookieConflictError
            raise CookieConflictError(f"There are multiple cookies with name, {name!r}")
        if not hits:
            return default
        return hits[0].value


class _DuplicateSubSession:
    """实测形态：SUB 同时存在于 .weibo.com / .weibo.cn / passport.weibo.com。"""

    def __init__(self):
        # 真实 SUB 形如 `_2A25<编码串>`，uid 数字串紧跟其后；三域同名以触发 CookieConflictError
        self.cookies = _CookiesJar([
            _Cookie("SUB", "_2A251795142309Kk9abc", domain=".weibo.com"),
            _Cookie("SUB", "_2A251795142310Kk9abc", domain=".weibo.cn"),
            _Cookie("SUB", "_2A251795142311Kk9abc", domain="passport.weibo.com"),
            _Cookie("SUBP", "0033WrSXqPxfM725", domain=".weibo.com"),
        ])

    def close(self):
        return None


class _FakeSession:
    def __init__(self, cookies=None):
        self.cookies = _CookiesJar(cookies or [])

    def close(self):
        return None


class WeiboQrRoutesTest(unittest.TestCase):
    def setUp(self):
        # 临时目录放在项目 runtime-data/tmp 下：沙箱/权限下面系统 TEMP 常常不可写
        self.root = Path(tempfile.mkdtemp(prefix='weibo-qr-', dir=_TEMP_ROOT))
        self.temp = SimpleNamespace(cleanup=lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.cookies_dir = self.root / "cookiesFile"
        self.cookies_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "db" / "cookie_store.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # 用真实 CookieManager 指向临时目录，避免碰到真实账号库
        from myUtils.cookie_manager import CookieManager

        self.manager = CookieManager(storage_path=self.db_path)
        self.manager.cookies_dir = self.cookies_dir

        patches = [
            patch("myUtils.cookie_manager.cookie_manager", self.manager),
            patch.object(weibo_qrcode, "_RESOLVE_MANAGER", None, create=True),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

        weibo_qrcode._SESSIONS.clear()
        app = FastAPI()
        app.include_router(weibo_qrcode.router, prefix="/api/v1")
        self.client = TestClient(app)

    def tearDown(self):
        weibo_qrcode._SESSIONS.clear()
        self.temp.cleanup()

    def _start(self):
        with patch.object(weibo_qrcode, "_new_http_session", return_value=_FakeSession()), \
                patch.object(weibo_qrcode, "weibo_qr_create", return_value=("QRID1", "https://v2.qr.weibo.cn/x.png")), \
                patch.object(weibo_qrcode, "_image_data_url", return_value="data:image/png;base64,AAAA"):
            response = self.client.post(
                "/api/v1/platforms/weibo/qrcode/start",
                json={"account_id": "account_weibo_test", "note": "测试备注"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["qrid"], "QRID1")
        self.assertEqual(body["expires_in"], weibo_qrcode.QR_TTL_SECONDS)
        self.assertTrue(body["image"].startswith("data:image/png"))
        return body

    def test_confirm_with_alt_ticket_registers_account(self):
        """实测回包：确认时 data 只有裸票据 alt，没有 url；仍须走完入库。"""
        self._start()

        alt_ticket = "ALT-8zoFSP-1795142309-6-877601396-e75cdb8d7e6e2e085ce4f30f92a0-2"
        with patch.object(
            weibo_qrcode, "weibo_qr_check",
            return_value={"retcode": weibo_qrcode.RETCODE_SUCCESS, "msg": "succ", "data": {"alt": alt_ticket}},
        ):
            polled = self.client.get("/api/v1/platforms/weibo/qrcode/poll", params={"qrid": "QRID1"})
        body = polled.json()
        self.assertEqual(body["status"], "confirmed", body)
        # 微博没给回调地址；旧前端要求 redirect 非空才会调 finish，
        # 所以 poll 回一个占位标记（finish 认得并忽略它）。
        self.assertEqual(body.get("redirect"), weibo_qrcode.ALT_SENTINEL)
        self.assertEqual(weibo_qrcode._SESSIONS["QRID1"].alt, alt_ticket)

        session = weibo_qrcode._SESSIONS["QRID1"]
        session.http = _FakeSession([
            _Cookie("SUB", "_2A25zk9abc"),
            _Cookie("SUBP", "0033WrSXqPxfM725"),
        ])

        called = {}
        def fake_exchange_alt(http, alt):
            called["alt"] = alt
            # 实测：alt 兑换一次就带回 uid / nick / 三个 crossDomainUrlList
            return {
                "uid": "1795142309",
                "nick": "显微博",
                "urls": ["https://passport.weibo.com/wbsso/login?ticket=ST-x"],
            }

        with patch.object(weibo_qrcode, "weibo_exchange_alt", side_effect=fake_exchange_alt), \
                patch.object(weibo_qrcode, "weibo_exchange_cookies",
                             side_effect=AssertionError("不该走 redirect 分支")), \
                patch.object(weibo_qrcode, "weibo_fetch_profile", return_value={}):
            finished = self.client.post("/api/v1/platforms/weibo/qrcode/finish", params={"qrid": "QRID1"})

        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual(called.get("alt"), alt_ticket, "finish 必须把 alt 票据交给换取逻辑")
        # uid 来自 alt 兑换，不需要 getUserInfo
        self.assertEqual(finished.json()["account"]["user_id"], "1795142309")

        cookie_file = self.cookies_dir / "weibo_1795142309.json"
        self.assertTrue(cookie_file.is_file())
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute("SELECT account_id, cookie_file, user_id FROM cookie_accounts").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "weibo_1795142309.json")
        self.assertEqual(rows[0][2], "1795142309")

    def test_duplicate_sub_cookies_do_not_break_login(self):
        """实测 bug：SUB 在多个域各一份，cookies.get('SUB') 会抛 CookieConflictError，
        旧实现因此把整条 finish 打挂，还误报成「user_id is required」。"""
        from requests.cookies import CookieConflictError

        session = _DuplicateSubSession()
        with self.assertRaises(CookieConflictError):
            session.cookies.get("SUB")  # 先确认这个模拟真的会抛，否则测试没有意义

        self.assertEqual(weibo_qrcode._first_cookie(session, "SUB"), "_2A251795142309Kk9abc")
        self.assertIn("SUB", weibo_qrcode._cookie_names(session))

        # 兜底路径：从 SUB 解析 uid 时不能因同名多域而抛异常
        import re
        sub = weibo_qrcode._first_cookie(session, "SUB")
        match = re.search(r"_2A25([0-9]{5,})", sub)
        self.assertIsNotNone(match, sub)
        self.assertEqual(match.group(1), "1795142309")

    def test_avatar_is_fetched_with_alt_uid(self):
        """头像只能按 uid 查 profile/info：alt 已给 uid 时必须把它传给取资料那步，
        否则 uid 尚未解析就被跳过，入库账号没有头像。"""
        self._start()
        session = weibo_qrcode._SESSIONS["QRID1"]
        session.alt = "ALT-avatar-test"
        session.status = "confirmed"
        session.http = _FakeSession([_Cookie("SUB", "_2A251795142309Kk9abc")])

        seen = {}

        def fake_exchange_alt(http, alt):
            return {"uid": "7852115291", "nick": "_Siulai", "urls": []}

        def fake_profile(http, known_uid=""):
            seen["known_uid"] = known_uid
            return {"uid": known_uid, "screen_name": "_Siulai",
                    "avatar": "https://tvax1.sinaimg.cn/large/abc.jpg"}

        with patch.object(weibo_qrcode, "weibo_exchange_alt", side_effect=fake_exchange_alt), \
                patch.object(weibo_qrcode, "weibo_fetch_profile", side_effect=fake_profile):
            finished = self.client.post("/api/v1/platforms/weibo/qrcode/finish", params={"qrid": "QRID1"})

        self.assertEqual(finished.status_code, 200, finished.text)
        # 关键：uid 必须传进取资料函数，否则头像查不到
        self.assertEqual(seen.get("known_uid"), "7852115291")
        self.assertEqual(finished.json()["account"].get("avatar"),
                         "https://tvax1.sinaimg.cn/large/abc.jpg")

        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute("SELECT avatar FROM cookie_accounts").fetchall()
        self.assertEqual(rows[0][0], "https://tvax1.sinaimg.cn/large/abc.jpg")

    def test_start_poll_finish_registers_account(self):
        self._start()

        with patch.object(weibo_qrcode, "weibo_qr_check", return_value={"retcode": weibo_qrcode.RETCODE_UNUSED, "msg": "未使用"}):
            polled = self.client.get("/api/v1/platforms/weibo/qrcode/poll", params={"qrid": "QRID1"})
        self.assertEqual(polled.status_code, 200, polled.text)
        self.assertEqual(polled.json()["status"], "pending")

        with patch.object(weibo_qrcode, "weibo_qr_check", return_value={"retcode": weibo_qrcode.RETCODE_SCANNED, "msg": "已扫描"}):
            polled = self.client.get("/api/v1/platforms/weibo/qrcode/poll", params={"qrid": "QRID1"})
        self.assertEqual(polled.json()["status"], "scanned")

        confirmed_payload = {
            "retcode": weibo_qrcode.RETCODE_SUCCESS,
            "msg": "确认",
            "data": {"url": "https://passport.weibo.com/sso/signin?entry=miniblog&code=ABC"},
        }
        with patch.object(weibo_qrcode, "weibo_qr_check", return_value=confirmed_payload):
            polled = self.client.get("/api/v1/platforms/weibo/qrcode/poll", params={"qrid": "QRID1"})
        body = polled.json()
        self.assertEqual(body["status"], "confirmed")
        self.assertIn("code=ABC", body["redirect"])

        session = weibo_qrcode._SESSIONS["QRID1"]
        session.http = _FakeSession([
            _Cookie("SUB", "_2A25zk9abc"),
            _Cookie("SUBP", "0033WrSXqPxfM725"),
            _Cookie("irrelevant", "x", domain="example.com"),
        ])
        with patch.object(weibo_qrcode, "weibo_exchange_cookies", return_value=None), \
                patch.object(weibo_qrcode, "weibo_fetch_profile",
                             return_value={"uid": "1234567890", "screen_name": "微博测试号", "avatar": "https://tvax1/a.jpg"}):
            finished = self.client.post(
                "/api/v1/platforms/weibo/qrcode/finish",
                params={"qrid": "QRID1", "redirect": body["redirect"]},
            )
        self.assertEqual(finished.status_code, 200, finished.text)
        result = finished.json()
        self.assertTrue(result["success"])
        self.assertEqual(result["account"]["user_id"], "1234567890")

        cookie_file = self.cookies_dir / "weibo_1234567890.json"
        self.assertTrue(cookie_file.is_file())
        payload = json.loads(cookie_file.read_text(encoding="utf-8"))
        names = {cookie["name"] for cookie in payload["cookies"]}
        self.assertEqual(names, {"SUB", "SUBP"})

        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT account_id, platform, name, cookie_file, user_id FROM cookie_accounts"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:2], ("account_weibo_test", "weibo"))
        self.assertEqual(rows[0][3], "weibo_1234567890.json")
        self.assertEqual(rows[0][4], "1234567890")

        # 重复 finish 幂等
        again = self.client.post("/api/v1/platforms/weibo/qrcode/finish", params={"qrid": "QRID1"})
        self.assertTrue(again.json()["success"])

    def test_finish_without_uid_is_rejected(self):
        self._start()
        session = weibo_qrcode._SESSIONS["QRID1"]
        session.redirect = "https://passport.weibo.com/sso/signin?code=X"
        session.http = _FakeSession([_Cookie("SUB", "_2A25zk9abc")])
        with patch.object(weibo_qrcode, "weibo_exchange_cookies", return_value=None), \
                patch.object(weibo_qrcode, "weibo_fetch_profile", return_value={}):
            finished = self.client.post("/api/v1/platforms/weibo/qrcode/finish", params={"qrid": "QRID1"})
        self.assertEqual(finished.status_code, 502)
        # 报错要明确指出「取不到 uid」并给出可执行动作，不能是含糊的 user_id is required
        detail = finished.json()["detail"]
        self.assertIn("uid", detail)
        self.assertIn("编辑", detail)
        # 不留临时 cookie 文件
        self.assertEqual(sorted(p.name for p in self.cookies_dir.glob("*.json")), [])

    def test_unknown_qrid_and_delete(self):
        missing = self.client.get("/api/v1/platforms/weibo/qrcode/poll", params={"qrid": "NOPE"})
        self.assertEqual(missing.status_code, 404)

        self._start()
        closed = self.client.delete("/api/v1/platforms/weibo/qrcode/QRID1")
        self.assertTrue(closed.json()["success"])
        self.assertNotIn("QRID1", weibo_qrcode._SESSIONS)


class WeiboToolCatalogTest(unittest.TestCase):
    def test_tools_registered(self):
        from fastapi_app.services.tool_catalog import TOOLS

        for name in ("login_to_weibo", "weibo_qrcode_status", "check_account_weibo"):
            self.assertIn(name, TOOLS)
            self.assertTrue(TOOLS[name].parameters.get("type") == "object")


if __name__ == "__main__":
    unittest.main()
