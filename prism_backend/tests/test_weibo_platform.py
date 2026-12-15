"""WS1：微博（weibo，platform code 10）账号平台测试。

覆盖：平台码/注册表、账号 schema、cookie_manager 提取与落库、登录态校验三态、
浏览器登录成功判定纯函数、资料同步（TikHub mock）。

约束：无需网络、无需真实 TikHub key、无需真实浏览器。

注意：本文件不使用 pytest 的 tmp_path —— 当前运行环境的 DSH 沙箱下
`%TEMP%/pytest-of-*` 不可创建（既有测试同样报 OSError），同时仓库 `tmp/`
的子目录因 ACL 不可删除。因此在 tests/ 下使用固定临时目录，测试前重建、
测试后清理，避免污染仓库。
"""
import asyncio
import contextlib
import json
import shutil
import threading
from pathlib import Path

import pytest
from pydantic import ValidationError

from fastapi_app.api.v1.accounts import router as accounts_router
from fastapi_app.api.v1.auth import browser_login
from fastapi_app.api.v1.auth.schemas import PlatformType
from fastapi_app.schemas.account import AccountBase, AccountCreate
from myUtils import fast_cookie_validator as fcv
from myUtils import fetch_user_info_service as fus
from myUtils.cookie_manager import CODE_TO_PLATFORM, PLATFORM_CODES, CookieManager
from myUtils.login_status_checker import PLATFORM_CREATOR_URLS
from platforms import registry

_TMP_ROOT = Path(__file__).resolve().parent / "_tmp_weibo_platform"


@contextlib.contextmanager
def _temp_root():
    if _TMP_ROOT.exists():
        shutil.rmtree(_TMP_ROOT, ignore_errors=True)
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        yield _TMP_ROOT
    finally:
        shutil.rmtree(_TMP_ROOT, ignore_errors=True)


def _make_cookie_manager(root: Path) -> CookieManager:
    """构造一个指向临时目录的 CookieManager（不触碰真实账号库）。"""
    manager = CookieManager.__new__(CookieManager)
    manager.db_path = root / "cookie_store.db"
    manager.cookies_dir = root / "cookiesFile"
    manager.cookies_dir.mkdir(parents=True, exist_ok=True)
    manager.frontend_snapshot_path = root / "frontend_accounts_snapshot.json"
    manager.lock = threading.Lock()
    manager._ensure_database()
    return manager


# ───────────────────────── 1. 平台码 / 注册表 ─────────────────────────


def test_platform_code_10_and_aliases():
    assert PLATFORM_CODES["weibo"] == 10
    assert CODE_TO_PLATFORM[10] == "weibo"
    # 既有平台映射不变
    assert PLATFORM_CODES["xiaohongshu"] == 1
    assert PLATFORM_CODES["twitter"] == 9

    assert registry.normalize_platform_code("weibo") == 10
    assert registry.normalize_platform_code("wb") == 10
    assert registry.normalize_platform_code("WEIBO") == 10
    assert registry.normalize_platform_code(10) == 10


def test_registry_weibo_meta_has_no_uploader():
    meta = registry.get_platform_meta("weibo")
    assert meta is not None
    assert meta["code"] == 10
    assert meta["name"] == "微博"
    assert meta["login_url"] == "https://weibo.com/login.php"
    assert meta["publish_url"] is None
    assert meta["uploader"] is None

    # 构建注册表时跳过无 uploader 的平台：微博不出现，其它平台不受影响
    uploaders = registry._build_registry()
    assert 10 not in uploaders
    assert set(range(1, 10)).issubset(set(uploaders))
    with pytest.raises(ValueError):
        registry.get_uploader_by_platform_code(10)

    listed = {item["code"]: item for item in registry.list_platforms()}
    assert 10 in listed and listed[10]["name"] == "微博"


# ───────────────────────── 2. 账号 / 登录 schemas ─────────────────────────


def test_account_schemas_accept_platform_code_10():
    created = AccountCreate(
        account_id="weibo-test",
        name="微博测试号",
        platform="weibo",
        platform_code=10,
        cookie={"cookies": []},
    )
    assert created.platform_code == 10
    assert AccountBase(name="微博测试号", platform="weibo", platform_code=10).platform_code == 10
    # 9 仍可用（推特），11 越界
    assert AccountBase(name="x", platform="twitter", platform_code=9).platform_code == 9
    for bad_code in (0, 11):
        with pytest.raises(ValidationError):
            AccountBase(name="x", platform="weibo", platform_code=bad_code)


