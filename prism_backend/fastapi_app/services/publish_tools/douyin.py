"""抖音发布工具 —— 独立模块：改这里只影响抖音，其他平台不受牵连。"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    ToolSpec, _common_note_params, _common_video_params, check_cover_keys, check_params,
    clean_tags, display_name, login_params, parse_schedule, pick_alias, reject_unknown_params,
    require_note_args, require_video_args, resolve_declaration, run_main, unified_cover_params,
    unified_declaration_params,
)

NAME = "douyin"
MARKETING_DECLARATION = "内容含营销推广信息"
# 统一参数：cover_landscape / cover_portrait + declaration / auto_declaration / content_labels / file_id
UNIFIED_PROPS: Dict[str, Any] = {
    **unified_cover_params("thumbnail_landscape（横封面 4:3）", "thumbnail_portrait（竖封面 3:4）"),
    **unified_declaration_params("抖音自主声明原文：内容由AI生成 / 内容为个人观点或见解 / 内容为转载信息 / "
                                 "内容含营销推广信息 / 虚构演绎，仅供娱乐 / 无需添加自主声明"),
}


def douyin_covers(kwargs: Dict[str, Any], allowed) -> Dict[str, str]:
    """统一封面参数 → 抖音原生参数。旧参数名仍可用；未知封面参数名直接报错。"""
    check_cover_keys(kwargs, allowed, NAME)
    return {
        "thumbnail_landscape": pick_alias(kwargs, "cover_landscape", "thumbnail_landscape"),
        "thumbnail_portrait": pick_alias(kwargs, "cover_portrait", "thumbnail_portrait", "thumbnail"),
    }


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props.update({
        "thumbnail_landscape": {"type": "string", "description": "横版封面图片（可选）", "default": ""},
        "thumbnail_portrait": {"type": "string", "description": "竖版封面图片（可选）", "default": ""},
        "product_link": {"type": "string", "description": "商品链接（购物车）", "default": ""},
        "product_title": {"type": "string", "description": "商品短标题", "default": ""},
        "declaration": {"type": "string", "description": "自主声明内容（如 '内容由AI生成'）", "default": ""},
        "location": {"type": "string", "description": "地理位置 POI", "default": ""},
        "random_cover": {"type": "boolean", "description": "随机选推荐封面", "default": False},
        "mini_program_link": {"type": "string", "description": "小程序链接", "default": ""},
        "mini_program_title": {"type": "string", "description": "小程序标题", "default": ""},
        "mini_program_name": {"type": "string", "description": "挂载小程序/对象名", "default": ""},
        "mini_program_type": {"type": "string", "description": "挂载对象类型", "default": ""},
        "who_can_see": {"type": "string", "description": "谁可以看：公开/好友可见/仅自己可见", "default": ""},
        "save_permission": {"type": "string", "description": "保存权限：允许/不允许", "default": ""},
        "hotspot": {"type": "string", "description": "关联热点词", "default": ""},
        "collection": {"type": "string", "description": "合集名/不选择合集", "default": ""},
        "cover_orientation": {"type": "string", "enum": ["landscape", "portrait"], "description": "封面朝向", "default": "landscape"},
        "cover_file": {"type": "string", "description": "自定义封面文件路径", "default": ""},
        "preview": {"type": "boolean", "description": "预览模式：跑到发布前停住，绝不真正发布", "default": False},
    })
    props.update(UNIFIED_PROPS)
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _note_params() -> Dict[str, Any]:
    props = _common_note_params()
    props.update({
        "bgm": {"type": "string", "description": "BGM 音乐名（可选）", "default": ""},
        "declaration": {"type": "string", "description": "自主声明内容", "default": ""},
        "location": {"type": "string", "description": "地理位置 POI", "default": ""},
        "collection": {"type": "string", "description": "合集名/不加入合集", "default": ""},
        "who_can_see": {"type": "string", "description": "谁可以看：公开/好友可见/仅自己可见", "default": ""},
        "save_permission": {"type": "string", "description": "保存权限：允许/不允许", "default": ""},
        "hotspot": {"type": "string", "description": "关联热点词", "default": ""},
        "mini_program_name": {"type": "string", "description": "挂载小程序/游戏/应用名", "default": ""},
        "mini_program_type": {"type": "string", "description": "挂载对象类型", "default": ""},
        "cover_file": {"type": "string", "description": "封面图片本地路径（可选）", "default": ""},
        "cover_orientation": {"type": "string", "enum": ["landscape", "portrait"], "description": "封面朝向", "default": "landscape"},
        **unified_declaration_params("抖音图文自主声明原文与视频相同。图文没有 cover_landscape / cover_portrait，封面用 cover_file。"),
    })
    return {"type": "object", "properties": props, "required": ["account_file", "images", "title"]}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_douyin")
        account_file, file_path, title = require_video_args(kwargs)
        tags = clean_tags(kwargs.get("tags"))
        desc = str(kwargs.get("description") or "")
        schedule = parse_schedule(kwargs.get("schedule"))
        covers = douyin_covers(kwargs, _video_params()["properties"])
        declaration, declaration_info = resolve_declaration(NAME, kwargs, kwargs.get("declaration"))
        debug = bool(kwargs.get("debug", False))
        headless = bool(kwargs.get("headless", True))

        from uploader.douyin_uploader.main_refactored import DOUYIN_PUBLISH_STRATEGY_SCHEDULED, DouYinVideo
        app = DouYinVideo(
            title, file_path, tags, schedule, account_file,
            thumbnail_landscape_path=covers["thumbnail_landscape"] or None,
            thumbnail_portrait_path=covers["thumbnail_portrait"] or None,
            productLink=str(kwargs.get("product_link") or ""),
            productTitle=str(kwargs.get("product_title") or ""),
            desc=desc,
            publish_strategy=DOUYIN_PUBLISH_STRATEGY_SCHEDULED if schedule else "immediate",
            debug=debug, headless=headless,
            declaration=declaration,
            random_cover=bool(kwargs.get("random_cover", False)),
            miniprogramLink=str(kwargs.get("mini_program_link") or ""),
            miniprogramTitle=str(kwargs.get("mini_program_title") or ""),
            location=str(kwargs.get("location") or ""),
            preview_only=bool(kwargs.get("preview", False)),
            who_can_see=str(kwargs.get("who_can_see") or ""),
            save_permission=str(kwargs.get("save_permission") or ""),
            hotspot=str(kwargs.get("hotspot") or ""),
            collection=str(kwargs.get("collection") or ""),
            cover_orientation=str(kwargs.get("cover_orientation") or "landscape"),
            cover_file=str(kwargs.get("cover_file") or ""),
            miniProgram=({"name": kwargs.get("mini_program_name"), "type": kwargs.get("mini_program_type")} if kwargs.get("mini_program_name") else None),
        )
        await run_main(app)
        preview = bool(kwargs.get("preview", False))
        return {"success": True, "platform": NAME, "kind": "video", "preview_only": preview, "published": not preview,
                "platform_readback": "not_performed",
                "message": "抖音预览结束，已停在「发布」前，未发布" if preview else f"{display_name(NAME)} 视频发布流程结束（success 不是平台回读，请读回核对）",
                "covers": covers, "declaration": declaration, "declaration_source": declaration_info}

    return handler


def _draft_params() -> Dict[str, Any]:
    params = _video_params()
    props = {key: value for key, value in params["properties"].items() if key not in ("preview", "schedule")}
    props["marketing_declaration"] = {"type": "boolean", "description": "声明内容含营销推广信息（等于 declaration=内容含营销推广信息）", "default": False}
    props["paid_price"] = {"type": "number", "description": "付费视频售价（元）；发布后不可改。协议需用户本人在页面勾选", "default": 0}
    props["paid_title"] = {"type": "string", "description": "付费视频商品标题（最多 28 字）", "default": ""}
    props["paid_free_trial"] = {"type": "boolean", "description": "付费视频是否有试看", "default": False}
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _draft_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _draft_params()["properties"], "save_draft_to_douyin")
        account_file, file_path, title = require_video_args(kwargs)
        explicit = str(kwargs.get("declaration") or "").strip()
        if kwargs.get("marketing_declaration"):
            if explicit and explicit != MARKETING_DECLARATION:
                raise ValueError("自主声明只能选一项，marketing_declaration 与 declaration 冲突")
            explicit = MARKETING_DECLARATION
        declaration, declaration_info = resolve_declaration(NAME, kwargs, explicit)
        covers = douyin_covers(kwargs, _draft_params()["properties"])
        if kwargs.get("product_link") and not kwargs.get("product_title"):
            raise ValueError("商品链接需同时提供 product_title")
        from uploader.douyin_uploader.main_refactored import DouYinVideo
        app = DouYinVideo(
            title, file_path, clean_tags(kwargs.get("tags")), 0, account_file,
            thumbnail_landscape_path=covers["thumbnail_landscape"] or None,
            thumbnail_portrait_path=covers["thumbnail_portrait"] or None,
            productLink=str(kwargs.get("product_link") or ""),
            productTitle=str(kwargs.get("product_title") or ""),
            desc=str(kwargs.get("description") or ""),
            headless=bool(kwargs.get("headless", True)),
            declaration=declaration,
            location=str(kwargs.get("location") or ""),
            who_can_see=str(kwargs.get("who_can_see") or ""),
            save_permission=str(kwargs.get("save_permission") or ""),
            hotspot=str(kwargs.get("hotspot") or ""),
            collection=str(kwargs.get("collection") or ""),
            save_draft=True,
            paid_video=({"price": kwargs["paid_price"], "title": kwargs.get("paid_title"), "free_trial": bool(kwargs.get("paid_free_trial"))} if kwargs.get("paid_price") else None),
        )
        await run_main(app)
        result = app.draft_result or {"success": False, "platform": NAME, "published": False, "message": "未确认草稿已保存"}
        result["declaration"] = declaration
        result["declaration_source"] = declaration_info
        return result

    return handler


def _build_douyin_note_app(kwargs: Dict[str, Any], *, tool_name: str, preview_only: bool = False, save_draft: bool = False):
    reject_unknown_params(kwargs, _note_params()["properties"], tool_name)
    account_file, title, images = require_note_args(kwargs)
    declaration, declaration_info = resolve_declaration(NAME, kwargs, kwargs.get("declaration"))
    body = str(kwargs.get("note") or "")
    tags = clean_tags(kwargs.get("tags"))
    schedule = parse_schedule(kwargs.get("schedule"))
    debug = bool(kwargs.get("debug", False))
    headless = bool(kwargs.get("headless", True))

    from uploader.douyin_uploader.main_refactored import DOUYIN_PUBLISH_STRATEGY_SCHEDULED, DouYinNote
    app = DouYinNote(
        images, body, tags, schedule, account_file, title=title,
        publish_strategy=DOUYIN_PUBLISH_STRATEGY_SCHEDULED if schedule else "immediate",
        debug=debug, headless=headless,
        bgm=str(kwargs.get("bgm") or ""),
        declaration=declaration,
        location=str(kwargs.get("location") or ""),
        collection=(kwargs.get("collection") or None),
        who_can_see=str(kwargs.get("who_can_see") or ""),
        save_permission=str(kwargs.get("save_permission") or ""),
        hotspot=str(kwargs.get("hotspot") or ""),
        mini_program=(
            {"name": kwargs.get("mini_program_name"), "type": kwargs.get("mini_program_type")}
            if kwargs.get("mini_program_name")
            else None
        ),
        cover_file=str(kwargs.get("cover_file") or ""),
        cover_orientation=str(kwargs.get("cover_orientation") or "landscape"),
        preview_only=preview_only,
        save_draft=save_draft,
    )
    return app, declaration, declaration_info


def _note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app, declaration, declaration_info = _build_douyin_note_app(kwargs, tool_name="publish_note_to_douyin")
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "note",
                "platform_readback": "not_performed",
                "declaration": declaration, "declaration_source": declaration_info,
                "message": "抖音 图文/笔记发布流程结束（success 不是平台回读）"}

    return handler


def _preview_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app, declaration, declaration_info = _build_douyin_note_app(
            kwargs, tool_name="preview_note_douyin", preview_only=True
        )
        await run_main(app)
        result = app.preview_result or {"success": False, "platform": NAME, "kind": "note", "published": False, "message": "未拿到抖音图文预览结果"}
        result["declaration"] = declaration
        result["declaration_source"] = declaration_info
        return result

    return handler


def _draft_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app, declaration, declaration_info = _build_douyin_note_app(
            kwargs, tool_name="save_draft_note_to_douyin", save_draft=True
        )
        await run_main(app)
        result = app.draft_result or {"success": False, "platform": NAME, "kind": "note", "published": False, "message": "未确认抖音图文草稿已保存"}
        result["declaration"] = declaration
        result["declaration_source"] = declaration_info
        return result

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        headless = bool(kwargs.get("headless", False))
        from uploader.douyin_uploader.main_refactored import douyin_setup
        result = await douyin_setup(str(account_file), handle=True, return_detail=True, headless=headless)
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
        from uploader.douyin_uploader.main_refactored import cookie_auth
        valid = await cookie_auth(str(account_file))
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(
        name="save_draft_to_douyin",
        description="把视频存为抖音草稿（点「暂存离开」，绝不发布，发布接口被拦截）。thumbnail_landscape=4:3、thumbnail_portrait=3:4 可同时上传；"
                    "marketing_declaration 声明营销推广；账号已有草稿时报错不覆盖。草稿保存在该账号的浏览器状态内，上传页「继续编辑」找回。",
        parameters=_draft_params(),
        handler=_draft_handler(),
        category="douyin_publish",
        output_summary="保存抖音草稿；published 恒为 False",
    ),
    ToolSpec(
        name="publish_video_to_douyin",
        description="发布视频到抖音。account_file 为抖音账号 cookie json 路径，file_path 为本地视频，title 为题；"
                    "支持商品链接、自主声明、位置、随机封面、小程序挂载、谁可以看、保存权限、关联热点、合集、封面朝向等。",
        parameters=_video_params(),
        handler=_video_handler(),
        category="douyin_publish",
        output_summary="上传或预览流程结束；success 不是平台回读。标题超 30 字、换行或含 # 会在上传前报错",
    ),
    ToolSpec(
        name="preview_note_douyin",
        description="抖音图文「预览模式」：上传图片并填写标题/正文/话题/声明/位置等后停在「发布」前，截图并回读页面字段；绝不点击发布，发布接口被拦截。",
        parameters=_note_params(),
        handler=_preview_note_handler(),
        category="douyin_publish",
        output_summary="返回抖音图文页面回读与截图路径；published 恒为 False",
    ),
    ToolSpec(
        name="save_draft_note_to_douyin",
        description="把图文存为抖音草稿（点「暂存离开」，绝不发布，发布接口被拦截）。账号已有草稿时报错不覆盖。",
        parameters=_note_params(),
        handler=_draft_note_handler(),
        category="douyin_publish",
        output_summary="保存抖音图文草稿；published 恒为 False",
    ),
    ToolSpec(
        name="publish_note_to_douyin",
        description="发布图文/笔记到抖音（图片流）。images 为本地图片路径列表，title 为题，note 为正文。",
        parameters=_note_params(),
        handler=_note_handler(),
        category="douyin_publish",
        output_summary="向抖音发布图文/笔记；成功返回 success=True",
    ),
    ToolSpec(
        name="login_to_douyin",
        description="登录抖音账号并写入 account_file（storage_state）。扫码/有头交互。",
        parameters=login_params(),
        handler=_login_handler(),
        category="douyin_login",
        output_summary="登录抖音账号；成功返回 success=True",
    ),
    ToolSpec(
        name="check_account_douyin",
        description="校验抖音账号登录态（account_file 是否有效）。",
        parameters=check_params(),
        handler=_check_handler(),
        category="douyin_login",
        output_summary="返回 抖音 账号登录态是否有效",
    ),
]
