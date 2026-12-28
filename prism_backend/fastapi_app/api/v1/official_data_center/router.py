"""官方数据中台路由（/api/v1/official-data & /openapi/brand/official-media 兼容入口）。

一、商业官方接口（TikHub 巨量算数 / 星图 / 小红书蒲公英 / B站花火）：
- ``GET  /health``            TikHub 配置状态 + 支持的平台
- ``GET  /catalog``           平台/动作目录（前端表单与 Agent 发现用）
- ``POST /query``             官方数据查询 + 快照回收（persist 默认 true）
- ``GET  /history``           回收记录列表
- ``GET  /history/{id}``      单条快照详情（payload 已解析）

二、创作者中心直连采集与深度数据（兼容各 Bot Linux 桌面 Chrome 爬虫插件）：
- ``GET  /overview``                统一概览（创作者中心作品/日报 + TikHub 快照 + 平台字段覆盖）
- ``GET  /accounts``                已同步创作者中心账号列表（按官方永久 ID 隔离）
- ``GET  /daily``                   近 N 天日级趋势（播放/互动/总粉丝/净增/主页访问/硬币弹幕）
- ``GET  /works``                   创作者中心作品深度明细（完播率/均播时长/作品涨粉/硬币/弹幕等）
- ``GET  /runs``                    插件采集同步运行记录
- ``GET  /collector/config``        获取本工作区插件直连配置与密钥
- ``POST /collector/token/rotate``  轮换本工作区采集密钥
- ``GET  /collector/health``        插件连通性 & 密钥验证
- ``POST /collector/ingest``        接收 Chrome 插件作品 + 日报批量入库并同步 video_analytics
- ``GET  /collector/extension.zip`` 动态打包下载优化版 Prism Chrome 采集插件（不含任何硬编码密钥）

三、原插件协议零改动兼容路由（挂载于 ``/openapi/brand/official-media``）：
- ``GET  /openapi/brand/official-media/health``
- ``POST /openapi/brand/official-media/ingest``
"""

from __future__ import annotations

import csv
import io
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field

from fastapi_app.core.config import settings
from fastapi_app.services.official_data_hub import (
    OfficialDataError,
    OfficialDataHub,
    TikHubRequestError,
)
from fastapi_app.services.official_media_store import (
    OfficialMediaStore,
    get_collector_config,
    rotate_collector_key,
    verify_collector_key,
)

router = APIRouter(prefix="/official-data", tags=["官方数据中台"])
openapi_compat_router = APIRouter(prefix="/openapi/brand/official-media", tags=["官媒插件兼容协议"])


def get_hub() -> OfficialDataHub:
    """构造 hub 实例（测试可 patch 此函数注入 tmp DB / fake client）。"""
    return OfficialDataHub()


def get_media_store() -> OfficialMediaStore:
    """构造创作者中心官媒存储实例（按当前工作区隔离）。"""
    return OfficialMediaStore()


class LocalCrawlerRunRequest(BaseModel):
    platform: str = Field(..., description="平台：douyin / xiaohongshu / bilibili / channels")
    account_ids: Optional[List[str]] = Field(None, description="限定账号 ID，不传则采该平台全部工作区账号")


class FeishuExportRequest(BaseModel):
    target: str = Field("bitable", pattern="^(bitable|sheet)$", description="目标类型：bitable（多维表格）或 sheet（电子表格）")
    platform: Optional[str] = Field(None, description="可选平台筛选")
    account_id: Optional[str] = Field(None, description="可选官方账号 ID 筛选")
    days: int = Field(30, ge=1, le=365, description="日报天数")
    reuse_existing: bool = Field(True, description="多维表格是否复用并刷新当前工作区上次同步的表")
    title: Optional[str] = Field(None, description="可选自定义标题")
    bot_id: Optional[str] = Field(None, description="可选指定飞书 Bot 槽位")


class OfficialDataQueryRequest(BaseModel):
    platform: str = Field(..., description="平台 key：douyin_juliang/xingtu/xiaohongshu_pgy/bilibili_huahuo")
    action: str = Field(..., description="动作 key，见 GET /api/v1/official-data/catalog")
    params: Dict[str, Any] = Field(default_factory=dict, description="官方接口参数（原样透传）")
    persist: bool = Field(default=True, description="是否持久化本次回收快照（默认 true）")


