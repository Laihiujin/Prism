"""小红书预览模式与发布护栏的单元测试（不启动浏览器、不触网）。"""
import asyncio

import pytest

import fastapi_app.services.tool_catalog  # noqa: F401  (import order for publish_tools)
from fastapi_app.services.publish_tools import build_publish_tool_specs
from uploader.xiaohongshu_uploader.main_refactored import (
    XHS_ORIGINAL_LABEL_RE,
    XHS_PUBLISH_BUTTON_TEXT_RE,
    XiaoHongShuVideo,
    XiaohongshuPublishBlocked,
    XiaohongshuValidationError,
    is_publish_request,
    validate_xhs_meta,
    xhs_preview_dir,
)


def test_preview_tool_registered():
    names = {spec.name for spec in build_publish_tool_specs()}
    assert "preview_xiaohongshu" in names


def test_title_over_limit_raises():
    with pytest.raises(XiaohongshuValidationError, match="标题 21 字"):
        validate_xhs_meta("一" * 21, [])
    validate_xhs_meta("一" * 20, [])


def test_too_many_tags_raises():
    with pytest.raises(XiaohongshuValidationError, match="话题 11 个"):
        validate_xhs_meta("ok", [f"t{i}" for i in range(11)])
    validate_xhs_meta("ok", [f"t{i}" for i in range(10)])


def test_publish_endpoint_detection():
    assert is_publish_request("POST", "https://edith.xiaohongshu.com/web_api/sns/v2/note")
    assert not is_publish_request("GET", "https://edith.xiaohongshu.com/web_api/sns/v2/note")
    assert not is_publish_request("POST", "https://edith.xiaohongshu.com/web_api/sns/v1/search/topic")


def test_exact_button_and_original_text():
    assert XHS_PUBLISH_BUTTON_TEXT_RE.match(" 发布 ")
    assert not XHS_PUBLISH_BUTTON_TEXT_RE.match("定时发布")
    assert XHS_ORIGINAL_LABEL_RE.match("原创声明")
    assert not XHS_ORIGINAL_LABEL_RE.match("原创声明 内容类型声明 发布")


def test_preview_mode_can_never_click_publish(tmp_path):
    app = XiaoHongShuVideo("t", str(tmp_path / "v.mp4"), [], 0, str(tmp_path / "c.json"), preview_only=True)

    class _NoPage:
        def __getattr__(self, name):  # 任何页面操作都说明越过了护栏
            raise AssertionError(f"page.{name} must not be touched in preview mode")

    with pytest.raises(XiaohongshuPublishBlocked):
        asyncio.run(app.click_publish_until_success(_NoPage(), "视频"))


def test_preview_dir_respects_runtime_data_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PRISM_RUNTIME_DATA_DIR", str(tmp_path))
    assert xhs_preview_dir() == tmp_path / "previews" / "xiaohongshu"


def test_inline_topic_split_keeps_text_verbatim():
    from uploader.xiaohongshu_uploader.main_refactored import _XHS_INLINE_TOPIC_RE
    line = "#双摄守护一眼AI心 #解锁品质生活"
    parts = [p for p in _XHS_INLINE_TOPIC_RE.split(line) if p]
    assert parts == ["#双摄守护一眼AI心", " ", "#解锁品质生活"]
    assert "".join(parts) == line


def test_upload_status_is_strict():
    from uploader.xiaohongshu_uploader.main_refactored import classify_xhs_upload_status as c
    assert c("视频文件 | 重新上传") == "unknown"          # 只有「重新上传」不算完成
    assert c("上传中 37%") == "uploading"
    assert c("检测为高清视频 | 上传中 99%") == "uploading"  # 有进行中标记优先
    assert c("检测为高清视频。清晰的画面能极大提升观看体验") == "done"
    assert c("上传成功") == "done"
    assert c("", ["100%"]) == "done"
    assert c("上传失败，请重试") == "failed"


def test_legacy_entry_passes_description_and_preview(monkeypatch):
    import platforms.xiaohongshu.upload as legacy_entry
    import uploader.xiaohongshu_uploader.main as legacy

    captured = {}

    class _FakeVideo:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.preview_result = {"success": True, "preview_only": True, "published": False}

        async def main(self):
            captured["main_called"] = True

    monkeypatch.setattr(legacy, "XiaoHongShuVideo", _FakeVideo)
    monkeypatch.setattr(legacy_entry, "resolve_cookie_file", lambda p: p)
    monkeypatch.setattr(legacy_entry, "resolve_video_file", lambda p: p)
    result = asyncio.run(legacy_entry.xiaohongshu_upload.upload(
        account_file="c.json", title="t", file_path="v.mp4", tags=["a"],
        description="正文第一行\n#a", preview_only=True,
    ))
    assert captured["desc"] == "正文第一行\n#a"
    assert captured["preview_only"] is True
    assert captured["main_called"]
    assert result["published"] is False


def test_legacy_thumbnail_uses_verified_xhs_flow(tmp_path):
    import uploader.xiaohongshu_uploader.main as legacy
    from uploader.xiaohongshu_uploader.main_refactored import XiaoHongShuVideo as Verified

    app = legacy.XiaoHongShuVideo("t", str(tmp_path / "v.mp4"), ["a"], 0, str(tmp_path / "c.json"),
                                  thumbnail_path="x.png", desc="d", preview_only=True)
    helper = app.meta_helper()
    assert isinstance(helper, Verified)
    assert helper.preview_only and helper.desc == "d" and helper.thumbnail_path == "x.png"


def test_cover_aspect_check_requires_portrait_within_5pct():
    from uploader.xiaohongshu_uploader.main_refactored import check_cover_aspect, pick_crop_ratio_label

    assert check_cover_aspect((900, 1200), (900, 1200))[0] is True
    assert check_cover_aspect((900, 1200), (1080, 1440))[0] is True
    assert check_cover_aspect((900, 1200), (1000, 1200))[0] is False  # 差 > 5%
    assert check_cover_aspect((900, 1200), (1200, 900))[0] is False   # 横图
    assert check_cover_aspect((900, 1200), (0, 0))[0] is False
    assert pick_crop_ratio_label(900, 1200) == "3:4"
    assert pick_crop_ratio_label(1200, 900) == "4:3"


def test_legacy_viewport_matches_refactored_default():
    from uploader.xiaohongshu_uploader import main as legacy

    assert legacy.XHS_LEGACY_VIEWPORT == {"width": 1280, "height": 720}
