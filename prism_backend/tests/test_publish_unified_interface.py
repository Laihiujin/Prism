"""统一发布接口：封面参数映射、B站自动走原生投稿页、素材标记 → 各平台声明、小红书原创默认值。"""
import asyncio
import inspect

import pytest
from PIL import Image

from fastapi_app.services import material_labels
from fastapi_app.services.publish_tools import _base, bilibili, channels, douyin, xiaohongshu


def _img(path, size):
    Image.new("RGB", size, (120, 80, 40)).save(path)
    return str(path)


def _handler(module, name):
    return next(spec.handler for spec in module.SPECS if spec.name == name)


@pytest.fixture(autouse=True)
def _no_material_db(monkeypatch, tmp_path):
    # 不碰真实素材库；派生封面写到临时目录
    monkeypatch.setattr(material_labels, "file_id_for_path", lambda path: None)
    monkeypatch.setenv("PRISM_RUNTIME_DATA_DIR", str(tmp_path / "runtime"))


# ---- 素材标记 → 各平台声明 --------------------------------------------------

@pytest.mark.parametrize("platform, expected", [
    ("douyin", "内容由AI生成"), ("channels", "含AI生成内容"), ("bilibili", "含AI生成内容"), ("xiaohongshu", None),
])
def test_ai_label_maps_to_platform_wording(platform, expected):
    assert material_labels.declaration_for(platform, ["ai_generated"]) == expected


def test_label_priority_and_defaults():
    assert material_labels.declaration_for("douyin", ["marketing", "fiction"]) == "虚构演绎，仅供娱乐"
    assert material_labels.declaration_for("channels", ["marketing"]) == "内容包含营销广告"
    assert material_labels.declaration_for("bilibili", []) == "内容无需标注"
    assert material_labels.declaration_for("douyin", []) is None
    assert material_labels.declaration_for("channels", []) is None


def test_explicit_declaration_cannot_bypass_ai_label():
    # P0：素材标为 AI 生成时，显式的非 AI 声明或 auto_declaration=false 都不能跳过 AI 声明
    with pytest.raises(ValueError, match="冲突"):
        _base.resolve_declaration("douyin", {"content_labels": ["ai_generated"]}, "无需添加自主声明")
    with pytest.raises(ValueError, match="auto_declaration=false"):
        _base.resolve_declaration("douyin", {"content_labels": ["ai_generated"], "auto_declaration": False})
    value, info = _base.resolve_declaration("douyin", {"content_labels": ["fiction"]}, "无需添加自主声明")
    assert value == "无需添加自主声明" and info["source"] == "explicit"
    value, info = _base.resolve_declaration("douyin", {"content_labels": ["fiction"], "auto_declaration": False})
    assert value is None and info["source"] == "auto_declaration_off"
    value, info = _base.resolve_declaration("channels", {"content_labels": ["ai_generated"]})
    assert value == "含AI生成内容" and info["source"] == "explicit_labels"


def test_label_lookup_failure_refuses_to_continue(monkeypatch):
    def boom(path):
        raise RuntimeError("db locked")
    monkeypatch.setattr(material_labels, "file_id_for_path", boom)
    with pytest.raises(ValueError, match="无标记"):
        material_labels.resolve_platform_declaration("douyin", file_path="x.mp4")
    with pytest.raises(ValueError, match="无标记"):
        material_labels.resolve_platform_declaration_labels(file_path="x.mp4")


def test_missing_material_is_still_unlabeled():
    info = material_labels.resolve_platform_declaration("bilibili", file_path="not-in-library.mp4")
    assert info["source"] == "default_no_material"
    assert info["declaration"] == "内容无需标注"
    assert info["labels"] == []


# ---- 统一封面参数 ------------------------------------------------------------

def test_unknown_cover_param_is_an_error():
    allowed = douyin._video_params()["properties"]
    with pytest.raises(ValueError, match="cover_path"):
        douyin.douyin_covers({"cover_path": "a.jpg"}, allowed)


