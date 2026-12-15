"""
账号管理API路由
"""
from fastapi import APIRouter, Body, HTTPException, status, Depends, Query
from typing import Optional, Any, Dict, Literal
import asyncio
import re
import subprocess
from datetime import datetime, timezone
import json
from pathlib import Path

from ....schemas.account import (
    AccountResponse,
    AccountListResponse,
    AccountCreate,
    AccountUpdate,
    AccountStatsResponse,
    DeepSyncResponse,
    AccountFilterRequest,
    FrontendAccountSnapshotRequest
)
from ....schemas.common import Response, StatusResponse
from .services import account_service
from ....core.logger import logger
from ....core.exceptions import NotFoundException, BadRequestException
from ....core.config import settings
from .tools import router as tools_router
from myUtils.cookie_manager import cookie_manager
from platforms.path_utils import resolve_cookie_file
from fastapi_app.services.browser_runtime import get_browser_runtime_snapshot, resolve_browser_backend

_PLATFORM_PROFILE_URLS = {
    "douyin": "https://creator.douyin.com/",
    "kuaishou": "https://cp.kuaishou.com/",
    "xiaohongshu": "https://creator.xiaohongshu.com/new/home",
    "tencent": "https://channels.weixin.qq.com/platform",
    "channels": "https://channels.weixin.qq.com/platform",
    "tiktok": "https://www.tiktok.com/tiktokstudio/upload",
    "youtube": "https://studio.youtube.com/",
    "weibo": "https://weibo.com/",
    "wechat_mp": "https://mp.weixin.qq.com/",
}


def _parse_weibo_profile_payload(payload: Any) -> Dict[str, Any]:
    """容错解析 TikHub 微博用户信息响应（data 包裹或直接数据对象）。"""
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, dict):
        for key in ("user", "user_info", "profile"):
            nested = data.get(key)
            if isinstance(nested, dict):
                data = nested
                break
    if not isinstance(data, dict):
        return {}
    uid = data.get("uid") or data.get("id") or data.get("idstr") or data.get("user_id")
    name = data.get("nickname") or data.get("screen_name") or data.get("name")
    avatar = (
        data.get("avatar")
        or data.get("avatar_large")
        or data.get("profile_image_url")
        or data.get("avatar_hd")
    )
    profile: Dict[str, Any] = {}
    if uid:
        profile["user_id"] = str(uid)
    if name:
        profile["name"] = str(name)
    if avatar:
        profile["avatar"] = str(avatar)
    return profile


def _normalize_weibo_profile(profile: Any) -> Dict[str, Any]:
    """统一微博资料键名：TikHub parse 返回 uid/nickname，本地后备返回 user_id/name。"""
    if not isinstance(profile, dict):
        return {}
    uid = profile.get("user_id") or profile.get("uid") or profile.get("id") or profile.get("idstr")
    name = profile.get("name") or profile.get("nickname") or profile.get("screen_name")
    avatar = (
        profile.get("avatar")
        or profile.get("avatar_large")
        or profile.get("profile_image_url")
    )
    normalized: Dict[str, Any] = {}
    if uid:
        normalized["user_id"] = str(uid)
    if name:
        normalized["name"] = str(name)
    if avatar:
        normalized["avatar"] = str(avatar)
    return normalized


