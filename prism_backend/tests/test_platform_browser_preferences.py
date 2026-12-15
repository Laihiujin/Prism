"""平台浏览器偏好的解析顺序。

设置页只有一处版本选择（「平台浏览器偏好」）。这里锁住后端解析行为，避免
「选了 Hibbiki，平台却跑在别的组件上」这种静默回退：
- 固定到具体组件：`browser:<id>` 必须命中该组件
- 引擎级：`chromium` / `firefox` 走该引擎默认组件
- 未设置：沿用当前 active 组件（不是"另挑一个默认组件"）
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import browser_provider_registry as registry
from tools import project_browsers

WINDOWS = "hibbiki-chromium-win64"
FINGERPRINT = "fingerprint-chromium"
FIREFOX = "patchright-firefox"


def _entry(provider: str, version: str, executable: str, name: str) -> dict:
    return {
        "id": f"{provider}@{version}" if version else provider,
        "provider": provider,
        "version": version,
        "name": name,
        "kind": "firefox" if provider == FIREFOX else "chromium",
        "executablePath": executable,
    }


@pytest.fixture()
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """用假的组件列表 + 空的运行时数据目录，避免依赖本机真实安装情况。"""
    installed = [
        _entry(WINDOWS, "v155.0", str(tmp_path / "hibbiki.exe"), "Hibbiki Chromium v155.0"),
        _entry(FINGERPRINT, "v143.0", str(tmp_path / "fp.exe"), "Fingerprint Chromium v143.0"),
        _entry(FIREFOX, "firefox-1460", str(tmp_path / "firefox.exe"), "Patchright Firefox firefox-1460"),
    ]
    active = {"provider": FINGERPRINT, "kind": "chromium", "name": "Fingerprint Chromium v143.0",
              "executablePath": installed[1]["executablePath"]}
    monkeypatch.setattr(project_browsers, "installed_browsers", lambda kind=None: [
        item for item in installed if not kind or item["kind"] == kind
    ])
    monkeypatch.setattr(project_browsers, "active_state", lambda: dict(active))
    monkeypatch.setattr(project_browsers, "default_executable", lambda kind: next(
        (item for item in installed if item["kind"] == kind), None
    ))

    prefs = tmp_path / "platform-browser-preferences.json"
    monkeypatch.setattr(registry, "runtime_data_root", lambda: tmp_path)
    # _platform_preferences() 走的是模块内的局部 import，同样要指到临时目录
    monkeypatch.setenv("PRISM_RUNTIME_DATA_DIR", str(tmp_path))
    return prefs


def _write(prefs: Path, payload: dict) -> None:
    prefs.write_text(json.dumps(payload), encoding="utf-8")


def test_pinned_component_wins(sandbox):
    _write(sandbox, {"douyin": f"browser:{WINDOWS}@v155.0"})
    resolved = project_browsers.resolve_for_platform("douyin")
    assert resolved["provider"] == WINDOWS
    assert project_browsers.effective_browsers_by_platform()["douyin"]["matchesPreference"] is True


def test_unset_platform_inherits_active_component(sandbox):
    _write(sandbox, {"kuaishou": "chromium"})
    douyin = project_browsers.effective_browsers_by_platform()["douyin"]
    assert douyin["provider"] == FINGERPRINT
    assert douyin["explicit"] is False
    assert douyin["matchesPreference"] is True


def test_explicit_auto_matches_any_component(sandbox):
    _write(sandbox, {"douyin": "auto"})
    douyin = project_browsers.effective_browsers_by_platform()["douyin"]
    assert douyin["explicit"] is True
    assert douyin["matchesPreference"] is True


def test_engine_level_preference_uses_engine_default(sandbox):
    _write(sandbox, {"channels": "chromium", "bilibili": "firefox"})
    effective = project_browsers.effective_browsers_by_platform()
    assert effective["channels"]["kind"] == "chromium"
    assert effective["bilibili"]["kind"] == "firefox"
    assert effective["bilibili"]["matchesPreference"] is True


def test_tencent_alias_resolves_to_channels(sandbox):
    _write(sandbox, {"tencent": f"browser:{WINDOWS}@v155.0"})
    assert project_browsers.resolve_for_platform("channels")["provider"] == WINDOWS
