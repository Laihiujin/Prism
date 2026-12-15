"""各平台图文发布预设、草稿、预览工具注册与行为测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi_app.services.note_presets import (
    delete_note_preset,
    get_note_preset,
    list_note_presets,
    save_note_preset,
)
from fastapi_app.services.tool_catalog import TOOLS


def test_note_draft_preview_and_preset_tools_registered():
    expected_tools = {
        "save_draft_to_xiaohongshu",
        "preview_bilibili",
        "preview_note_bilibili",
        "save_draft_note_to_bilibili",
        "preview_note_douyin",
        "save_draft_note_to_douyin",
        "preview_note_xiaohongshu",
        "save_draft_note_to_xiaohongshu",
        "preview_note_kuaishou",
        "save_draft_note_to_kuaishou",
        "preview_note_wechat_mp",
        "save_draft_note_to_wechat_mp",
        "check_account_wechat_mp",
        "save_note_preset",
        "list_note_presets",
        "delete_note_preset",
    }
    missing = expected_tools - set(TOOLS.keys())
    assert not missing, f"缺少图文工具注册: {sorted(missing)}"


def test_note_preset_crud_and_platform_filter(tmp_path: Path):
    res_dy = save_note_preset(
        preset_id="dy_note_1",
        preset_name="抖音产品图文模板",
        platform="douyin",
        title="双摄守护家",
        note="正文内容",
        tags=["#智能锁", "门锁"],
        images=["/tmp/a.jpg", "/tmp/b.jpg"],
        image_file_ids=[11, 12],
        declaration="AI生成",
        settings_data={"who_can_see": "仅自己可见", "bgm": "轻音乐"},
        base_dir=tmp_path,
    )
    assert res_dy["success"] is True
    assert res_dy["preset"]["tags"] == ["智能锁", "门锁"]
    assert res_dy["preset"]["image_file_ids"] == [11, 12]

    save_note_preset(
        preset_id="all_note_1",
        preset_name="全平台通用图文模板",
        platform="all",
        title="通用标题",
        note="通用正文",
        base_dir=tmp_path,
    )

    dy_list = list_note_presets(platform="douyin", base_dir=tmp_path)
    assert dy_list["count"] == 2
    xhs_list = list_note_presets(platform="xiaohongshu", base_dir=tmp_path)
    assert xhs_list["count"] == 1
    assert xhs_list["presets"][0]["preset_id"] == "all_note_1"

    fetched = get_note_preset("dy_note_1", base_dir=tmp_path)
    assert fetched is not None
    assert fetched["declaration"] == "AI生成"
    assert fetched["settings"]["bgm"] == "轻音乐"

    deleted = delete_note_preset("dy_note_1", base_dir=tmp_path)
    assert deleted["success"] is True
    assert get_note_preset("dy_note_1", base_dir=tmp_path) is None


def test_note_preview_and_draft_reject_unknown_params():
    for name in (
        "save_draft_to_xiaohongshu",
        "preview_bilibili",
        "preview_note_bilibili",
        "save_draft_note_to_bilibili",
        "preview_note_douyin",
        "save_draft_note_to_douyin",
        "preview_note_xiaohongshu",
        "save_draft_note_to_xiaohongshu",
        "preview_note_kuaishou",
        "save_draft_note_to_kuaishou",
        "preview_note_wechat_mp",
        "save_draft_note_to_wechat_mp",
        "check_account_wechat_mp",
    ):
        spec = TOOLS[name]
        try:
            asyncio.run(spec.handler(nonexistent_flag=True))
            raise AssertionError(f"{name} 应拒绝未知参数")
        except ValueError as exc:
            assert "nonexistent_flag" in str(exc) or "不认识" in str(exc) or "未知" in str(exc)


def test_wechat_mp_note_preset_and_guards(tmp_path: Path):
    res = save_note_preset(
        preset_id="mp_note_1",
        preset_name="公众号新品图文",
        platform="wechat_mp",
        title="新品发布图文",
        note="正文内容",
        tags=["智能锁"],
        settings_data={"author": "品牌官方", "digest": "摘要", "mode": "article"},
        base_dir=tmp_path,
    )
    assert res["success"] is True
    listed = list_note_presets(platform="wechat_mp", base_dir=tmp_path)
    assert listed["count"] == 1
    assert listed["presets"][0]["preset_id"] == "mp_note_1"

    from uploader.wechat_mp_uploader import (
        WechatMPNote,
        WechatMPPublishBlocked,
        is_wechat_mp_draft_write_request,
        is_wechat_mp_publish_request,
    )

    assert is_wechat_mp_publish_request("POST", "https://mp.weixin.qq.com/cgi-bin/masssend?t=ajax-response")
    assert is_wechat_mp_publish_request("POST", "https://mp.weixin.qq.com/cgi-bin/freepublish?action=publish")
    assert not is_wechat_mp_publish_request("POST", "https://mp.weixin.qq.com/cgi-bin/operate_appmsg?sub=create")
    assert is_wechat_mp_draft_write_request("POST", "https://mp.weixin.qq.com/cgi-bin/operate_appmsg?sub=create")
    assert not is_wechat_mp_draft_write_request("GET", "https://mp.weixin.qq.com/cgi-bin/operate_appmsg?sub=create")

    try:
        WechatMPNote(account_file="a.json", title="test", preview_only=False, save_draft=False)
        raise AssertionError("微信公众号工具不应允许直接发布模式")
    except WechatMPPublishBlocked:
        pass


def test_bilibili_preview_guard_and_xhs_video_draft_guard():
    from uploader.bilibili_uploader.article_draft import (
        is_article_draft_write_request,
        is_article_submit_request,
    )
    from uploader.bilibili_uploader.browser_draft import is_draft_write_request, is_submit_request
    from uploader.xiaohongshu_uploader.main_refactored import XiaohongshuPublishBlocked, XiaoHongShuVideo

    assert is_submit_request("POST", "https://member.bilibili.com/x/vu/web/add")
    assert is_draft_write_request("POST", "https://member.bilibili.com/x/vupre/web/draft/add")
    assert not is_draft_write_request("GET", "https://member.bilibili.com/x/vupre/web/draft/view?id=1")
    assert is_article_submit_request("POST", "https://member.bilibili.com/x/article/creative/article/addup")
    assert is_article_draft_write_request("POST", "https://member.bilibili.com/x/article/creative/draft/addup")
    assert not is_article_draft_write_request("GET", "https://member.bilibili.com/x/article/creative/draft/addup")

    video = XiaoHongShuVideo("测试标题", "dummy.mp4", [], 0, "dummy.json", save_draft=True)
    try:
        asyncio.run(video.click_publish_until_success(None, "视频"))
        raise AssertionError("save_draft=True 时禁止点击发布")
    except XiaohongshuPublishBlocked:
        pass