def _normalize_weibo_uid(raw: Any) -> str:
    """微博 user_id 实为 uid：允许纯数字或粘贴主页 URL（https://weibo.com/u/<uid>）。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    match = re.search(r"/u/(\d+)", text) or re.search(r"(\d{4,})", text)
    return match.group(1) if match else text


router = APIRouter(tags=["账号管理"])

# 活动浏览器会话注册表（生产版应改为 Redis runtime registry + 并发锁）
_ACTIVE_SESSIONS: Dict[str, Any] = {}

# 包含工具路由
router.include_router(tools_router)


@router.get("/browser-backends/registry")
async def get_browser_backend_registry():
    """Return live provider selection and declared capabilities."""
    from fastapi_app.services.browser_backend import BrowserBackendManager
    runtime = get_browser_runtime_snapshot()

    return {
        "status": "success",
        "result": {
            "default": runtime["backend"],
            "generation": runtime["generation"],
            "providers": BrowserBackendManager.describe(),
        },
    }


@router.get("", response_model=AccountListResponse, include_in_schema=False)
@router.get("/", response_model=AccountListResponse)
async def list_accounts(
    platform: Optional[str] = None,
    status: Optional[str] = None,
    skip: int = 0,
    limit: int = 100
):
    """
    获取账号列表

    - **platform**: 平台过滤（xiaohongshu/channels/douyin/kuaishou/bilibili/tiktok/youtube）
    - **status**: 状态过滤（valid/expired/error/file_missing）
    - **skip**: 跳过数量
    - **limit**: 限制数量（最大1000）
    """
    try:
        result = await account_service.list_accounts(platform, status, skip, limit)
        return AccountListResponse(
            success=True,
            total=result["total"],
            items=result["items"]
        )
    except Exception as e:
        logger.error(f"获取账号列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{account_id}", response_model=Response[AccountResponse])
async def get_account(account_id: str):
    """
    获取账号详情

    - **account_id**: 账号ID
    """
    try:
        account = await account_service.get_account(account_id)
        return Response(success=True, data=account)
    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"获取账号详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/resolve/youtube-channel", response_model=Response[dict], summary="解析 YouTube 频道名/URL 为频道信息")
async def resolve_youtube_channel(payload: dict = Body(...)):
    """
    注册 YouTube 账号前，用 TikHub 把频道名 / @handle / 频道 URL 解析为
    频道 ID、频道名、头像，供前端预填账号信息。
    """
    try:
        channel = str((payload or {}).get("channel") or "").strip()
        if not channel:
            raise BadRequestException("channel 不能为空（支持 @handle / 频道名 / 频道 URL）")

        from myUtils.tikhub_client import get_tikhub_client

        tikhub = get_tikhub_client()
        if not tikhub:
            raise BadRequestException("TikHub API key 未配置，无法解析 YouTube 频道")

        async with tikhub as client:
            channel_id = await client.resolve_youtube_channel_id(channel)
            if not channel_id:
                return Response(
                    success=False,
                    data={"resolved": False, "reason": f"无法解析频道: {channel}（TikHub 未返回 channel_id）"},
                )
            info = {}
            try:
                raw = await client.fetch_youtube_channel_info(channel_id=channel_id)
                info = client.parse_youtube_channel_info(raw)
            except Exception:
                info = {}
            return Response(
                success=True,
                data={
                    "resolved": True,
                    "channel_id": channel_id,
                    "name": info.get("name") or channel,
                    "original_name": info.get("original_name") or channel,
                    "avatar": info.get("avatar"),
                },
            )
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"解析 YouTube 频道失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/twitter/whoami", response_model=Response[dict], summary="查询本机 xurl 默认账号信息")
async def twitter_whoami(payload: dict = Body(default={})):
    """用 xurl 当前默认账号 / 指定 app 查询推特账号 handle，用于前端预填。"""
    try:
        from platforms.twitter import xurl_client

        app = str((payload or {}).get("app") or "").strip() or None
        if not xurl_client.xurl_available():
            return Response(success=False, data={"ok": False, "reason": "未找到 xurl 命令，请先安装并完成 xurl auth"})
        await xurl_client.auth_status()
        handle = await xurl_client.whoami(app=app)
        return Response(success=True, data={"ok": True, "handle": handle, "app": app})
    except Exception as exc:  # noqa: BLE001
        return Response(success=False, data={"ok": False, "reason": str(exc)})


@router.post("/twitter/login", response_model=Response[dict], summary="启动推特 OAuth 浏览器登录")
async def twitter_login(payload: dict = Body(...)):
    """在「运行后端的主机」上启动 xurl OAuth 2.0 PKCE 流程，弹出浏览器让用户授权。

    前置：用户已一次性 `xurl auth apps add my-app --client-id ... --client-secret ...` 注册 app。
    本接口**不接收任何密钥**；浏览器授权完成后 token 自动写入 ~/.xurl，
    前端可轮询 `/twitter/whoami`（带同一 app）确认就绪后再绑定。
    """
    try:
        from platforms.twitter import xurl_client

        app = str((payload or {}).get("app") or "").strip() or None
        if not app:
            raise BadRequestException("app 必填（xurl app 名）")

        if not xurl_client.xurl_available():
            raise BadRequestException("未找到 xurl 命令，请先安装并完成 `xurl auth apps add`")

        xurl_client.start_oauth_browser(app)
        return Response(success=True, data={"ok": True, "app": app, "message": "浏览器授权流程已启动，请在弹出的浏览器中完成授权"})
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"启动推特 OAuth 登录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/twitter/bind", response_model=Response[dict], summary="绑定一个推特账号（校验 xurl 认证后写入账号库）")
async def bind_twitter_account(payload: dict = Body(...)):
    """注册/绑定一个推特账号。

    前置条件：用户已在运行后端的主机上用 `xurl auth oauth2 --app <app>` 完成一次登录。
    这里只是校验并入库（cookie_file 记为 xurl app 名，发布时直接用 xurl CLI）。
    """
    try:
        from platforms.twitter import xurl_client

        app = str((payload or {}).get("app") or "").strip() or None
        if not app:
            raise BadRequestException("app 必填（xurl app 名）")

        if not xurl_client.xurl_available():
            raise BadRequestException("未找到 xurl 命令，请先安装并完成 xurl auth")

        await xurl_client.auth_status()
        handle = await xurl_client.whoami(app=app)
        if not handle:
            raise BadRequestException(f"xurl 未能取到该 app 的账号（app={app}）。请用 `xurl auth oauth2 --app {app}` 登录。")

        account_id = f"twitter_{handle}"
        cookie_manager.add_account(
            "twitter",
            {
                "id": account_id,
                "account_id": account_id,
                "name": f"@{handle}",
                "cookie_file": app,
                "status": "valid",
                "user_id": handle,
            },
        )
        return Response(
            success=True,
            data={"account_id": account_id, "handle": handle, "app": app, "platform": "twitter"},
        )
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"绑定推特账号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/enrich-tikhub", response_model=Response[dict], summary="用 TikHub 反查补全账号真实信息")
async def enrich_account_tikhub(account_id: str):
    """
    用 TikHub 反查补全 TikTok/YouTube/微博 账号的账号名（uniqueId / 微博昵称）、昵称、头像。

    适用于 TikTok/YouTube/微博：登录时本地只拿到数字 uid / 占位名，
    通过 TikHub 的用户资料接口反查真实 uniqueId、昵称、头像并写回账号库。
    """
    try:
        account = cookie_manager.get_account_by_id(account_id)
        if not account:
            raise NotFoundException(f"账号不存在: {account_id}")

        platform = (account.get("platform") or "").strip().lower()
        if platform not in ("tiktok", "youtube", "weibo"):
            raise BadRequestException(f"平台 {platform} 暂不支持 TikHub 反查补全（仅 tiktok/youtube/weibo）")

        user_id = (account.get("user_id") or "").strip()
        if not user_id:
            raise BadRequestException("该账号缺少 user_id，无法反查")

        from myUtils.tikhub_client import get_tikhub_client

        tikhub = get_tikhub_client()
        if not tikhub:
            raise BadRequestException("TikHub API key 未配置，无法反查补全")

        # user_id 可能是兜底占位符（如 tiktok_tiktok-001 / youtube_youtube-001），
        # 无法直接反查；此时回退用账号 name/note（用户填的频道名或 handle）反查。
        lookup = user_id
        if lookup.startswith(f"{platform}_"):
            lookup = (account.get("name") or account.get("note") or "").strip() or user_id

        async with tikhub as client:
            if platform == "weibo":
                # 微博走 Web V2 用户信息接口（语义键 weibo_user_info，uid 必填）。
                fetch_weibo = getattr(client, "fetch_weibo_user_info", None)
                if not callable(fetch_weibo):
                    raise BadRequestException("当前 TikHub 客户端不支持微博接口，请升级后重试")
                try:
                    payload = await fetch_weibo(lookup)
                except Exception as exc:  # noqa: BLE001
                    raise BadRequestException(f"TikHub 微博反查失败：{exc}") from exc
                parser = getattr(client, "parse_weibo_user_info", None)
                profile = parser(payload) if callable(parser) else _parse_weibo_profile_payload(payload)
                profile = _normalize_weibo_profile(profile)
            else:
                profile = await client.fetch_account_profile(platform, lookup)

        if not profile:
            return Response(
                success=False,
                data={"account_id": account_id, "updated": False, "reason": "反查无结果（可能是账号不存在或 TikHub 接口受限）"},
            )

        update_kwargs = {}
        if profile.get("user_id") and str(profile["user_id"]) != str(user_id):
            update_kwargs["user_id"] = str(profile["user_id"])
        if profile.get("name"):
            update_kwargs["name"] = str(profile["name"])
        if profile.get("original_name"):
            update_kwargs["original_name"] = str(profile["original_name"])
        if profile.get("avatar"):
            update_kwargs["avatar"] = str(profile["avatar"])

        updated = bool(update_kwargs)
        if updated:
            cookie_manager.update_account(account_id, **update_kwargs)

        return Response(
            success=True,
            data={
                "account_id": account_id,
                "updated": updated,
                "name": profile.get("name"),
                "original_name": profile.get("original_name"),
                "avatar": profile.get("avatar"),
                "user_id": profile.get("user_id"),
            },
        )
    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"TikHub 反查补全失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{account_id}/creator-center/data", response_model=Response[dict])
async def get_creator_center_data(account_id: str):
    """
    获取打开创作中心所需的数据（URL 和 storage_state），供 Electron 前端自主打开。
    """
    try:
        account = cookie_manager.get_account_by_id(account_id)
        if not account:
            raise NotFoundException(f"账号不存在: {account_id}")

        platform = (account.get("platform") or "").strip().lower()
        cookie_file = account.get("cookie_file") or account.get("cookieFile")
        if not cookie_file:
            raise BadRequestException("该账号缺少 cookie_file")

        cookie_path = resolve_cookie_file(cookie_file)
        p = Path(cookie_path)
        if not p.exists():
            raise BadRequestException(f"Cookie 文件不存在: {cookie_path}")

        raw_state = json.loads(p.read_text(encoding="utf-8"))
        storage_state = raw_state
        if platform == "bilibili" and isinstance(raw_state, dict) and "cookie_info" in raw_state:
            storage_state = _build_storage_state_from_biliup_cookie(raw_state)

        url = _PLATFORM_PROFILE_URLS.get(platform)
        if not url:
            if platform == "bilibili":
                url = "https://member.bilibili.com/platform/home"
            else:
                raise BadRequestException(f"不支持的平台: {platform}")

        return Response(success=True, data={
            "url": url,
            "platform": platform,
            "storage_state": storage_state,
            "account_id": account_id,
            "user_id": account.get("user_id")
        })

    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"获取创作中心数据失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/creator-center/open", response_model=Response[dict])
async def open_creator_center(account_id: str, view: Literal["home", "publish"] = Query("home")):
    """
    打开该账号对应平台的创作中心（使用该账号 cookie 登录态）。

    说明：会在运行 Worker 的机器上打开浏览器窗口（需要 `scripts/launchers/start_worker.bat` 已启动）。
    """
    try:
        account = cookie_manager.get_account_by_id(account_id)
        if not account:
            raise NotFoundException(f"账号不存在: {account_id}")

        platform = (account.get("platform") or "").strip().lower()
        from fastapi_app.services.creator_publish_targets import creator_publish_url
        try:
            target_url = creator_publish_url(platform) if view == "publish" else None
        except ValueError as exc:
            raise BadRequestException(str(exc)) from exc
        cookie_file = account.get("cookie_file") or account.get("cookieFile")
        if not cookie_file:
            raise BadRequestException("该账号缺少 cookie_file，无法打开创作中心")

        cookie_path = resolve_cookie_file(cookie_file)
        p = Path(cookie_path)
        if not p.exists():
            raise BadRequestException(f"Cookie 文件不存在: {cookie_path}")

        raw_state = json.loads(p.read_text(encoding="utf-8"))
        storage_state = raw_state
        if platform == "bilibili" and isinstance(raw_state, dict) and "cookie_info" in raw_state:
            storage_state = _build_storage_state_from_biliup_cookie(raw_state)

        from automation_worker.client import get_worker_client
        client = get_worker_client()
        try:
            # 创作者中心始终以可见窗口打开（headless=False），不跟随 PLAYWRIGHT_HEADLESS。
            # 该无头开关只服务于登录/发布等自动化操作，创作者中心是给用户看的，必须显示窗口。
            data = await client.open_creator_center(
                platform=platform,
                storage_state=storage_state,
                account_id=account_id,
                apply_fingerprint=True,
                url=target_url,
            )
            return Response(success=True, data=data)
        except Exception as e:
            # No biliup fallback here: `biliup login` is an interactive terminal menu and always
            # fails from the backend ("IO error: not a terminal"), hiding the real cause.
            friendly = _creator_center_error_message(str(e))
            if friendly:
                raise HTTPException(status_code=friendly[0], detail=friendly[1])
            raise

    except HTTPException:
        raise
    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"打开创作中心失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/sec-uid", response_model=Response[dict])
async def fetch_account_sec_uid(account_id: str):
    """
    Fetch Douyin sec_uid using creator center with stored cookies.
    """
    try:
        account = cookie_manager.get_account_by_id(account_id)
        if not account:
            raise NotFoundException(f"Account not found: {account_id}")

        platform = (account.get("platform") or "").strip().lower()
        if platform != "douyin":
            raise BadRequestException("sec_uid only supported for douyin")

        cookie_file = account.get("cookie_file") or account.get("cookieFile")
        if not cookie_file:
            raise BadRequestException("Missing cookie_file for account")

        cookie_path = resolve_cookie_file(cookie_file)
        p = Path(cookie_path)
        if not p.exists():
            raise BadRequestException(f"Cookie file not found: {cookie_path}")

        raw_state = json.loads(p.read_text(encoding="utf-8"))
        storage_state = raw_state

        from automation_worker.client import get_worker_client
        client = get_worker_client()
        data = await client.fetch_creator_sec_uid(
            platform=platform,
            storage_state=storage_state,
            account_id=account_id,
            headless=True,
        )
        sec_uid = (data or {}).get("sec_uid")

        if sec_uid:
            if not isinstance(raw_state, dict):
                raw_state = {}
            user_info = raw_state.get("user_info")
            if not isinstance(user_info, dict):
                user_info = {}
                raw_state["user_info"] = user_info
            if user_info.get("sec_uid") != sec_uid:
                user_info["sec_uid"] = sec_uid
                p.write_text(json.dumps(raw_state, ensure_ascii=True, indent=2), encoding="utf-8")

        return Response(success=True, data={"sec_uid": sec_uid})

    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Fetch sec_uid failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _creator_center_error_message(error: str):
    """Map known worker failures to a clear status + message instead of a bare 500."""
    if "socket directory" in error:
        # Chrome 在 $TMPDIR 下建 ProcessSingleton 的 socket 目录。TMPDIR 不可写时
        # 它只会说 "Failed to create socket directory" + "Failed to create a
        # ProcessSingleton"，看起来像 profile 被占用，实际 profile 完全干净。
        return 409, (
            "浏览器无法创建临时 socket 目录，打不开创作者中心。"
            "这不是账号被占用，而是浏览器降权后的临时目录（TMPDIR）不可写；"
            "请先在 设置 → 浏览器管理中重启 Worker 后重试。"
        )
    if "Opening in existing browser session" in error:
        return 409, (
            "浏览器配置目录冲突（检测到已有同会话正在运行，或父目录权限导致回退到了默认配置目录）。"
            "请稍后重试；若反复出现，请在 设置 → 浏览器管理中重启 Worker。"
        )
    if "ProcessSingleton" in error or "profile directory" in error:
        return 409, (
            "该账号的浏览器配置目录仍被占用，打不开创作者中心。"
            "若桌面上看不到这个账号的窗口，通常是上一次浏览器异常退出（或容器重建）留下的锁；"
            "请先结束该账号已打开的窗口后重试。"
        )
    if "SingletonLock" in error:
        return 409, (
            "该账号的浏览器配置目录被另一台机器的旧进程锁定（常见于 Docker 重建后），"
            "已尝试清理失效的锁但仍被占用；请在设置 → 浏览器管理中重启 Worker 后重试。"
        )
    if "Login required" in error or "cookies may be expired" in error:
        # Worker 打开后判断登录态失败（401）：这是登录态问题，不是浏览器打不开。
        # 原样透传会变成 500「启动 Chromium 失败」，把用户引到浏览器设置上。
        detail = error.split("):", 1)[1].strip() if "):" in error else ""
        return 401, (
            "该账号的登录态已失效（浏览器打开后被平台送回登录页），请先在账号页重新扫码登录。"
            + (f"（{detail}）" if detail else "")
        )
    if "浏览器启动失败" in error:
        return 502, error
    if "Persona Studio" in error and ("不可达" in error or "unreachable" in error.lower()):
        return 503, "Persona Studio 服务未启动（127.0.0.1:8787），该账号使用 Persona 浏览器，请先启动 Persona 服务。"
    if "ERR_NAME_NOT_RESOLVED" in error or "ERR_NAME_RESOLUTION_FAILED" in error:
        return 502, (
            "浏览器无法解析平台域名（DNS 解析失败），通常是本机网络或代理/VPN 临时异常。"
            "请确认网络可用后重试；若正在使用代理/VPN，请让该平台域名走直连。"
        )
    if "ERR_INTERNET_DISCONNECTED" in error or "ERR_NETWORK_CHANGED" in error:
        return 502, "浏览器所在机器网络已断开或正在切换，请检查网络连接后重试。"
    return None


def _build_storage_state_from_biliup_cookie(cookie_data: Dict[str, Any]) -> Dict[str, Any]:
    from uploader.bilibili_uploader.cookie_refresher import to_biliup_cookie_format

    normalized = to_biliup_cookie_format(cookie_data or {})
    cookies_list = (normalized.get("cookie_info") or {}).get("cookies") or []
    if not isinstance(cookies_list, list):
        cookies_list = []
    return {"cookies": cookies_list, "origins": []}


async def _open_bilibili_creator_center_with_biliup(
    account_id: str,
    cookie_path: Path,
) -> Dict[str, Any]:
    # `biliup login` is an interactive terminal menu; run from the backend it always exits 1
    # ("IO error: not a terminal"). Never spawn it here: reuse an existing biliup cookie or ask
    # for the non-interactive QR login (account page / prism_login_qrcode_image platform=bilibili).
    if not cookie_path.is_file():
        raise BadRequestException("B站登录信息不存在，请在账号页用扫码登录（biliup 的终端登录无法在后台运行）")
    cookie_data = json.loads(cookie_path.read_text(encoding="utf-8"))
    storage_state = _build_storage_state_from_biliup_cookie(cookie_data)
    if not storage_state.get("cookies"):
        raise BadRequestException("B站登录信息无效或已过期，请在账号页用扫码重新登录")

    try:
        extracted = cookie_manager._extract_user_info_from_cookie("bilibili", cookie_data) or {}
        name = extracted.get("name")
        avatar = extracted.get("avatar")
        user_id = extracted.get("user_id")
        update_kwargs = {
            "status": "valid",
            "last_checked": datetime.now(timezone.utc).isoformat(),
        }
        if user_id:
            update_kwargs["user_id"] = str(user_id)
        if name:
            update_kwargs["name"] = str(name)
        if avatar:
            update_kwargs["avatar"] = str(avatar)
        cookie_manager.update_account(account_id, **update_kwargs)
    except Exception as e:
        logger.warning(f"更新 B站账号信息失败（忽略）: {e}")

    from automation_worker.client import get_worker_client
    client = get_worker_client()
    return await client.open_creator_center(
        platform="bilibili",
        storage_state=storage_state,
        account_id=account_id,
        apply_fingerprint=True,
        headless=False,
    )


@router.post("/{account_id}/creator-center/open-biliup", response_model=Response[dict])
async def open_creator_center_biliup(account_id: str):
    """
    使用 biliup.exe 登录并打开 B站创作者中心（解决 B站账号 cookie 为空/不兼容的问题）。
    """
    try:
        account = cookie_manager.get_account_by_id(account_id)
        if not account:
            raise NotFoundException(f"账号不存在: {account_id}")

        platform = (account.get("platform") or "").strip().lower()
        if platform != "bilibili":
            raise BadRequestException("仅支持 Bilibili 账号")

        cookie_file = account.get("cookie_file") or account.get("cookieFile")
        if not cookie_file:
            raise BadRequestException("该账号缺少 cookie_file，无法打开创作中心")

        cookie_path = resolve_cookie_file(cookie_file)
        p = Path(cookie_path)
        data = await _open_bilibili_creator_center_with_biliup(account_id, p)
        return Response(success=True, data=data)

    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except subprocess.CalledProcessError as e:
        logger.error(f"biliup.exe 登录失败: {e}")
        raise HTTPException(status_code=500, detail="biliup.exe 登录失败")
    except Exception as e:
        logger.error(f"打开创作中心失败(Biliup): {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("", response_model=StatusResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
@router.post("/", response_model=StatusResponse, status_code=status.HTTP_201_CREATED)
async def create_account(account_data: AccountCreate):
    """
    创建账号

    需要提供完整的账号信息和Cookie数据
    """
    try:
        result = await account_service.create_account(account_data.dict())
        return StatusResponse(**result)
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"创建账号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.patch("/{account_id}", response_model=StatusResponse)
async def update_account(account_id: str, update_data: AccountUpdate):
    """
    更新账号信息

    - **account_id**: 账号ID
    - 可更新字段: name（账号名）、note（备注）、status、avatar、original_name
    """
    try:
        # 只包含非None的字段
        data = update_data.dict(exclude_unset=True)
        # 账号名 / 备注都允许清空（空账号名没有意义，直接拒绝，避免列表出现空白行）
        if "name" in data:
            name_value = (data.get("name") or "").strip()
            if not name_value:
                raise BadRequestException("账号名不能为空；如需去掉自定义名，请使用「还原账号名」")
            if len(name_value) > 100:
                raise BadRequestException("账号名最长 100 个字符")
            data["name"] = name_value
        if "note" in data and isinstance(data.get("note"), str):
            if len(data["note"]) > 500:
                raise BadRequestException("备注最长 500 个字符")
        # 微博：user_id 存的是 uid；允许用户粘贴主页 URL（https://weibo.com/u/<uid>），入库前归一化。
        if data.get("user_id"):
            try:
                current = cookie_manager.get_account_by_id(account_id)
            except Exception:
                current = None
            if (current or {}).get("platform") == "weibo":
                data["user_id"] = _normalize_weibo_uid(data["user_id"])
        result = await account_service.update_account(account_id, data)
        return StatusResponse(**result)
    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BadRequestException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"更新账号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/restore-name", response_model=Response[dict], summary="把账号名还原为平台原始显示名")
async def restore_account_name(account_id: str):
    """
    还原账号名

    从该账号自己的 cookie 文件里重新解析平台显示名并写回 `name`（备注不动）。
    解析不到时返回 400，由前端提示手动填写；不会借用其他账号的资料。
    """
    try:
        account = account_service.manager.get_account_by_id(account_id)
        if not account:
            raise NotFoundException(f"账号不存在: {account_id}")
        detected = account_service.manager.extract_platform_identity(account_id)
        if not detected:
            raise BadRequestException("未能从账号登录信息中解析出原始名称，请手动填写账号名")
        result = await account_service.update_account(account_id, {"name": detected})
        return Response(
            success=True,
            message=result.get("message", "账号名已还原"),
            data={"name": detected, "previous_name": account.get("name")},
        )
    except (NotFoundException, BadRequestException):
        raise
    except Exception as e:
        logger.error(f"还原账号名失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{account_id}", response_model=StatusResponse)
async def delete_account(account_id: str):
    """
    删除账号

    - **account_id**: 账号ID
    - 会同时删除Cookie文件
    """
    try:
        result = await account_service.delete_account(account_id)
        return StatusResponse(**result)
    except NotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"删除账号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))





# DISABLED: deep-sync 会导致账号数据混乱，已禁用
# @router.post("/deep-sync", response_model=DeepSyncResponse)
# async def deep_sync_accounts():
#     """
#     深度同步账号
#
#     - 备份现有Cookie文件
#     - 扫描磁盘文件，添加未入库的账号
#     - 标记文件丢失的账号
#     - 清理超过7天的备份
#     """
#     try:
#         result = await account_service.deep_sync()
#         return DeepSyncResponse(**result)
#     except Exception as e:
#         logger.error(f"深度同步失败: {e}")
#         raise HTTPException(status_code=500, detail=str(e))


