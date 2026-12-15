import asyncio
from pathlib import Path

import pytest
from PIL import Image

import fastapi_app.services.tool_catalog  # noqa: F401  (import order for publish_tools)
from fastapi_app.services.publish_tools import build_publish_tool_specs
from uploader.bilibili_uploader.browser_draft import (
    main_cover_entry,
    BilibiliDraftError,
    BilibiliDraftRequest,
    draft_mismatches,
    is_submit_request,
    validate_request,
)
from uploader.douyin_uploader.main_refactored import is_publish_request, split_description_topics


def _request(tmp_path: Path, **overrides) -> BilibiliDraftRequest:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    return BilibiliDraftRequest(cookie_file="c.json", file_path=str(video), title="title", **overrides)


def _image(tmp_path: Path, name: str, size: tuple[int, int]) -> str:
    path = tmp_path / name
    Image.new("RGB", size).save(path)
    return str(path)


@pytest.mark.parametrize("url", [
    "https://member.bilibili.com/x/vu/web/add/v3?csrf=a",
    "https://member.bilibili.com/x/vu/web/edit",
    "https://member.bilibili.com/x/vu/client/add",
])
def test_bilibili_submit_endpoints_are_blocked(url):
    assert is_submit_request("POST", url)


def test_bilibili_draft_save_is_allowed():
    assert not is_submit_request("POST", "https://member.bilibili.com/x/vupre/web/draft/add")
    assert not is_submit_request("GET", "https://member.bilibili.com/x/vu/web/add/v3")


def test_douyin_publish_endpoint_is_blocked():
    assert is_publish_request("POST", "https://creator.douyin.com/web/api/media/aweme/create_v2/?a=1")
    assert not is_publish_request("POST", "https://creator.douyin.com/aweme/v1/open/publish/limit_app_groups/")


def test_channels_publish_endpoint_is_blocked():
    from uploader.tencent_uploader.main import is_publish_request as channels_publish
    assert channels_publish("POST", "https://channels.weixin.qq.com/cgi-bin/mmfinderassistant-bin/post/post_create?a=1")
    assert not channels_publish("POST", "https://channels.weixin.qq.com/cgi-bin/mmfinderassistant-bin/post/post_draft_create")


def test_only_self_and_commercial_conflict(tmp_path):
    with pytest.raises(BilibiliDraftError, match="只能选一个"):
        validate_request(_request(tmp_path, only_self=True, commercial=True, commercial_tab="其他"))


def test_commercial_defaults_to_adding_goods_after_submit(tmp_path):
    request = _request(tmp_path, commercial=True)
    validate_request(request)
    assert request.commercial_tab == "视频带货"
    assert request.commercial_option == "投稿后再添加商品"


def test_covers_need_both_ratios(tmp_path):
    with pytest.raises(BilibiliDraftError, match="同时提供"):
        validate_request(_request(tmp_path, cover_4x3=_image(tmp_path, "a.jpg", (1200, 900))))


def test_cover_ratio_is_checked(tmp_path):
    with pytest.raises(BilibiliDraftError, match="比例不符"):
        validate_request(_request(
            tmp_path,
            cover_4x3=_image(tmp_path, "a.jpg", (1920, 1080)),
            cover_16x9=_image(tmp_path, "b.jpg", (1920, 1080)),
        ))
    validate_request(_request(
        tmp_path,
        cover_4x3=_image(tmp_path, "c.jpg", (1200, 900)),
        cover_16x9=_image(tmp_path, "d.jpg", (1920, 1080)),
    ))


def test_matrix_group_needs_both_ratios(tmp_path):
    main = dict(cover_4x3=_image(tmp_path, "a.jpg", (1200, 900)), cover_16x9=_image(tmp_path, "b.jpg", (1920, 1080)))
    with pytest.raises(BilibiliDraftError, match="每组"):
        validate_request(_request(tmp_path, **main, matrix_covers=[{"cover_4x3": main["cover_4x3"]}]))


