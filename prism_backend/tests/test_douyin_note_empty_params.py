# -*- coding: utf-8 -*-
"""离线校验：抖音图文空的 热点 / 谁可以看 / 保存权限 不得变成字符串 "None"。

不启动浏览器、不登录、不发布：上传器用假对象替换，页面用记录调用的假 page。
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
import types
from pathlib import Path

import pytest

from fastapi_app.services.publish_tools import douyin as douyin_tools

BACKEND = Path(__file__).resolve().parents[1]
EMPTY_KEYS = ("who_can_see", "save_permission", "hotspot")


def _handler(name):
    return next(spec.handler for spec in douyin_tools.SPECS if spec.name == name)


def _module(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def _install_fake_note_uploader(monkeypatch):
    captured = {}

    class FakeDouYinNote:
        def __init__(self, *args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs

        async def main(self):
            captured["main_called"] = True

    for pkg in ("uploader", "uploader.douyin_uploader"):
        _module(monkeypatch, pkg).__path__ = []
    _module(
        monkeypatch,
        "uploader.douyin_uploader.main_refactored",
        DOUYIN_PUBLISH_STRATEGY_SCHEDULED="scheduled",
        DouYinNote=FakeDouYinNote,
    )
    monkeypatch.setattr(douyin_tools, "resolve_declaration", lambda *a, **k: (None, {"source": "test"}))
    return captured


def _image(tmp_path):
    path = tmp_path / "note.png"
    path.write_bytes(b"png")
    return str(path)


@pytest.mark.parametrize("value", [None, ""])
def test_note_handler_passes_empty_string_not_none_text(monkeypatch, tmp_path, value):
    captured = _install_fake_note_uploader(monkeypatch)
    extra = {key: value for key in EMPTY_KEYS} if value is not None else {}
    result = asyncio.run(_handler("publish_note_to_douyin")(
        account_file="a.json", images=[_image(tmp_path)], title="标题", **extra))

    assert result["success"] is True and captured.get("main_called") is True
    for key in EMPTY_KEYS:
        assert captured["kwargs"][key] == "", key
        assert captured["kwargs"][key] != "None", key


def test_note_handler_keeps_explicit_values(monkeypatch, tmp_path):
    captured = _install_fake_note_uploader(monkeypatch)
    asyncio.run(_handler("publish_note_to_douyin")(
        account_file="a.json", images=[_image(tmp_path)], title="标题",
        who_can_see="仅自己可见", save_permission="不允许", hotspot="热点词"))

    assert captured["kwargs"]["who_can_see"] == "仅自己可见"
    assert captured["kwargs"]["save_permission"] == "不允许"
    assert captured["kwargs"]["hotspot"] == "热点词"


# ---- 上传器层：空值时假 page 上不得发生任何点击/输入/选择 ----------------------


class RecordingPage:
    """任何页面交互都会被记录；空值路径应当一次都不触发。"""

    def __init__(self):
        self.calls = []
        self.keyboard = types.SimpleNamespace(
            press=self._record("keyboard.press"), type=self._record("keyboard.type"))

    def _record(self, name):
        async def call(*args, **kwargs):
            self.calls.append((name, args))
        return call

    def locator(self, *args, **kwargs):
        self.calls.append(("locator", args))
        raise AssertionError("empty value must not touch the page")

    def get_by_text(self, *args, **kwargs):
        self.calls.append(("get_by_text", args))
        raise AssertionError("empty value must not touch the page")

    async def wait_for_timeout(self, *args, **kwargs):
        self.calls.append(("wait_for_timeout", args))


def _load_main_refactored(monkeypatch):
    """用桩替换浏览器/配置依赖后按文件加载 main_refactored（不导入 uploader 包，避免建目录）。"""
    noop = lambda *a, **k: None  # noqa: E731
    for pkg in ("utils", "config", "myUtils", "uploader"):
        _module(monkeypatch, pkg).__path__ = []
    _module(monkeypatch, "utils.automation_provider", Page=object, Playwright=object, async_playwright=noop)
    _module(monkeypatch, "config.conf", BASE_DIR=BACKEND, DEBUG_MODE=False,
            LOCAL_CHROME_HEADLESS=True, LOCAL_CHROME_PATH="")
    spec = importlib.util.spec_from_file_location("uploader.base_video", BACKEND / "uploader" / "base_video.py")
    base_video = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "uploader.base_video", base_video)
    spec.loader.exec_module(base_video)
    _module(monkeypatch, "utils.base_social_media", set_init_script=noop)
    _module(monkeypatch, "utils.login_qrcode", build_login_qrcode_path=noop, decode_qrcode_from_path=noop,
            print_terminal_qrcode=noop, remove_qrcode_file=noop, save_data_url_image=noop)
    _module(monkeypatch, "utils.log", douyin_logger=logging.getLogger("test.douyin"))
    _module(monkeypatch, "myUtils.browser_context", launch_optional_browser=noop)
    _module(monkeypatch, "myUtils.publish_page_controls", dismiss_publish_guides=noop,
            douyin_video_upload_input=noop)
    spec = importlib.util.spec_from_file_location(
        "douyin_main_refactored_under_test", BACKEND / "uploader" / "douyin_uploader" / "main_refactored.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("method", ["set_hotspot", "set_who_can_see", "set_save_permission"])
@pytest.mark.parametrize("value", ["", None])
def test_uploader_setters_skip_page_on_empty(monkeypatch, method, value):
    mr = _load_main_refactored(monkeypatch)
    page = RecordingPage()
    ok = asyncio.run(getattr(mr.DouYinVideo, method)(object(), page, value))
    assert ok is True
    assert page.calls == []
