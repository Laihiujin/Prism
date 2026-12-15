"""平台浏览器选择必须一路传到实际启动：选哪个组件就启动哪个组件，解析不到就报错。

全部用假的 playwright（只记录 launch 参数），不会真的打开浏览器。
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import browser_provider_registry as registry
from tools import project_browsers

HIBBIKI = "hibbiki-chromium-win64"
FINGERPRINT = "fingerprint-chromium"
FIREFOX = "patchright-firefox"
HIBBIKI_ID = f"{HIBBIKI}@v155.0.8059.40-r1697595"
FINGERPRINT_ID = f"{FINGERPRINT}@150.0.7871.186"
FIREFOX_ID = f"{FIREFOX}@firefox-1511"
_PLATFORM_ENV = [f"PRISM_PLATFORM_BROWSER_{p.upper()}" for p in project_browsers._PLATFORM_KEYS] + [
    "PRISM_PLATFORM_BROWSER_TENCENT", "PRISM_PLATFORM_BROWSER_PREFERENCES", "PRISM_RUNTIME_SETTINGS_PATH",
]


def _entry(provider, version, executable, name, kind):
    return {"id": f"{provider}@{version}", "provider": provider, "version": version,
            "name": name, "kind": kind, "executablePath": executable}


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    # 与本机一致的布局：active = hibbiki（Chromium 默认组件），另有 fingerprint-chromium 与 patchright Firefox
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

    import myUtils.persona_publish_browser as persona
    import platforms.publish_verification as verification
    monkeypatch.setattr(persona, "persona_account_for_publish", lambda: None)
    monkeypatch.setattr(verification, "attach_browser", lambda b: b)

    prefs = tmp_path / "platform-browser-preferences.json"
    return {"prefs": prefs, "installed": {i["id"]: i for i in installed}}


def _write(sandbox, payload):
    sandbox["prefs"].write_text(json.dumps(payload), encoding="utf-8")


def _exe(sandbox, component_id):
    return sandbox["installed"][component_id]["executablePath"]


def _started(opts):
    """实际启动的是哪个组件。

    容器里以 root 跑，`prepare_chromium_launch` 会把组件路径换成 setpriv 包装
    脚本，所以不能直接比 `executable_path` 字符串；用 `launched_component`
    还原成组件再看。开发机（非 root）下它是原样返回，两种环境断言一致。
    """
    from myUtils.launch_sandbox import launched_component

    return launched_component(opts.get("executable_path"))


class _Engine:
    def __init__(self, name, calls, fail=False):
        self.name, self.calls, self.fail = name, calls, fail
        self.executable_path = f"/nonexistent/{name}"

    async def launch(self, **opts):
        self.calls.append((self.name, opts))
        if self.fail:
            raise RuntimeError("Target closed")
        return _FakeBrowser()


class _FakeBrowser:
    async def new_context(self, **_):
        return object()


class _Playwright:
    def __init__(self, fail=()):
        self.calls = []
        self.chromium = _Engine("chromium", self.calls, "chromium" in fail)
        self.firefox = _Engine("firefox", self.calls, "firefox" in fail)


def _launch(pw, **kw):
    from myUtils.browser_context import launch_optional_browser
    return asyncio.run(launch_optional_browser(pw, **kw))


def test_pinned_non_default_chromium_launches_that_exact_executable(sandbox):
    _write(sandbox, {"douyin": f"browser:{FINGERPRINT_ID}"})
    pw = _Playwright()
    _launch(pw, platform="douyin", headless=True)
    assert pw.calls == [("chromium", pw.calls[0][1])]
    assert _started(pw.calls[0][1]) == _exe(sandbox, FINGERPRINT_ID)  # 以前会是 hibbiki


def test_pinned_component_beats_caller_local_chrome_path_and_channel(sandbox):
    _write(sandbox, {"xiaohongshu": f"browser:{FINGERPRINT_ID}"})
    pw = _Playwright()
    _launch(pw, platform="xiaohongshu", headless=True,
            executable_path=_exe(sandbox, HIBBIKI_ID), channel="chromium")
    opts = pw.calls[0][1]
    assert _started(opts) == _exe(sandbox, FINGERPRINT_ID)
    assert "channel" not in opts


def test_firefox_preference_launches_project_firefox(sandbox):
    _write(sandbox, {"bilibili": "firefox"})
    pw = _Playwright()
    _launch(pw, platform="bilibili", headless=True, executable_path=_exe(sandbox, HIBBIKI_ID))
    assert [c[0] for c in pw.calls] == ["firefox"]
    assert _started(pw.calls[0][1]) == _exe(sandbox, FIREFOX_ID)


def test_pinned_firefox_failure_does_not_fall_back_to_chromium(sandbox):
    _write(sandbox, {"kuaishou": f"browser:{FIREFOX_ID}"})
    pw = _Playwright(fail=("firefox",))
    with pytest.raises(RuntimeError, match="未改用"):
        _launch(pw, platform="kuaishou", headless=True)
    assert [c[0] for c in pw.calls] == ["firefox"]


def test_pinned_chromium_failure_does_not_try_default_chromium(sandbox):
    _write(sandbox, {"douyin": f"browser:{FINGERPRINT_ID}"})
    pw = _Playwright(fail=("chromium",))
    with pytest.raises(RuntimeError, match="未改用"):
        _launch(pw, platform="douyin", headless=True)
    assert len(pw.calls) == 1


def test_missing_pinned_component_raises_without_launching(sandbox):
    _write(sandbox, {"douyin": f"browser:{FINGERPRINT}@0.0.0"})
    pw = _Playwright()
    with pytest.raises(project_browsers.PlatformBrowserUnavailable):
        _launch(pw, platform="douyin", headless=True)
    assert pw.calls == []
    effective = project_browsers.effective_browsers_by_platform()["douyin"]
    assert effective["error"] and effective["matchesPreference"] is False


def test_engine_preference_without_component_raises(sandbox, monkeypatch):
    _write(sandbox, {"channels": "firefox"})
    monkeypatch.setattr(project_browsers, "default_executable", lambda kind: None)
    with pytest.raises(project_browsers.PlatformBrowserUnavailable):
        project_browsers.resolve_for_platform("channels")


def test_invalid_explicit_value_raises(sandbox):
    _write(sandbox, {"douyin": "edge"})
    with pytest.raises(project_browsers.PlatformBrowserUnavailable):
        project_browsers.resolve_for_platform("douyin")


def test_tencent_and_channels_resolve_identically(sandbox):
    _write(sandbox, {"tencent": f"browser:{FINGERPRINT_ID}"})
    pw = _Playwright()
    _launch(pw, platform="tencent", headless=True)
    _launch(pw, platform="channels", headless=True)
    assert [_started(c[1]) for c in pw.calls] == [_exe(sandbox, FINGERPRINT_ID)] * 2
    assert project_browsers.effective_browsers_by_platform()["channels"]["id"] == FINGERPRINT_ID


def test_file_preference_beats_desktop_env(sandbox, monkeypatch):
    _write(sandbox, {"douyin": "firefox"})
    monkeypatch.setenv("PRISM_PLATFORM_BROWSER_DOUYIN", "chromium")
    assert project_browsers.resolve_for_platform("douyin")["id"] == FIREFOX_ID
    monkeypatch.setenv("PRISM_PLATFORM_BROWSER_KUAISHOU", "firefox")
    assert project_browsers.preference_source("kuaishou") == "env"
    assert project_browsers.resolve_for_platform("kuaishou")["id"] == FIREFOX_ID


def test_effective_reports_real_executable_path(sandbox):
    _write(sandbox, {"douyin": "firefox"})
    effective = project_browsers.effective_browsers_by_platform()
    assert effective["douyin"]["executablePath"] == _exe(sandbox, FIREFOX_ID)
    assert effective["tiktok"]["executablePath"] == _exe(sandbox, HIBBIKI_ID)


def test_unset_platform_does_not_fall_back_to_another_browser(sandbox):
    _write(sandbox, {})
    pw = _Playwright(fail=("chromium",))
    with pytest.raises(RuntimeError, match="未改用"):
        _launch(pw, platform="tiktok", headless=True, channel="chromium")
    assert len(pw.calls) == 1
    assert _started(pw.calls[0][1]) == _exe(sandbox, HIBBIKI_ID)
    assert "channel" not in pw.calls[0][1]


def test_factory_uses_pinned_executable(sandbox, monkeypatch):
    import myUtils.automation_context_factory as factory
    monkeypatch.setattr(factory, "get_fingerprint_policy", lambda *_: {
        "apply_fingerprint": False, "apply_stealth": False, "use_persistent_profile": False})
    monkeypatch.setattr(factory, "resolve_proxy", lambda _p: None)
    _write(sandbox, {"douyin": f"browser:{FINGERPRINT_ID}", "kuaishou": "firefox"})
    pw = _Playwright()
    asyncio.run(factory.create_context_with_policy(
        pw, platform="douyin", account_id=None, headless=True,
        launch_kwargs={"executable_path": _exe(sandbox, HIBBIKI_ID)}))
    asyncio.run(factory.create_context_with_policy(pw, platform="kuaishou", account_id=None, headless=True))
    assert pw.calls[0][0] == "chromium" and _started(pw.calls[0][1]) == _exe(sandbox, FINGERPRINT_ID)
    assert pw.calls[1][0] == "firefox" and _started(pw.calls[1][1]) == _exe(sandbox, FIREFOX_ID)


def test_factory_missing_pinned_component_raises(sandbox, monkeypatch):
    import myUtils.automation_context_factory as factory
    monkeypatch.setattr(factory, "get_fingerprint_policy", lambda *_: {
        "apply_fingerprint": False, "apply_stealth": False, "use_persistent_profile": False})
    _write(sandbox, {"douyin": "browser:winchrome@missing"})
    pw = _Playwright()
    with pytest.raises(project_browsers.PlatformBrowserUnavailable):
        asyncio.run(factory.create_context_with_policy(pw, platform="douyin", account_id=None, headless=True))
    assert pw.calls == []


def test_put_normalizes_tencent_and_rejects_unresolvable(sandbox, monkeypatch):
    from fastapi import HTTPException
    from fastapi_app.api.v1.system import router as system_router

    _write(sandbox, {"tencent": "chromium", "douyin": "firefox"})
    result = system_router.update_browser_platform_preferences({"tencent": f"browser:{FINGERPRINT_ID}"})
    saved = json.loads(sandbox["prefs"].read_text(encoding="utf-8"))
    assert saved == {"douyin": "firefox", "channels": f"browser:{FINGERPRINT_ID}"}
    assert result["effective"]["channels"]["id"] == FINGERPRINT_ID
    for bad in ({"douyin": f"browser:{FINGERPRINT}@0.0.0"}, {"douyin": "edge"}):
        with pytest.raises(HTTPException):
            system_router.update_browser_platform_preferences(bad)
    monkeypatch.setattr(project_browsers, "installed_browsers",
                        lambda kind=None: [] if kind == "firefox" else list(sandbox["installed"].values()))
    with pytest.raises(HTTPException):
        system_router.update_browser_platform_preferences({"bilibili": "firefox"})
    assert json.loads(sandbox["prefs"].read_text(encoding="utf-8"))["douyin"] == "firefox"


def test_creator_center_context_uses_its_own_component(sandbox, monkeypatch):
    import myUtils.automation_context_factory as factory

    monkeypatch.setattr(factory, "get_fingerprint_policy", lambda *_: {
        "apply_fingerprint": False, "apply_stealth": False, "use_persistent_profile": False})
    monkeypatch.setattr(factory, "resolve_proxy", lambda _p: None)
    _write(sandbox, {"douyin": "firefox", "creator_center": f"browser:{FINGERPRINT_ID}"})
    pw = _Playwright()
    asyncio.run(factory.create_context_with_policy(
        pw, platform="douyin", account_id=None, headless=True, force_ephemeral=True, creator_center=True))
    assert pw.calls[0][0] == "chromium"
    assert _started(pw.calls[0][1]) == _exe(sandbox, FINGERPRINT_ID)


def test_engine_override_missing_component_does_not_launch_bundled_browser(sandbox, monkeypatch, tmp_path):
    import myUtils.automation_context_factory as factory

    bundled = tmp_path / "bundled-chrome"
    bundled.write_bytes(b"x")
    monkeypatch.setattr(factory, "get_fingerprint_policy", lambda *_: {
        "apply_fingerprint": False, "apply_stealth": False, "use_persistent_profile": False})
    monkeypatch.setattr(project_browsers, "default_executable", lambda kind: None)
    pw = _Playwright()
    pw.chromium.executable_path = str(bundled)
    with pytest.raises(factory.BrowserReadinessError):
        asyncio.run(factory.create_context_with_policy(
            pw, platform="douyin", account_id="acc", headless=True, engine_override="chromium",
            launch_kwargs={"executable_path": _exe(sandbox, HIBBIKI_ID), "channel": "chrome"}))
    assert pw.calls == []


def test_changing_creator_center_browser_closes_sessions(sandbox, monkeypatch):
    from fastapi_app.api.v1.system import router as system_router

    calls = []
    monkeypatch.setattr(
        system_router, "_close_creator_center_sessions",
        lambda: calls.append("closed") or {"success": True, "closed": 3, "error": None},
    )
    _write(sandbox, {"creator_center": "firefox"})
    result = system_router.update_browser_platform_preferences({"creator_center": "chromium"})
    assert calls == ["closed"]
    assert result["creatorCentersClosed"]["closed"] == 3
    same = []
    monkeypatch.setattr(
        system_router, "_close_creator_center_sessions",
        lambda: same.append("closed") or {"success": True, "closed": 1, "error": None},
    )
    result = system_router.update_browser_platform_preferences({"creator_center": "chromium"})
    assert same == []
    assert result["creatorCentersClosed"] is None