@router.delete("/invalid", response_model=StatusResponse)
async def delete_invalid_accounts():
    """
    删除所有失效账号

    - 删除状态不为'valid'的账号
    - 同时删除对应的Cookie文件
    """
    try:
        result = await account_service.delete_invalid_accounts()
        return StatusResponse(**result)
    except Exception as e:
        logger.error(f"删除失效账号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stats/summary", response_model=Response[AccountStatsResponse])
async def get_account_stats():
    """
    获取账号统计信息

    - 总数、各状态数量
    - 按平台分组统计
    """
    try:
        stats = await account_service.get_stats()
        return Response(success=True, data=stats)
    except Exception as e:
        logger.error(f"获取统计失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/filter", response_model=AccountListResponse)
async def filter_accounts(filter_req: AccountFilterRequest):
    """
    高级筛选账号

    - 支持多条件组合筛选
    - 支持分页
    """
    try:
        result = await account_service.list_accounts(
            platform=filter_req.platform,
            status=filter_req.status,
            skip=filter_req.skip,
            limit=filter_req.limit
        )
        return AccountListResponse(
            success=True,
            total=result["total"],
            items=result["items"]
        )
    except Exception as e:
        logger.error(f"筛选账号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/prune-by-frontend", response_model=Response[dict])
async def prune_by_frontend_snapshot(request: FrontendAccountSnapshotRequest):
    """
    Delete backend accounts/cookies that are not present in frontend list.
    """
    try:
        snapshot = [{"account_id": acc.account_id, "platform": acc.platform, "user_id": acc.user_id} for acc in request.accounts]
        cookie_manager.save_frontend_snapshot(snapshot)
        result = cookie_manager.prune_accounts_not_in_frontend(snapshot)
        return Response(success=True, data=result)
    except Exception as e:
        logger.error(f"Prune by frontend failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# DISABLED: sync-user-info 功能暂时关闭（等待优化）
# @router.post("/sync-user-info", response_model=Response[dict])
# async def sync_user_info():
#     """
#     同步所有账号的用户信息
#
#     - 通过访问平台页面抓取最新的用户名、头像、ID
#     - 更新cookie文件和数据库
#     - 支持平台: 快手、抖音、视频号、小红书、B站
#     """
#     try:
#         result = await account_service.sync_user_info()
#         return Response(success=True, data=result)
#     except Exception as e:
#         logger.error(f"同步用户信息失败: {e}")
#         raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# 账号环境 / 固定身份绑定（Proxy Manager + Persona Studio）
# ============================================================

from ....schemas.common import StatusResponse as _StatusResponse  # noqa: E402
from pydantic import BaseModel as _BaseModel  # noqa: E402


class _BindProxyRequest(_BaseModel):
    proxy_id: str


class _RebindProxyRequest(_BaseModel):
    proxy_id: str


class _BrowserActionRequest(_BaseModel):
    headless: bool = True


def _proxy_service():
    from fastapi_app.services.ip_pool_service import get_ip_pool_service
    return get_ip_pool_service()


@router.get("/{account_id}/environment")
async def get_account_environment(account_id: str):
    """
    账号环境视图：展示固定身份绑定关系。
    Account → Browser Profile(Persona) → Sticky Proxy → Patchright。
    """
    try:
        account = cookie_manager.get_account_by_id(account_id)
        if not account:
            raise HTTPException(status_code=404, detail="账号不存在")

        binding = cookie_manager.get_account_binding(account_id) or {}
        proxy_id = binding.get("proxy_id")
        proxy = None
        proxy_service = None
        try:
            proxy_service = _proxy_service()
            if proxy_id:
                proxy = proxy_service.get_ip(proxy_id)
        except Exception as e:
            logger.warning(f"读取代理服务失败: {e}")

        # Persona serve 在线状态
        persona_online = False
        try:
            from fastapi_app.services.persona_client import get_persona_client
            persona_online = await get_persona_client().health()
        except Exception:
            persona_online = False

        # Runtime 锁状态（安全信息，不含敏感数据）
        runtime_status = {"locked": False}
        try:
            from fastapi_app.services.runtime_lock_service import get_runtime_lock_service
            runtime_status = get_runtime_lock_service().status(account_id)
        except Exception:
            pass

        active_record = _ACTIVE_SESSIONS.get(account_id)
        active_session = active_record.get("session") if active_record else None
        configured_backend = resolve_browser_backend(binding)
        active_backend = active_session.backend if active_session else configured_backend
        active_engine = (
            active_session.extra.get("engine")
            if active_session and isinstance(active_session.extra, dict)
            else None
        )

        env = {
            "account": {
                "account_id": account.get("account_id"),
                "platform": account.get("platform"),
                "name": account.get("name"),
                "user_id": account.get("user_id"),
            },
            "browser": {
                "backend": active_backend,
                "configured_backend": configured_backend,
                "generation": getattr(active_session, "generation", None),
                "persona_profile_id": binding.get("persona_profile_id"),
                "persona_online": persona_online,
                "engine": active_engine,
            },
            "runtime": runtime_status,
            "proxy": {
                "proxy_id": proxy_id,
                "name": proxy.name if proxy else None,
                "host": proxy.ip if proxy else None,
                "port": proxy.port if proxy else None,
                "protocol": proxy.protocol if proxy else None,
                "exit_ip": proxy.exit_ip if proxy else None,
                "asn": proxy.asn if proxy else None,
                "isp": proxy.isp if proxy else None,
                "country": proxy.country if proxy else None,
                "region": proxy.region if proxy else None,
                "city": proxy.city if proxy else None,
                "latency_ms": proxy.latency_ms if proxy else None,
                "status": proxy.status if proxy else None,
                "last_check_at": proxy.last_check_at if proxy else None,
            },
            "identity": {
                "stable": bool(proxy_id),
                "relationship": f"Account → Browser Backend ({active_backend}) → Sticky Proxy → Platform Adapter",
            },
        }
        return {"status": "success", "result": env}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取账号环境失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{account_id}/runtime")
async def get_account_runtime(account_id: str):
    """查询账号 Browser Runtime 状态（锁 + 浏览器后端）。"""
    try:
        from fastapi_app.services.runtime_lock_service import get_runtime_lock_service
        lock_service = get_runtime_lock_service()
        lock_status = lock_service.status(account_id)
        binding = cookie_manager.get_account_binding(account_id) or {}
        active_record = _ACTIVE_SESSIONS.get(account_id)
        active_session = active_record.get("session") if active_record else None
        configured_backend = resolve_browser_backend(binding)
        return {
            "status": "success",
            "result": {
                "account_id": account_id,
                "locked": lock_status.get("locked", False),
                "operation": lock_status.get("operation"),
                "task_id": lock_status.get("task_id"),
                "worker_id": lock_status.get("worker_id"),
                "acquired_at": lock_status.get("acquired_at"),
                "expires_at": lock_status.get("expires_at"),
                "ttl_remaining": lock_status.get("ttl_remaining"),
                "browser_backend": active_session.backend if active_session else configured_backend,
                "configured_browser_backend": configured_backend,
                "browser_backend_generation": getattr(active_session, "generation", None),
                "active_local": active_session is not None,
            },
        }
    except Exception as e:
        logger.error(f"查询账号 Runtime 状态失败 {account_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/proxy/bind")
async def bind_account_proxy(account_id: str, request: _BindProxyRequest):
    """固定绑定账号到代理（sticky，登录/发布/数据回收复用同一代理）。"""
    try:
        service = _proxy_service()
        success = service.bind_account_to_ip(request.proxy_id, account_id)
        return {"status": "success", "result": {"success": success, "message": "账号已固定绑定到代理"}}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"绑定代理失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/proxy/unbind")
