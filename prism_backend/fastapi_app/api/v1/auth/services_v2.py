from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

project_root = Path(__file__).resolve().parent.parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from .schemas import PlatformType

try:
    from prism_backend.reverse_api.login import DouyinQrLoginAdapter, QrLoginChallenge, QrLoginState
except ImportError:
    from reverse_api.login import DouyinQrLoginAdapter, QrLoginChallenge, QrLoginState

try:
    from config.conf import PLAYWRIGHT_HEADLESS
except Exception:
    PLAYWRIGHT_HEADLESS = True


def get_adapter_config() -> Dict[str, Any]:
    return {"headless": PLAYWRIGHT_HEADLESS}


def _load_adapter(platform: PlatformType):
    module_name = {
        PlatformType.BILIBILI: "app_new.platforms.bilibili",
        PlatformType.DOUYIN: "app_new.platforms.douyin",
        PlatformType.KUAISHOU: "app_new.platforms.kuaishou",
        PlatformType.XIAOHONGSHU: "app_new.platforms.xiaohongshu",
        PlatformType.TENCENT: "app_new.platforms.tencent",
    }[platform]
    class_name = {
        PlatformType.BILIBILI: "BilibiliAdapter",
        PlatformType.DOUYIN: "DouyinAdapter",
        PlatformType.KUAISHOU: "KuaishouAdapter",
        PlatformType.XIAOHONGSHU: "XiaohongshuAdapter",
        PlatformType.TENCENT: "TencentAdapter",
    }[platform]
    module = importlib.import_module(module_name)
    return getattr(module, class_name)


def _confirmed_status():
    base_module = importlib.import_module("app_new.platforms.base")
    return getattr(base_module, "LoginStatus").CONFIRMED


class BilibiliLoginServiceV2:
    @staticmethod
    async def get_qrcode() -> Tuple[str, str, str]:
        adapter = _load_adapter(PlatformType.BILIBILI)(get_adapter_config())
        qr_data = await adapter.get_qrcode()
        return qr_data.session_id, qr_data.qr_url, qr_data.qr_image

    @staticmethod
    async def poll_status(session_id: str) -> Dict[str, Any]:
        adapter = _load_adapter(PlatformType.BILIBILI)(get_adapter_config())
        result = await adapter.poll_status(session_id)
        response = {"status": result.status.value, "message": result.message}
        if result.status == _confirmed_status():
            response["data"] = {
                "cookies": result.cookies,
                "user_info": {
                    "user_id": result.user_info.user_id or "",
                    "username": result.user_info.username or result.user_info.name or "",
                    "name": result.user_info.name or "",
                    "avatar": result.user_info.avatar or "",
                },
            }
        return response

    @staticmethod
    async def supports_api_login() -> bool:
        return True

    @staticmethod
    def get_sse_type() -> None:
        return None


class DouyinLoginServiceV2:
    """⚠️【已废弃·死代码】仅被本文件末尾 get_login_service_v2 的映射表引用，
    而该函数全仓库零调用。实际抖音登录走 app_new/platforms/douyin.py
    （经 automation_worker）。改动本类不影响线上登录。"""

    _adapter = DouyinQrLoginAdapter()

    @staticmethod
    async def get_qrcode() -> Tuple[str, str, str]:
        challenge = await DouyinLoginServiceV2._adapter.create_challenge()
        return (
            challenge.challenge_id,
            str(challenge.runtime_context.get("login_url", "https://creator.douyin.com/")),
            challenge.qr_content,
        )

    @staticmethod
    async def poll_status(session_id: str) -> Dict[str, Any]:
        challenge = QrLoginChallenge(
            platform="douyin", challenge_id=session_id, qr_content=""
        )
        result = await DouyinLoginServiceV2._adapter.poll(challenge)
        response = {"status": result.state.value, "message": result.message}
        if result.state is QrLoginState.CONFIRMED:
            payload = result.session_payload
            user_info = payload.get("user_info")
            response["data"] = {
                "cookies": payload.get("cookies", {}),
                "user_info": {
                    "user_id": getattr(user_info, "user_id", None) or "",
                    "username": getattr(user_info, "username", None) or getattr(user_info, "name", None) or "",
                    "name": getattr(user_info, "name", None) or "",
                    "avatar": getattr(user_info, "avatar", None) or "",
                },
                "full_state": payload.get("storage_state"),
            }
        return response

    @staticmethod
    async def supports_api_login() -> bool:
        return True

    @staticmethod
    def get_sse_type() -> None:
        return None