def test_douyin_cover_mapping_and_aliases():
    allowed = douyin._video_params()["properties"]
    assert douyin.douyin_covers({"cover_landscape": "l.jpg", "cover_portrait": "p.jpg"}, allowed) == {
        "thumbnail_landscape": "l.jpg", "thumbnail_portrait": "p.jpg"}
    assert douyin.douyin_covers({"thumbnail": "p.jpg"}, allowed)["thumbnail_portrait"] == "p.jpg"
    with pytest.raises(ValueError, match="冲突"):
        douyin.douyin_covers({"cover_portrait": "a.jpg", "thumbnail_portrait": "b.jpg"}, allowed)


def test_channels_cover_and_mark_mapping():
    allowed = channels._draft_params()["properties"]
    out = channels.channels_inputs({"cover_landscape": "l.jpg", "cover_portrait": "p.jpg",
                                    "content_labels": ["ai_generated"]}, allowed)
    assert (out["cover_4x3"], out["cover_3x4"], out["video_mark"]) == ("l.jpg", "p.jpg", "含AI生成内容")
    # P0：营销标注不能顶掉 AI 标注（视频标注只能选一项）→ 报冲突，不替用户贴营销标签
    with pytest.raises(ValueError, match="冲突"):
        channels.channels_inputs({"marketing_mark": True, "content_labels": ["ai_generated"]}, allowed)
    out = channels.channels_inputs({"marketing_mark": True, "content_labels": []}, allowed)
    assert out["video_mark"] == "内容包含营销广告"
    with pytest.raises(ValueError, match="冲突"):
        channels.channels_inputs({"marketing_mark": True, "declaration": "含AI生成内容"}, allowed)


def test_bilibili_landscape_goes_by_ratio_and_derives_missing(tmp_path):
    allowed = bilibili._video_params()["properties"]
    wide = _img(tmp_path / "w.png", (1920, 1080))
    out = bilibili.bilibili_covers({"cover_landscape": wide}, allowed)
    assert out["cover_16x9"] == wide and out["cover_4x3"].endswith("_4x3.png") and out["warnings"]
    four = _img(tmp_path / "f.png", (1200, 900))
    out = bilibili.bilibili_covers({"cover_landscape": four, "cover_16x9": wide}, allowed)
    assert (out["cover_4x3"], out["cover_16x9"], out["warnings"]) == (four, wide, [])
    with pytest.raises(ValueError, match="竖版"):
        bilibili.bilibili_covers({"cover_portrait": four}, allowed)


def test_xhs_cover_and_original_default(tmp_path):
    allowed = xiaohongshu._video_params()["properties"]
    out = xiaohongshu.xhs_inputs({"cover_portrait": "p.jpg"}, allowed)
    assert out["thumbnail"] == "p.jpg" and out["declare_original"] is False
    assert xiaohongshu.xhs_inputs({"declare_original": True}, allowed)["declare_original"] is True
    with pytest.raises(ValueError, match="竖版"):
        xiaohongshu.xhs_inputs({"cover_landscape": "l.jpg"}, allowed)
    assert "手动" in xiaohongshu.xhs_inputs({"content_labels": ["ai_generated"]}, allowed)["content_declaration_todo"]


def test_xhs_original_default_matches_across_paths():
    from platforms.xiaohongshu.upload import _declare_original
    from uploader.xiaohongshu_uploader import main as legacy, main_refactored
    assert inspect.signature(main_refactored.XiaoHongShuVideo.__init__).parameters["declare_original"].default is False
    assert inspect.signature(legacy.XiaoHongShuVideo.__init__).parameters["declare_original"].default is False
    assert _declare_original({}) is False
    assert _declare_original({"platform_settings": {"declare_original": True}}) is True
    assert xiaohongshu._preview_params()["properties"]["declare_original"]["default"] is False


# ---- B站自动路由 -------------------------------------------------------------

@pytest.fixture
def captured(monkeypatch):
    calls = []

    async def fake_upload(account_file, file_path, title, desc, tags, tid, schedule, kwargs, files=None, part_titles=None):
        calls.append({"tid": tid, "kwargs": kwargs, "ps": bilibili._python_upload_kwargs(kwargs)["platform_settings"]})
        return {"success": True}

    monkeypatch.setattr(bilibili, "_run_python_upload", fake_upload)
    return calls


