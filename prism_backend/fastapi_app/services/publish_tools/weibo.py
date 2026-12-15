"""微博发布工具 —— 与其它平台独立（改这里只影响微博）。

微博当前在本仓库里是「账号导入 + 数据回收」平台：
- 账号通道：账号页「扫码登录」（/api/v1/platforms/weibo/qrcode/*，扫码确认后自动写入
  cookiesFile/weibo_<uid>.json 并入库）或本机浏览器登录；
- 发布通道：微博网页版创作中心还没有稳定的自动化实现，发布工具**不提供**，
  避免出现「有工具但实际发不出去」的假能力。需要发布时请先在平台页面手动发布。

本模块只登记登录相关工具，保证 MCP tools/list、prism_cli.py tool list/invoke
和 /api/v1/tool-catalog 都能发现「微博扫码登录」这条通道。
"""

from __future__ import annotations

from typing import Any, Callable, Dict

from ._base import ToolSpec


def _login_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_id": {"type": "string", "description": "要绑定的账号ID（可省略，默认自动生成 account_xxx）", "default": ""},
            "name": {"type": "string", "description": "账号昵称；留空时由微博资料回填", "default": ""},
            "note": {"type": "string", "description": "备注", "default": ""},
        },
    }


def _login_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        from fastapi_app.api.v1.platforms.weibo_qrcode import (
            WeiboQrStartRequest, weibo_qrcode_start,
        )

        payload = WeiboQrStartRequest(
            account_id=str(kwargs.get("account_id") or "").strip() or None,
            name=str(kwargs.get("name") or "").strip() or None,
            note=str(kwargs.get("note") or "").strip() or None,
        )
        result = await weibo_qrcode_start(payload=payload, account_id=None)
        return {
            "success": True,
            "qrid": result.qrid,
            "image": result.image,
            "expires_in": result.expires_in,
            "next": "让用户在手机微博 App 里扫码并确认；随后 poll 状态，confirmed 后调用 finish 完成入库",
        }

    return handler


def _poll_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "qrid": {"type": "string", "description": "login_to_weibo 返回的 qrid"},
            "redirect": {"type": "string", "description": "已确认时附带的登录回调地址（finish 需要）", "default": ""},
            "finish": {"type": "boolean", "description": "status=confirmed 时自动换 Cookie 并入库", "default": True},
        },
        "required": ["qrid"],
    }


def _poll_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        from fastapi_app.api.v1.platforms.weibo_qrcode import (
            weibo_qrcode_finish, weibo_qrcode_poll,
        )

        qrid = str(kwargs.get("qrid") or "").strip()
        if not qrid:
            raise ValueError("qrid 必填")
        polled = await weibo_qrcode_poll(qrid=qrid)
        result: Dict[str, Any] = {"success": True, "status": polled.status, "message": polled.message}
        if polled.redirect:
            result["redirect"] = polled.redirect
        finish = kwargs.get("finish", True)
        if polled.status == "confirmed" and finish not in (False, "false", "0"):
            redirect = str(kwargs.get("redirect") or "").strip() or polled.redirect
            finished = await weibo_qrcode_finish(qrid=qrid, redirect=redirect)
            result.update({"success": bool(finished.get("success")), "account": finished.get("account")})
        return result

    return handler


def _check_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "账号 cookie json（weibo_<uid>.json，相对 cookiesFile/ 或绝对路径）"},
        },
        "required": ["account_file"],
    }


def _check_handler() -> Callable[..., Any]:
    async def handler(**kwargs: Any) -> Dict[str, Any]:
        import json
        from pathlib import Path

        account_file = str(kwargs.get("account_file") or "").strip()
        if not account_file:
            raise ValueError("account_file 必填")
        path = Path(account_file)
        if not path.is_absolute():
            from fastapi_app.core.config import settings

            path = Path(settings.COOKIE_FILES_DIR) / account_file
        if not path.is_file():
            return {"success": False, "account_file": account_file, "message": "cookie 文件不存在"}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return {"success": False, "account_file": account_file, "message": f"cookie 文件无法解析：{exc}"}
        cookies = payload.get("cookies") if isinstance(payload, dict) else None
        names = {str(cookie.get("name")) for cookie in cookies or [] if isinstance(cookie, dict)}
        has_session = bool({"SUB", "SUBP", "SUB_"} & names)
        return {
            "success": has_session,
            "account_file": path.name,
            "cookie_count": len(cookies or []),
            "has_login_cookie": has_session,
            "message": "存在微博登录 Cookie（SUB）" if has_session else "cookie 文件里没有微博登录 Cookie（SUB），需要重新登录",
        }

    return handler


SPECS = [
    ToolSpec(
        name="login_to_weibo",
        description="启动微博扫码登录：返回 qrid 与二维码图片（data URL）。用户在手机微博 App 扫码确认后，用 weibo_qrcode_status 查询/完成入库。",
        parameters=_login_params(), handler=_login_handler(), category="weibo_login",
        output_summary="返回微博扫码 qrid 与二维码；确认后用 weibo_qrcode_status 收尾",
    ),
    ToolSpec(
        name="weibo_qrcode_status",
        description="查询微博扫码状态（pending/scanned/confirmed/expired/failed）；confirmed 且 finish=true 时自动换取 Cookie、写入 weibo_<uid>.json 并注册账号。",
        parameters=_poll_params(), handler=_poll_handler(), category="weibo_login",
        output_summary="返回扫码状态；confirmed 时返回已入库的微博账号",
    ),
    ToolSpec(
        name="check_account_weibo",
        description="校验微博账号 cookie 文件（weibo_<uid>.json）里是否还有登录态 Cookie（SUB）。",
        parameters=_check_params(), handler=_check_handler(), category="weibo_login",
        output_summary="返回微博 cookie 文件是否仍含登录 Cookie",
    ),
]
