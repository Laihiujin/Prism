"""舆情控制中台 API 路由（/api/v1/sentiment/*）。"""

from __future__ import annotations

import time
from tempfile import SpooledTemporaryFile
from typing import List, Literal, Optional

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from fastapi_app.services.sentiment_hub import SentimentHub
from fastapi_app.services import sentiment_jobs
from fastapi_app.services.sentiment_utilities import expand_monitoring_keywords, normalize_share_links

router = APIRouter(prefix="/sentiment", tags=["舆情控制中台"])


def _hub() -> SentimentHub:
    return SentimentHub()


class CreateTopicRequest(BaseModel):
    name: str = Field(..., description="监控主题名称")
    keywords: List[str] = Field(..., description="监控关键词列表")
    negative_words: List[str] = Field(default_factory=list, description="自定义负面风险词")
    platforms: List[str] = Field(default_factory=lambda: ["douyin", "xiaohongshu"])
    source_mode: str = Field(default="browser_first", description="browser_first / browser_only / tikhub_backup")


class CrawlSentimentRequest(BaseModel):
    topic_id: Optional[int] = Field(None)
    keyword: Optional[str] = Field(None)
    platforms: Optional[List[str]] = Field(None)
    source_mode: str = Field(default="browser_first")
    max_items_per_pair: Optional[int] = Field(
        default=None, ge=1, strict=True, description="每个关键词、每个平台最多入库的去重帖子数；空值不限"
    )


class UpdateItemRequest(BaseModel):
    status: Optional[str] = Field(None, description="new / reviewed / ignored")
    sentiment: Optional[str] = Field(None, description="positive / neutral / negative")


class BatchDeleteItemsRequest(BaseModel):
    ids: List[int] = Field(..., min_length=1, max_length=500, description="待永久删除的舆情明细 ID 列表")


class WatchTopicRequest(BaseModel):
    enabled: bool
    interval_seconds: int = Field(300, ge=60, le=3600)


SortOrder = Literal["risk", "published", "collected", "engagement", "comments"]


class ShareLinksRequest(BaseModel):
    text: str = Field(min_length=1, max_length=6000)


class KeywordSuggestionsRequest(BaseModel):
    seed: str = Field(min_length=1, max_length=80)


@router.post("/utilities/links")
async def normalize_sentiment_links(payload: ShareLinksRequest):
    try:
        return {"success": True, "data": {"items": normalize_share_links(payload.text)}}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})


@router.post("/utilities/keywords")
async def suggest_sentiment_keywords(payload: KeywordSuggestionsRequest):
    try:
        return {"success": True, "data": {"items": expand_monitoring_keywords(payload.seed)}}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})


@router.get("/overview")
async def sentiment_overview(
    topic_id: Optional[int] = Query(None),
    platform: Optional[str] = Query(None),
    days: int = Query(30, ge=1, le=180),
):
    return {"success": True, "data": _hub().overview(topic_id=topic_id, platform=platform, days=days)}


@router.get("/topics")
async def list_sentiment_topics():
    return {"success": True, "data": {"items": _hub().list_topics()}}


@router.post("/topics")
async def create_sentiment_topic(payload: CreateTopicRequest):
    try:
        topic = _hub().create_topic(
            name=payload.name,
            keywords=payload.keywords,
            negative_words=payload.negative_words,
            platforms=payload.platforms,
            source_mode=payload.source_mode,
        )
        return {"success": True, "data": topic}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})


@router.delete("/topics/{topic_id}")
async def delete_sentiment_topic(topic_id: int):
    ok = _hub().delete_topic(topic_id)
    if not ok:
        return JSONResponse(status_code=404, content={"success": False, "error": "主题不存在"})
    return {"success": True, "data": {"deleted": True, "id": topic_id}}


@router.patch("/topics/{topic_id}/watch")
async def configure_watch(topic_id: int, payload: WatchTopicRequest):
    hub = _hub()
    if not hub.set_watch(topic_id, enabled=payload.enabled, interval=payload.interval_seconds, now=int(time.time())):
        return JSONResponse(status_code=404, content={"success": False, "error": "主题不存在"})
    return {"success": True, "data": hub.get_topic(topic_id)}


