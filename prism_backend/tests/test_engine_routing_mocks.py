"""Mock-only coverage for browser routing that landed after the pinning tests.

No live browser, no platform login, no publish. Playwright, HTTP, and session
close are fakes. These tests do not read back a platform page.

Covered commits on main:
- 11fb29f chromium skips fingerprint/stealth init_script; firefox still injects
- 7399603 login QR forces headless chromium via engine_override; Bilibili QR
  stays on the TV HTTP API; publish/factory without that override keeps the
  platform Firefox preference and does not launch the other engine
- ed0411a creator_center preference defaults to Firefox, fails closed, and a
  switch closes creator-center sessions
"""
import asyncio
import importlib
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import browser_provider_registry as registry
from tools import project_browsers

HIBBIKI = "hibbiki-chromium-win64"
FINGERPRINT = "fingerprint-chromium"
FIREFOX = "patchright-firefox"
HIBBIKI_ID = f"{HIBBIKI}@v155.0.8059.40-r1697595"
FIREFOX_ID = f"{FIREFOX}@firefox-1511"
_PLATFORM_ENV = [f"PRISM_PLATFORM_BROWSER_{p.upper()}" for p in project_browsers._PLATFORM_KEYS] + [
    "PRISM_PLATFORM_BROWSER_TENCENT", "PRISM_PLATFORM_BROWSER_PREFERENCES", "PRISM_RUNTIME_SETTINGS_PATH",
]
_LOGIN_QR = (
    ("app_new.platforms.douyin", "DouyinAdapter", "douyin"),
    ("app_new.platforms.kuaishou", "KuaishouAdapter", "kuaishou"),
    ("app_new.platforms.tencent", "TencentAdapter", "tencent"),
    ("app_new.platforms.xiaohongshu", "XiaohongshuAdapter", "xiaohongshu"),
)


def _started(opts):
    """实际启动的是哪个组件。

    容器里以 root 跑，`prepare_chromium_launch` 会把组件路径换成 setpriv 包装
    脚本，所以不能直接比 `executable_path` 字符串；用 `launched_component`
    还原成组件再看。开发机（非 root）下它是原样返回，两种环境断言一致。
    """
    from myUtils.launch_sandbox import launched_component

    return launched_component(opts.get("executable_path"))


def _entry(provider, version, executable, name, kind):
    return {"id": f"{provider}@{version}", "provider": provider, "version": version,
            "name": name, "kind": kind, "executablePath": executable}


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    installed = [
        _entry(HIBBIKI, "v155.0.8059.40-r1697595", str(tmp_path / "hibbiki" / "chrome.exe"), "Hibbiki", "chromium"),
        _entry(FINGERPRINT, "150.0.7871.186", str(tmp_path / "fp" / "chrome.exe"), "Fingerprint", "chromium"),
        _entry(FIREFOX, "firefox-1511", str(tmp_path / "ff" / "firefox.exe"), "Patchright Firefox", "firefox"),
    ]
    active = {"provider": HIBBIKI, "kind": "chromium", "executablePath": installed[0]["executablePath"]}
    monkeypatch.setattr(project_browsers, "installed_browsers",
                        lambda kind=None: [i for i in installed if not kind or i["kind"] == kind])
    monkeypatch.setattr(project_browsers, "active_state", lambda: dict(active))
    monkeypatch.setattr(project_browsers, "default_executable",
                        lambda kind: next((i for i in installed if i["kind"] == kind), None))
    monkeypatch.setattr(project_browsers, "is_project_executable",
                        lambda path: any(str(path) == i["executablePath"] for i in installed))
    monkeypatch.setattr(registry, "runtime_data_root", lambda: tmp_path)
    monkeypatch.setattr(registry, "browsers_root", lambda: tmp_path / "components" / "browsers")
    for name in _PLATFORM_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("myUtils.persona_publish_browser.persona_account_for_publish", lambda: None)
    monkeypatch.setattr("platforms.publish_verification.attach_browser", lambda browser: browser)
    monkeypatch.setattr("platforms.publish_verification.attach_context", lambda context: context)
    return {"prefs": tmp_path / "platform-browser-preferences.json",
            "installed": {item["id"]: item for item in installed}, "root": tmp_path}


