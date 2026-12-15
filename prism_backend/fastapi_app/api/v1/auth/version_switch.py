"""
【已废弃】登录服务版本切换配置

⚠️ 本文件为零引用的历史遗留配置，不参与任何实际登录链路。
全仓库没有任何代码 import 本模块或调用 should_use_v2_service()。

实际的扫码登录链路是：
    前端 → fastapi_app/api/v1/auth/router.py:/qrcode/generate
         → automation_worker.client.get_worker_client()
         → automation_worker/worker.py（PLATFORM_ADAPTERS）
         → app_new/platforms/*.py 的 Adapter

历史上的 services.py::LOGIN_SERVICES 与 services_v2.py 的对应类都已不在
这条链路上，因此这里的 USE_V2_SWITCHES 开关无论如何设置都不会生效。

保留文件本身只是为了不破坏可能存在的旧脚本 import；新代码请勿依赖。
"""

# 历史值：无论 True/False 都不影响实际运行链路（无调用方）。
USE_V2_LOGIN_SERVICES = True

# 历史平台级开关，已无实际作用。
PLATFORM_V2_SWITCHES = {
    "bilibili": True,
    "douyin": True,
    "kuaishou": True,
    "xiaohongshu": True,
    "tencent": True,
}


def should_use_v2_service(platform: str) -> bool:
    """
    【已废弃】历史上的版本判断函数，当前零调用。

    实际登录实现请直接看 app_new/platforms/<platform>.py。
    """
    if not USE_V2_LOGIN_SERVICES:
        return False

    return PLATFORM_V2_SWITCHES.get(platform.lower(), False)