async def unbind_account_proxy(account_id: str):
    """解除账号固定代理绑定。"""
    try:
        service = _proxy_service()
        success = service.unbind_account(account_id)
        return {"status": "success", "result": {"success": success, "message": "已解除代理绑定" if success else "账号无绑定"}}
    except Exception as e:
        logger.error(f"解绑代理失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{account_id}/proxy/rebind")
async def rebind_account_proxy(account_id: str, request: _RebindProxyRequest):
    """换绑：解绑原代理并绑定到新代理。"""
    try:
        service = _proxy_service()
        success = service.bind_account_to_ip(request.proxy_id, account_id)
        return {"status": "success", "result": {"success": success, "message": "账号已换绑到新代理"}}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"换绑代理失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{account_id}/persona-proxy", response_model=Response[dict])
async def get_account_persona_proxy(account_id: str):
    """读取账号绑定的 persona 代理地区，及可用地区列表。"""
    binding = cookie_manager.get_account_binding(account_id) or {}
    from fastapi_app.services.persona_proxies import list_proxies
    return {
        "status": "success",
        "result": {
            "account_id": account_id,
            "persona_proxy": binding.get("persona_proxy") or "direct",
            "available": list_proxies(),
        },
    }


@router.put("/{account_id}/persona-proxy", response_model=Response[dict])
async def set_account_persona_proxy(account_id: str, region: str = Body(..., embed=True)):
    """设置账号使用的 persona 代理地区（direct/sg/jp/us/de/tw/hk）。"""
    from fastapi_app.services.persona_proxies import PERSONA_PROXIES
    region = (region or "direct").strip().lower()
    if region not in PERSONA_PROXIES:
        raise HTTPException(status_code=400, detail=f"未知地区: {region}，可选: {', '.join(PERSONA_PROXIES)}")
    ok = cookie_manager.set_account_binding(account_id, persona_proxy=region)
    return {
        "status": "success",
        "result": {"account_id": account_id, "persona_proxy": region, "updated": ok},
    }