def _write(sandbox, payload):
    sandbox["prefs"].write_text(json.dumps(payload), encoding="utf-8")


def _exe(sandbox, component_id):
    return sandbox["installed"][component_id]["executablePath"]


class _Context:
    def __init__(self):
        self.scripts = []
        self.opts = None

    async def add_init_script(self, script=None, path=None):
        self.scripts.append(script if script is not None else path)


class _Browser:
    async def new_context(self, **opts):
        context = _Context()
        context.opts = opts
        return context


class _Engine:
    def __init__(self, name, calls, fail=False):
        self.name, self.calls, self.fail = name, calls, fail
        self.executable_path = f"/nonexistent/{name}"

    async def launch(self, **opts):
        self.calls.append((self.name, opts))
        if self.fail:
            raise RuntimeError("Target closed")
        return _Browser()


class _Playwright:
    def __init__(self, fail=()):
        self.calls = []
        self.chromium = _Engine("chromium", self.calls, "chromium" in fail)
        self.firefox = _Engine("firefox", self.calls, "firefox" in fail)


class _Fingerprints:
    def __init__(self):
        self.init_calls = 0

    def get_or_create_fingerprint(self, **_kwargs):
        return {"user_agent": "fp-ua", "id": "fp"}

    def apply_to_context(self, fingerprint, context_options):
        context_options["user_agent"] = fingerprint["user_agent"]
        return context_options

    def get_init_script(self, _fingerprint):
        self.init_calls += 1
        return "FINGERPRINT_INIT"


def _install_account(monkeypatch, user_id="user-1"):
    module = sys.modules.get("myUtils.cookie_manager")
    if module is None:
        module = types.ModuleType("myUtils.cookie_manager")
        monkeypatch.setitem(sys.modules, "myUtils.cookie_manager", module)
    monkeypatch.setattr(module, "cookie_manager", types.SimpleNamespace(
        get_account_by_id=lambda account_id: {"user_id": user_id, "account_id": account_id},
        get_account_binding=lambda account_id: {
            "platform": "douyin", "browser_backend": "patchright", "account_id": account_id,
        },
    ), raising=False)


def _install_fingerprints(monkeypatch):
    manager = _Fingerprints()
    module = types.ModuleType("myUtils.device_fingerprint")
    module.device_fingerprint_manager = manager
    monkeypatch.setitem(sys.modules, "myUtils.device_fingerprint", module)
    return manager


def _prepare_factory(monkeypatch, *, fingerprint=False):
    import myUtils.automation_context_factory as factory
    policy = {
        "apply_fingerprint": fingerprint,
        "apply_stealth": fingerprint,
        "use_persistent_profile": False,
        "proxy": None,
    }
    monkeypatch.setattr(factory, "get_fingerprint_policy", lambda *_args, **_kwargs: dict(policy))
    monkeypatch.setattr(factory, "resolve_proxy", lambda _policy: None)
    if fingerprint:
        async def stealth(context):
            await context.add_init_script("STEALTH_INIT")
            return context
        monkeypatch.setattr(factory, "set_init_script", stealth)
    return factory


def _open(factory, playwright, **kwargs):
    return asyncio.run(factory.create_context_with_policy(
        playwright, platform="douyin", account_id="acc-route-1", headless=True, **kwargs,
    ))


def test_chromium_engine_skips_fingerprint_and_stealth_init_scripts(sandbox, monkeypatch):
    factory = _prepare_factory(monkeypatch, fingerprint=True)
    manager = _install_fingerprints(monkeypatch)
    _install_account(monkeypatch)
    _write(sandbox, {"douyin": "chromium"})
    _browser, context, fingerprint, _policy = _open(factory, _Playwright())
    assert fingerprint["user_agent"] == "fp-ua"
    assert context.opts["user_agent"] == "fp-ua"
    assert context.scripts == []
    assert manager.init_calls == 0


