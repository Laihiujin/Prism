from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from myUtils import wechat_mp_store
from myUtils.tikhub_client import TIKHUB_NOT_CONFIGURED_MESSAGE, get_tikhub_client

router = APIRouter(prefix="/recovery", tags=["recovery"])


class RecoveryCollectRequest(BaseModel):
    account_ids: Optional[List[str]] = Field(None, description="Optional account IDs to recover")
    platform: Optional[str] = Field(None, description="Platform filter: kuaishou/xiaohongshu/channels/weibo")


class WechatMpCollectRequest(BaseModel):
    username: str = Field(..., description="公众号 username（gh_ 开头 / 微信号）或文章链接")
    max_articles: int = Field(
        20,
        ge=1,
        le=50,
        description="最多采集文章数（每篇 1 次 TikHub 计费，默认 20）",
    )


def _require_client():
    client = get_tikhub_client()
    if not client:
        raise HTTPException(status_code=400, detail=TIKHUB_NOT_CONFIGURED_MESSAGE)
    return client


@router.get("/health")
async def health_check():
    client = get_tikhub_client()
    return {
        "status": "ok",
        "module": "recovery",
        "tikhub_configured": bool(client),
    }


@router.get("/kuaishou/user-info")
async def kuaishou_user_info(user_id: str):
    client = _require_client()
    return await client.fetch_kuaishou_user_info(user_id=user_id)


@router.get("/kuaishou/user-posts")
async def kuaishou_user_posts(user_id: str, pcursor: Optional[str] = None):
    client = _require_client()
    return await client.fetch_kuaishou_user_posts(user_id=user_id, pcursor=pcursor)


@router.get("/xiaohongshu/user-info")
async def xiaohongshu_user_info(user_id: str):
    client = _require_client()
    return await client.fetch_xiaohongshu_user_info(user_id=user_id)


@router.get("/xiaohongshu/user-notes")
async def xiaohongshu_user_notes(user_id: str, last_cursor: Optional[str] = None):
    client = _require_client()
    return await client.fetch_xiaohongshu_user_notes_v2(user_id=user_id, last_cursor=last_cursor)


@router.get("/channels/home")
async def channels_home(username: str, last_buffer: Optional[str] = None):
    client = _require_client()
    return await client.fetch_channels_home(username=username, last_buffer=last_buffer)


@router.get("/channels/video-detail")
async def channels_video_detail(id: Optional[str] = None, export_id: Optional[str] = None):
    if not id and not export_id:
        raise HTTPException(status_code=422, detail="Provide id or export_id")
    client = _require_client()
    return await client.fetch_channels_video_detail(video_id=id, export_id=export_id)


@router.get("/channels/user-profile")
async def channels_user_profile(username: str):
    """视频号用户主页资料（TikHub WeChat Channels V2 fetch_user_profile）。"""
    client = _require_client()
    return await client.fetch_channels_user_profile(username=username)


@router.get("/channels/channel-info")
async def channels_channel_info(username: str):
    """视频号 channel_info（TikHub WeChat Channels V2 fetch_channel_info）。"""
    client = _require_client()
    return await client.fetch_channels_channel_info(username=username)


# ── 微博（TikHub Weibo Web V2）──────────────────────────────────────


@router.get("/weibo/user-info")
async def weibo_user_info(uid: str):
    client = _require_client()
    return await client.fetch_weibo_user_info(uid=uid)


@router.get("/weibo/user-posts")
async def weibo_user_posts(
    uid: str,
    page: int = 0,
    feature: Optional[int] = None,
    since_id: Optional[str] = None,
):
    client = _require_client()
    return await client.fetch_weibo_user_posts(
        uid=uid, page=page, feature=feature, since_id=since_id
    )


@router.get("/weibo/user-videos")
async def weibo_user_videos(uid: str, cursor: Optional[str] = None):
    client = _require_client()
    return await client.fetch_weibo_user_videos(uid=uid, cursor=cursor)


# ── 微信公众号（TikHub WeChat-Media-Platform V2）────────────────────


@router.get("/wechat_mp/account")
async def wechat_mp_account(username: str):
    client = _require_client()
    return await client.fetch_wechat_mp_account_profile(username=username)


@router.post("/wechat_mp/collect")
async def wechat_mp_collect(payload: WechatMpCollectRequest):
    """按公众号 username 采集文章数据并落 analytics（不是账号循环）。"""
    _require_client()
    from myUtils.video_collector import collector  # noqa: PLC0415

    result = await collector.collect_wechat_mp_articles(payload.username, payload.max_articles)
    if not result.get("success"):
        raise HTTPException(
            status_code=400,
            detail=result.get("error") or "微信公众号数据采集失败",
        )
    return {"status": "success", "data": result}


@router.get("/wechat_mp/sources")
async def wechat_mp_sources():
    """本地来源管理：不需要 TikHub key（只读 wechat_mp_store）。"""
    items = wechat_mp_store.list_sources()
    return {"success": True, "data": {"items": items, "total": len(items)}}


@router.delete("/wechat_mp/sources/{username}")
async def wechat_mp_source_delete(username: str):
    """本地来源管理：不需要 TikHub key（只删来源配置，不删 analytics 数据）。"""
    deleted = wechat_mp_store.delete_source(username)
    return {
        "success": True,
        "data": {"username": username, "deleted": deleted},
    }


@router.post("/collect")
async def collect_recovery_data(payload: RecoveryCollectRequest):
    from myUtils.video_collector import collector

    results = await collector.collect_all_accounts(
        account_ids=payload.account_ids,
        platform_filter=payload.platform,
    )
    return {"status": "success", "data": results}
