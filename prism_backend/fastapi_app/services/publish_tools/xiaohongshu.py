"""小红书发布工具 —— 独立模块：改这里只影响小红书，其他平台不受牵连。"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    ToolSpec, _common_note_params, _common_video_params, check_cover_keys, check_params,
    clean_tags, display_name, login_params, parse_schedule, pick_alias, reject_unknown_params,
    require_note_args, require_video_args, resolve_declaration, run_main, unified_cover_params,
    unified_declaration_params,
)

NAME = "xiaohongshu"
# 原创声明默认不勾：与视频号（declare_original 默认 false）、B站（不改页面默认）一致；
# 品牌商单/AI 生成内容不宜默认声明原创。需要时显式传 declare_original=true。
DECLARE_ORIGINAL_DEFAULT = False
UNIFIED_PROPS: Dict[str, Any] = {
    **unified_cover_params("小红书封面必须竖版：单独传横版会报错，和竖版一起传时忽略并告警",
                           "thumbnail（竖封面 3:4；新版编辑器会自动裁成 3:4 并核对比例）"),
    **unified_declaration_params(
        "小红书「内容类型声明」工具暂不自动设置：只按素材标记在返回里给出 content_declaration_todo 提示",
        explicit_applies=False,
    ),
}


def _reject_unwritable_declaration(explicit: str) -> None:
    if str(explicit or "").strip():
        raise ValueError("小红书工具不能把 declaration 写进页面，已拒绝直接发布；"
                         "请用 preview_xiaohongshu 预览后在页面手动选择声明")


def xhs_inputs(kwargs: Dict[str, Any], allowed) -> Dict[str, Any]:
    """统一参数 → 小红书原生参数：竖封面 + 原创默认 + 内容声明提示。"""
    check_cover_keys(kwargs, allowed, NAME)
    warnings = []
    portrait = pick_alias(kwargs, "cover_portrait", "thumbnail")
    if str(kwargs.get("cover_landscape") or "").strip():
        if not portrait:
            raise ValueError("小红书封面必须是竖版（3:4）：请传 cover_portrait，不要只传 cover_landscape")
        warnings.append("小红书没有横版封面位，已忽略 cover_landscape")
    _declaration, info = resolve_declaration(NAME, kwargs, "")
    labels = info.get("labels") or []
    todo = (f"素材标记 {labels}：小红书「内容类型声明」工具不会自动设置，请在页面手动核对/选择" if labels else "")
    declare_original = kwargs.get("declare_original")
    return {"thumbnail": portrait, "warnings": warnings, "content_labels": labels, "content_declaration_todo": todo,
            "declare_original": DECLARE_ORIGINAL_DEFAULT if declare_original is None else bool(declare_original)}


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props["headless"] = {"type": "boolean", "description": "无头浏览器；小红书发布建议 false（有头）；false 可见窗口便于观察", "default": False}
    props["declare_original"] = {"type": "boolean", "description": "是否勾选原创声明（默认 false，需要时显式开启）", "default": DECLARE_ORIGINAL_DEFAULT}
    props.update(UNIFIED_PROPS)
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _preview_params() -> Dict[str, Any]:
    props = _common_video_params()
    props["headless"] = {"type": "boolean", "description": "无头浏览器；false 可见窗口便于观察", "default": True}
    props["declare_original"] = {"type": "boolean", "description": "是否勾选原创声明（默认 false，与发布一致）", "default": DECLARE_ORIGINAL_DEFAULT}
    props.pop("schedule", None)
    props.update(UNIFIED_PROPS)
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _note_params() -> Dict[str, Any]:
    props = _common_note_params()
    props.update(unified_declaration_params(
        "小红书图文同样不能把声明写进页面。发布时 declaration 非空会报错；含 ai_generated 会拒绝",
        explicit_applies=False,
    ))
    return {"type": "object", "properties": props, "required": ["account_file", "images", "title"]}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_xiaohongshu")
        _reject_unwritable_declaration(kwargs.get("declaration"))
        account_file, file_path, title = require_video_args(kwargs)
        tags = clean_tags(kwargs.get("tags"))
        desc = str(kwargs.get("description") or "")
        schedule = parse_schedule(kwargs.get("schedule"))
        inputs = xhs_inputs(kwargs, _video_params()["properties"])
        if "ai_generated" in inputs["content_labels"]:
            # 小红书「内容类型声明」工具暂不能设置：AI 素材不能直接发布出去而缺声明（开浏览器前拦下）
            raise ValueError("素材已标记 AI 生成，但小红书「内容类型声明」本工具暂不能自动设置，已拒绝直接发布；"
                             "请先用小红书预览工具核对，再在页面手动选择 AI 声明后由人工发布")
        thumbnail = inputs["thumbnail"]
        debug = bool(kwargs.get("debug", False))
        headless = bool(kwargs.get("headless", False))

        from uploader.xiaohongshu_uploader.main_refactored import XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED, XiaoHongShuVideo
        app = XiaoHongShuVideo(
            title, file_path, tags, schedule, account_file,
            thumbnail_path=str(thumbnail) if thumbnail else None,
            desc=desc, debug=debug, headless=headless,
            publish_strategy=XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED if schedule else "immediate",
            declare_original=inputs["declare_original"],
        )
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "video",
                "platform_readback": "not_performed",
                "message": f"{display_name(NAME)} 视频发布流程结束（success 不是平台回读，请读回核对）",
                "declare_original": inputs["declare_original"], "warnings": inputs["warnings"],
                "content_declaration_todo": inputs["content_declaration_todo"]}

    return handler


def _preview_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _preview_params()["properties"], "preview_xiaohongshu")
        account_file, file_path, title = require_video_args(kwargs)
        tags = clean_tags(kwargs.get("tags"))
        desc = str(kwargs.get("description") or "")
        inputs = xhs_inputs(kwargs, _preview_params()["properties"])
        thumbnail = inputs["thumbnail"]

        from uploader.xiaohongshu_uploader.main_refactored import XiaoHongShuVideo, validate_xhs_meta
        validate_xhs_meta(title, tags, desc)  # 超限直接报错，不开浏览器
        app = XiaoHongShuVideo(
            title, file_path, tags, 0, account_file,
            thumbnail_path=thumbnail or None,
            desc=desc, debug=bool(kwargs.get("debug", False)),
            headless=bool(kwargs.get("headless", True)),
            preview_only=True,
            declare_original=inputs["declare_original"],
        )
        await run_main(app)
        result = app.preview_result or {
            "success": False, "platform": NAME, "preview_only": True, "published": False,
            "message": "未拿到小红书预览回读结果",
        }
        result["warnings"] = list(result.get("warnings") or []) + inputs["warnings"]
        if str(kwargs.get("declaration") or "").strip():
            result["warnings"].append("小红书预览不会写入 declaration，请在页面手动选择内容类型声明")
        result["content_declaration_todo"] = inputs["content_declaration_todo"]
        # 预览不代表声明已设置：有标记时明确标出需要人工选择
        result["declaration_set"] = False
        result["needs_manual_declaration"] = bool(inputs["content_labels"])
        return result

    return handler


def _draft_video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _preview_params()["properties"], "save_draft_to_xiaohongshu")
        account_file, file_path, title = require_video_args(kwargs)
        tags = clean_tags(kwargs.get("tags"))
        desc = str(kwargs.get("description") or "")
        inputs = xhs_inputs(kwargs, _preview_params()["properties"])
        thumbnail = inputs["thumbnail"]

        from uploader.xiaohongshu_uploader.main_refactored import XiaoHongShuVideo, validate_xhs_meta
        validate_xhs_meta(title, tags, desc)  # 超限直接报错，不开浏览器
        app = XiaoHongShuVideo(
            title, file_path, tags, 0, account_file,
            thumbnail_path=thumbnail or None,
            desc=desc, debug=bool(kwargs.get("debug", False)),
            headless=bool(kwargs.get("headless", True)),
            save_draft=True,
            declare_original=inputs["declare_original"],
        )
        await run_main(app)
        result = app.draft_result or {
            "success": False, "platform": NAME, "kind": "video", "saved_as": "draft", "published": False,
            "message": "未确认小红书视频草稿已保存",
        }
        result["warnings"] = list(result.get("warnings") or []) + inputs["warnings"]
        if str(kwargs.get("declaration") or "").strip():
            result["warnings"].append("小红书草稿不会写入 declaration，请在页面手动选择内容类型声明")
        result["content_declaration_todo"] = inputs["content_declaration_todo"]
        result["declaration_set"] = False
        result["needs_manual_declaration"] = bool(inputs["content_labels"])
        return result

    return handler


def _build_xhs_note_app(kwargs: Dict[str, Any], *, tool_name: str, preview_only: bool = False, save_draft: bool = False):
    reject_unknown_params(kwargs, _note_params()["properties"], tool_name)
    if not (preview_only or save_draft):
        _reject_unwritable_declaration(kwargs.get("declaration"))
    account_file, title, images = require_note_args(kwargs)
    _, info = resolve_declaration(NAME, kwargs, "")
    if not (preview_only or save_draft) and "ai_generated" in (info.get("labels") or []):
        raise ValueError("素材已标记 AI 生成，但小红书「内容类型声明」本工具暂不能自动设置，已拒绝直接发布；"
                         "请先用 preview_note_xiaohongshu / save_draft_note_to_xiaohongshu 核对，再在页面手动选择 AI 声明后由人工发布")
    body = str(kwargs.get("note") or "")
    tags = clean_tags(kwargs.get("tags"))
    schedule = parse_schedule(kwargs.get("schedule"))
    debug = bool(kwargs.get("debug", False))
    headless = bool(kwargs.get("headless", preview_only or save_draft))

    from uploader.xiaohongshu_uploader.main_refactored import XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED, XiaoHongShuNote
    app = XiaoHongShuNote(
        images, body, tags, schedule, account_file, title=title,
        publish_strategy=XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED if schedule else "immediate",
        debug=debug, headless=headless,
        preview_only=preview_only,
        save_draft=save_draft,
    )
    return app, info


def _note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app, info = _build_xhs_note_app(kwargs, tool_name="publish_note_to_xiaohongshu")
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "note",
                "platform_readback": "not_performed",
                "declaration_set": False,
                "content_declaration_todo": (
                    f"素材标记 {info.get('labels')}：小红书「内容类型声明」工具不会自动设置，请在页面手动核对"
                    if info.get("labels") else ""
                ),
                "message": "小红书 图文/笔记发布流程结束（success 不是平台回读）"}

    return handler


def _preview_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app, info = _build_xhs_note_app(kwargs, tool_name="preview_note_xiaohongshu", preview_only=True)
        await run_main(app)
        result = app.preview_result or {
            "success": False, "platform": NAME, "kind": "note", "preview_only": True, "published": False,
            "message": "未拿到小红书图文预览回读结果",
        }
        result["declaration_set"] = False
        result["needs_manual_declaration"] = bool(info.get("labels"))
        result["content_declaration_todo"] = (
            f"素材标记 {info.get('labels')}：小红书「内容类型声明」工具不会自动设置，请在页面手动核对"
            if info.get("labels") else ""
        )
        return result

    return handler


def _draft_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app, info = _build_xhs_note_app(kwargs, tool_name="save_draft_note_to_xiaohongshu", save_draft=True)
        await run_main(app)
        result = app.draft_result or {
            "success": False, "platform": NAME, "kind": "note", "saved_as": "draft", "published": False,
            "message": "未确认小红书图文草稿已保存",
        }
        result["declaration_set"] = False
        result["needs_manual_declaration"] = bool(info.get("labels"))
        return result

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        headless = bool(kwargs.get("headless", False))
        from uploader.xiaohongshu_uploader.main_refactored import xiaohongshu_setup
        result = await xiaohongshu_setup(str(account_file), handle=True, return_detail=True, headless=headless)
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
        from uploader.xiaohongshu_uploader.main_refactored import cookie_auth
        valid = await cookie_auth(str(account_file))
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(name="preview_xiaohongshu", description="小红书视频「预览模式」：上传视频并填写标题/正文/话题/封面/原创声明后停在「发布」前，截图并回读页面字段；绝不点击发布，发布接口在网络层被拦截。",
             parameters=_preview_params(), handler=_preview_handler(), category="xiaohongshu_publish",
             output_summary="返回页面回读（标题/正文/话题/封面/原创）与截图路径；published 恒为 False"),
    ToolSpec(name="save_draft_to_xiaohongshu", description="小红书视频「存草稿」：上传视频并填写标题/正文/话题/封面/原创声明后点「暂存离开」存入草稿箱；绝不点击发布，发布接口在网络层被拦截。",
             parameters=_preview_params(), handler=_draft_video_handler(), category="xiaohongshu_publish",
             output_summary="保存小红书视频草稿并返回截图与回读；published 恒为 False"),
    ToolSpec(name="publish_video_to_xiaohongshu", description="发布视频到小红书。account_file 为小红书账号 cookie json 路径，file_path 为本地视频，title 为题。",
             parameters=_video_params(), handler=_video_handler(), category="xiaohongshu_publish",
             output_summary="向小红书发布单个视频；成功返回 success=True"),
    ToolSpec(name="preview_note_xiaohongshu", description="小红书图文「预览模式」：上传图片并填写标题/正文/话题后停在「发布」前，截图并回读页面字段；绝不点击发布，发布接口在网络层被拦截。",
             parameters=_note_params(), handler=_preview_note_handler(), category="xiaohongshu_publish",
             output_summary="返回小红书图文页面回读与截图路径；published 恒为 False"),
    ToolSpec(name="save_draft_note_to_xiaohongshu", description="小红书图文「存草稿」：上传图片并填写标题/正文/话题后点「暂存离开」存入草稿箱；绝不点击发布，发布接口在网络层被拦截。",
             parameters=_note_params(), handler=_draft_note_handler(), category="xiaohongshu_publish",
             output_summary="保存小红书图文草稿并返回截图与回读；published 恒为 False"),
    ToolSpec(name="publish_note_to_xiaohongshu", description="发布图文/笔记到小红书（图片流）。images 为本地图片路径列表，title 为题，note 为正文。",
             parameters=_note_params(), handler=_note_handler(), category="xiaohongshu_publish",
             output_summary="向小红书发布图文/笔记；成功返回 success=True"),
    ToolSpec(name="login_to_xiaohongshu", description="登录小红书账号并写入 account_file（storage_state）。扫码/有头交互。",
             parameters=login_params(), handler=_login_handler(), category="xiaohongshu_login",
             output_summary="登录小红书账号；成功返回 success=True"),
    ToolSpec(name="check_account_xiaohongshu", description="校验小红书账号登录态（account_file 是否有效）。",
             parameters=check_params(), handler=_check_handler(), category="xiaohongshu_login",
             output_summary="返回 小红书 账号登录态是否有效"),
]