def test_firefox_still_injects_fingerprint_and_stealth_init_scripts(sandbox, monkeypatch):
    factory = _prepare_factory(monkeypatch, fingerprint=True)
    manager = _install_fingerprints(monkeypatch)
    _install_account(monkeypatch)
    _write(sandbox, {"douyin": "firefox"})
    playwright = _Playwright()
    _browser, context, _fingerprint, _policy = _open(factory, playwright)
    assert [name for name, _opts in playwright.calls] == ["firefox"]
    assert _started(playwright.calls[0][1]) == _exe(sandbox, FIREFOX_ID)
    assert context.opts["user_agent"] == "fp-ua"
    assert context.scripts == ["FINGERPRINT_INIT", "STEALTH_INIT"]
    assert manager.init_calls == 1


def test_login_chromium_override_skips_init_scripts_even_when_platform_is_firefox(sandbox, monkeypatch):
    factory = _prepare_factory(monkeypatch, fingerprint=True)
    manager = _install_fingerprints(monkeypatch)
    _install_account(monkeypatch)
    _write(sandbox, {"douyin": f"browser:{FIREFOX_ID}"})
    playwright = _Playwright()
    _browser, context, _fingerprint, _policy = _open(factory, playwright, engine_override="chromium")
    assert [name for name, _opts in playwright.calls] == ["chromium"]
    assert playwright.calls[0][1]["headless"] is True
    assert _started(playwright.calls[0][1]) == _exe(sandbox, HIBBIKI_ID)
    assert context.scripts == []
    assert manager.init_calls == 0


def test_login_override_does_not_fall_back_to_pinned_firefox_when_chromium_is_missing(sandbox, monkeypatch):
    factory = _prepare_factory(monkeypatch)
    _write(sandbox, {"douyin": f"browser:{FIREFOX_ID}"})
    monkeypatch.setattr(project_browsers, "default_executable",
                        lambda kind: sandbox["installed"][FIREFOX_ID] if kind == "firefox" else None)
    playwright = _Playwright()
    with pytest.raises(factory.BrowserReadinessError) as raised:
        asyncio.run(factory.create_context_with_policy(
            playwright, platform="douyin", account_id=None, headless=True, engine_override="chromium"))
    assert raised.value.details["browser"] == "chromium"
    assert playwright.calls == []


def test_factory_firefox_preference_does_not_launch_chromium_when_firefox_fails(sandbox, monkeypatch):
    factory = _prepare_factory(monkeypatch)
    _write(sandbox, {"douyin": "firefox"})
    playwright = _Playwright(fail=("firefox",))
    with pytest.raises(RuntimeError, match="Target closed"):
        asyncio.run(factory.create_context_with_policy(
            playwright, platform="douyin", account_id=None, headless=True))
    assert [name for name, _opts in playwright.calls] == ["firefox"]


def test_publish_launcher_keeps_firefox_preference_without_engine_override(sandbox):
    """Publish uses launch_optional_browser, which has no login engine_override.

    Fail-closed when that Firefox launch fails is already covered by
    test_platform_browser_pinning.py::test_pinned_firefox_failure_does_not_fall_back_to_chromium.
    """
    from myUtils.browser_context import launch_optional_browser

    _write(sandbox, {"douyin": "firefox", "kuaishou": "firefox", "channels": "firefox", "xiaohongshu": "firefox"})
    for platform in ("douyin", "kuaishou", "channels", "xiaohongshu"):
        playwright = _Playwright()
        asyncio.run(launch_optional_browser(playwright, platform=platform, headless=True))
        assert [name for name, _opts in playwright.calls] == ["firefox"]
        assert _started(playwright.calls[0][1]) == _exe(sandbox, FIREFOX_ID)
        assert "engine_override" not in playwright.calls[0][1]


@pytest.mark.parametrize(("module_name", "class_name", "platform"), _LOGIN_QR)
def test_login_qr_adapter_requests_headless_chromium_override(module_name, class_name, platform, monkeypatch):
    from app_new import session_manager as sessions

    module = importlib.import_module(module_name)
    recorded = {}

    async def stop_before_navigation(*_args, **kwargs):
        recorded.update(kwargs)
        raise RuntimeError("stop before navigation")

    class _Starter:
        async def start(self):
            return object()

    monkeypatch.setattr(module, "create_context_with_policy", stop_before_navigation)
    monkeypatch.setattr(module, "async_playwright", lambda: _Starter())
    for manager in (
        sessions.douyin_session_manager, sessions.kuaishou_session_manager,
        sessions.tencent_session_manager, sessions.xiaohongshu_session_manager,
    ):
        monkeypatch.setattr(manager, "redis", None)

    adapter = getattr(module, class_name)()
    with pytest.raises(RuntimeError, match="stop before navigation"):
        asyncio.run(adapter.get_qrcode())
    assert recorded["platform"] == platform
    assert recorded["engine_override"] == "chromium"
    assert recorded["headless"] is True