def test_matrix_save_is_read_back(tmp_path):
    main = dict(cover_4x3=_image(tmp_path, "a.jpg", (1200, 900)), cover_16x9=_image(tmp_path, "b.jpg", (1920, 1080)))
    request = _request(tmp_path, **main, matrix_covers=[{"cover_4x3": main["cover_4x3"], "cover_16x9": main["cover_16x9"]}])
    base = {"title": "title", "is_only_self": 0, "cover": "c", "cover43": "d"}
    assert any("封面矩阵" in item for item in draft_mismatches(request, base))
    pair = {"cover": "c", "cover43": "d"}
    assert draft_mismatches(request, {**base, "ab_cover_info": {"ab_covers": [pair, pair]}}) == []


def test_mismatches_report_unsaved_fields(tmp_path):
    request = _request(tmp_path, only_self=True, close_danmu=True, tags=["a"])
    view = {"title": "title", "is_only_self": 0, "up_close_danmu": False, "tag": "a,b"}
    problems = " ".join(draft_mismatches(request, view))
    assert "is_only_self" in problems and "up_close_danmu" in problems and "tag" in problems
    assert draft_mismatches(request, {"title": "title", "is_only_self": 1, "up_close_danmu": True, "tag": "a"}) == []


def test_draft_tools_are_registered_without_schedule():
    specs = {spec.name: spec for spec in build_publish_tool_specs()}
    assert "schedule" not in specs["save_draft_to_douyin"].parameters["properties"]
    assert "preview" not in specs["save_draft_to_douyin"].parameters["properties"]
    assert "schedule" not in specs["save_draft_to_bilibili"].parameters["properties"]


@pytest.mark.parametrize("html,expected", [
    ("<div><span>添加封面1</span><span>添加主封面</span></div>", "添加主封面"),
    ("<div><span>添加主封面</span><span>添加封面1</span></div>", "添加主封面"),
    ("<div><span>添加封面</span></div>", "添加封面"),
])
def test_main_cover_entry_skips_cover_matrix_slots(html, expected):
    from patchright.async_api import async_playwright

    async def run():
        async with async_playwright() as runtime:
            browser = await runtime.chromium.launch(headless=True, channel="chrome")
            try:
                page = await browser.new_page()
                await page.set_content(html)
                return await main_cover_entry(page).inner_text()
            finally:
                await browser.close()

    assert asyncio.run(run()) == expected


def test_cli_reaches_every_mcp_tool():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from fastapi_app.agent.mcp_server import _collect_tools
    from fastapi_app.services.tool_catalog import all_tools
    from prism_cli import mcp_only_tools

    assert {tool.name for tool in all_tools()} | set(mcp_only_tools()) == set(_collect_tools())


def test_layout_skill_links_complete_live_tool_inventory():
    from fastapi_app.agent.mcp_server import _collect_tools

    skill = (Path(__file__).resolve().parents[2] / "docs/hermes-skills/prism-project-layout/SKILL.md").read_text(encoding="utf-8")
    from fastapi_app.services.agent_capabilities import capability_manifest

    assert "prism capabilities" in skill
    assert {tool["name"] for tool in capability_manifest()["tools"]} == set(_collect_tools())


def test_preset_settings_reach_their_platform_and_request_wins():
    from fastapi_app.api.v1.publish.material_presets import merge_preset_settings

    preset = {"settings": {"is_only_self": 1, "tid": 95}}
    merged = merge_preset_settings({"bilibili": {"tid": 188}, "douyin": {"a": 1}}, 5, preset)
    assert merged["bilibili"] == {"is_only_self": 1, "tid": 188}
    assert merged["douyin"] == {"a": 1}
    assert merge_preset_settings(None, 2, {"settings": {"save_as_draft": True}}) == {"channels": {"save_as_draft": True}}
    assert merge_preset_settings({"x": {}}, 3, None) == {"x": {}}


def test_bilibili_close_reply_drops_selection_reply(tmp_path):
    # B站勾上关闭评论后精选评论被禁用，同时要求两者会报「勾选项状态未生效」。
    request = _request(tmp_path, close_reply=True, selection_reply=True)
    validate_request(request)
    assert request.close_reply is True
    assert request.selection_reply is None


def test_douyin_description_topics_merge_with_tags():
    body, topics = split_description_topics(
        "第一行\n第二行\n​\xa0#话题甲\xa0 ​\xa0#话题乙\xa0 #话题甲",
        ["话题乙", "#话题丙"],
    )
    assert body == "第一行\n第二行"
    assert topics == ["话题甲", "话题乙", "话题丙"]
