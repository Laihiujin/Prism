"""快手发布工具 —— 独立模块：改这里只影响快手，其他平台不受牵连。"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    block_unsupported_ai_declaration,
    ToolSpec, _common_note_params, _common_video_params, check_params,
    clean_tags, display_name, login_params, material_label_params, parse_schedule,
    reject_unknown_params, require_note_args, require_video_args, run_main,
)

NAME = "kuaishou"


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props["title"] = {
        **props["title"],
        "description": "标题。快手只有一个描述框：与 description 不同且都非空时，按「标题\\n描述」原样填入",
    }
    props["description"] = {
        **props["description"],
        "description": "描述原文。与标题写入同一个描述框，不会作为第二个字段提交",
    }
    props.update(material_label_params("快手工具还不能设置 AI 声明。"))
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _note_params() -> Dict[str, Any]:
    props = _common_note_params()
    props.update(material_label_params("快手图文工具还不能设置 AI 声明。"))
    return {"type": "object", "properties": props, "required": ["account_file", "images", "title"]}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_kuaishou")
        account_file, file_path, title = require_video_args(kwargs)
        block_unsupported_ai_declaration(NAME, kwargs)  # 本平台还不能设置 AI 声明
        tags = clean_tags(kwargs.get("tags"))
        desc = str(kwargs.get("description") or "")
        schedule = parse_schedule(kwargs.get("schedule"))
        thumbnail = str(kwargs.get("thumbnail") or "")
        debug = bool(kwargs.get("debug", False))
        headless = bool(kwargs.get("headless", True))

        from uploader.ks_uploader.main_refactored import (
            KUAISHOU_PUBLISH_STRATEGY_SCHEDULED, KSVideo, _kuaishou_description_box_text,
        )
        caption = _kuaishou_description_box_text(title, desc)
        app = KSVideo(
            title, file_path, tags, schedule, account_file,
            thumbnail_path=str(thumbnail) if thumbnail else None,
            desc=desc, debug=debug, headless=headless,
            publish_strategy=KUAISHOU_PUBLISH_STRATEGY_SCHEDULED if schedule else "immediate",
        )
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "video",
                "submitted_caption": caption,
                "platform_readback": "not_performed",
                "message": f"{display_name(NAME)} 上传流程结束；描述框原文是 submitted_caption。success 不是平台回读"}

    return handler


def _build_ks_note_app(kwargs: Dict[str, Any], *, tool_name: str, preview_only: bool = False, save_draft: bool = False):
    reject_unknown_params(kwargs, _note_params()["properties"], tool_name)
    account_file, title, images = require_note_args(kwargs)
    if not (preview_only or save_draft):
        block_unsupported_ai_declaration(NAME, kwargs)
    body = str(kwargs.get("note") or "")
    tags = clean_tags(kwargs.get("tags"))
    schedule = parse_schedule(kwargs.get("schedule"))
    debug = bool(kwargs.get("debug", False))
    headless = bool(kwargs.get("headless", True))

    from uploader.ks_uploader.main_refactored import KUAISHOU_PUBLISH_STRATEGY_SCHEDULED, KSNote
    return KSNote(
        images, body, tags, schedule, account_file, title=title,
        publish_strategy=KUAISHOU_PUBLISH_STRATEGY_SCHEDULED if schedule else "immediate",
        debug=debug, headless=headless,
        preview_only=preview_only,
        save_draft=save_draft,
    )


def _note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app = _build_ks_note_app(kwargs, tool_name="publish_note_to_kuaishou")
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "note",
                "platform_readback": "not_performed",
                "message": "快手 图文/笔记上传流程结束；success 不是平台回读"}

    return handler


def _preview_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app = _build_ks_note_app(kwargs, tool_name="preview_note_kuaishou", preview_only=True)
        await run_main(app)
        return app.preview_result or {
            "success": False, "platform": NAME, "kind": "note", "preview_only": True, "published": False,
            "message": "未拿到快手图文预览回读结果",
        }

    return handler


def _draft_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app = _build_ks_note_app(kwargs, tool_name="save_draft_note_to_kuaishou", save_draft=True)
        await run_main(app)
        return app.draft_result or {
            "success": False, "platform": NAME, "kind": "note", "saved_as": "draft", "published": False,
            "message": "未确认快手图文草稿已保存",
        }

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        headless = bool(kwargs.get("headless", False))
        from uploader.ks_uploader.main_refactored import ks_setup
        result = await ks_setup(str(account_file), handle=True, return_detail=True, headless=headless)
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
        from uploader.ks_uploader.main_refactored import cookie_auth
        valid = await cookie_auth(str(account_file))
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(name="publish_video_to_kuaishou", description="发布视频到快手。account_file 为快手账号 cookie json 路径，file_path 为本地视频。"
             "标题和描述写入同一个描述框，返回 submitted_caption。素材标为 AI 生成时拒绝。success 不是平台回读。",
             parameters=_video_params(), handler=_video_handler(), category="kuaishou_publish",
             output_summary="上传流程结束；返回描述框原文 submitted_caption。success 不是平台回读"),
    ToolSpec(name="preview_note_kuaishou", description="快手图文「预览模式」：上传图片并填写正文/话题后停在「发布」前，截图并回读页面字段；绝不点击发布，发布接口在网络层被拦截。",
             parameters=_note_params(), handler=_preview_note_handler(), category="kuaishou_publish",
             output_summary="返回快手图文页面回读与截图路径；published 恒为 False"),
    ToolSpec(name="save_draft_note_to_kuaishou", description="快手图文「存草稿」：上传图片并填写正文/话题后点击存草稿；绝不点击发布，发布接口在网络层被拦截。",
             parameters=_note_params(), handler=_draft_note_handler(), category="kuaishou_publish",
             output_summary="保存快手图文草稿并返回截图与回读；published 恒为 False"),
    ToolSpec(name="publish_note_to_kuaishou", description="发布图文/笔记到快手（图片流）。images 为本地图片路径列表，title 为题，note 为正文。",
             parameters=_note_params(), handler=_note_handler(), category="kuaishou_publish",
             output_summary="向快手发布图文/笔记；成功返回 success=True"),
    ToolSpec(name="login_to_kuaishou", description="登录快手账号并写入 account_file（storage_state）。扫码/有头交互。",
             parameters=login_params(), handler=_login_handler(), category="kuaishou_login",
             output_summary="登录快手账号；成功返回 success=True"),
    ToolSpec(name="check_account_kuaishou", description="校验快手账号登录态（account_file 是否有效）。",
             parameters=check_params(), handler=_check_handler(), category="kuaishou_login",
             output_summary="返回 快手 账号登录态是否有效"),
]