def test_bilibili_qr_generate_uses_tv_http_and_does_not_open_a_browser(monkeypatch):
    from fastapi_app.api.v1.auth import router as auth
    from fastapi_app.api.v1.auth.schemas import PlatformType

    seen = {}

    async def fake_auth_code(client):
        seen["client"] = type(client).__module__ + "." + type(client).__name__
        return "https://example.test/bilibili-qr", "auth-code-1"

    class _Worker:
        def __init__(self):
            self.generate_calls = 0

        async def health_info(self):
            return {"status": "ok"}

        async def cancel_session(self, _session_id):
            return True

        async def generate_qrcode(self, **_kwargs):
            self.generate_calls += 1
            raise AssertionError("Bilibili TV QR success must not open a browser")

    worker = _Worker()
    monkeypatch.setattr("automation_worker.client.get_worker_client", lambda: worker)
    monkeypatch.setattr("uploader.bilibili_uploader.tv_qr_login.request_auth_code", fake_auth_code)
    result = None
    try:
        result = asyncio.run(auth.generate_qrcode(
            platform=PlatformType.BILIBILI, account_id="bili-tv-mock",
            login_role="creator", session_id=None, headless=None,
        ))
        stored = auth.login_sessions[result.qr_id]
        assert result.success is True
        assert result.expires_in == 180
        assert result.qr_image.startswith("data:image/png;base64,")
        assert seen["client"].startswith("httpx.")
        assert worker.generate_calls == 0
        assert stored["mode"] == "bilibili_tv"
        assert stored["auth_code"] == "auth-code-1"
        assert "browser" not in stored
        assert "playwright" not in stored
    finally:
        if result is not None:
            auth.login_sessions.pop(result.qr_id, None)


def test_creator_center_defaults_to_firefox_and_ignores_platform_chromium(sandbox):
    _write(sandbox, {"douyin": "chromium", "channels": f"browser:{HIBBIKI_ID}"})
    assert project_browsers.creator_center_preference() == "firefox"
    assert project_browsers.has_explicit_creator_center_preference() is False
    resolved = project_browsers.resolve_for_creator_center()
    assert resolved["kind"] == "firefox"
    assert resolved["id"] == FIREFOX_ID
    assert project_browsers.resolve_for_platform("douyin")["kind"] == "chromium"


def test_creator_center_auto_still_means_firefox_not_the_active_chromium(sandbox):
    _write(sandbox, {"creator_center": "auto"})
    assert project_browsers.resolve_for_creator_center()["kind"] == "firefox"
    effective = project_browsers.effective_creator_center_browser()
    assert effective["matchesPreference"] is True
    assert effective["kind"] == "firefox"
    assert effective["id"] == FIREFOX_ID


def test_creator_center_missing_firefox_does_not_fall_back(sandbox, monkeypatch):
    _write(sandbox, {"douyin": "chromium"})
    monkeypatch.setattr(project_browsers, "default_executable",
                        lambda kind: sandbox["installed"][HIBBIKI_ID] if kind == "chromium" else None)
    with pytest.raises(project_browsers.PlatformBrowserUnavailable, match="不会自动换成其他引擎"):
        project_browsers.resolve_for_creator_center()
    effective = project_browsers.effective_creator_center_browser()
    assert effective["matchesPreference"] is False
    assert effective["kind"] == ""
    assert effective["id"] == ""
    assert "firefox" in effective["error"]


