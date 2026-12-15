"""YouTube 发布工具 —— 独立模块：改这里只影响 YouTube，其他平台不受牵连。"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    block_unsupported_ai_declaration,
    ToolSpec, _common_video_params, check_params, clean_tags, display_name,
    login_params, material_label_params, parse_schedule, reject_unknown_params,
    require_video_args, run_main,
)

NAME = "youtube"


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props["schedule"] = {
        **props["schedule"],
        "description": "定时。本工具还不能提交定时：传入非空会直接报错，不会把定时稿当成立即发布",
    }
    props.update({
        "playlist": {"type": "string", "description": "播放列表（可选）", "default": ""},
        "visibility": {"type": "string", "enum": ["public", "unlisted", "private"], "description": "可见性", "default": "public"},
        **material_label_params("YouTube 工具还不能设置 AI 声明。"),
    })
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_youtube")
        raw_schedule = kwargs.get("schedule")
        if raw_schedule not in (None, "", 0, "0"):
            parsed = parse_schedule(raw_schedule)
            if parsed:
                raise ValueError("YouTube 专用工具不会提交 schedule（定时会被丢掉）。已拒绝，避免把定时稿当成立即发布")
        account_file, file_path, title = require_video_args(kwargs)
        block_unsupported_ai_declaration(NAME, kwargs)  # 本平台还不能设置 AI 声明
        tags = clean_tags(kwargs.get("tags"))
        desc = str(kwargs.get("description") or "")
        thumbnail = str(kwargs.get("thumbnail") or "")
        debug = bool(kwargs.get("debug", False))
        headless = bool(kwargs.get("headless", True))

        from uploader.youtube_uploader.main_refactored import YouTubeVideo
        app = YouTubeVideo(
            title, file_path, tags, account_file,
            description=desc,
            thumbnail_path=str(thumbnail) if thumbnail else None,
            playlist=str(kwargs.get("playlist") or ""),
            visibility=str(kwargs.get("visibility") or "public"),
            debug=debug, headless=headless,
        )
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "video",
                "platform_readback": "not_performed",
                "message": f"{display_name(NAME)} 上传流程结束；success 不是平台回读，请到 YouTube 工作室核对标题、描述、封面和可见性"}

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        from uploader.youtube_uploader.main_refactored import youtube_setup
        result = await youtube_setup(str(account_file), handle=True, return_detail=True, headless=False)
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
        from uploader.youtube_uploader.main_refactored import cookie_auth
        valid = await cookie_auth(str(account_file))
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(name="publish_video_to_youtube", description="发布视频到 YouTube。account_file 为 YouTube 账号 cookie json 路径，file_path 为本地视频，title 为题。"
             "description / thumbnail / playlist / visibility 会传给上传器；schedule 非空直接报错。素材标为 AI 生成时拒绝。success 不是平台回读。",
             parameters=_video_params(), handler=_video_handler(), category="youtube_publish",
             output_summary="上传流程结束；success 不是平台回读。定时非空会报错"),
    ToolSpec(name="login_to_youtube", description="登录 YouTube 账号并写入 account_file（storage_state）。",
             parameters=login_params(), handler=_login_handler(), category="youtube_login",
             output_summary="登录 YouTube 账号；成功返回 success=True"),
    ToolSpec(name="check_account_youtube", description="校验 YouTube 账号登录态（account_file 是否有效）。",
             parameters=check_params(), handler=_check_handler(), category="youtube_login",
             output_summary="返回 YouTube 账号登录态是否有效"),
]