class CollectorIngestRequest(BaseModel):
    runId: Optional[str] = None
    platform: str
    publicAccountId: str
    accountName: str
    sourcePage: Optional[str] = None
    windowLabel: Optional[str] = None
    collectorVersion: Optional[str] = None
    startedAt: Optional[str] = None
    followersTotal: Optional[int] = None
    works: List[Dict[str, Any]] = Field(default_factory=list)
    daily: List[Dict[str, Any]] = Field(default_factory=list)
    syncToAnalytics: bool = Field(default=True, description="是否同步回写到数据中心 video_analytics")


def _error_response(exc: OfficialDataError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": str(exc)},
    )


def _unexpected_response(action: str, exc: BaseException) -> JSONResponse:
    logger.opt(exception=exc).error(f"official-data {action} failed unexpectedly: {exc}")
    message = str(exc).strip() or exc.__class__.__name__
    if len(message) > 300:
        message = message[:300] + "…"
    error = TikHubRequestError(f"官方数据查询失败：{message}")
    return _error_response(error)


def _is_local_trusted_request(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    if host in ("127.0.0.1", "::1", "localhost"):
        return True
    # Docker bridge / private RFC1918 subnets
    if host.startswith(("172.", "10.", "192.168.")):
        return True
    return False


def _collector_extension_dir() -> Optional[Path]:
    import os  # noqa: PLC0415

    runtime_dir = Path(os.environ.get("PRISM_RUNTIME_DATA_DIR") or "/app/runtime-data")
    candidates = [
        Path(settings.BASE_DIR).parent / "tools" / "prism-creator-collector",
        Path("/app/tools/prism-creator-collector"),
        runtime_dir / "components" / "prism-creator-collector",
        Path(__file__).resolve().parents[5] / "tools" / "prism-creator-collector",
    ]
    for cand in candidates:
        if (cand / "manifest.json").is_file():
            return cand
    return None


# ===========================================================================
# 一、TikHub 商业官方接口
# ===========================================================================


@router.get("/health")
async def health() -> Dict[str, Any]:
    """TikHub 是否已配置 + 支持的平台列表（不返回 key 内容）。"""
    try:
        data = get_hub().health()
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("health", exc)
    return {"success": True, "data": data}


@router.get("/catalog")
async def catalog() -> Dict[str, Any]:
    """平台/动作目录：key/label/method/path/required_params。"""
    try:
        data = get_hub().catalog()
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("catalog", exc)
    return {"success": True, "data": data}


@router.post("/query")
async def query(payload: OfficialDataQueryRequest) -> Dict[str, Any]:
    """调用 TikHub 官方数据接口，返回归一化 items；persist 默认 true。"""
    try:
        data = await get_hub().query(
            platform=payload.platform,
            action=payload.action,
            params=payload.params,
            persist=payload.persist,
        )
    except OfficialDataError as exc:
        return _error_response(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("query", exc)
    return {"success": True, "data": data}


@router.get("/history")
async def history(
    platform: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """回收记录列表（按时间倒序，最多 limit 条）。"""
    try:
        data = get_hub().history(platform=platform, limit=limit)
    except OfficialDataError as exc:
        return _error_response(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("history", exc)
    return {"success": True, "data": data}


@router.get("/history/{snapshot_id}")
async def history_detail(snapshot_id: int) -> Dict[str, Any]:
    """单条回收快照详情（params/payload 均已解析为 JSON）。"""
    try:
        data = get_hub().snapshot(snapshot_id)
    except OfficialDataError as exc:
        return _error_response(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("history_detail", exc)
    return {"success": True, "data": data}


# ===========================================================================
# 二、创作者中心直连数据查询 & Chrome 插件接入
# ===========================================================================


@router.get("/overview")
async def overview(
    days: int = Query(30, ge=1, le=365),
    platform: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """官方数据中台综合概览：创作者中心作品/日报 + TikHub 商业快照 + 平台字段矩阵。"""
    try:
        store_data = get_media_store().overview(days=days, platform=platform)
        tikhub_health = get_hub().health()
        store_data["tikhub_hub"]["configured"] = bool(tikhub_health.get("configured"))
        store_data["tikhub_hub"]["platforms"] = tikhub_health.get("platforms") or []
        return {"success": True, "data": store_data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("overview", exc)


@router.get("/accounts")
async def list_creator_accounts(platform: Optional[str] = Query(None)) -> Dict[str, Any]:
    try:
        items = get_media_store().list_accounts(platform=platform)
        return {"success": True, "data": {"items": items}}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("accounts", exc)


@router.get("/daily")
async def list_creator_daily(
    days: int = Query(30, ge=1, le=365),
    platform: Optional[str] = Query(None),
    account_id: Optional[str] = Query(None),
) -> Dict[str, Any]:
    try:
        items = get_media_store().daily_series(
            days=days,
            platform=platform,
            public_account_id=account_id,
        )
        return {"success": True, "data": {"items": items, "days": days}}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("daily", exc)


@router.get("/works")
async def list_creator_works(
    platform: Optional[str] = Query(None),
    account_id: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    sort: str = Query("published_at"),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    try:
        data = get_media_store().list_works(
            platform=platform,
            public_account_id=account_id,
            q=q,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("works", exc)


@router.get("/works/{platform}/{work_id}")
async def get_creator_work_detail(platform: str, work_id: str):
    """单作品创作者中心深度诊断详情（含同平台均值基准）。"""
    try:
        detail = get_media_store().get_work_detail(platform=platform, work_id=work_id)
        if detail is None:
            return JSONResponse(status_code=404, content={"success": False, "error": f"未找到作品：{platform}/{work_id}"})
        return {"success": True, "data": detail}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("work_detail", exc)


@router.post("/crawler/run")
async def run_creator_crawler(payload: LocalCrawlerRunRequest):
    """启动本地创作者中心深度爬虫异步任务（抖音/小红书/B站/视频号）。"""
    from fastapi_app.services.creator_center_crawler import start_crawler_job  # noqa: PLC0415

    try:
        job = start_crawler_job(platform=payload.platform, account_ids=payload.account_ids)
        return {"success": True, "data": job}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("crawler_run", exc)


@router.get("/crawler/status/{job_id}")
async def creator_crawler_status(job_id: str):
    from fastapi_app.services.creator_center_crawler import get_crawler_job  # noqa: PLC0415

    job = get_crawler_job(job_id)
    if job is None:
        return JSONResponse(status_code=404, content={"success": False, "error": "爬虫任务不存在或已过期"})
    return {"success": True, "data": job}


@router.get("/export")
async def export_creator_data(
    scope: str = Query("all", pattern="^(works|daily|all)$", description="导出范围：works / daily / all"),
    format: str = Query("excel", pattern="^(csv|excel)$", description="导出格式：csv / excel"),
    platform: Optional[str] = Query(None),
    account_id: Optional[str] = Query(None),
    days: int = Query(30, ge=1, le=365),
):
    """导出官方数据中台创作者中心详细数据（含 5秒跳出/完播/CTR/均播/硬币弹幕与 30 天日报）。"""
    try:
        store = get_media_store()
        works_data = (
            store.list_works(platform=platform, public_account_id=account_id, limit=1000, offset=0)["items"]
            if scope in ("works", "all")
            else []
        )
        daily_data = (
            store.daily_series(days=days, platform=platform, public_account_id=account_id)
            if scope in ("daily", "all")
            else []
        )
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("export", exc)

    work_headers = [
        "平台", "账号名称", "官方账号ID", "作品ID", "标题", "发布时间", "发布状态", "可见性",
        "播放/阅读", "点赞", "评论", "收藏", "分享/转发", "总互动",
        "5秒跳出率(%)", "5秒完播率(%)", "2秒跳出率(%)", "完整完播率(%)",
        "平均播放时长(s)", "视频时长(s)", "封面点击率CTR(%)", "曝光量",
        "作品涨粉", "B站硬币", "B站弹幕", "作品链接", "更新时间",
    ]
    work_rows = [
        [
            w.get("platformLabel") or w.get("platform") or "",
            w.get("accountName") or "",
            w.get("publicAccountId") or "",
            w.get("workId") or "",
            (w.get("title") or "").replace("\r", " ").replace("\n", " "),
            w.get("publishedAt") or "",
            w.get("publishStatus") or "",
            w.get("visibility") or "",
            w.get("views"),
            w.get("likes"),
            w.get("comments"),
            w.get("favorites"),
            w.get("shares"),
            w.get("interactions"),
            w.get("bounceRate5s"),
            w.get("completionRate5s"),
            w.get("bounceRate2s"),
            w.get("fullPlayRate"),
            w.get("avgPlayTimeSec"),
            w.get("duration"),
            w.get("coverCtr"),
            w.get("exposureCount"),
            w.get("followCount"),
            w.get("coinCount"),
            w.get("danmakuCount"),
            w.get("workUrl") or "",
            w.get("updatedAt") or "",
        ]
        for w in works_data
    ]

    daily_headers = [
        "日期", "上报账号数", "日播放/阅读", "日点赞", "日评论", "日收藏", "日分享",
        "累计粉丝", "净增粉丝", "新增粉丝", "取关数", "主页访问", "当日发文",
        "视频号推荐", "B站日硬币", "B站日弹幕",
    ]
    daily_rows = [
        [
            d.get("statDate") or "",
            d.get("accountsReporting"),
            d.get("views"),
            d.get("likes"),
            d.get("comments"),
            d.get("favorites"),
            d.get("shares"),
            d.get("followersTotal"),
            d.get("netFollowers"),
            d.get("newFollowers"),
            d.get("unfollows"),
            d.get("profileVisits"),
            d.get("publishedCount"),
            d.get("recommendations"),
            d.get("coinCount"),
            d.get("danmakuCount"),
        ]
        for d in daily_data
    ]

    tag = f"{platform or 'all'}_{scope}"

    if format == "excel":
        try:
            import openpyxl  # noqa: PLC0415

            wb = openpyxl.Workbook()
            first_sheet = True
            if scope in ("works", "all"):
                ws = wb.active
                ws.title = "作品深度明细"
                first_sheet = False
                ws.append(work_headers)
                for row in work_rows:
                    ws.append(row)
            if scope in ("daily", "all"):
                ws_d = wb.active if first_sheet else wb.create_sheet("30天日级报表")
                ws_d.title = "30天日级报表"
                ws_d.append(daily_headers)
                for row in daily_rows:
                    ws_d.append(row)
            out = io.BytesIO()
            wb.save(out)
            out.seek(0)
            return StreamingResponse(
                out,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="prism_official_data_{tag}.xlsx"'},
            )
        except ImportError:
            format = "csv"

    # UTF-8 with BOM so Excel opens Chinese cleanly
    text_buf = io.StringIO()
    writer = csv.writer(text_buf)
    if scope == "daily":
        writer.writerow(daily_headers)
        writer.writerows(daily_rows)
    else:
        writer.writerow(work_headers)
        writer.writerows(work_rows)
    raw_bytes = ("\ufeff" + text_buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(raw_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="prism_official_data_{tag}.csv"'},
    )


@router.get("/feishu-export/status")
async def feishu_export_status() -> Dict[str, Any]:
    """查询本机飞书 Bot 的多维表格/电子表格同步能力及上次同步链接。"""
    try:
        from fastapi_app.services.feishu_table_sync import get_feishu_export_status  # noqa: PLC0415

        data = await get_feishu_export_status()
        return {"success": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("feishu_export_status", exc)


@router.post("/feishu-export")
async def feishu_export_create(payload: FeishuExportRequest):
    """使用具备表格权限的飞书 Bot，将官方数据中台明细同步至飞书多维表格或飞书电子表格。"""
    try:
        from fastapi_app.services.feishu_table_sync import (  # noqa: PLC0415
            sync_official_data_to_bitable,
            sync_official_data_to_sheet,
        )

        if payload.target == "sheet":
            data = await sync_official_data_to_sheet(
                platform=payload.platform,
                account_id=payload.account_id,
                days=payload.days,
                title=payload.title,
                bot_id=payload.bot_id,
            )
        else:
            data = await sync_official_data_to_bitable(
                platform=payload.platform,
                account_id=payload.account_id,
                days=payload.days,
                reuse_existing=payload.reuse_existing,
                title=payload.title,
                bot_id=payload.bot_id,
            )
        return {"success": True, "data": data}
    except RuntimeError as exc:
        return JSONResponse(status_code=400, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("feishu_export", exc)


@router.get("/runs")
async def list_collector_runs(
    platform: Optional[str] = Query(None),
    limit: int = Query(30, ge=1, le=200),
) -> Dict[str, Any]:
    try:
        items = get_media_store().list_runs(platform=platform, limit=limit)
        return {"success": True, "data": {"items": items}}
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("runs", exc)


@router.get("/collector/config")
async def collector_config() -> Dict[str, Any]:
    """返回当前工作区 Chrome 插件直连配置、密钥与支持平台字段清单。"""
    try:
        cfg = get_collector_config()
        cfg["extension_available"] = _collector_extension_dir() is not None
        cfg["counts"] = get_media_store().counts()
        return {"success": True, "data": cfg}
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("collector_config", exc)


@router.post("/collector/token/rotate")
async def collector_token_rotate() -> Dict[str, Any]:
    """轮换当前工作区的 Chrome 采集插件密钥。"""
    try:
        cfg = rotate_collector_key()
        cfg["extension_available"] = _collector_extension_dir() is not None
        cfg["counts"] = get_media_store().counts()
        return {"success": True, "data": cfg}
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("collector_token_rotate", exc)


class MiaodaConfigPayload(BaseModel):
    miaoda_url: str = Field(default="", description="飞书妙搭根地址，如 https://xxx.feishuapp.com/app/app_xxx")
    collector_key: str = Field(default="", description="妙搭官媒直连密钥（可带 gatewayKey::userKey）")


@router.get("/miaoda/config")
async def get_miaoda_config_route() -> Dict[str, Any]:
    """读取已配置的妙搭推送地址与（脱敏的）密钥。"""
    try:
        from fastapi_app.services.official_media_store import get_miaoda_config  # noqa: PLC0415

        return {"success": True, "data": get_miaoda_config()}
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("miaoda_config", exc)


@router.post("/miaoda/config")
async def save_miaoda_config_route(payload: MiaodaConfigPayload) -> Dict[str, Any]:
    """保存妙搭推送地址与密钥；之后推送不必再手填。"""
    try:
        from fastapi_app.services.official_media_store import save_miaoda_config  # noqa: PLC0415

        data = save_miaoda_config(miaoda_url=payload.miaoda_url, collector_key=payload.collector_key)
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return _unexpected_response("miaoda_config_save", exc)


def _handle_collector_health(
    request: Request,
    x_collector_key: Optional[str],
    authorization: Optional[str],
) -> JSONResponse:
    ok, label_or_err = verify_collector_key(
        x_collector_key,
        authorization,
        is_local_trusted=_is_local_trusted_request(request),
    )
    if not ok:
        return JSONResponse(status_code=401, content={"code": 401, "success": False, "message": label_or_err, "error": label_or_err})
    counts = get_media_store().counts()
    return JSONResponse(
        status_code=200,
        content={
            "code": 0,
            "success": True,
            "data": {
                "keyLabel": label_or_err,
                "workspaceId": settings.WORKSPACE_ID,
                "counts": counts,
            },
        },
    )


def _handle_collector_ingest(
    request: Request,
    payload: CollectorIngestRequest,
    x_collector_key: Optional[str],
    authorization: Optional[str],
) -> JSONResponse:
    ok, label_or_err = verify_collector_key(
        x_collector_key,
        authorization,
        is_local_trusted=_is_local_trusted_request(request),
    )
    if not ok:
        return JSONResponse(status_code=401, content={"code": 401, "success": False, "message": label_or_err, "error": label_or_err})
    try:
        receipt = get_media_store().ingest(
            payload.model_dump(),
            sync_to_analytics=payload.syncToAnalytics,
        )
        return JSONResponse(
            status_code=200,
            content={"code": 0, "success": True, "data": receipt},
        )
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"code": 422, "success": False, "message": str(exc), "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        logger.opt(exception=exc).error(f"collector ingest failed: {exc}")
        return JSONResponse(status_code=500, content={"code": 500, "success": False, "message": f"入库失败：{exc}", "error": f"入库失败：{exc}"})


@router.get("/collector/health")
async def collector_health(
    request: Request,
    x_collector_key: Optional[str] = Header(None, alias="X-Collector-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    return _handle_collector_health(request, x_collector_key, authorization)


@router.post("/collector/ingest")
async def collector_ingest(
    request: Request,
    payload: CollectorIngestRequest,
    x_collector_key: Optional[str] = Header(None, alias="X-Collector-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    return _handle_collector_ingest(request, payload, x_collector_key, authorization)


@router.get("/collector/extension.zip")
async def download_collector_extension():
    """动态打包下载优化版 Prism Chrome 采集插件（纯源码，无硬编码密钥）。"""
    ext_dir = _collector_extension_dir()
    if ext_dir is None:
        return JSONResponse(
            status_code=404,
            content={"success": False, "error": "未找到内置 Prism Chrome 插件目录（tools/prism-creator-collector）"},
        )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(ext_dir.rglob("*")):
            if file_path.is_file() and not file_path.name.startswith("."):
                arcname = file_path.relative_to(ext_dir).as_posix()
                if arcname == "default-config.js":
                    # 永远不把运行态工作区密钥打进可下载 zip
                    zf.writestr(arcname, "globalThis.__PRISM_COLLECTOR_DEFAULTS__ = {};\n")
                else:
                    zf.write(file_path, arcname=arcname)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="PrismCreatorCollector-v1.3.0.zip"'},
    )


# ===========================================================================
# 三、原 Chrome 插件零改动兼容入口（/openapi/brand/official-media/*）
# ===========================================================================


@openapi_compat_router.get("/health")
async def compat_health(
    request: Request,
    x_collector_key: Optional[str] = Header(None, alias="X-Collector-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    return _handle_collector_health(request, x_collector_key, authorization)


@openapi_compat_router.post("/ingest")
async def compat_ingest(
    request: Request,
    payload: CollectorIngestRequest,
    x_collector_key: Optional[str] = Header(None, alias="X-Collector-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    return _handle_collector_ingest(request, payload, x_collector_key, authorization)


# ===========================================================================
# 四、商业平台自有浏览器登录态与直采（小红书蒲公英 / 抖音星图，优先于 TikHub 备用）
# ===========================================================================


class CommercialLoginOpenRequest(BaseModel):
    platform: str = Field(..., description="xiaohongshu_pgy 或 xingtu")


class CommercialCookieSaveRequest(BaseModel):
    platform: str = Field(..., description="xiaohongshu_pgy 或 xingtu")
    cookie_text: str = Field(..., description="Cookie 请求头字符串或 Playwright storage_state JSON")


class CommercialBrowserCrawlRequest(BaseModel):
    platform: str = Field(..., description="xiaohongshu_pgy 或 xingtu")
    action: str = Field(..., description="动作 key：content_square/bloggers/blogger_detail/search_creator/creator_detail")
    params: Dict[str, Any] = Field(default_factory=dict)
    persist: bool = Field(default=True)


@router.get("/commercial/login/status")
async def commercial_login_status():
    from fastapi_app.services.commercial_browser_crawler import get_commercial_login_status

    return {"success": True, "data": get_commercial_login_status()}


@router.post("/commercial/login/open")
async def commercial_login_open(payload: CommercialLoginOpenRequest):
    from fastapi_app.services.commercial_browser_crawler import open_commercial_login

    try:
        data = await open_commercial_login(payload.platform)
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"commercial_login_open failed: {exc}")
        return JSONResponse(status_code=500, content={"success": False, "error": str(exc)})


@router.post("/commercial/qrcode/start")
async def commercial_qrcode_start(payload: CommercialLoginOpenRequest):
    from fastapi_app.services.commercial_browser_crawler import start_commercial_qrcode

    try:
        data = await start_commercial_qrcode(payload.platform)
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        logger.opt(exception=exc).warning(f"commercial_qrcode_start failed: {exc}")
        return JSONResponse(status_code=500, content={"success": False, "error": f"获取二维码失败：{exc}"})


@router.get("/commercial/qrcode/status/{session_id}")
async def commercial_qrcode_status(session_id: str):
    from fastapi_app.services.commercial_browser_crawler import poll_commercial_qrcode

    data = await poll_commercial_qrcode(session_id)
    return {"success": True, "data": data}


@router.delete("/commercial/qrcode/{session_id}")
async def commercial_qrcode_cancel(session_id: str):
    from fastapi_app.services.commercial_browser_crawler import cancel_commercial_qrcode

    data = await cancel_commercial_qrcode(session_id)
    return {"success": True, "data": data}


@router.post("/commercial/login/save")
async def commercial_login_save(payload: CommercialCookieSaveRequest):
    from fastapi_app.services.commercial_browser_crawler import save_commercial_cookies

    try:
        data = save_commercial_cookies(payload.platform, payload.cookie_text)
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"success": False, "error": str(exc)})


@router.delete("/history/{snapshot_id}")
async def delete_official_snapshot(snapshot_id: int):
    ok = get_hub().delete_snapshot(snapshot_id)
    if not ok:
        return JSONResponse(status_code=404, content={"success": False, "error": "快照不存在"})
    return {"success": True, "data": {"deleted": True, "id": snapshot_id}}


@router.get("/history-cleanup-preview")
def preview_official_snapshot_cleanup(platform: str = Query(..., min_length=1)):
    if platform not in {"douyin_juliang", "xingtu", "xiaohongshu_pgy", "bilibili_huahuo"}:
        return JSONResponse(status_code=422, content={"success": False, "error": "请指定具体商业平台"})
    return {"success": True, "data": {"total": get_hub().count_snapshots(platform)}}


@router.delete("/history-cleanup")
def confirm_official_snapshot_cleanup(
    platform: str,
    expected_count: int = Query(..., ge=1),
):
    if platform not in {"douyin_juliang", "xingtu", "xiaohongshu_pgy", "bilibili_huahuo"}:
        return JSONResponse(status_code=422, content={"success": False, "error": "请指定具体商业平台"})
    try:
        deleted = get_hub().clear_snapshots(platform=platform, expected_count=expected_count)
    except ValueError as exc:
        return JSONResponse(status_code=409, content={"success": False, "error": str(exc)})
    return {"success": True, "data": {"deleted": deleted}}


@router.delete("/history")
async def clear_official_snapshots(platform: Optional[str] = Query(None)):
    deleted = get_hub().clear_snapshots(platform=platform)
    return {"success": True, "data": {"deleted": deleted}}


class BatchDeleteIdsRequest(BaseModel):
    ids: List[int] = Field(default_factory=list)


class MiaodaExportRequest(BaseModel):
    miaoda_url: str = Field(default="", description="飞书妙搭服务端根地址；留空用服务器已配置的默认值")
    collector_key: str = Field(default="", description="妙搭采集密钥；留空用服务器已配置的默认值")
    platform: Optional[str] = Field(None)
    days: int = Field(default=30, ge=1, le=365)


@router.post("/works/batch-delete")
async def batch_delete_official_works(payload: BatchDeleteIdsRequest):
    deleted = get_media_store().delete_works(payload.ids)
    return {"success": True, "data": {"deleted": deleted}}


@router.delete("/works")
async def clear_official_works(platform: Optional[str] = Query(None)):
    deleted = get_media_store().clear_works(platform=platform)
    return {"success": True, "data": {"deleted": deleted}}


@router.delete("/runs/{run_id}")
async def delete_official_run(run_id: int):
    deleted = get_media_store().delete_runs([run_id])
    if deleted == 0:
        return JSONResponse(status_code=404, content={"success": False, "error": "采集记录不存在"})
    return {"success": True, "data": {"deleted": deleted, "id": run_id}}


@router.post("/runs/batch-delete")
async def batch_delete_official_runs(payload: BatchDeleteIdsRequest):
    deleted = get_media_store().delete_runs(payload.ids)
    return {"success": True, "data": {"deleted": deleted}}


@router.delete("/runs")
async def clear_official_runs(platform: Optional[str] = Query(None)):
    deleted = get_media_store().clear_runs(platform=platform)
    return {"success": True, "data": {"deleted": deleted}}


@router.post("/miaoda-export")
async def export_official_data_to_miaoda(payload: MiaodaExportRequest):
    """将官方数据中台全量/指定平台数据按妙搭协议推送到飞书妙搭。

    地址与密钥优先用请求里的值；留空则用服务器已写入的默认值
    （runtime-data/data/miaoda_config.json 或环境变量 PRISM_MIAODA_URL /
    PRISM_MIAODA_COLLECTOR_KEY）。这样前端不用每次弹框手填。
    """
    import httpx

    from fastapi_app.services.official_media_store import get_miaoda_config  # noqa: PLC0415

    saved = get_miaoda_config()
    base = (payload.miaoda_url or "").strip().rstrip("/") or str(saved.get("miaoda_url") or "").rstrip("/")
    if not base.startswith("http"):
        return JSONResponse(
            status_code=422,
            content={"success": False, "error": "还没有配置飞书妙搭地址；请在 设置 → 数据中台 填写一次，或设置 PRISM_MIAODA_URL"},
        )
    endpoint = base if base.endswith("/ingest") else f"{base}/openapi/brand/official-media/ingest"
    collector_key = (payload.collector_key or "").strip() or str(saved.get("collector_key") or "").strip()

    store = get_media_store()
    platforms = None if (payload.platform in (None, "", "all")) else payload.platform
    accounts = store.list_accounts(platform=platforms)

    # 全量取作品：`list_works` 单次最多 1000 条（接口分页的硬上限），
    # 所以这里按 offset 翻页把每个账号的作品取干净，不能一次传个大 limit 了事——
    # 那样只会被静默截断在 1000 条。
    PAGE_SIZE = 1000

    def _all_works(platform: str, public_account_id: str) -> List[Dict[str, Any]]:
        collected: List[Dict[str, Any]] = []
        offset = 0
        while True:
            page = store.list_works(
                platform=platform,
                public_account_id=public_account_id or None,
                limit=PAGE_SIZE,
                offset=offset,
            )
            items = page.get("items") or []
            collected.extend(items)
            total = int(page.get("total") or 0)
            offset += len(items)
            if not items or offset >= total:
                break
        return collected

    headers = {"Content-Type": "application/json"}
    if collector_key:
        # 兼容采集插件「gatewayKey::userKey」双头形式
        if "::" in collector_key:
            gateway_key, user_key = collector_key.split("::", 1)
            if gateway_key.strip():
                headers["Authorization"] = f"Bearer {gateway_key.strip()}"
            if user_key.strip():
                headers["X-Collector-Key"] = user_key.strip()
        else:
            headers["X-Collector-Key"] = collector_key

    # 妙搭协议（与 prism-creator-collector 插件一致，实测字段必须平铺在顶层）：
    #   runId / platform / publicAccountId / accountName / followersTotal / works / daily
    # 少 runId 会被 400「采集批次ID不能为空」；用 account{} 嵌套会 400「公开账号ID不能为空」；
    # 日报字段名必须是 daily，写成 dailyMetrics 会被忽略。
    # 单次请求体过大时妙搭网关会 413：按 500 条作品分片，日报只在第一批带。
    BATCH_SIZE = 500

    async def _push_works(client: "httpx.AsyncClient", plat: str, acc: Dict[str, Any],
                          works: List[Dict[str, Any]], daily_rows: List[Dict[str, Any]]) -> Optional[str]:
        chunks = [works[i:i + BATCH_SIZE] for i in range(0, len(works), BATCH_SIZE)] or [[]]
        for index, chunk in enumerate(chunks):
            body = {
                "runId": f"prism_{plat}_{index}_{uuid.uuid4().hex[:12]}",
                "platform": plat,
                "publicAccountId": str(acc.get("public_account_id") or ""),
                "accountName": str(acc.get("account_name") or ""),
                "followersTotal": acc.get("followers_total"),
                "sourcePage": acc.get("source_page") or "prism_official_hub",
                "windowLabel": acc.get("last_window_label"),
                "collectorVersion": "prism-server-1.4.0",
                "works": chunk,
                "daily": daily_rows if index == 0 else [],
                "syncToAnalytics": False,
            }
            r = await client.post(endpoint, headers=headers, json=body)
            if r.status_code >= 400:
                detail = ""
                try:
                    detail = r.text[:200]
                except Exception:  # noqa: BLE001
                    detail = ""
                return f"HTTP {r.status_code} {detail}".strip()
        return None

    pushed = 0
    works_pushed = 0
    errors: List[str] = []
    per_account: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=120.0) as client:
        for acc in accounts:
            plat = acc["platform"]
            public_id = str(acc.get("public_account_id") or "")
            # 按公开账号 ID 归属作品：同平台多账号必须各推各的，不能按名字猜。
            plat_works = _all_works(plat, public_id)
            daily_rows = store.daily_series(days=payload.days, platform=plat, public_account_id=public_id or None)
            try:
                failure = await _push_works(client, plat, acc, plat_works, daily_rows)
                if failure:
                    errors.append(f"{plat}/{acc.get('account_name')}: {failure}")
                    per_account.append({
                        "platform": plat,
                        "publicAccountId": public_id,
                        "accountName": acc.get("account_name"),
                        "works": len(plat_works),
                        "daily": len(daily_rows),
                        "ok": False,
                        "error": failure,
                    })
                else:
                    pushed += 1
                    works_pushed += len(plat_works)
                    per_account.append({
                        "platform": plat,
                        "publicAccountId": public_id,
                        "accountName": acc.get("account_name"),
                        "works": len(plat_works),
                        "daily": len(daily_rows),
                        "ok": True,
                    })
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{plat}/{acc.get('account_name')}: {exc}")
                per_account.append({
                    "platform": plat,
                    "publicAccountId": public_id,
                    "accountName": acc.get("account_name"),
                    "works": len(plat_works),
                    "daily": len(daily_rows),
                    "ok": False,
                    "error": str(exc),
                })

    if pushed == 0 and errors:
        return JSONResponse(status_code=502, content={"success": False, "error": "；".join(errors[:3])})
    return {
        "success": True,
        "data": {
            "pushed_accounts": pushed,
            "total_accounts": len(accounts),
            "pushed_works": works_pushed,
            "total_works": sum(row["works"] for row in per_account),
            "per_account": per_account,
            "errors": errors,
            "endpoint": endpoint,
        },
    }


@router.delete("/commercial/login/{platform}")
async def commercial_login_clear(platform: str):
    from fastapi_app.services.commercial_browser_crawler import clear_commercial_cookies

    try:
        data = clear_commercial_cookies(platform)
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})


@router.post("/commercial/crawl")
async def commercial_browser_crawl(payload: CommercialBrowserCrawlRequest):
    from fastapi_app.services.commercial_browser_crawler import crawl_commercial_browser

    try:
        data = await crawl_commercial_browser(
            platform=payload.platform,
            action=payload.action,
            params=payload.params,
            persist=payload.persist,
        )
        return {"success": True, "data": data}
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"success": False, "error": str(exc)})
    except RuntimeError as exc:
        return JSONResponse(status_code=502, content={"success": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        logger.opt(exception=exc).error(f"commercial_browser_crawl failed: {exc}")
        return JSONResponse(status_code=500, content={"success": False, "error": f"商业直采失败：{exc}"})