def test_creator_center_invalid_or_missing_component_does_not_substitute(sandbox):
    _write(sandbox, {"creator_center": "edge"})
    with pytest.raises(project_browsers.PlatformBrowserUnavailable, match="取值无效"):
        project_browsers.resolve_for_creator_center()
    _write(sandbox, {"creator_center": "browser:missing-component@0"})
    with pytest.raises(project_browsers.PlatformBrowserUnavailable, match="不会自动换成其他组件"):
        project_browsers.resolve_for_creator_center()
    effective = project_browsers.effective_creator_center_browser()
    assert effective["kind"] == ""
    assert effective["matchesPreference"] is False


def test_creator_center_save_rejects_uninstalled_engine(sandbox, monkeypatch):
    from fastapi import HTTPException
    from fastapi_app.api.v1.system import router as system_router

    _write(sandbox, {"douyin": "firefox"})
    chromium = [item for item in sandbox["installed"].values() if item["kind"] == "chromium"]
    monkeypatch.setattr(project_browsers, "installed_browsers",
                        lambda kind=None: [] if kind == "firefox" else list(chromium))
    with pytest.raises(HTTPException):
        system_router.update_browser_platform_preferences({"creator_center": "firefox"})
    saved = json.loads(sandbox["prefs"].read_text(encoding="utf-8"))
    assert saved == {"douyin": "firefox"}
    assert "creator_center" not in saved


def test_anonymous_creator_center_uses_its_own_firefox_preference(sandbox, monkeypatch):
    """匿名创作者中心走独立的 creator_center 偏好（默认 firefox），不看平台发布偏好。

    早期实现靠 ``engine_override="firefox"`` 表达这件事；``ed0411a`` 之后改成
    ``creator_center=True`` 交给 ``resolve_for_creator_center()`` 解析，这样也支持
    固定到具体组件（``browser:<id>``）。所以这里断言真正启动的引擎和组件，而不是
    某个关键字还在不在。
    """
    from fastapi_app.services.creator_runtime import start_creator_browser

    _write(sandbox, {"douyin": "chromium"})  # 平台发布偏好故意设成 chromium
    factory = _prepare_factory(monkeypatch)
    playwright = _Playwright()

    class _PW:
        async def start(self):
            return playwright

        async def stop(self):
            return None

    monkeypatch.setattr("utils.automation_provider.async_playwright", lambda: _PW())
    monkeypatch.setattr("myUtils.automation_context_factory.create_context_with_policy",
                        factory.create_context_with_policy)
    asyncio.run(start_creator_browser("douyin", None, True, {}))
    # 平台偏好是 chromium，创作者中心默认 firefox —— 说明用的确实是另一份偏好
    assert [name for name, _opts in playwright.calls] == ["firefox"]
    assert _started(playwright.calls[0][1]) == _exe(sandbox, FIREFOX_ID)
    assert playwright.calls[0][1]["headless"] is True


def test_account_creator_center_launches_firefox_not_platform_chromium(sandbox, monkeypatch):
    from fastapi_app.core.config import settings
    from fastapi_app.services.creator_runtime import start_creator_browser

    _write(sandbox, {"douyin": f"browser:{HIBBIKI_ID}"})
    _install_account(monkeypatch)
    monkeypatch.setattr(settings, "BROWSER_PROFILES_DIR", str(sandbox["root"] / "profiles"))
    monkeypatch.setattr("fastapi_app.services.browser_backend.get_browser_backend", lambda name=None: object())
    calls = []

    class _PersistentEngine:
        def __init__(self, name):
            self.name = name

        async def launch_persistent_context(self, **kwargs):
            calls.append((self.name, kwargs))
            return types.SimpleNamespace(pages=[object()])

    class _PW:
        def __init__(self):
            self.chromium = _PersistentEngine("chromium")
            self.firefox = _PersistentEngine("firefox")

        async def start(self):
            return self

        async def stop(self):
            return None

    monkeypatch.setattr("utils.automation_provider.async_playwright", lambda: _PW())
    asyncio.run(start_creator_browser("douyin", "acc-route-1", True, {}))
    assert [name for name, _kwargs in calls] == ["firefox"]
    assert _started(calls[0][1]) == _exe(sandbox, FIREFOX_ID)
    assert calls[0][1]["headless"] is True
    assert _started(calls[0][1]) != _exe(sandbox, HIBBIKI_ID)


