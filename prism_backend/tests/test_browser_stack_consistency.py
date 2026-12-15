"""登录必须走临时 Chromium；Chrome for Testing 的目录不能算项目组件。"""
import ast
from pathlib import Path

from tools import project_browsers

ROOT = Path(__file__).resolve().parents[1]


def _policy_keywords(relative: str, function: str) -> dict:
    tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
    target = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == function)
    calls = [
        node for node in ast.walk(target)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "create_context_with_policy"
    ]
    assert calls, relative
    values = {}
    for keyword in calls[0].keywords:
        if isinstance(keyword.value, ast.Constant):
            values[keyword.arg] = keyword.value.value
        elif isinstance(keyword.value, ast.Name) and keyword.value.id == "None":
            values[keyword.arg] = None
    return values


def test_qr_and_login_entrypoints_use_ephemeral_chromium():
    """扫码 / 手动登录页固定临时 Chromium，不复用账号 profile。

    短信登录（``phone_login.py``）不在这条规则里：它要拿到验证码后的登录态，
    必须落在账号自己的持久化 profile 上，因此走 ``account_id`` + 平台偏好，
    不传 ``engine_override`` / ``force_ephemeral``（见
    ``test_sms_login_keeps_the_account_profile`` 与 ``7fc9244``）。
    """
    expected = {
        "app_new/platforms/douyin.py": "get_qrcode",
        "app_new/platforms/kuaishou.py": "get_qrcode",
        "app_new/platforms/xiaohongshu.py": "get_qrcode",
        "app_new/platforms/tencent.py": "get_qrcode",
        "app_new/platforms/browser_manual.py": "get_qrcode",
    }
    for relative, function in expected.items():
        values = _policy_keywords(relative, function)
        assert values["engine_override"] == "chromium", relative
        assert values["account_id"] is None, relative
        assert values["force_ephemeral"] is True, relative


def test_sms_login_keeps_the_account_profile():
    """短信登录必须写回账号 profile，不能被改成一次性上下文。

    改成 ``force_ephemeral=True`` / ``account_id=None`` 会让验证码通过后的
    登录态留在临时目录里、随浏览器关闭消失，账号下次仍然掉线。
    """
    values = _policy_keywords("app_new/platforms/phone_login.py", "start")
    assert "force_ephemeral" not in values
    assert "engine_override" not in values
    # account_id 取自 config（ast.Call，不是字面量），因此不会进 values；
    # 一旦有人把它写死成 account_id=None 就会出现在 values 里。
    assert "account_id" not in values


def test_patchright_chromium_build_is_not_a_project_browser(tmp_path, monkeypatch):
    root = tmp_path / "browsers"
    blocked = root / "patchright" / "versions" / "current" / "chromium-1200" / "chrome"
    blocked.parent.mkdir(parents=True)
    blocked.write_bytes(b"x")
    allowed = root / "hibbiki-chromium-win64" / "versions" / "1" / "chrome"
    allowed.parent.mkdir(parents=True)
    allowed.write_bytes(b"x")
    monkeypatch.setattr(project_browsers, "browsers_root", lambda: root)
    assert project_browsers.is_project_executable(blocked) is False
    assert project_browsers.is_project_executable(allowed) is True