@router.get("/{account_id}/browser-engine", response_model=Response[dict])
async def get_account_browser_engine_route(account_id: str):
    """读取账号当前浏览器后端（patchright 本机 / persona）以及 Persona 引擎。"""
    from fastapi_app.services.browser_engine import get_account_browser_engine

    try:
        result = await get_account_browser_engine(account_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    result["backend"] = result.get("browser_backend")
    return {"success": True, "data": result}


@router.put("/{account_id}/browser-engine", response_model=Response[dict])
async def set_account_browser_engine_route(account_id: str, backend: str = Body(..., embed=True)):
    """切换账号浏览器后端：patchright（本机启动）或 persona（Persona CDP）。

    两者不是同一种东西：
    - patchright：Prism 自己 launch()，文件按本地路径直接注入，大小不受限。
    - persona：经 connect_over_cdp 连接，Playwright 必须把文件内容走协议传输，
      单个文件达到 50MB 即被驱动拒绝（Locator.set_input_files: Cannot transfer
      files larger than 50Mb to a browser not co-located with the server）。
    """
    from fastapi_app.services.browser_backend import (
        PERSONA_ENGINES,
        default_persona_engine,
    )
    from fastapi_app.services.browser_engine import set_account_browser_engine
    from fastapi_app.services.persona_client import get_persona_client

    backend = (backend or "").strip().lower()
    if backend not in ("patchright", "persona"):
        raise HTTPException(
            status_code=400, detail=f"未知后端: {backend}，可选: patchright, persona"
        )
    binding = cookie_manager.get_account_binding(account_id)
    if not binding:
        raise HTTPException(status_code=404, detail=f"账号不存在: {account_id}")

    try:
        if backend == "patchright":
            result = await set_account_browser_engine(account_id, "local")
        else:
            engine = None
            profile_id = binding.get("persona_profile_id")
            if profile_id:
                try:
                    profile = await get_persona_client().get_profile(profile_id)
                except Exception:
                    profile = None
                engine = (profile or {}).get("engine")
            if engine not in PERSONA_ENGINES:
                engine = default_persona_engine(binding.get("platform"))
            result = await set_account_browser_engine(account_id, engine)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"切换账号浏览器后端失败: {e}")
        raise HTTPException(
            status_code=502, detail=f"切换失败（Persona 服务可能未启动）: {e}"
        )

    result["backend"] = result.get("browser_backend")
    result["requested_backend"] = backend
    return {"success": True, "data": result}


