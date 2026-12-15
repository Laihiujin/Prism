"""浏览器后端解析（browser_runtime）的行为约定。

解析优先级（见 fastapi_app/services/browser_runtime.py）：
  网页端覆盖文件 runtime-data/browser-backend-default.json
    > 桌面端设置文件 browserBackendDefault
    > 环境变量 PRISM_BROWSER_BACKEND_DEFAULT
    > persona runtime
    > patchright

注意：这些用例必须把 PRISM_RUNTIME_DATA_DIR 指向临时目录。开发机的
runtime-data/browser-backend-default.json 真实存在且优先级最高，不隔离的话
会把用例里的环境变量/设置文件全部盖掉（本用例集曾因此长期误报失败）。
"""
import json

from fastapi_app.services.browser_runtime import (
    get_browser_runtime_snapshot,
    get_default_browser_backend,
    resolve_browser_backend,
    set_browser_backend_override,
)
from fastapi_app.services.browser_backend import BrowserBackendManager
from utils.automation_provider import get_automation_runtime_registry


def _isolate_runtime_dir(tmp_path, monkeypatch):
    """把运行时数据目录（含浏览器后端覆盖文件）隔离到临时目录。"""
    monkeypatch.setenv("PRISM_RUNTIME_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("PRISM_RUNTIME_SETTINGS_PATH", raising=False)
    monkeypatch.delenv("PRISM_BROWSER_BACKEND_DEFAULT", raising=False)
    return tmp_path


def test_runtime_file_changes_are_visible_without_module_reload(tmp_path, monkeypatch):
    _isolate_runtime_dir(tmp_path, monkeypatch)
    settings_file = tmp_path / "runtime-settings.json"
    monkeypatch.setenv("PRISM_RUNTIME_SETTINGS_PATH", str(settings_file))

    settings_file.write_text(json.dumps({"browserBackendDefault": "patchright"}), encoding="utf-8")
    assert get_default_browser_backend() == "patchright"

    # 同一进程内改文件就要立刻生效，不能依赖模块重载
    settings_file.write_text(json.dumps({"browserBackendDefault": "persona"}), encoding="utf-8")
    assert get_default_browser_backend() == "persona"


def test_runtime_snapshot_exposes_persisted_generation(tmp_path, monkeypatch):
    _isolate_runtime_dir(tmp_path, monkeypatch)
    settings_file = tmp_path / "runtime-settings.json"
    settings_file.write_text(
        json.dumps({"browserBackendDefault": "persona", "browserBackendGeneration": 7}),
        encoding="utf-8",
    )
    monkeypatch.setenv("PRISM_RUNTIME_SETTINGS_PATH", str(settings_file))

    assert get_browser_runtime_snapshot() == {"backend": "persona", "generation": 7}


def test_account_binding_wins_over_live_default(tmp_path, monkeypatch):
    _isolate_runtime_dir(tmp_path, monkeypatch)
    monkeypatch.setenv("PRISM_BROWSER_BACKEND_DEFAULT", "persona")

    # 账号上的 sticky 绑定优先于全局默认
    assert resolve_browser_backend({"browser_backend": "patchright"}) == "patchright"
    assert resolve_browser_backend({}) == "persona"


def test_invalid_runtime_value_falls_back_safely(tmp_path, monkeypatch):
    _isolate_runtime_dir(tmp_path, monkeypatch)
    monkeypatch.setenv("PRISM_BROWSER_BACKEND_DEFAULT", "unknown")

    assert get_default_browser_backend() == "patchright"


def test_web_ui_override_wins_over_env_and_settings(tmp_path, monkeypatch):
    """网页端写入的覆盖文件必须压过环境变量与桌面端设置文件。

    否则 pm2 启动时注入的 PRISM_BROWSER_BACKEND_DEFAULT 会让网页端切换永远不生效。
    """
    _isolate_runtime_dir(tmp_path, monkeypatch)
    monkeypatch.setenv("PRISM_BROWSER_BACKEND_DEFAULT", "patchright")
    settings_file = tmp_path / "runtime-settings.json"
    settings_file.write_text(json.dumps({"browserBackendDefault": "patchright"}), encoding="utf-8")
    monkeypatch.setenv("PRISM_RUNTIME_SETTINGS_PATH", str(settings_file))

    assert get_default_browser_backend() == "patchright"

    set_browser_backend_override("persona")
    assert get_default_browser_backend() == "persona"
    assert get_browser_runtime_snapshot()["backend"] == "persona"


def test_provider_manifests_expose_capabilities():
    providers = BrowserBackendManager.describe()
    assert "persistent_context" in providers["patchright"]["capabilities"]
    assert "identity" in providers["persona"]["capabilities"]
    runtimes = get_automation_runtime_registry()
    assert runtimes["patchright"]["installed"] is True