def test_account_creator_center_missing_firefox_does_not_launch(sandbox, monkeypatch):
    from fastapi_app.core.config import settings
    from fastapi_app.services.creator_runtime import start_creator_browser

    _write(sandbox, {"douyin": "chromium", "creator_center": "firefox"})
    _install_account(monkeypatch)
    monkeypatch.setattr(settings, "BROWSER_PROFILES_DIR", str(sandbox["root"] / "profiles"))
    monkeypatch.setattr("fastapi_app.services.browser_backend.get_browser_backend", lambda name=None: object())
    monkeypatch.setattr(project_browsers, "default_executable",
                        lambda kind: sandbox["installed"][HIBBIKI_ID] if kind == "chromium" else None)
    launched = []

    def fail_if_called():
        launched.append("playwright")
        raise AssertionError("missing creator-center Firefox must not launch Chromium")

    monkeypatch.setattr("utils.automation_provider.async_playwright", fail_if_called)
    with pytest.raises(RuntimeError, match="不会自动换成其他引擎"):
        asyncio.run(start_creator_browser("douyin", "acc-route-1", True, {}))
    assert launched == []


def test_creator_center_switch_closes_only_creator_sessions(sandbox, monkeypatch, tmp_path):
    monkeypatch.setenv("PRISM_RUNTIME_DATA_DIR", str(tmp_path / "runtime"))
    from fastapi_app.api.v1.auth import router as auth
    from fastapi_app.api.v1.system import router as system_router
    from automation_worker import worker

    _write(sandbox, {"creator_center": "firefox", "douyin": "firefox"})
    closed = []

    class _Closable:
        def __init__(self, name):
            self.name = name

        async def close(self):
            closed.append(self.name)

        async def stop(self):
            closed.append(self.name)

    class _Backend:
        async def stop(self, session):
            closed.append(("owned", session))

    owned_session = object()
    previous = dict(worker.sessions)
    worker.sessions.clear()
    worker.sessions.update({
        "owned-cc": {"type": "creator_center", "owned_backend": _Backend(), "owned_browser_session": owned_session},
        "plain-cc": {
            "type": "creator_center",
            "page": _Closable("page"),
            "context": _Closable("context"),
            "browser": _Closable("browser"),
            "pw": _Closable("pw"),
        },
        "login-qr": {"type": "qr_login", "platform": "douyin", "account_id": "acc-route-1"},
    })

    class _Bridge:
        async def close_all_creator_centers(self):
            result = await worker.close_all_creator_centers()
            return bool(result.get("success"))

    monkeypatch.setattr("automation_worker.client.get_worker_client", lambda: _Bridge())
    try:
        saved = system_router.update_browser_platform_preferences({"creator_center": "chromium"})
        assert saved["success"] is True
        assert project_browsers.resolve_for_creator_center()["kind"] == "chromium"
        assert project_browsers.resolve_for_platform("douyin")["kind"] == "firefox"
        assert set(worker.sessions) == {"owned-cc", "plain-cc", "login-qr"}
        result = asyncio.run(auth.close_all_creator_centers())
        assert result == {"success": True}
        assert set(worker.sessions) == {"login-qr"}
        assert ("owned", owned_session) in closed
        assert closed.count("page") == 1
        assert "login-qr" not in [item for item in closed if isinstance(item, str)]
    finally:
        worker.sessions.clear()
        worker.sessions.update(previous)


def test_settings_hook_closes_creator_centers_after_saving_the_preference():
    source = (Path(__file__).resolve().parents[2] / "prism_frontend" / "src" / "app" / "settings" / "hooks" / "useSettingsActions.ts").read_text(encoding="utf-8")
    start = source.index("const setCreatorCenterBrowserPreference")
    end = source.index("const setPlatformProxyPreference")
    body = source[start:end]
    platform_body = source[source.index("const setPlatformBrowserPreference"):start]
    assert "creator_center: browser" in body
    assert body.index("platform-preferences") < body.index("/api/v1/auth/sessions/close-creator-centers")
    assert 'method: "POST"' in body
    assert "close-creator-centers" not in platform_body