class KuaishouLoginServiceV2:
    """⚠️【已废弃·死代码】仅被 get_login_service_v2 映射表引用，该函数零调用。

    排查「快手二维码出不来」时不要改这里——真实链路是
    app_new/platforms/kuaishou.py::KuaishouAdapter（经 automation_worker）。
    """

    @staticmethod
    async def get_qrcode() -> Tuple[str, str, str]:
        adapter = _load_adapter(PlatformType.KUAISHOU)(get_adapter_config())
        qr_data = await adapter.get_qrcode()
        return qr_data.session_id, qr_data.qr_url, qr_data.qr_image

    @staticmethod
    async def poll_status(session_id: str) -> Dict[str, Any]:
        adapter = _load_adapter(PlatformType.KUAISHOU)(get_adapter_config())
        result = await adapter.poll_status(session_id)
        response = {"status": result.status.value, "message": result.message}
        if result.status == _confirmed_status():
            response["data"] = {
                "cookies": result.cookies,
                "user_info": {
                    "user_id": result.user_info.user_id or "",
                    "username": result.user_info.username or result.user_info.name or "",
                    "name": result.user_info.name or "",
                    "avatar": result.user_info.avatar or "",
                },
                "full_state": result.full_state,
            }
        return response

    @staticmethod
    async def supports_api_login() -> bool:
        return True

    @staticmethod
    def get_sse_type() -> None:
        return None


class XiaohongshuLoginServiceV2:
    """⚠️【已废弃·死代码】仅被 get_login_service_v2 映射表引用，该函数零调用。
    实际小红书登录走 app_new/platforms/xiaohongshu.py（经 automation_worker）。"""

    @staticmethod
    async def get_qrcode() -> Tuple[str, str, str]:
        adapter = _load_adapter(PlatformType.XIAOHONGSHU)(get_adapter_config())
        qr_data = await adapter.get_qrcode()
        return qr_data.session_id, qr_data.qr_url, qr_data.qr_image

    @staticmethod
    async def poll_status(session_id: str) -> Dict[str, Any]:
        adapter = _load_adapter(PlatformType.XIAOHONGSHU)(get_adapter_config())
        result = await adapter.poll_status(session_id)
        response = {"status": result.status.value, "message": result.message}
        if result.status == _confirmed_status():
            response["data"] = {
                "cookie": result.cookies.get("cookie", "") if result.cookies else "",
                "login_info": {
                    "user_id": result.user_info.user_id or "",
                    "name": result.user_info.name or "",
                    "avatar": result.user_info.avatar or "",
                },
                "full_state": result.full_state,
            }
        return response

    @staticmethod
    async def supports_api_login() -> bool:
        return True

    @staticmethod
    def get_sse_type() -> None:
        return None


class TencentLoginServiceV2:
    """⚠️【已废弃·死代码】仅被 get_login_service_v2 映射表引用，该函数零调用。
    实际视频号登录走 app_new/platforms/tencent.py（经 automation_worker）。"""

    @staticmethod
    async def get_qrcode() -> Tuple[str, str, str]:
        adapter = _load_adapter(PlatformType.TENCENT)(get_adapter_config())
        qr_data = await adapter.get_qrcode()
        return qr_data.session_id, qr_data.qr_url, qr_data.qr_image

    @staticmethod
    async def poll_status(session_id: str) -> Dict[str, Any]:
        adapter = _load_adapter(PlatformType.TENCENT)(get_adapter_config())
        result = await adapter.poll_status(session_id)
        response = {"status": result.status.value, "message": result.message}
        if result.status == _confirmed_status():
            user_info_data = {
                "user_id": result.user_info.user_id or "",
                "name": result.user_info.name or "",
                "avatar": result.user_info.avatar or "",
            }
            if result.user_info.extra and "finder_username" in result.user_info.extra:
                user_info_data["finder_username"] = result.user_info.extra["finder_username"]
            response["data"] = {
                "cookies": result.cookies,
                "user_info": user_info_data,
                "full_state": result.full_state,
            }
        return response

    @staticmethod
    async def supports_api_login() -> bool:
        return True

    @staticmethod
    def get_sse_type() -> None:
        return None


def get_login_service_v2(platform: PlatformType):
    """⚠️【已废弃·零调用】本函数没有被任何代码用于 V2/旧版切换，所谓
    「版本切换」机制事实上并未接入。真实登录链路是
    router.py → automation_worker.client → worker.py → app_new/platforms/*.py。

    例外：BilibiliLoginServiceV2 仍被 platforms/bilibili/router_biliup.py 直接
    引用（不走本函数），因此该类保留。
    """
    service_map = {
        PlatformType.BILIBILI: BilibiliLoginServiceV2,
        PlatformType.XIAOHONGSHU: XiaohongshuLoginServiceV2,
        PlatformType.DOUYIN: DouyinLoginServiceV2,
        PlatformType.KUAISHOU: KuaishouLoginServiceV2,
        PlatformType.TENCENT: TencentLoginServiceV2,
    }
    return service_map[platform]
