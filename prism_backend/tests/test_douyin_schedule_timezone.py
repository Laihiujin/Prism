# -*- coding: utf-8 -*-
"""离线校验：抖音定时发布时间统一按北京时间输入。不启动浏览器、不登录、不发布。"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from platforms.douyin.schedule_tz import (
    BEIJING_TZ, format_douyin_schedule, parse_schedule_text, to_beijing_naive,
)

BACKEND = Path(__file__).resolve().parents[1]


# ---- 纯函数 --------------------------------------------------------------------

def test_utc_z_string_becomes_beijing_wall_time():
    got = parse_schedule_text("2026-12-01T10:30Z")
    assert got == datetime(2026, 12, 1, 18, 30) and got.tzinfo is None
    assert format_douyin_schedule(got) == "2026-12-01 18:30"


def test_aware_utc_datetime_formats_as_beijing():
    aware = datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc)
    assert format_douyin_schedule(aware) == "2026-12-01 18:30"
    assert to_beijing_naive(aware) == datetime(2026, 12, 1, 18, 30)


@pytest.mark.parametrize("text", ["2026-12-01 10:30:00+08:00", "2026-12-01T10:30+08:00"])
def test_plus_eight_keeps_wall_time_and_is_naive(text):
    got = parse_schedule_text(text)
    assert got == datetime(2026, 12, 1, 10, 30) and got.tzinfo is None
    # 归一化后可与 naive now 比较，不再 TypeError（旧代码 platforms/douyin/upload.py:286）
    assert isinstance((got - datetime.now()).total_seconds(), float)


def test_other_offset_is_converted():
    assert parse_schedule_text("2026-12-01T10:30-05:00") == datetime(2026, 12, 1, 23, 30)


@pytest.mark.parametrize("text, expected", [
    ("2026-12-01 10:30", datetime(2026, 12, 1, 10, 30)),
    ("2026-12-01 10:30:45", datetime(2026, 12, 1, 10, 30, 45)),
    ("2026-12-01T10:30:45", datetime(2026, 12, 1, 10, 30, 45)),
])
def test_naive_strings_unchanged(text, expected):
    assert parse_schedule_text(text) == expected


def test_naive_datetime_unchanged():
    naive = datetime(2026, 12, 1, 10, 30)
    assert to_beijing_naive(naive) is naive
    assert format_douyin_schedule(naive) == "2026-12-01 10:30"


@pytest.mark.parametrize("text", ["", "   ", "tomorrow 3pm", "2026/12/01 10:30"])
def test_unparseable_returns_none(text):
    assert parse_schedule_text(text) is None


def test_beijing_tz_is_fixed_utc_plus_8_without_tzdata():
    assert BEIJING_TZ.utcoffset(None) == timedelta(hours=8)


# ---- 上传器接线（main_refactored，桩替换浏览器依赖） ---------------------------

def _module(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def _load_main_refactored(monkeypatch):
    noop = lambda *a, **k: None  # noqa: E731

    async def async_noop(*a, **k):
        return None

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
    _module(monkeypatch, "myUtils.publish_page_controls", dismiss_publish_guides=async_noop,
            douyin_video_upload_input=noop)
    spec = importlib.util.spec_from_file_location(
        "douyin_main_refactored_tz_under_test", BACKEND / "uploader" / "douyin_uploader" / "main_refactored.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    async def count(self):
        return 0

    async def click(self, *a, **k):
        self.page.calls.append(("click", self.selector))


class FakePage:
    def __init__(self):
        self.calls = []
        self.typed = []

        async def type_(text, *a, **k):
            self.typed.append(text)

        async def press(key, *a, **k):
            self.calls.append(("press", key))

        self.keyboard = types.SimpleNamespace(type=type_, press=press)

    def locator(self, selector, *a, **k):
        return FakeLocator(self, selector)


def test_set_schedule_time_douyin_types_beijing_wall_time(monkeypatch):
    mr = _load_main_refactored(monkeypatch)

    async def no_sleep(*a, **k):
        return None

    monkeypatch.setattr(mr.asyncio, "sleep", no_sleep)
    page = FakePage()
    aware = datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc)
    asyncio.run(mr.DouYinBaseUploader.set_schedule_time_douyin(object(), page, aware))
    assert page.typed == ["2026-12-01 18:30"]


def test_validate_base_args_normalizes_aware_publish_date(monkeypatch, tmp_path):
    mr = _load_main_refactored(monkeypatch)

    async def ok(*a, **k):
        return True

    monkeypatch.setattr(mr, "cookie_auth", ok)
    account = tmp_path / "account.json"
    account.write_text("{}", encoding="utf-8")
    target = datetime.now(timezone.utc) + timedelta(days=1)
    fake = types.SimpleNamespace(
        account_file=str(account), headless=True,
        publish_strategy=mr.DOUYIN_PUBLISH_STRATEGY_SCHEDULED, publish_date=target,
        validate_publish_date=mr.DouYinBaseUploader.validate_publish_date,
    )
    asyncio.run(mr.DouYinBaseUploader.validate_base_args(fake))
    assert fake.publish_date.tzinfo is None
    assert fake.publish_date == target.astimezone(BEIJING_TZ).replace(tzinfo=None)


def test_validate_base_args_keeps_naive_publish_date(monkeypatch, tmp_path):
    mr = _load_main_refactored(monkeypatch)

    async def ok(*a, **k):
        return True

    monkeypatch.setattr(mr, "cookie_auth", ok)
    account = tmp_path / "account.json"
    account.write_text("{}", encoding="utf-8")
    naive = (datetime.now() + timedelta(days=1)).replace(microsecond=0)
    fake = types.SimpleNamespace(
        account_file=str(account), headless=True,
        publish_strategy=mr.DOUYIN_PUBLISH_STRATEGY_SCHEDULED, publish_date=naive,
        validate_publish_date=mr.DouYinBaseUploader.validate_publish_date,
    )
    asyncio.run(mr.DouYinBaseUploader.validate_base_args(fake))
    assert fake.publish_date == naive