@router.post("/{account_id}/browser/start")
async def start_account_browser(account_id: str, request: _BrowserActionRequest):
    """
    启动账号浏览器环境（统一 BrowserBackend）。

    链路：AccountRuntimeLock → 读取绑定 → 选择 backend → 注入固定 Proxy → 启动。
    同一账号同时只允许一个活跃 Runtime；冲突返回 409 ACCOUNT_RUNTIME_BUSY。
    """
    from fastapi_app.services.runtime_lock_service import (
        get_runtime_lock_service, RuntimeLockConflict, RuntimeLockUnavailable,
        LockHeartbeat,
    )

    lock_service = get_runtime_lock_service()
    import uuid as _uuid
    task_id = f"api-start-{_uuid.uuid4().hex[:8]}"

    # 1. 获取锁（非阻塞；冲突 → 409）
    lock = None
    try:
        lock = lock_service.acquire_or_raise(
            account_id, operation="browser_start", task_id=task_id
        )
    except RuntimeLockConflict as e:
        return {
            "status": "error",
            "code": "ACCOUNT_RUNTIME_BUSY",
            "detail": str(e),
            "runtime": e.status,
        }
    except RuntimeLockUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))

    # 2. 启动浏览器（锁保持持有，heartbeat 续期）
    heartbeat = None
    try:
        binding = cookie_manager.get_account_binding(account_id) or {}
        proxy_id = binding.get("proxy_id")
        backend_name = resolve_browser_backend(binding)
        runtime_snapshot = get_browser_runtime_snapshot()

        from fastapi_app.services.browser_backend import get_browser_backend
        from fastapi_app.services.persona_proxies import resolve_proxy as resolve_persona_proxy

        backend = get_browser_backend(backend_name)
        proxy_config = None
        proxy_meta = None
        profile = {
            "persona_profile_id": binding.get("persona_profile_id") or account_id,
        }

        # Persona 代理池（ClashParty 端口 7001–7006）：账号绑定 persona_proxy 地区时优先用
        persona_region = (binding.get("persona_proxy") or "direct").strip().lower()
        pp_config, pp_opts = resolve_persona_proxy(persona_region)
        if persona_region != "direct" and pp_config:
            proxy_config = pp_config
            proxy_meta = {
                "name": f"persona-{persona_region}",
                "region": persona_region,
                "country": pp_config.get("country"),
            }
            if pp_opts.get("locale"):
                profile["locale"] = pp_opts["locale"]
            if pp_opts.get("timezone_id"):
                profile["timezone_id"] = pp_opts["timezone_id"]
        else:
            # 直连或未绑 persona 代理时，回退到 IP 池代理
            if proxy_id:
                from fastapi_app.services.ip_pool_service import get_ip_pool_service
                proxy_service = get_ip_pool_service()
                proxy_obj = proxy_service.get_ip(proxy_id)
                if proxy_obj:
                    url = proxy_obj.to_proxy_url()
                    if url:
                        proxy_config = {"server": url}
                    proxy_meta = {
                        "proxy_id": proxy_id,
                        "name": proxy_obj.name,
                        "host": proxy_obj.ip,
                        "port": proxy_obj.port,
                        "exit_ip": proxy_obj.exit_ip,
                        "status": proxy_obj.status,
                    }
                    # Persona Proxy 需带 country 用于指纹 locale/timezone 对齐
                    if proxy_obj.country:
                        proxy_config["country"] = proxy_obj.country
        session = await backend.start(
            account_id,
            profile=profile,
            proxy=proxy_config,
            headless=request.headless,
        )
        session.generation = int(runtime_snapshot["generation"])
        # 会话句柄 + 锁 + 心跳暂存（Runtime 保持存活期间持续持有锁）
        heartbeat = LockHeartbeat(lock_service, account_id, lock["token"])
        heartbeat.start()
        _ACTIVE_SESSIONS[account_id] = {
            "session": session,
            "lock": lock,
            "heartbeat": heartbeat,
        }
        return {
            "status": "success",
            "result": {
                "success": True,
                "backend": backend_name,
                "browser_backend_generation": session.generation,
                "account_id": account_id,
                "proxy": proxy_meta,
                "persona_profile_id": binding.get("persona_profile_id"),
                "runtime": {
                    "locked": True,
                    "operation": lock["operation"],
                    "task_id": lock["task_id"],
                    "acquired_at": lock["acquired_at"],
                },
                "message": "浏览器环境已启动",
            },
        }
    except NotImplementedError as e:
        # 启动失败：释放锁
        if lock:
            lock_service.release(account_id, lock["token"])
        return {"status": "success", "result": {"success": False, "message": str(e)}}
    except Exception as e:
        if lock:
            lock_service.release(account_id, lock["token"])
        logger.error(f"启动账号浏览器失败 {account_id}: {e}")
        raise HTTPException(status_code=500, detail=f"启动浏览器失败: {e}")