@router.post("/crawl")
async def crawl_sentiment(payload: CrawlSentimentRequest):
    try:
        res = await _hub().crawl(
            topic_id=payload.topic_id,
            keyword=payload.keyword,
            platforms=payload.platforms,
            source_mode=payload.source_mode,
            max_items_per_pair=payload.max_items_per_pair,
        )
        return {"success": True, "data": res}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"success": False, "error": f"舆情抓取失败：{exc}"})


@router.get("/items")
async def list_sentiment_items(
    topic_id: Optional[int] = Query(None),
    platform: Optional[str] = Query(None),
    sentiment: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    risk_level: Optional[str] = Query(None),
    hide_ads: bool = Query(False),
    sort: SortOrder = Query("risk"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    data = _hub().list_items(
        topic_id=topic_id,
        platform=platform,
        sentiment=sentiment,
        status=status,
        keyword=keyword,
        risk_level=risk_level,
        hide_ads=hide_ads,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return {"success": True, "data": data}


@router.post("/crawl/jobs", status_code=202)
async def start_sentiment_job(payload: CrawlSentimentRequest):
    try:
        job = sentiment_jobs.start_job(_hub(), **payload.model_dump())
        return {"success": True, "data": job.snapshot()}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except RuntimeError as exc:
        return JSONResponse(status_code=429, content={"success": False, "error": str(exc)})


@router.get("/crawl/jobs/{job_id}")
async def read_sentiment_job(job_id: str):
    job = sentiment_jobs.get_job(_hub(), job_id)
    if job is None:
        return JSONResponse(status_code=404, content={"success": False, "error": "任务不存在或服务已重启"})
    return {"success": True, "data": job.snapshot()}


@router.post("/crawl/jobs/{job_id}/cancel")
async def cancel_sentiment_job(job_id: str):
    job = sentiment_jobs.get_job(_hub(), job_id)
    if job is None:
        return JSONResponse(status_code=404, content={"success": False, "error": "任务不存在或服务已重启"})
    sentiment_jobs.cancel_job(job)
    return {"success": True, "data": job.snapshot()}


@router.patch("/items/{item_id}")
async def update_sentiment_item(item_id: int, payload: UpdateItemRequest):
    ok = _hub().update_item(item_id, status=payload.status, sentiment=payload.sentiment)
    if not ok:
        return JSONResponse(status_code=404, content={"success": False, "error": "记录不存在或无有效更新字段"})
    return {"success": True, "data": {"updated": True, "id": item_id}}


@router.post("/items/trash-platform")
def trash_platform_items(
    platform: Literal["douyin", "xiaohongshu", "bilibili", "kuaishou"],
    expected_count: int = Query(..., ge=1),
):
    count = _hub().trash_platform_items(platform, expected_count=expected_count)
    if count is None:
        return JSONResponse(status_code=409, content={"success": False, "error": "条数已变动，请重新预览"})
    return {"success": True, "data": {"trashed": count}}


@router.post("/items/batch-delete")
async def batch_delete_sentiment_items(payload: BatchDeleteItemsRequest):
    result = _hub().delete_items(payload.ids)
    return {"success": True, "data": result}


@router.delete("/items")
async def clear_sentiment_items(
    topic_id: Optional[int] = Query(None),
    platform: Optional[str] = Query(None),
    sentiment: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    risk_level: Optional[str] = Query(None),
):
    result = _hub().clear_items(
        topic_id=topic_id,
        platform=platform,
        sentiment=sentiment,
        status=status,
        keyword=keyword,
        risk_level=risk_level,
    )
    return {"success": True, "data": result}


@router.delete("/items/{item_id}/comments")
async def clear_sentiment_item_comments(item_id: int):
    deleted = _hub().clear_item_comments(item_id)
    return {"success": True, "data": {"deleted": deleted, "item_id": item_id}}


class BatchDeleteSentimentRequest(BaseModel):
    ids: List[int] = Field(default_factory=list)


class SentimentFeishuExportRequest(BaseModel):
    target: str = Field(default="bitable", description="bitable 或 sheet")
    topic_id: Optional[int] = Field(None)
    platform: Optional[str] = Field(None)
    sentiment: Optional[str] = Field(None)
    status: Optional[str] = Field(None)
    keyword: Optional[str] = Field(None)
    hide_ads: bool = Field(default=False)
    title: Optional[str] = Field(None)


@router.post("/items/batch-delete")
async def batch_delete_sentiment_items(payload: BatchDeleteSentimentRequest):
    hub = _hub()
    deleted = 0
    for item_id in payload.ids:
        if hub.delete_item(int(item_id)):
            deleted += 1
    return {"success": True, "data": {"deleted": deleted}}


@router.post("/feishu-export")
async def export_sentiment_to_feishu(payload: SentimentFeishuExportRequest):
    from fastapi_app.services.feishu_table_sync import sync_sentiment_to_feishu

    res = _hub().list_items(
        topic_id=payload.topic_id,
        platform=payload.platform,
        sentiment=payload.sentiment,
        status=payload.status,
        keyword=payload.keyword,
        hide_ads=payload.hide_ads,
        page=1,
        page_size=100,
    )
    try:
        data = await sync_sentiment_to_feishu(
            target="sheet" if payload.target == "sheet" else "bitable",
            items=res.get("items") or [],
            title=payload.title,
        )
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"success": False, "error": f"飞书导出失败：{exc}"})


@router.delete("/items/{item_id}")
async def remove_sentiment_item(item_id: int, permanent: bool = Query(False)):
    if permanent:
        if not _hub().delete_item(item_id):
            return JSONResponse(status_code=404, content={"success": False, "error": "舆情记录不存在"})
        return {"success": True, "data": {"id": item_id, "deleted": True}}
    if not _hub().set_item_trashed(item_id, trashed=True):
        return JSONResponse(status_code=404, content={"success": False, "error": "舆情记录不存在"})
    return {"success": True, "data": {"id": item_id, "trashed": True}}


@router.post("/items/{item_id}/restore")
async def restore_sentiment_item(item_id: int):
    if not _hub().set_item_trashed(item_id, trashed=False):
        return JSONResponse(status_code=404, content={"success": False, "error": "舆情记录不存在"})
    return {"success": True, "data": {"id": item_id, "trashed": False}}


@router.get("/export")
def export_sentiment_csv(
    topic_id: Optional[int] = Query(None),
    platform: Optional[str] = Query(None),
    sentiment: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    sort: SortOrder = Query("risk"),
):
    # Build the snapshot before handing it to the client, so a slow download
    # never holds a read lock on the workspace's SQLite database.
    content = SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode="w+b")
    try:
        for chunk in _hub().iter_csv(
            topic_id=topic_id, platform=platform, sentiment=sentiment,
            status=status, keyword=keyword, sort=sort,
        ):
            content.write(chunk)
        size = content.tell()
        content.seek(0)
    except BaseException:
        content.close()
        raise
    return StreamingResponse(
        iter(lambda: content.read(64 * 1024), b""),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="prism-sentiment-report.csv"',
            "Content-Length": str(size),
        },
        background=BackgroundTask(content.close),
    )


@router.post("/items/{item_id}/comments/crawl")
async def crawl_sentiment_item_comments(item_id: int, max_comments: int = Query(40, ge=5, le=100)):
    try:
        res = await _hub().crawl_item_comments(item_id, max_comments=max_comments)
        return {"success": True, "data": res}
    except ValueError as exc:
        return JSONResponse(status_code=404, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"success": False, "error": f"评论区深挖失败：{exc}"})


@router.get("/items/{item_id}/comments")
async def list_sentiment_item_comments(
    item_id: int,
    sentiment: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    data = _hub().list_item_comments(item_id, sentiment=sentiment, page=page, page_size=page_size)
    return {"success": True, "data": data}
