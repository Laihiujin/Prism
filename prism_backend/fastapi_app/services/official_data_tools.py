"""官方数据中台本地 MCP / CLI 工具集（自动暴露至 Prism MCP、CLI 与 tool-catalog API）。

提供无浏览器插件依赖的纯本地 MCP / CLI 能力：
- ``official_data_crawl_creator_center``：直采抖音 / 小红书 / B站 / 视频号创作者中心深度数据
- ``official_data_summary``：查询官方数据中台总览、作品深度指标（5秒跳出/完播/CTR/均播/硬币弹幕）与近 N 天日报
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi_app.services.tool_catalog import prism_tool

_CORE_PLATFORMS = ("douyin", "xiaohongshu", "bilibili", "channels")


@prism_tool(
    name="official_data_crawl_creator_center",
    category="analytics",
    description="使用本项目已登录账号直采创作者中心深度数据（含5秒跳出/完播、2秒跳出、均播时长、CTR、硬币弹幕与30天日报），支持 douyin/xiaohongshu/bilibili/channels 或 all。",
    parameters={
        "type": "object",
        "properties": {
            "platform": {
                "type": "string",
                "enum": ["all", "douyin", "xiaohongshu", "bilibili", "channels"],
                "default": "all",
                "description": "采集平台，传 all 依次采集核心 4 平台",
            },
            "account_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "可选：限定只采指定账号 ID 列表",
            },
        },
    },
)
async def official_data_crawl_creator_center(
    platform: str = "all",
    account_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    from fastapi_app.services.creator_center_crawler import crawl_creator_platform  # noqa: PLC0415

    plat = (platform or "all").strip().lower()
    targets = list(_CORE_PLATFORMS) if plat == "all" else [plat]
    results: Dict[str, Any] = {}
    for target in targets:
        results[target] = await crawl_creator_platform(target, account_ids=account_ids)
    return {
        "success": True,
        "data": results if plat == "all" else results[targets[0]],
    }


@prism_tool(
    name="official_data_summary",
    category="analytics",
    description="只读查询当前工作区官方数据中台汇总、账号列表、作品深度明细（5秒跳出/完播/CTR/均播/硬币弹幕）及近 N 天日报。",
    parameters={
        "type": "object",
        "properties": {
            "platform": {
                "type": "string",
                "description": "可选平台筛选：douyin / xiaohongshu / bilibili / channels",
            },
            "days": {"type": "integer", "default": 30, "minimum": 1, "maximum": 365},
            "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 200},
        },
    },
)
def official_data_summary(
    platform: Optional[str] = None,
    days: int = 30,
    limit: int = 20,
) -> Dict[str, Any]:
    from fastapi_app.services.official_media_store import OfficialMediaStore  # noqa: PLC0415

    store = OfficialMediaStore()
    plat = (platform or "").strip().lower() or None
    overview = store.overview(days=int(days or 30), platform=plat)
    accounts = store.list_accounts(platform=plat)
    works = store.list_works(platform=plat, limit=int(limit or 20), offset=0)
    daily = store.daily_series(days=int(days or 30), platform=plat)
    return {
        "success": True,
        "data": {
            "overview": overview,
            "accounts": accounts,
            "works_total": works["total"],
            "works": works["items"],
            "daily_days": len(daily),
            "daily_tail": daily[-7:],
        },
    }