@router.post("/{account_id}/browser/stop")
async def stop_account_browser(account_id: str, force: bool = False):
    """
    停止账号浏览器进程（Profile 数据永久保留，仅关闭进程）。

    默认只能停止当前调用方持有的 Runtime（token 校验）；
    force=true 为管理员强制停止（显式操作，不默认启用）。
    """
    from fastapi_app.services.runtime_lock_service import get_runtime_lock_service
    lock_service = get_runtime_lock_service()

    entry = _ACTIVE_SESSIONS.get(account_id)
    if entry is None:
        return {"status": "success", "result": {"success": True, "message": "无活动浏览器会话"}}
    session = entry["session"]
    lock = entry["lock"]
    heartbeat = entry.get("heartbeat")

    # token 校验：默认只允许持有者释放
    if not force:
        current = lock_service.status(account_id)
        if not current.get("locked"):
            pass  # 锁已过期，允许清理本地会话
        elif current.get("task_id") != lock.get("task_id") or current.get("worker_id") != lock.get("worker_id"):
            raise HTTPException(
                status_code=409,
                detail="Runtime 由其他调用方持有（task_id 不匹配）；如需强制停止请传 force=true",
            )

    try:
        # 停止心跳 → 关闭浏览器 → 释放锁（try/finally）
        try:
            if heartbeat:
                heartbeat.stop()
            from fastapi_app.services.browser_backend import get_browser_backend
            backend = get_browser_backend(session.backend)
            await backend.stop(session)
        finally:
            _ACTIVE_SESSIONS.pop(account_id, None)
            lock_service.release(account_id, lock["token"])
        return {"status": "success", "result": {"success": True, "message": "浏览器已关闭，Profile 已保留"}}
    except Exception as e:
        logger.error(f"停止账号浏览器失败 {account_id}: {e}")
        raise HTTPException(status_code=500, detail=f"停止浏览器失败: {e}")


_COOKIE_IMPORT_DOMAINS: Dict[str, str] = {
    "douyin": ".douyin.com",
    "xiaohongshu": ".xiaohongshu.com",
    "bilibili": ".bilibili.com",
    "channels": ".weixin.qq.com",
    "tencent": ".weixin.qq.com",
    "kuaishou": ".kuaishou.com",
    "weibo": ".weibo.com",
}


def _parse_cookie_text_to_storage_state(cookie_text: str, platform: str) -> tuple[Dict[str, Any], Dict[str, str]]:
    """
    将粘贴的 Cookie 文本解析为 Playwright storage_state 结构。
    支持三种格式：
    1. 标准 HTTP Cookie 请求头（k=v; k2=v2）
    2. Cookie-Editor 导出的 JSON 数组（[{"name": ..., "value": ..., "domain": ...}]）
    3. Playwright storage_state JSON 对象（{"cookies": [...], "origins": [...]}）
    """
    raw = (cookie_text or "").strip()
    if not raw:
        raise ValueError("Cookie 内容不能为空")
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()

    default_domain = _COOKIE_IMPORT_DOMAINS.get(platform, ".douyin.com")
    cookies: list[Dict[str, Any]] = []
    origins: list[Any] = []
    kv_map: Dict[str, str] = {}

    if raw.startswith("{") or raw.startswith("["):
        try:
            parsed = json.loads(raw)
        except Exception as exc:
            raise ValueError(f"Cookie JSON 解析失败: {exc}") from exc

        if isinstance(parsed, dict) and isinstance(parsed.get("cookies"), list):
            raw_list = parsed["cookies"]
            if isinstance(parsed.get("origins"), list):
                origins = parsed["origins"]
        elif isinstance(parsed, list):
            raw_list = parsed
        else:
            raise ValueError("不支持的 Cookie JSON 格式，需要数组或含 cookies 字段的对象")

        for item in raw_list:
            if not isinstance(item, dict):
                continue
            cname = str(item.get("name") or "").strip()
            cval = str(item.get("value") or "")
            if not cname:
                continue
            domain = str(item.get("domain") or default_domain).strip() or default_domain
            path = str(item.get("path") or "/").strip() or "/"
            expires = item.get("expires")
            if expires is None:
                expires = item.get("expirationDate", -1)
            try:
                expires_num = float(expires) if expires is not None else -1
            except Exception:
                expires_num = -1
            same_site_raw = str(item.get("sameSite") or "Lax").strip().lower()
            same_site_map = {"strict": "Strict", "lax": "Lax", "none": "None", "no_restriction": "None"}
            same_site = same_site_map.get(same_site_raw, "Lax")
            cookies.append({
                "name": cname,
                "value": cval,
                "domain": domain,
                "path": path,
                "expires": expires_num,
                "httpOnly": bool(item.get("httpOnly", False)),
                "secure": bool(item.get("secure", True)),
                "sameSite": same_site,
            })
            kv_map[cname] = cval
    else:
        for seg in raw.split(";"):
            part = seg.strip()
            if not part or "=" not in part:
                continue
            cname, cval = part.split("=", 1)
            cname = cname.strip()
            cval = cval.strip()
            if not cname:
                continue
            cookies.append({
                "name": cname,
                "value": cval,
                "domain": default_domain,
                "path": "/",
                "expires": -1,
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            })
            kv_map[cname] = cval

    if not cookies:
        raise ValueError("未解析出任何有效的 Cookie 键值对")
    return {"cookies": cookies, "origins": origins}, kv_map