def test_platform_type_contains_weibo():
    assert PlatformType("weibo") is PlatformType.WEIBO
    assert PlatformType.WEIBO.value == "weibo"
    # 既有成员行为不变
    assert PlatformType("tiktok") is PlatformType.TIKTOK


def test_weibo_qrcode_login_is_rejected_with_browser_hint():
    from fastapi import HTTPException

    from fastapi_app.api.v1.auth.router import generate_qrcode

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(generate_qrcode(platform=PlatformType.WEIBO, account_id="weibo-acct"))
    assert exc_info.value.status_code == 400
    assert "browser" in exc_info.value.detail


# ───────────────────── 3. cookie_manager 提取 / 落库 ─────────────────────


def test_cookie_manager_extracts_weibo_user_info():
    manager = CookieManager.__new__(CookieManager)
    data = {
        "cookies": [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com"}],
        "origins": [],
        "user_info": {"uid": "7788", "name": "微博昵称", "avatar": "https://example.com/a.jpg"},
    }
    assert manager._extract_user_id_from_cookie("weibo", data) == "7788"
    info = manager._extract_user_info_from_cookie("weibo", data)
    assert info == {
        "user_id": "7788",
        "name": "微博昵称",
        "avatar": "https://example.com/a.jpg",
    }

    # 其次从 cookie 项里找 uid / _WEIBO_UID
    assert (
        manager._extract_user_id_from_cookie(
            "weibo", {"cookies": [{"name": "_WEIBO_UID", "value": "9900"}]}
        )
        == "9900"
    )
    assert (
        manager._extract_user_id_from_cookie(
            "weibo", {"cookies": [{"name": "uid", "value": "9901"}]}
        )
        == "9901"
    )

    # 最后返回空：微博无 uid 不允许抛异常
    empty = manager._extract_user_info_from_cookie(
        "weibo", {"cookies": [{"name": "SUB", "value": "x"}], "origins": []}
    )
    assert empty == {"user_id": None, "name": None, "avatar": None}
    assert manager._extract_user_id_from_cookie("weibo", {"cookies": []}) is None


def test_add_account_weibo_persists_cookie_and_db():
    with _temp_root() as root:
        manager = _make_cookie_manager(root)
        cookie = {
            "cookies": [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com", "path": "/"}],
            "origins": [],
            "user_info": {
                "uid": "556677",
                "name": "微博测试号",
                "avatar": "https://example.com/avatar.jpg",
            },
        }
        manager.add_account("weibo", {"account_id": "weibo-001", "cookie": cookie, "note": "测试"})

        rows = manager.list_flat_accounts()
        assert len(rows) == 1
        row = rows[0]
        assert row["account_id"] == "weibo-001"
        assert row["platform"] == "weibo"
        assert row["platform_code"] == 10
        assert row["user_id"] == "556677"
        assert row["name"] == "微博测试号"
        assert row["status"] == "valid"

        cookie_file = root / "cookiesFile" / "weibo_556677.json"
        assert cookie_file.exists()
        saved = json.loads(cookie_file.read_text(encoding="utf-8"))
        assert saved["user_info"]["uid"] == "556677"
        assert any(ck.get("name") == "SUB" for ck in saved["cookies"])

        # 重新读取数据库确认已落库（而非仅内存）
        fetched = manager.get_account_by_id("weibo-001")
        assert fetched is not None
        assert fetched["user_id"] == "556677"
        assert fetched["cookie"]["user_info"]["name"] == "微博测试号"


# ───────────────────── 4. fast_cookie_validator 三态 ─────────────────────


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        if text is None:
            text = json.dumps(payload, ensure_ascii=False) if payload is not None else ""
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("fixture: no json body")
        return self._payload


class _FakeAsyncClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.requests = []
        self.init_kwargs = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return self.response

    async def post(self, url, **kwargs):  # pragma: no cover - 微博只用 GET
        return await self.get(url, **kwargs)


def _run_weibo_validation(monkeypatch, response=None, error=None):
    holder = {}

    def _factory(**kwargs):
        client = _FakeAsyncClient(response=response, error=error)
        client.init_kwargs = kwargs
        holder["client"] = client
        return client

    monkeypatch.setattr(fcv.httpx, "AsyncClient", _factory)
    cookie_data = {"cookies": [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com"}]}
    result = asyncio.run(
        fcv.FastCookieValidator().validate_cookie_fast("weibo", cookie_data=cookie_data)
    )
    return result, holder.get("client")


def test_weibo_validator_platform_map():
    assert fcv.PLATFORM_NAMES[10] == "weibo"
    assert fcv.PLATFORM_CODES["weibo"] == 10
    # 既有平台映射不变
    assert fcv.PLATFORM_NAMES[1] == "xiaohongshu"
    assert fcv.PLATFORM_NAMES[8] == "baijiahao"
    assert "weibo" in fcv.FAST_CHECKS


def test_weibo_valid_state(monkeypatch):
    response = _FakeResponse(
        200,
        {
            "ok": 1,
            "data": {
                "user": {
                    "id": 1234567890,
                    "screen_name": "微博测试号",
                    "avatar_large": "https://example.com/a.jpg",
                }
            },
        },
    )
    result, client = _run_weibo_validation(monkeypatch, response=response)
    assert result["status"] == "valid"
    assert result["ok"] is True
    assert result["user_id"] == "1234567890"
    assert result["name"] == "微博测试号"
    assert result["avatar"] == "https://example.com/a.jpg"
    assert result["http_status"] == 200

    url, kwargs = client.requests[0]
    assert url == "https://weibo.com/ajax/setting/getUserInfo"
    assert kwargs["headers"]["Referer"] == "https://weibo.com/"
    assert "SUB=fixture-sub" in kwargs["headers"]["Cookie"]
    assert client.init_kwargs["timeout"] == 10.0  # 微博 10s 超时


def test_weibo_expired_state(monkeypatch):
    # JSON 登录提示
    result, _ = _run_weibo_validation(
        monkeypatch, response=_FakeResponse(200, {"ok": 0, "message": "请先登录"})
    )
    assert result["status"] == "expired"
    assert result["ok"] is False
    assert result["user_id"] is None

    # 302 跳转
    result, _ = _run_weibo_validation(monkeypatch, response=_FakeResponse(302, None, text=""))
    assert result["status"] == "expired"

    # Sina Visitor System 访客页
    result, _ = _run_weibo_validation(
        monkeypatch,
        response=_FakeResponse(200, None, text="<html><title>Sina Visitor System</title></html>"),
    )
    assert result["status"] == "expired"


def test_weibo_error_state(monkeypatch):
    # 网络异常 → error（不得误判 expired）
    result, _ = _run_weibo_validation(
        monkeypatch, error=fcv.httpx.ConnectError("fixture network down")
    )
    assert result["status"] == "error"
    assert "fixture network down" in result["error"]

    # HTTP 5xx → error
    result, _ = _run_weibo_validation(
        monkeypatch, response=_FakeResponse(500, None, text="server error")
    )
    assert result["status"] == "error"
    assert "500" in result["error"]

    # 200 但 JSON 里没有任何用户信息 → error，不误判 expired
    result, _ = _run_weibo_validation(
        monkeypatch, response=_FakeResponse(200, {"ok": 0, "message": "系统繁忙"})
    )
    assert result["status"] == "error"


# ───────────────────── 5. 浏览器登录判定纯函数 ─────────────────────


def test_weibo_login_done_pure_function():
    cookies = [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com"}]
    assert browser_login._weibo_login_done("https://weibo.com/", cookies) is True
    assert browser_login._weibo_login_done("https://weibo.com/u/1234567890", cookies) is True
    # 明确的登录页 → 未完成
    assert browser_login._weibo_login_done("https://weibo.com/login.php", cookies) is False
    assert browser_login._weibo_login_done("https://passport.weibo.com/sso/signin", cookies) is False
    # 无 SUB / SUB 为空 → 未完成（即使 URL 正常）
    assert browser_login._weibo_login_done("https://weibo.com/", []) is False
    assert (
        browser_login._weibo_login_done(
            "https://weibo.com/", [{"name": "SUB", "value": ""}]
        )
        is False
    )
    # 游客 SUB（_2Ak 开头）→ 未完成（不能误判为已登录）
    assert (
        browser_login._weibo_login_done(
            "https://weibo.com/newlogin?tabtype=weibo&openLoginLayer=0",
            [{"name": "SUB", "value": "_2AkM_guest_visitor_cookie", "domain": ".weibo.com"}],
        )
        is False
    )


def test_weibo_login_done_accepts_newlogin_landing_page():
    """回归：微博登录成功落地页是 /newlogin?...，含 "login" 字样。

    实测 2026-11-13：用户在 17:26:48 已登录成功（SUB 已写入 profile），
    但旧判定要求「URL 不含 login」，导致轮询 10 分钟超时、cookie 不落盘、
    账号不入库。SUB 存在即应判定登录完成。
    """
    cookies = [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com"}]
    landing = (
        "https://weibo.com/newlogin?tabtype=weibo&gid=102803"
        "&openLoginLayer=0&url=https://weibo.com/"
    )
    assert browser_login._weibo_login_done(landing, cookies) is True


def test_weibo_login_done_trusts_sub_when_url_missing():
    """URL 取不到时，以 SUB 为准（上下文 cookies 可用、page.url 可能为空）。"""
    cookies = [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com"}]
    assert browser_login._weibo_login_done("", cookies) is True
    # 也接受 storage_state dict 形态
    assert browser_login._weibo_login_done("https://weibo.com/", {"cookies": cookies}) is True


def test_browser_login_platforms_include_weibo():
    assert "weibo" in browser_login._BROWSER_LOGIN_PLATFORMS
    # 既有平台不变
    assert {"tiktok", "youtube"}.issubset(browser_login._BROWSER_LOGIN_PLATFORMS)


def test_run_login_dispatches_weibo_to_manual_browser_login(monkeypatch):
    captured = {}

    async def _fake_manual(platform, account, cookie_path, headless=False):
        captured["args"] = (platform, account, cookie_path)
        return {"success": True, "platform": platform, "account": account}

    monkeypatch.setattr(browser_login, "_manual_browser_login", _fake_manual)
    result = asyncio.run(browser_login._run_login("weibo", "acct-1", Path("weibo_acct-1.json")))
    assert result["success"] is True
    assert captured["args"] == ("weibo", "acct-1", Path("weibo_acct-1.json"))


def test_merge_weibo_user_info_preserves_storage_state():
    with _temp_root() as root:
        cookie_path = root / "weibo_1234567890.json"
        cookie_path.write_text(
            json.dumps(
                {
                    "cookies": [{"name": "SUB", "value": "fixture-sub", "domain": ".weibo.com"}],
                    "origins": [],
                }
            ),
            encoding="utf-8",
        )
        browser_login._merge_weibo_user_info(
            cookie_path,
            {"uid": "1234567890", "name": "微博昵称", "avatar": "https://example.com/a.jpg"},
        )
        data = json.loads(cookie_path.read_text(encoding="utf-8"))
        assert data["cookies"][0]["name"] == "SUB"
        assert data["origins"] == []
        assert data["user_info"]["uid"] == "1234567890"
        assert data["user_info"]["user_id"] == "1234567890"
        assert data["user_info"]["name"] == "微博昵称"
        assert data["user_info"]["avatar"] == "https://example.com/a.jpg"

        # 合并后的 cookie JSON 能被 cookie_manager 正确提取（登录成功入库链路）
        manager = CookieManager.__new__(CookieManager)
        assert manager._extract_user_id_from_cookie("weibo", data) == "1234567890"


# ───────────────────── 6. 资料同步 / 账号路由 / 状态检查映射 ─────────────────────


def test_fetch_user_info_service_has_weibo_config():
    assert "weibo" in fus.PLATFORM_CONFIGS
    parsed = fus._parse_weibo_profile_payload(
        {"data": {"user": {"id": 42, "screen_name": "昵称", "avatar_large": "https://a/b.jpg"}}}
    )
    assert parsed == {"user_id": "42", "name": "昵称", "avatar": "https://a/b.jpg"}
    assert fus._parse_weibo_profile_payload({"data": {}}) == {}
    # 兼容 TikHub parse_weibo_user_info 的 uid/nickname 键名 与本地 user_id/name 键名
    assert fus._normalize_weibo_profile(
        {"uid": "42", "nickname": "昵称", "avatar": "https://a/b.jpg", "followers": 0}
    ) == {"user_id": "42", "name": "昵称", "avatar": "https://a/b.jpg"}
    assert fus._normalize_weibo_profile({"user_id": 43, "name": "n"}) == {
        "user_id": "43",
        "name": "n",
    }
    assert fus._normalize_weibo_profile(None) == {}


def test_sync_weibo_account_info_skipped_without_tikhub(monkeypatch):
    monkeypatch.setattr("myUtils.tikhub_client.get_tikhub_client", lambda: None)
    with _temp_root() as root:
        cookie_path = root / "weibo_123.json"
        cookie_path.write_text(
            json.dumps({"cookies": [], "user_info": {"uid": "123"}}), encoding="utf-8"
        )
        outcome = asyncio.run(
            fus._sync_weibo_account_info({"account_id": "weibo-a", "user_id": "123"}, cookie_path)
        )
        assert outcome == "skipped"


def test_sync_weibo_account_info_updated_with_tikhub(monkeypatch):
    class _FakeTikHubClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def fetch_weibo_user_info(self, uid):
            return {"data": {"user": {"id": uid, "screen_name": "微博昵称", "avatar_large": "https://a/b.jpg"}}}

        def parse_weibo_user_info(self, payload):
            # 与 WS2 TikHub client 的真实返回键名一致（uid/nickname/avatar）
            return {"uid": "456", "nickname": "微博昵称", "avatar": "https://a/b.jpg", "followers": 0}

    updates = {}

    def _fake_update(account_id, **kwargs):
        updates["account_id"] = account_id
        updates.update(kwargs)
        return True

    monkeypatch.setattr("myUtils.tikhub_client.get_tikhub_client", lambda: _FakeTikHubClient())
    monkeypatch.setattr(fus.cookie_manager, "update_account", _fake_update)

    with _temp_root() as root:
        cookie_path = root / "weibo_456.json"
        cookie_path.write_text(
            json.dumps({"cookies": [], "origins": [], "user_info": {"uid": "456"}}),
            encoding="utf-8",
        )
        outcome = asyncio.run(
            fus._sync_weibo_account_info({"account_id": "weibo-b", "user_id": "456"}, cookie_path)
        )
        assert outcome == "updated"
        assert updates["account_id"] == "weibo-b"
        assert updates["name"] == "微博昵称"
        assert updates["avatar"] == "https://a/b.jpg"
        saved = json.loads(cookie_path.read_text(encoding="utf-8"))
        assert saved["user_info"]["name"] == "微博昵称"
        assert saved["user_info"]["user_id"] == "456"
        assert saved["user_info"]["uid"] == "456"
        assert saved["origins"] == []


def test_fetch_all_user_info_dispatches_weibo_without_failing_batch(monkeypatch):
    with _temp_root() as root:
        cookie_path = root / "weibo_123.json"
        cookie_path.write_text(
            json.dumps({"cookies": [], "user_info": {"uid": "123"}}), encoding="utf-8"
        )
        account = {
            "account_id": "weibo-c",
            "platform": "weibo",
            "user_id": "123",
            "cookie_file": "weibo_123.json",
            "name": "微博测试号",
        }
        monkeypatch.setattr(fus.cookie_manager, "list_flat_accounts", lambda: [account])
        monkeypatch.setattr(fus.cookie_manager, "_resolve_cookie_path", lambda _file: cookie_path)
        monkeypatch.setattr("myUtils.tikhub_client.get_tikhub_client", lambda: None)

        async def _no_sleep(_seconds):
            return None

        monkeypatch.setattr(fus.asyncio, "sleep", _no_sleep)
        stats = asyncio.run(fus.fetch_all_user_info())
        assert stats["total"] == 1
        # 无 TikHub key：微博账号被跳过而不是整批失败
        assert stats["skipped"] == 1
        assert stats["failed"] == 0


def test_weibo_platform_maps_in_routes_and_status_checker():
    assert accounts_router._PLATFORM_PROFILE_URLS["weibo"] == "https://weibo.com/"
    assert PLATFORM_CREATOR_URLS["weibo"] == "https://weibo.com/"
    # 既有映射不变
    assert accounts_router._PLATFORM_PROFILE_URLS["tiktok"].startswith("https://www.tiktok.com")
    assert PLATFORM_CREATOR_URLS["youtube"] == "https://studio.youtube.com"


def test_accounts_router_normalizes_weibo_profile():
    assert accounts_router._normalize_weibo_profile(
        {"uid": "42", "nickname": "昵称", "avatar": "https://a/b.jpg", "followers": 0}
    ) == {"user_id": "42", "name": "昵称", "avatar": "https://a/b.jpg"}
    assert accounts_router._normalize_weibo_profile(
        accounts_router._parse_weibo_profile_payload(
            {"data": {"user": {"id": "43", "screen_name": "微博名"}}}
        )
    ) == {"user_id": "43", "name": "微博名"}


def test_accounts_router_normalizes_weibo_uid_input():
    assert accounts_router._normalize_weibo_uid("1234567890") == "1234567890"
    assert accounts_router._normalize_weibo_uid("https://weibo.com/u/1234567890") == "1234567890"
    assert accounts_router._normalize_weibo_uid(" https://weibo.com/u/1234567890?from=page ") == "1234567890"
    assert accounts_router._normalize_weibo_uid("") == ""
    # 非数字输入原样保留，交由 TikHub 报错而不是静默吞掉
    assert accounts_router._normalize_weibo_uid("someone") == "someone"