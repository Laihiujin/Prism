"""视频号（channels / tencent）发布工具 —— 独立模块：改这里只影响视频号，其他平台不受牵连。"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    ToolSpec, _common_video_params, check_cover_keys, check_params, clean_tags, display_name,
    login_params, parse_schedule, pick_alias, reject_unknown_params, require_video_args,
    resolve_declaration, run_main, unified_cover_params, unified_declaration_params,
)

NAME = "channels"
MARKETING_MARK = "内容包含营销广告"
# 统一参数：cover_landscape / cover_portrait + declaration / auto_declaration / content_labels / file_id
UNIFIED_PROPS: Dict[str, Any] = {
    **unified_cover_params("cover_4x3（4:3 分享卡片）", "cover_3x4（3:4 个人主页卡片）"),
    **unified_declaration_params("视频号视频标注原文：含AI生成内容 / 内容为虚构剧情，仅供娱乐 / 个人观点，仅供参考 / "
                                 "内容包含营销广告 / 内容为自行拍摄 / 内容为转载（等同旧参数 video_mark）"),
}


def channels_inputs(kwargs: Dict[str, Any], allowed) -> Dict[str, Any]:
    """统一参数 → 视频号原生参数（封面 + 视频标注）。"""
    check_cover_keys(kwargs, allowed, NAME)
    covers = {
        "cover_4x3": pick_alias(kwargs, "cover_landscape", "cover_4x3"),
        "cover_3x4": pick_alias(kwargs, "cover_portrait", "cover_3x4", "thumbnail"),
    }
    explicit = pick_alias(kwargs, "declaration", "video_mark")
    if kwargs.get("marketing_mark"):
        if explicit and explicit != MARKETING_MARK:
            raise ValueError("视频标注只能选一项，marketing_mark 与 declaration/video_mark 冲突")
        explicit = MARKETING_MARK
    mark, info = resolve_declaration(NAME, kwargs, explicit)
    return {**covers, "video_mark": mark or "", "declaration_source": info}


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props.update({
        "short_title": {"type": "string", "description": "短标题（可选）", "default": ""},
        "category": {"type": "integer", "description": "分类 ID（可选）", "default": 0},
        "video_mark": {"type": "string", "description": "视频标注，如 含AI生成内容", "default": ""},
        "declare_original": {"type": "boolean", "description": "显式声明原创", "default": False},
        "cover_3x4": {"type": "string", "description": "个人主页卡片封面（3:4）本地路径；留空则用平台自动截帧", "default": ""},
        "cover_4x3": {"type": "string", "description": "分享卡片封面（4:3）本地路径", "default": ""},
        "marketing_mark": {"type": "boolean", "description": "视频标注：内容包含营销广告（等同 declaration=内容包含营销广告）", "default": False},
    })
    props.update(UNIFIED_PROPS)
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_channels")
        account_file, file_path, title = require_video_args(kwargs)
        tags = clean_tags(kwargs.get("tags"))
        schedule = parse_schedule(kwargs.get("schedule"))
        # thumbnail 是 3:4 主页卡片封面的旧别名
        inputs = channels_inputs(kwargs, _video_params()["properties"])
        cover_3x4, cover_4x3 = inputs["cover_3x4"], inputs["cover_4x3"]

        from uploader.tencent_uploader.main import TencentVideo
        app = TencentVideo(
            title, file_path, tags, schedule, account_file,
            category=kwargs.get("category") or None,
            description=str(kwargs.get("description") or ""),
            cover_3x4=cover_3x4,
            cover_4x3=cover_4x3,
            video_mark=inputs["video_mark"],
            declare_original=bool(kwargs.get("declare_original")),
            short_title=str(kwargs.get("short_title") or ""),
            headless=kwargs.get("headless"),
        )
        await run_main(app)
        extra = {"platform": NAME, "kind": "video", "verified_fields": False,
                 "covers": {"cover_3x4": cover_3x4, "cover_4x3": cover_4x3},
                 "video_mark": inputs["video_mark"], "declaration_source": inputs["declaration_source"]}
        outcome = getattr(app, "publish_result", None)
        if not (isinstance(outcome, dict) and outcome.get("success") is True and outcome.get("status") == "submitted"):
            # 没有明确的提交证据：如实返回未知/失败，绝不报成功，也不要自动重试发表
            base = outcome if isinstance(outcome, dict) else {
                "status": "unknown", "needs_verification": True,
                "message": "视频号发表流程没有返回明确结果，请到视频号助手核实，不要直接重试"}
            return {**base, **extra, "success": False}
        # 视频号只确认跳到了作品列表页；封面/短标题/标注是否生效必须到作品管理读回
        return {**outcome, **extra, "success": True,
                "readback_required": True,
                "message": f"{display_name(NAME)} 已点发表并进入作品列表（status=submitted 只是页面跳转，platform_readback=not_performed）；封面/短标题/标注请到作品管理读回核对"}

    return handler


def _draft_params() -> Dict[str, Any]:
    props = {key: value for key, value in _common_video_params().items() if key not in ("schedule", "thumbnail")}
    props.update({
        "short_title": {"type": "string", "description": "短标题（6-16 字，可选）；留空则从标题推导", "default": ""},
        "cover_3x4": {"type": "string", "description": "个人主页卡片封面（3:4）本地路径", "default": ""},
        "cover_4x3": {"type": "string", "description": "分享卡片封面（4:3）本地路径", "default": ""},
        "marketing_mark": {"type": "boolean", "description": "视频标注：内容包含营销广告", "default": False},
        "video_mark": {"type": "string", "description": "视频标注文字，如 含AI生成内容", "default": ""},
        "declare_original": {"type": "boolean", "description": "显式声明原创并确认平台原创声明条款", "default": False},
    })
    props.update(UNIFIED_PROPS)
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _draft_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _draft_params()["properties"], "save_draft_to_channels")
        account_file, file_path, title = require_video_args(kwargs)
        inputs = channels_inputs(kwargs, _draft_params()["properties"])
        from uploader.tencent_uploader.main import TencentVideo
        app = TencentVideo(
            title, file_path, clean_tags(kwargs.get("tags")), 0, account_file,
            description=str(kwargs.get("description") or ""),
            cover_3x4=inputs["cover_3x4"],
            cover_4x3=inputs["cover_4x3"],
            video_mark=inputs["video_mark"],
            declare_original=bool(kwargs.get("declare_original")),
            save_draft=True,
            short_title=str(kwargs.get("short_title") or ""),
            headless=bool(kwargs.get("headless", True)),
            debug=bool(kwargs.get("debug", False)),
        )
        await run_main(app)
        result = app.draft_result or {"success": False, "platform": NAME, "published": False, "message": "未确认草稿已保存"}
        result["video_mark"] = inputs["video_mark"]
        result["declaration_source"] = inputs["declaration_source"]
        return result

    return handler


def _preview_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _draft_params()["properties"], "preview_video_channels")
        account_file, file_path, title = require_video_args(kwargs)
        inputs = channels_inputs(kwargs, _draft_params()["properties"])
        from uploader.tencent_uploader.main import TencentVideo
        app = TencentVideo(
            title, file_path, clean_tags(kwargs.get("tags")), 0, account_file,
            description=str(kwargs.get("description") or ""),
            video_mark=inputs["video_mark"],
            declare_original=bool(kwargs.get("declare_original")),
            preview_only=True,
            short_title=str(kwargs.get("short_title") or ""),
            cover_3x4=inputs["cover_3x4"],
            cover_4x3=inputs["cover_4x3"],
            headless=bool(kwargs.get("headless", True)),
        )
        await run_main(app)
        result = app.draft_result or {"success": False, "platform": NAME, "published": False, "message": "未确认手机预览"}
        result["video_mark"] = inputs["video_mark"]
        result["declaration_source"] = inputs["declaration_source"]
        return result

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        from uploader.tencent_uploader.main import weixin_setup
        result = await weixin_setup(str(account_file), handle=True)
        success = result.get("success") if isinstance(result, dict) else bool(result)
        return {"success": bool(success), "account_file": account_file, "message": (result.get("message") if isinstance(result, dict) else "")}

    return handler


def _check_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        from pathlib import Path
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        if not Path(account_file).is_file():
            return {"success": False, "account_file": account_file, "message": "cookie 文件不存在"}
        from uploader.tencent_uploader.main import cookie_auth
        valid = await cookie_auth(str(account_file))
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(name="preview_video_channels", description="仅点击视频号手机预览，不保存草稿、不发表。发表接口被拦截。",
             parameters=_draft_params(), handler=_preview_handler(), category="channels_publish",
             output_summary="请求手机预览；published 恒为 False"),
    ToolSpec(name="save_draft_to_channels", description="把视频存入视频号草稿箱（点「保存草稿」，不发表，发表接口被拦截）。支持双封面、视频标注及显式原创声明。",
             parameters=_draft_params(), handler=_draft_handler(), category="channels_publish",
             output_summary="保存视频号草稿；published 恒为 False"),
    ToolSpec(name="publish_video_to_channels", description="发布视频到视频号。account_file 为视频号账号 cookie json 路径，file_path 为本地视频，title 为题。"
             "success 且 status=submitted 只表示页面跳到了作品列表（platform_readback=not_performed，verified_fields=false），不是平台回读。",
             parameters=_video_params(), handler=_video_handler(), category="channels_publish",
             output_summary="点了发表并跳到作品列表时 success=True；这不是平台回读"),
    ToolSpec(name="login_to_channels", description="登录视频号账号并写入 account_file（storage_state）。",
             parameters=login_params(), handler=_login_handler(), category="channels_login",
             output_summary="登录视频号账号；成功返回 success=True"),
    ToolSpec(name="check_account_channels", description="校验视频号账号登录态（account_file 是否有效）。",
             parameters=check_params(), handler=_check_handler(), category="channels_login",
             output_summary="返回 视频号 账号登录态是否有效"),
]