def _video(tmp_path):
    path = tmp_path / "v.mp4"
    path.write_bytes(b"0")
    return str(path)


def test_bilibili_dual_cover_and_labels_route_to_native(tmp_path, captured):
    wide = _img(tmp_path / "w.png", (1920, 1080))
    result = asyncio.run(_handler(bilibili, "publish_video_to_bilibili")(
        account_file="a.json", file_path=_video(tmp_path), title="t", category="科技数码",
        cover_landscape=wide, content_labels=["ai_generated"]))
    ps = captured[0]["ps"]
    assert result["routing"]["native_page"] is True
    assert ps["native_page"] is True and ps["category"] == "科技数码"
    assert ps["cover_16x9"] == wide and ps["cover_4x3"]
    assert ps["creation_statement"] == "含AI生成内容"


def test_bilibili_commercial_keeps_commercial_flag(tmp_path, captured):
    asyncio.run(_handler(bilibili, "publish_video_to_bilibili")(
        account_file="a.json", file_path=_video(tmp_path), title="t", tid=188, commercial=True,
        commercial_tab="其他", commercial_industry="3C及电器", commercial_brand="示例品牌", commercial_form="定制软广",
        auto_declaration=False))
    ps = captured[0]["ps"]
    assert ps["commercial"] is True and ps["native_page"] is False
    assert ps["commercial_form"] == "定制软广" and ps["creation_statement"] == "内容无需标注"


def test_bilibili_plain_upload_is_not_rerouted(tmp_path, captured, monkeypatch):
    class Done:
        returncode = 0
    import uploader.bilibili_uploader.runtime as runtime
    monkeypatch.setattr(runtime, "run_biliup_command", lambda command: Done())
    result = asyncio.run(_handler(bilibili, "publish_video_to_bilibili")(
        account_file="a.json", file_path=_video(tmp_path), title="t", tid=95))
    assert captured == [] and result["routing"]["native_page"] is False


def test_bilibili_native_with_schedule_is_an_error(tmp_path, captured):
    with pytest.raises(ValueError, match="定时"):
        asyncio.run(_handler(bilibili, "publish_video_to_bilibili")(
            account_file="a.json", file_path=_video(tmp_path), title="t", category="科技数码",
            schedule="2030-01-01 10:00", auto_declaration=False))


def test_bilibili_requires_some_partition(tmp_path, captured):
    with pytest.raises(ValueError, match="分区"):
        asyncio.run(_handler(bilibili, "publish_video_to_bilibili")(
            account_file="a.json", file_path=_video(tmp_path), title="t"))


def test_bilibili_multipart_rejects_native_only_fields(tmp_path):
    with pytest.raises(ValueError, match="不认识参数"):
        asyncio.run(_handler(bilibili, "publish_multipart_to_bilibili")(
            account_file="a.json", title="t", tid=95, files=[{"path": _video(tmp_path)}], category="科技数码"))


def test_every_tool_exposes_unified_params():
    for module, names in ((douyin, ("publish_video_to_douyin", "save_draft_to_douyin")),
                          (channels, ("publish_video_to_channels", "save_draft_to_channels", "preview_video_channels")),
                          (bilibili, ("publish_video_to_bilibili", "save_draft_to_bilibili")),
                          (xiaohongshu, ("publish_video_to_xiaohongshu", "preview_xiaohongshu"))):
        for spec in module.SPECS:
            if spec.name in names:
                props = spec.parameters["properties"]
                for key in ("cover_landscape", "cover_portrait", "declaration", "auto_declaration", "content_labels"):
                    assert key in props, (spec.name, key)


