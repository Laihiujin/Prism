# -*- coding: utf-8 -*-
"""只读/离线校验：定时解析、元数据适配、快手平台层参数透传。不发布、不上传。"""
from __future__ import annotations

import inspect
from datetime import datetime
from unittest.mock import patch

import pytest

from fastapi_app.services.publish_tools._base import parse_schedule
from myUtils.platform_metadata_adapter import format_metadata_for_platform
from platforms.kuaishou import upload as ks_upload_mod


def test_parse_schedule_empty_is_immediate():
    assert parse_schedule(None) == 0
    assert parse_schedule("") == 0
    assert parse_schedule("  ") == 0
    assert parse_schedule("0") == 0


def test_parse_schedule_supported_formats():
    assert parse_schedule("2026-12-01 10:30") == datetime(2026, 12, 1, 10, 30)
    assert parse_schedule("2026-12-01 10:30:45") == datetime(2026, 12, 1, 10, 30, 45)
    assert parse_schedule("2026-12-01T10:30:45") == datetime(2026, 12, 1, 10, 30, 45)
    got = parse_schedule("2026-12-01T10:30:45Z")
    assert got.year == 2026 and got.month == 12 and got.hour == 10
    assert parse_schedule("2026-12-01 10:30:00+08:00").replace(tzinfo=None) == datetime(2026, 12, 1, 10, 30, 0)


def test_parse_schedule_bad_format_raises():
    with pytest.raises(ValueError, match="不会按立即发布"):
        parse_schedule("tomorrow 3pm")
    with pytest.raises(ValueError, match="不会按立即发布"):
        parse_schedule("2026/12/01 10:30")


def test_adapter_keeps_verbatim_and_returns_all_fields():
    title = "定稿标题"
    desc = "双摄守护今晚也在。\n第二行保持换行。"
    tags = ["生活", "记录"]
    for code in (1, 2, 3, 4, 5, 6, 7):
        out = format_metadata_for_platform(code, {"title": title, "description": desc, "topics": tags})
        assert out["title"] == title
        assert out["description"] == desc
        assert out["tags"] == tags


def test_adapter_does_not_append_tags_to_description():
    desc = "正文定稿，不含话题。"
    tags = ["旅行", "美食"]
    for code in (1, 2):
        out = format_metadata_for_platform(code, {"title": "标题", "description": desc, "tags": tags})
        assert out["description"] == desc
        assert "#" not in out["description"]
        assert out["tags"] == tags


def test_adapter_title_overflow_raises():
    with pytest.raises(ValueError, match="不会自动截断"):
        format_metadata_for_platform(3, {"title": "字" * 31, "description": "简介", "topics": []})
    with pytest.raises(ValueError, match="不会自动截断"):
        format_metadata_for_platform(1, {"title": "字" * 21, "description": "简介", "topics": []})
    with pytest.raises(ValueError, match="不会自动截断"):
        format_metadata_for_platform(5, {"title": "字" * 81, "description": "简介", "topics": []})


def test_adapter_description_overflow_raises():
    with pytest.raises(ValueError, match="不会自动截断"):
        format_metadata_for_platform(1, {"title": "标题", "description": "字" * 1001, "topics": []})


def test_adapter_tag_count_overflow_raises():
    tags = [f"t{i}" for i in range(13)]
    with pytest.raises(ValueError, match="不会自动截断"):
        format_metadata_for_platform(5, {"title": "标题", "description": "简介", "topics": tags})


def test_kuaishou_platform_passes_desc_and_cover():
    captured = {}

    class FakeKS:
        def __init__(self, title, file_path, tags, publish_date, account_file, **kwargs):
            captured["init"] = {
                "title": title,
                "file_path": file_path,
                "tags": tags,
                "publish_date": publish_date,
                "account_file": account_file,
                **kwargs,
            }

        async def main(self):
            captured["main"] = True

    async def run():
        with patch.object(ks_upload_mod, "resolve_cookie_file", lambda p: p), \
             patch.object(ks_upload_mod, "resolve_video_file", lambda p: p), \
             patch.object(ks_upload_mod, "resolve_image_file", lambda p: f"resolved:{p}"):
            import uploader.ks_uploader.main_refactored as ks_mod
            with patch.object(ks_mod, "KSVideo", FakeKS):
                await ks_upload_mod.kuaishou_upload.upload(
                    account_file="cookies.json",
                    title="快手标题",
                    file_path="video.mp4",
                    tags=["生活"],
                    description="定稿描述原文",
                    thumbnail_path="cover.jpg",
                )

    import asyncio
    asyncio.run(run())
    assert captured.get("main") is True
    init = captured["init"]
    assert init["title"] == "快手标题"
    assert init["desc"] == "定稿描述原文"
    assert init["thumbnail_path"] == "resolved:cover.jpg"
    sig = inspect.signature(ks_upload_mod.KuaishouUpload.upload).parameters
    assert "description" in sig and "thumbnail_path" in sig


def test_kuaishou_description_box_keeps_verbatim_desc():
    from uploader.ks_uploader.main_refactored import _kuaishou_description_box_text
    assert _kuaishou_description_box_text("标题", "定稿描述") == "标题\n定稿描述"
    assert _kuaishou_description_box_text("同一段", "同一段") == "同一段"
    assert _kuaishou_description_box_text("标题", "") == "标题"
