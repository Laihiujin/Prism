"""微信公众号（mp.weixin.qq.com）图文预览、草稿与账号校验工具 —— 独立模块。

安全原则：微信公众号仅提供「图文预览」「存草稿箱」「登录态校验」，不提供自动群发/发表工具。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict

from ._base import (
    ToolSpec,
    check_params,
    clean_tags,
    reject_unknown_params,
    run_main,
)

NAME = "wechat_mp"


def _note_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "公众号账号 cookie json 路径（mp.weixin.qq.com storage_state）"},
            "title": {"type": "string", "description": "图文标题（最多 64 字）"},
            "note": {"type": "string", "description": "图文正文内容", "default": ""},
            "images": {
                "type": "array",
                "items": {"type": "string"},
                "description": "本地图片路径列表（可选；图片消息/小绿书模式建议提供）",
                "default": [],
            },
            "cover_image": {"type": "string", "description": "封面图本地路径（可选；不传时默认取 images[0]）", "default": ""},
            "author": {"type": "string", "description": "作者名（可选，最多 16 字）", "default": ""},
            "digest": {"type": "string", "description": "摘要（可选，最多 120 字）", "default": ""},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "话题标签（可选）", "default": []},
            "mode": {
                "type": "string",
                "enum": ["article", "image_text"],
                "description": "图文类型：article=公众号图文文章（默认），image_text=图片消息/小绿书",
                "default": "article",
            },
            "headless": {"type": "boolean", "description": "无头浏览器（默认 true）", "default": True},
            "debug": {"type": "boolean", "description": "调试模式", "default": False},
        },
        "required": ["account_file", "title"],
    }


def _build_mp_note_app(kwargs: Dict[str, Any], *, tool_name: str, preview_only: bool = False, save_draft: bool = False):
    reject_unknown_params(kwargs, _note_params()["properties"], tool_name)
    account_file = str(kwargs.get("account_file") or "").strip()
    title = str(kwargs.get("title") or "").strip()
    if not account_file:
        raise ValueError("account_file 必填")
    if not title:
        raise ValueError("title 必填")
    images = [str(p).strip() for p in (kwargs.get("images") or []) if str(p).strip()]
    from uploader.wechat_mp_uploader import WechatMPNote
    return WechatMPNote(
        account_file=account_file,
        title=title,
        content=str(kwargs.get("note") or ""),
        images=images,
        cover_image=str(kwargs.get("cover_image") or ""),
        author=str(kwargs.get("author") or ""),
        digest=str(kwargs.get("digest") or ""),
        tags=clean_tags(kwargs.get("tags")),
        mode=str(kwargs.get("mode") or "article"),
        preview_only=preview_only,
        save_draft=save_draft,
        headless=bool(kwargs.get("headless", True)),
        debug=bool(kwargs.get("debug", False)),
    )


def _preview_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app = _build_mp_note_app(kwargs, tool_name="preview_note_wechat_mp", preview_only=True)
        await run_main(app)
        return app.preview_result or {
            "success": False,
            "platform": NAME,
            "kind": "note",
            "preview_only": True,
            "published": False,
            "message": "未拿到微信公众号图文预览回读结果",
        }

    return handler


def _draft_note_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        app = _build_mp_note_app(kwargs, tool_name="save_draft_note_to_wechat_mp", save_draft=True)
        await run_main(app)
        return app.draft_result or {
            "success": False,
            "platform": NAME,
            "kind": "note",
            "saved_as": "draft",
            "published": False,
            "message": "未确认微信公众号图文草稿已保存",
        }

    return handler


def _check_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, check_params()["properties"], "check_account_wechat_mp")
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        if not Path(account_file).is_file():
            return {"success": False, "platform": NAME, "account_file": account_file, "message": "cookie 文件不存在"}
        from uploader.wechat_mp_uploader import cookie_auth
        valid = await cookie_auth(account_file)
        return {"success": bool(valid), "platform": NAME, "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(
        name="preview_note_wechat_mp",
        description="微信公众号图文「预览模式」：在 mp.weixin.qq.com 编辑器填入标题/作者/正文/摘要/图片后停在保存前，截图并回读字段；不存草稿、不发表，群发与草稿写接口均在网络层被拦截。",
        parameters=_note_params(),
        handler=_preview_note_handler(),
        category="wechat_mp_publish",
        output_summary="返回微信公众号图文预览截图与回读；published 恒为 False",
    ),
    ToolSpec(
        name="save_draft_note_to_wechat_mp",
        description="微信公众号图文「存草稿」：在 mp.weixin.qq.com 编辑器填入标题/作者/正文/摘要/图片后点「保存为草稿」存入草稿箱；绝不群发或发表，群发/发表接口在网络层被拦截。",
        parameters=_note_params(),
        handler=_draft_note_handler(),
        category="wechat_mp_publish",
        output_summary="保存微信公众号图文至草稿箱并返回截图与草稿箱链接；published 恒为 False",
    ),
    ToolSpec(
        name="check_account_wechat_mp",
        description="校验微信公众号账号登录态（account_file 能否进入 mp.weixin.qq.com 后台获取 token）。",
        parameters=check_params(),
        handler=_check_handler(),
        category="wechat_mp_login",
        output_summary="返回微信公众号账号登录态是否有效",
    ),
]
