"""公众号 / 服务号 browser login only. No publishing/collection, no cookie values in responses."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app_new.platforms.wechat_mp import WechatMPAdapter

router = APIRouter(prefix="/platforms/wechat-mp/login", tags=["公众号登录"])
_adapter = None  # no browser, database or credential access on import


def _get_adapter():
    global _adapter
    if _adapter is None:
        from config.conf import get_playwright_headless
        from fastapi_app.services.login_headed import resolve_login_headless
        _adapter = WechatMPAdapter(config={"headless": resolve_login_headless(
            platform="wechat_mp", env_headless=get_playwright_headless())})
    return _adapter


class StartRequest(BaseModel):
    # Separate from WeChat Channels (platform 2). Supports both 订阅号 and 服务号 via mp.weixin.qq.com.
    pass


class PointerRequest(BaseModel):
    action: Literal["click", "wheel", "key"] = "click"
    x: float = Field(default=0.5, ge=0.0, le=1.0)
    y: float = Field(default=0.5, ge=0.0, le=1.0)
    delta_x: float = Field(default=0.0, ge=-2000.0, le=2000.0)
    delta_y: float = Field(default=0.0, ge=-2000.0, le=2000.0)
    key: str = Field(default="", max_length=40)


@router.post("/start")
async def start(payload: StartRequest):
    try:
        qr = await _get_adapter().get_qrcode()
    except Exception:
        raise HTTPException(503, "公众号/服务号登录页暂不可用") from None
    return {"session_id": qr.session_id, "qr_image": qr.qr_image, "expires_in": qr.expires_in}


@router.get("/status")
async def status(session_id: str):
    result = await _get_adapter().poll_status(session_id)
    extra = (result.user_info.extra or {}) if result.user_info else {}
    verification = result.verification or {}
    return {
        "status": result.status.value,
        "message": result.message,
        "needs_interaction": bool(verification.get("needs_interaction")),
        "interaction_reason": verification.get("reason"),
        "account": (
            {
                "user_id": result.user_info.user_id,
                "name": result.user_info.name,
                "avatar": result.user_info.avatar,
                "account_id": extra.get("account_id"),
                "account_type": extra.get("account_type", "unknown"),
                "account_type_label": extra.get("account_type_label", "微信公众号"),
            }
            if result.user_info
            else None
        ),
    }


@router.get("/view")
async def view(session_id: str):
    """获取当前公众号/服务号登录页实时画面（用于多号选择或安全验证）。"""
    try:
        return await _get_adapter().capture_viewport(session_id)
    except LookupError as exc:
        raise HTTPException(410, str(exc)) from None
    except Exception:
        raise HTTPException(503, "登录画面暂不可用") from None


@router.post("/pointer")
async def pointer(session_id: str, payload: PointerRequest):
    """在公众号/服务号登录页执行点击或滚动（用于选择目标订阅号/服务号）。"""
    try:
        return await _get_adapter().dispatch_pointer(
            session_id,
            action=payload.action,
            x=payload.x,
            y=payload.y,
            delta_x=payload.delta_x,
            delta_y=payload.delta_y,
            key=payload.key,
        )
    except LookupError as exc:
        raise HTTPException(410, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception:
        raise HTTPException(503, "页面交互操作失败") from None


@router.post("/cancel")
async def cancel(session_id: str):
    await _get_adapter().cleanup_session(session_id)
    return {"status": "cancelled"}
