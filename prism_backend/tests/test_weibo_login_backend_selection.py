"""校验：微博「浏览器登录」应遵循全局/账号浏览器后端选择，而不是硬绑定 Persona。

背景（2026-11-13 联调实测）：
- 仓库当前默认后端是 `patchright`（runtime-data/browser-backend-default.json）。
- 但 `_manual_browser_login` 直接 `get_browser_backend("persona")`，导致：
  1) 未运行 Persona 时整条微博登录链路直接失败（"Persona Studio 服务不可达"）；
  2) Persona 的 profile 引擎（patchright）需要 patchright 自带 chromium，
     而项目已禁用 Chrome for Testing → "Executable doesn't exist ... chromium-1217"。
- 因此 weibo 手动登录必须和 creator-center / 其他账号浏览器一样走
  `resolve_browser_backend(binding)`，绑定 persona 时才用 Persona。

本测试只做静态断言（不启动浏览器、不连 Persona）。
"""
from __future__ import annotations

import re
from pathlib import Path

BROWSER_LOGIN = Path(__file__).resolve().parents[1] / "fastapi_app" / "api" / "v1" / "auth" / "browser_login.py"


def _manual_login_source() -> str:
    source = BROWSER_LOGIN.read_text(encoding="utf-8")
    start = source.index("async def _manual_browser_login(")
    end = source.index("async def ", start + 10)
    return source[start:end]


def test_weibo_manual_login_resolves_backend_instead_of_persona_hardcode():
    body = _manual_login_source()
    assert "resolve_browser_backend" in body, (
        "_manual_browser_login 未使用 resolve_browser_backend：微博登录会无视全局/账号浏览器后端设置"
    )
    assert 'get_browser_backend("persona")' not in body, (
        "_manual_browser_login 仍硬绑定 Persona：未运行 Persona 或项目禁用 Chrome for Testing 时必然失败"
    )


def test_weibo_manual_login_supports_both_backends():
    body = _manual_login_source()
    # persona 时用 storage_state 落盘；patchright 时用账号目录持久化（没有 storage_state 调用）
    assert "storage_state" in body, "缺少 persona 分支的 storage_state 落盘"
    assert re.search(r"patchright", body), "缺少 patchright 分支（账号级浏览器窗口）"


def test_weibo_login_done_helper_is_pure():
    source = BROWSER_LOGIN.read_text(encoding="utf-8")
    assert "def _weibo_login_done(" in source, "缺少 _weibo_login_done 纯函数（登录完成判定）"