async def _fetch_profile_from_cookie(platform: str, kv_map: Dict[str, str]) -> Dict[str, Any]:
    """使用导入的 Cookie 尝试获取平台真实昵称 / UID / 头像（绝不打印 Cookie 内容）。"""
    import httpx

    cookie_header = "; ".join(f"{k}={v}" for k, v in kv_map.items())
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    profile: Dict[str, Any] = {}

    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            if platform == "douyin":
                # 1) 优先创作者中心用户信息接口
                try:
                    resp = await client.get(
                        "https://creator.douyin.com/web/api/media/user/info/",
                        headers={
                            "Cookie": cookie_header,
                            "User-Agent": ua,
                            "Referer": "https://creator.douyin.com/",
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        user = data.get("user") or data.get("user_profile") or data.get("data") or {}
                        if isinstance(user, dict):
                            nickname = user.get("nickname") or user.get("screen_name") or user.get("name")
                            uid = user.get("uid") or user.get("id") or user.get("short_id") or user.get("unique_id")
                            avatar = ""
                            for av_key in ("avatar_larger", "avatar_medium", "avatar_thumb"):
                                av_obj = user.get(av_key)
                                if isinstance(av_obj, dict) and av_obj.get("url_list"):
                                    avatar = str(av_obj["url_list"][0])
                                    break
                            if not avatar and isinstance(user.get("avatar"), str):
                                avatar = user["avatar"]
                            if nickname:
                                profile["name"] = str(nickname).strip()
                            if uid:
                                profile["user_id"] = str(uid).strip()
                            if avatar:
                                profile["avatar"] = avatar
                except Exception:
                    pass

                # 2) 后备：抖音 Passport 账号信息接口
                if not profile.get("name") or not profile.get("user_id"):
                    try:
                        resp = await client.get(
                            "https://www.douyin.com/passport/web/account/info/",
                            headers={
                                "Cookie": cookie_header,
                                "User-Agent": ua,
                                "Referer": "https://www.douyin.com/",
                            },
                        )
                        if resp.status_code == 200:
                            payload = resp.json()
                            data = payload.get("data") if isinstance(payload, dict) else {}
                            if isinstance(data, dict) and (data.get("user_id_str") or data.get("user_id") or data.get("screen_name")):
                                if not profile.get("name") and data.get("screen_name"):
                                    profile["name"] = str(data["screen_name"]).strip()
                                if not profile.get("user_id"):
                                    uid = data.get("user_id_str") or data.get("user_id")
                                    if uid:
                                        profile["user_id"] = str(uid).strip()
                                if not profile.get("avatar") and data.get("avatar_url"):
                                    profile["avatar"] = str(data["avatar_url"]).strip()
                    except Exception:
                        pass

            elif platform == "bilibili":
                resp = await client.get(
                    "https://api.bilibili.com/x/web-interface/nav",
                    headers={"Cookie": cookie_header, "User-Agent": ua, "Referer": "https://www.bilibili.com/"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data") if isinstance(payload, dict) else {}
                    if isinstance(data, dict) and data.get("isLogin"):
                        if data.get("uname"):
                            profile["name"] = str(data["uname"]).strip()
                        if data.get("mid"):
                            profile["user_id"] = str(data["mid"]).strip()
                        if data.get("face"):
                            profile["avatar"] = str(data["face"]).strip()
    except Exception:
        pass

    return profile


@router.post("/import-cookie", summary="通过 Cookie 导入账号")
async def import_account_by_cookie(payload: Dict[str, Any] = Body(...)):
    """
    通过粘贴浏览器 Cookie（HTTP Header 字符串、Cookie-Editor JSON 或 Playwright storage_state）
    导入账号到当前工作空间的账号管理列表。
    """
    import uuid

    platform_raw = str(payload.get("platform") or "douyin").strip().lower()
    if platform_raw not in _COOKIE_IMPORT_DOMAINS:
        raise HTTPException(
            status_code=422,
            detail=f"不支持的平台: {platform_raw}，支持: {', '.join(_COOKIE_IMPORT_DOMAINS.keys())}",
        )
    normalized_platform = "channels" if platform_raw == "tencent" else platform_raw
    cookie_text = str(payload.get("cookie_text") or "").strip()
    if not cookie_text:
        raise HTTPException(status_code=422, detail="请粘贴 Cookie 内容")

    custom_name = str(payload.get("name") or "").strip()
    remark = str(payload.get("remark") or "").strip()

    try:
        storage_state, kv_map = _parse_cookie_text_to_storage_state(cookie_text, normalized_platform)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    profile = await _fetch_profile_from_cookie(normalized_platform, kv_map)
    resolved_name = custom_name or profile.get("name") or f"{normalized_platform}账号"
    resolved_uid = profile.get("user_id") or f"cookie_{uuid.uuid4().hex[:10]}"
    account_id = f"{normalized_platform}_{uuid.uuid4().hex[:10]}"

    account_details: Dict[str, Any] = {
        "id": account_id,
        "account_id": account_id,
        "user_id": resolved_uid,
        "name": resolved_name,
        "original_name": profile.get("name") or resolved_name,
        "avatar": profile.get("avatar") or "",
        "note": remark or "-",
        "cookie": storage_state,
        "status": "valid",
    }

    try:
        cookie_manager.add_account(normalized_platform, account_details)
    except Exception as exc:
        logger.error(f"Cookie 导入账号失败 ({normalized_platform}): {exc}")
        raise HTTPException(status_code=500, detail=f"导入账号失败: {exc}")

    return {
        "status": "success",
        "data": {
            "platform": normalized_platform,
            "name": account_details.get("name") or resolved_name,
            "verified": bool(profile.get("name") or profile.get("user_id")),
            "cookie_count": len(storage_state["cookies"]),
        },
        "message": f"账号「{account_details.get('name') or resolved_name}」已导入（共 {len(storage_state['cookies'])} 条 Cookie）",
    }