def test_secondary_platforms_fail_closed_on_unapplied_fields():
    from fastapi_app.services.publish_tools import baijiahao, tiktok, youtube

    assert "schedule" in youtube._video_params()["properties"]
    with pytest.raises(ValueError, match="schedule"):
        asyncio.run(_handler(youtube, "publish_video_to_youtube")(
            account_file="a.json", file_path="v.mp4", title="标题", schedule="2030-01-01 10:00",
            content_labels=[]))
    with pytest.raises(ValueError, match="description"):
        asyncio.run(_handler(baijiahao, "publish_video_to_baijiahao")(
            account_file="a.json", file_path="v.mp4", title="标题", description="正文"))
    with pytest.raises(ValueError, match="不认识参数"):
        asyncio.run(_handler(tiktok, "publish_video_to_tiktok")(
            account_file="a.json", file_path="v.mp4", title="标题", cover_landscape="a.jpg"))
    assert tiktok.tiktok_caption("标题", "正文") == "标题\n\n正文"
    assert "file_id" in tiktok._video_params()["properties"]
    assert "file_id" in youtube._video_params()["properties"]
    assert "file_id" in baijiahao._video_params()["properties"]


def test_note_publish_rejects_ai_material(tmp_path):
    image = tmp_path / "note.png"
    image.write_bytes(b"png")
    from fastapi_app.services.publish_tools import kuaishou
    with pytest.raises(ValueError, match="冲突"):
        asyncio.run(_handler(douyin, "publish_note_to_douyin")(
            account_file="a.json", images=[str(image)], title="标题",
            content_labels=["ai_generated"], declaration="无需添加自主声明"))
    with pytest.raises(ValueError, match="AI"):
        asyncio.run(_handler(kuaishou, "publish_note_to_kuaishou")(
            account_file="a.json", images=[str(image)], title="标题", content_labels=["ai_generated"]))
    with pytest.raises(ValueError, match="declaration"):
        asyncio.run(_handler(xiaohongshu, "publish_note_to_xiaohongshu")(
            account_file="a.json", images=[str(image)], title="标题", declaration="含AI生成内容"))


def test_explicit_empty_description_is_kept_and_unknown_batch_fields_fail():
    from pydantic import ValidationError
    from fastapi_app.schemas.publish import BatchPublishRequest, explicit_description

    assert explicit_description("", "ai描述") == ""
    assert explicit_description(None, "ai描述") == "ai描述"
    assert explicit_description(None, None) == ""
    payload = {
        "file_ids": [1], "accounts": ["a"], "title": "定稿", "description": "",
        "topics": ["话题"], "platform_settings": {"douyin": {"who_can_see": "公开"}},
    }
    request = BatchPublishRequest.model_validate(payload)
    assert request.description == ""
    with pytest.raises(ValidationError):
        BatchPublishRequest.model_validate({**payload, "short_title": "偷偷丢掉"})


def test_account_list_query_keeps_platform_and_status():
    from fastapi_app.services.platform_api import account_list_query

    assert account_list_query(count=50, platform="douyin", status="active") == {
        "limit": 50, "platform": "douyin", "status": "valid"}
    assert "status" not in account_list_query(status="all")
    assert "status" not in account_list_query()
    with pytest.raises(ValueError, match="状态"):
        account_list_query(status="nope")


def test_twitter_text_is_not_truncated():
    from platforms.twitter.xurl_client import compose_text

    assert compose_text("标题", "正文", ["话题"]) == "标题\n\n正文\n\n#话题"
    with pytest.raises(ValueError, match="280"):
        compose_text("字" * 281, "", [])


def test_douyin_preview_schema_keeps_visibility_and_schedule():
    from fastapi_app.services.tool_catalog import _preview_prefer, TOOLS

    props = TOOLS["douyin_preview"].parameters["properties"]
    for key in ("schedule", "who_can_see", "declaration", "file_id", "cover_landscape", "description"):
        assert key in props
    assert _preview_prefer("who_can_see", "仅自己可见", "") == "仅自己可见"
    with pytest.raises(ValueError, match="冲突"):
        _preview_prefer("who_can_see", "仅自己可见", "公开")
    with pytest.raises(ValueError, match="冲突"):
        from fastapi_app.services.tool_catalog import _preview_when
        _preview_when({"schedule": "2030-01-01 10:00", "publish_date": 1})
