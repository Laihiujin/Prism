"""百家号发布工具 —— 独立模块：改这里只影响百家号，其他平台不受牵连。"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import (
    block_unsupported_ai_declaration,
    ToolSpec, _common_video_params, check_params, clean_tags, display_name,
    login_params, material_label_params, parse_schedule, reject_unknown_params,
    require_video_args, run_main,
)

NAME = "baijiahao"


def _video_params() -> Dict[str, Any]:
    props = _common_video_params()
    props["description"] = {
        **props["description"],
        "description": "简介。本工具还不能写入简介：传入非空会直接报错，不会静默丢弃",
    }
    props["thumbnail"] = {
        **props["thumbnail"],
        "description": "封面。本工具还不能写入封面：传入非空会直接报错，不会静默丢弃",
    }
    props.update(material_label_params("百家号工具还不能设置 AI 声明。"))
    return {"type": "object", "properties": props, "required": ["account_file", "file_path", "title"]}


def _video_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        reject_unknown_params(kwargs, _video_params()["properties"], "publish_video_to_baijiahao")
        if str(kwargs.get("description") or "").strip() or str(kwargs.get("thumbnail") or "").strip():
            raise ValueError("百家号专用工具不会写入 description 或 thumbnail，传入非空已拒绝，不会静默丢弃")
        account_file, file_path, title = require_video_args(kwargs)
        block_unsupported_ai_declaration(NAME, kwargs)  # 本平台还不能设置 AI 声明
        tags = clean_tags(kwargs.get("tags"))
        schedule = parse_schedule(kwargs.get("schedule"))

        from uploader.baijiahao_uploader.main import BaiJiaHaoVideo
        app = BaiJiaHaoVideo(title, file_path, tags, schedule, account_file)
        await run_main(app)
        return {"success": True, "platform": NAME, "kind": "video",
                "platform_readback": "not_performed",
                "message": f"{display_name(NAME)} 上传流程结束；success 不是平台回读。简介和封面本工具未写入"}

    return handler


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        from uploader.baijiahao_uploader.main import baijiahao_setup
        result = await baijiahao_setup(str(account_file), handle=True)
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
        from uploader.baijiahao_uploader.main import cookie_auth
        valid = await cookie_auth(str(account_file))
        return {"success": bool(valid), "account_file": account_file}

    return handler


SPECS = [
    ToolSpec(name="publish_video_to_baijiahao", description="发布视频到百家号。account_file 为百家号账号 cookie json 路径，file_path 为本地视频，title 为题。"
             "description 或 thumbnail 非空会直接报错。schedule 会传给上传器，页面是否采纳未经平台回读。素材标为 AI 生成时拒绝。",
             parameters=_video_params(), handler=_video_handler(), category="baijiahao_publish",
             output_summary="上传流程结束；success 不是平台回读。简介和封面非空会报错"),
    ToolSpec(name="login_to_baijiahao", description="登录百家号账号并写入 account_file（storage_state）。",
             parameters=login_params(), handler=_login_handler(), category="baijiahao_login",
             output_summary="登录百家号账号；成功返回 success=True"),
    ToolSpec(name="check_account_baijiahao", description="校验百家号账号登录态（account_file 是否有效）。",
             parameters=check_params(), handler=_check_handler(), category="baijiahao_login",
             output_summary="返回 百家号 账号登录态是否有效"),
]
