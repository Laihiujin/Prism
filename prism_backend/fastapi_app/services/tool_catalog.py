"""声明式工具注册中心 —— Prism 能力暴露为 tool 的单一事实源。

新增一个「可给 agent/CLI/API 调用的能力」只需在下面 ``TOOLS`` 加一条 ``ToolSpec``，
三层暴露自动覆盖：
  1. MCP tool  (agent/mcp_server.py)  -> Prism MCP & Hermes MCP 的 tools/list + tools/call
  2. API       (api/v1/tool_catalog/router.py) -> POST /api/v1/tool-catalog/<name>
  3. CLI       (prism_cli.py)         -> prism tool list / prism tool invoke <name> ...

约定：
- ``name``：唯一小写下划线（MCP tool 名、CLI 子命令、API 路径共用）。
- ``parameters``：JSON Schema（{"type":"object","properties":...,"required":[...]}），
  会被 MCP 的 inputSchema、API 的 body 校验、CLI 的参数推导复用。
- ``handler``：实际处理逻辑。async 或 sync 均可；接收 ``**kwargs``（与 parameters 对齐），
  返回 dict。约定首层用 ``{"output": ...}`` 或 ``{"success": bool, "data": ...}``；
  抛异常会被 ``invoke`` 兜成 ``{"error": ...}``。

维护者：登记真实能力时，handler 内对重依赖（浏览器/上传器）用函数内延迟 import，
避免 tool_catalog 顶层 import 拖慢启动或触发副作用。
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# ToolSpec 定义在 tool_spec，这里 re-export：既保持
# `from fastapi_app.services.tool_catalog import ToolSpec` 可用，
# 又让 publish_tools 能在 tool_catalog 完成导入前拿到它（否则循环导入）。
from .tool_spec import ToolSpec  # noqa: F401


def prism_tool(name=None, description=None, category="", parameters=None, output_summary=""):
    """标记一个函数为「可暴露的能力」——供自动遍历扫描器发现。

    用法（写在任意被扫描目录的 .py 里）::

        from fastapi_app.services.tool_catalog import prism_tool

        @prism_tool(description="两个数相加", category="demo")
        def add(a: int, b: int = 1) -> dict:
            \"\"\"加法。\\n\\n:param a: 第一个数\\n:param b: 第二个数\\n\"\"\"
            return {"sum": a + b}

    扫描器（tool_auto_scanner）会遍历代码库，自动为每个 ``@prism_tool`` 函数生成
    ToolSpec 并注册 → 自动暴露到 MCP / API / CLI / 前端，无需手写登记。
    装饰器参数均可选；不给 name 用函数名，不给 description/parameters 会从
    docstring + 函数签名自动推导。
    """

    def deco(fn):
        fn._prism_tool = {
            "name": name or fn.__name__,
            "description": description,
            "category": category,
            "parameters": parameters,
            "output_summary": output_summary,
            "_handler": fn,
        }
        return fn

    return deco


def register_auto(spec: ToolSpec) -> Optional[ToolSpec]:
    """注册一个由自动扫描发现的工具；若与已有工具重名则跳过（手动登记优先）。"""
    if spec.name in TOOLS:
        return None
    TOOLS[spec.name] = spec
    return spec


# ---------------------------------------------------------------------------
# 内置轻量 handler（不依赖任何外部服务，便于验证三层链路与单测）
# ---------------------------------------------------------------------------

async def _echo_handler(**kwargs: Any) -> Dict[str, Any]:
    """原样返回入参，用于连通性验证。"""
    return {"output": kwargs}


def _preview_prefer(label: str, top: Any, nested: Any) -> str:
    """顶层参数和 platform_settings.douyin 同时给了不同值就拒绝，避免预览悄悄丢掉一边。"""
    primary = str(top or "").strip()
    secondary = str(nested or "").strip()
    if primary and secondary and primary != secondary:
        raise ValueError(f"douyin_preview 的 {label} 冲突：顶层与 platform_settings.douyin 不一致，已拒绝")
    return primary or secondary


def _preview_when(kwargs: Dict[str, Any]) -> tuple:
    """schedule（统一参数）或 publish_date。两者都给且时间戳不同则拒绝。空表示立即。"""
    from fastapi_app.services.publish_tools._base import parse_schedule

    schedule_raw = kwargs.get("schedule")
    scheduled = parse_schedule(schedule_raw) if str(schedule_raw or "").strip() else 0
    raw_date = kwargs.get("publish_date") or 0
    if scheduled and raw_date:
        if int(raw_date) != int(scheduled.timestamp()):
            raise ValueError("douyin_preview 的 schedule 与 publish_date 冲突，已拒绝")
    when = scheduled or raw_date or 0
    return when, ("scheduled" if when else "immediate")


async def _douyin_preview_handler(**kwargs: Any) -> Dict[str, Any]:
    """抖音预览模式：跑完上传+填表+封面+自主声明后停在发布前，绝不真正发布。"""
    from pathlib import Path

    from uploader.douyin_uploader.main_refactored import DouYinVideo
    from fastapi_app.services.publish_tools._base import pick_alias, reject_unknown_params, resolve_declaration
    from fastapi_app.services.publish_tools.douyin import douyin_covers

    reject_unknown_params(kwargs, _DOUYIN_PREVIEW_PROPS, "douyin_preview")
    file_path = kwargs.get("file_path")
    if not file_path:
        raise ValueError("file_path is required")
    if not Path(file_path).is_file():
        raise FileNotFoundError(file_path)
    covers = douyin_covers(kwargs, _DOUYIN_PREVIEW_PROPS)

    # 解包 platform_settings.douyin。顶层同名字段优先；两边都给且不同则报错。
    raw_settings = kwargs.get("platform_settings") or {}
    if not isinstance(raw_settings, dict):
        raise ValueError("douyin_preview 的 platform_settings 必须是对象")
    ps = raw_settings.get("douyin") or {}
    if not isinstance(ps, dict):
        raise ValueError("douyin_preview 的 platform_settings.douyin 必须是对象")

    explicit_declaration = _preview_prefer("declaration", kwargs.get("declaration"), ps.get("declaration"))
    declaration, declaration_info = resolve_declaration("douyin", kwargs, explicit_declaration)

    poi_name = ""
    if isinstance(ps.get("poi"), dict):
        poi_name = ps.get("poi", {}).get("name", "")
    location = _preview_prefer("location", kwargs.get("location"), poi_name)
    who_can_see = _preview_prefer("who_can_see", kwargs.get("who_can_see"), ps.get("whoCanSee") or ps.get("who_can_see"))
    save_permission = _preview_prefer("save_permission", kwargs.get("save_permission"), ps.get("savePermission") or ps.get("save_permission"))
    hotspot = _preview_prefer("hotspot", kwargs.get("hotspot"), ps.get("hotspot"))
    collection = _preview_prefer("collection", kwargs.get("collection"), ps.get("collection"))
    cover_orientation = _preview_prefer(
        "cover_orientation", kwargs.get("cover_orientation"), ps.get("coverOrientation") or ps.get("cover_orientation"),
    ) or "landscape"
    cover_file = _preview_prefer("cover_file", kwargs.get("cover_file"), ps.get("coverFile") or ps.get("cover_file"))
    desc = pick_alias(kwargs, "description", "desc")
    when, strategy = _preview_when(kwargs)
    mini = (
        {"name": kwargs.get("mini_program_name"), "type": kwargs.get("mini_program_type")}
        if kwargs.get("mini_program_name") else None
    )
    ps_mini = ps.get("miniProgram") or None
    if mini and ps_mini and mini != ps_mini:
        raise ValueError("douyin_preview 的小程序参数冲突：顶层与 platform_settings.douyin 不一致，已拒绝")

    app = DouYinVideo(
        title=kwargs.get("title") or Path(file_path).stem,
        file_path=file_path,
        tags=kwargs.get("tags") or [],
        publish_date=when,
        account_file=kwargs.get("account_file") or "cookiesFile/douyin_demo_account_.json",
        desc=desc,
        publish_strategy=strategy,
        debug=bool(kwargs.get("debug", False)),
        headless=bool(kwargs.get("headless", True)),
        preview_only=True,
        random_cover=bool(kwargs.get("random_cover", False) or ps.get("useAIRandomCover", False)),
        location=location,
        declaration=declaration,
        who_can_see=who_can_see,
        save_permission=save_permission,
        hotspot=hotspot,
        collection=collection,
        productLink=str(kwargs.get("product_link") or ""),
        productTitle=str(kwargs.get("product_title") or ""),
        miniprogramLink=str(kwargs.get("mini_program_link") or ""),
        miniprogramTitle=str(kwargs.get("mini_program_title") or ""),
        miniProgram=mini or ps_mini,
        cover_orientation=cover_orientation,
        cover_file=cover_file,
        thumbnail_landscape_path=covers["thumbnail_landscape"] or None,
        thumbnail_portrait_path=covers["thumbnail_portrait"] or None,
    )
    await app.main()
    return {
        "success": True,
        "preview_only": True,
        "published": False,
        "platform_readback": "not_performed",
        "message": "抖音预览流程结束，已停在「发布」前，未真正发布",
        "file": file_path,
        "covers": covers,
        "description": desc,
        "who_can_see": who_can_see,
        "publish_strategy": strategy,
        "declaration": declaration,
        "declaration_source": declaration_info,
    }


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------

TOOLS: Dict[str, ToolSpec] = {}


def _register(spec: ToolSpec) -> ToolSpec:
    old = TOOLS.get(spec.name)
    if old is not None:
        raise ValueError(f"duplicate tool name: {spec.name}")
    TOOLS[spec.name] = spec
    return spec


async def _hermes_desktop_handshake_handler(timeout_seconds: float = 1.5) -> Dict[str, Any]:
    from fastapi_app.agent.hermes_desktop import handshake_desktop
    return {"success": True, "data": await handshake_desktop(timeout_seconds=timeout_seconds)}


_register(ToolSpec(
    name="hermes_desktop_handshake",
    description="只读握手本机官方 Hermes Desktop，验证身份；不共享内嵌运行时、配置、会话或发布并发池。",
    parameters={"type": "object", "properties": {"timeout_seconds": {
        "type": "number", "minimum": 0.1, "maximum": 5, "default": 1.5}}, "additionalProperties": False},
    handler=_hermes_desktop_handshake_handler,
    category="agent",
    output_summary="独立运行时的桌面身份、版本、连接状态；不返回认证令牌",
))


_register(ToolSpec(
    name="echo",
    description="回显输入参数，用于验证工具链路连通性。",
    parameters={
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "任意回显内容", "default": ""},
        },
    },
    handler=_echo_handler,
    category="system",
    output_summary="返回 'message' 等入参",
))

def _douyin_unified_props() -> Dict[str, Any]:
    from fastapi_app.services.publish_tools.douyin import UNIFIED_PROPS
    return dict(UNIFIED_PROPS)


_register(ToolSpec(
    name="douyin_preview",
    description=(
        "抖音上传「预览模式」：完整跑上传+填表+封面+自主声明等步骤，但停在点「发布」前，"
        "绝不真正发布。用于安全验证发布链路，可配合 --headed 可见窗口调试。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {"type": "string", "description": "本地视频文件绝对路径"},
            "account_file": {"type": "string", "description": "抖音账号 cookie json，相对 prism_backend/ 或绝对路径", "default": "cookiesFile/douyin_demo_account_.json"},
            "title": {"type": "string", "description": "作品标题；缺省用文件名"},
            "desc": {"type": "string", "description": "作品描述", "default": ""},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "话题列表", "default": []},
            "publish_date": {"type": "integer", "description": "发布时间时间戳（0=立即）", "default": 0},
            "headless": {"type": "boolean", "description": "无头浏览器；false 则开可见窗口便于观察", "default": True},
            "debug": {"type": "boolean", "description": "debug 日志", "default": False},
            "random_cover": {"type": "boolean", "description": "随机选推荐封面", "default": False},
            "thumbnail_landscape": {"type": "string", "description": "横屏封面路径"},
            "thumbnail_portrait": {"type": "string", "description": "竖屏封面路径"},
            "cover_file": {"type": "string", "description": "指定封面文件路径"},
            "cover_orientation": {"type": "string", "description": "封面方向 landscape / portrait", "default": "landscape"},
            "description": {"type": "string", "description": "作品描述（与 desc 同义；两个都给且不同会报错）"},
            "thumbnail": {"type": "string", "description": "竖封面（旧参数，等同 cover_portrait）", "default": ""},
            "schedule": {"type": "string", "description": "定时 'YYYY-MM-DD HH:MM'。预览会按定时策略填表，仍然不会点击发布；与 publish_date 冲突会报错", "default": ""},
            "location": {"type": "string", "description": "地理位置 POI", "default": ""},
            "who_can_see": {"type": "string", "description": "谁可以看：公开/好友可见/仅自己可见", "default": ""},
            "save_permission": {"type": "string", "description": "保存权限：允许/不允许", "default": ""},
            "hotspot": {"type": "string", "description": "关联热点词", "default": ""},
            "collection": {"type": "string", "description": "合集名", "default": ""},
            "product_link": {"type": "string", "description": "商品链接", "default": ""},
            "product_title": {"type": "string", "description": "商品短标题", "default": ""},
            "mini_program_link": {"type": "string", "description": "小程序链接", "default": ""},
            "mini_program_title": {"type": "string", "description": "小程序标题", "default": ""},
            "mini_program_name": {"type": "string", "description": "挂载小程序/对象名", "default": ""},
            "mini_program_type": {"type": "string", "description": "挂载对象类型", "default": ""},
            "platform_settings": {"type": "object", "description": "可选。douyin 子对象里的 whoCanSee 等与顶层同名字段冲突时会报错，不会静默丢掉一边"},
            **_douyin_unified_props(),
        },
        "required": ["file_path"],
    },
    handler=_douyin_preview_handler,
    category="douyin",
    output_summary="跑完预览流程，停在发布前返回（不真正发布）",
))


async def _generate_ai_metadata_handler(**kwargs: Any) -> Dict[str, Any]:
    """AI 生成标题+话题并按平台落地（网感规则 + 平台字数/话题上限 + 可选语言）。"""
    from fastapi_app.db.session import main_db_pool
    from ai_service.metadata_generation_service import generate_metadata_for_files

    file_ids = kwargs.get("file_ids") or []
    if not file_ids:
        raise ValueError("file_ids is required")

    with main_db_pool.get_connection() as conn:
        summary = await generate_metadata_for_files(
            db=conn,
            file_ids=file_ids,
            force_regenerate=bool(kwargs.get("force_regenerate", False)),
            platform=kwargs.get("platform"),
            language=kwargs.get("language"),
            group_count=kwargs.get("group_count", 1),
            tags_only_groups=bool(kwargs.get("tags_only_groups", False)),
        )
    return {"success": True, "data": summary}


_register(ToolSpec(
    name="generate_ai_metadata",
    description=(
        "AI 生成视频标题+标签并写入素材，支持平台网感文案规则与中英双语。\n"
        "传 platform=douyin/xiaohongshu/kuaishou/bilibili/video_account/tiktok 时启用对应平台规则；"
        "language=zh/en/bilingual 控制输出语言（TikTok 默认 bilingual）。\n"
        "group_count>1 时为每个视频生成多组差异化标题+话题（写入 ai_tag_groups，第1组回填 ai_title/ai_tags）；"
        "tags_only_groups=True 时各组只换话题、标题复用第1组。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_ids": {"type": "array", "items": {"type": "integer"}, "description": "视频文件ID列表"},
            "force_regenerate": {"type": "boolean", "description": "是否强制重新生成（即使已有AI内容）", "default": False},
            "platform": {"type": "string", "description": "目标平台 douyin/xiaohongshu/kuaishou/bilibili/video_account/tiktok；为空则通用生成", "default": ""},
            "language": {"type": "string", "description": "输出语言 zh/en/bilingual；TikTok 默认 bilingual（中英双语）", "default": ""},
            "group_count": {"type": "integer", "description": "为每个视频生成几组差异化标题+话题（1-5，1=旧行为）", "default": 1},
            "tags_only_groups": {"type": "boolean", "description": "True 时每组只换话题、标题复用第1组", "default": False},
        },
        "required": ["file_ids"],
    },
    handler=_generate_ai_metadata_handler,
    category="title_topic",
    output_summary="返回每条素材的 ai_title / ai_tags / ai_tag_groups（按平台落地）",
))


# ---------------------------------------------------------------------------
# CMS 访问状态（只读；密码和会话不会通过工具目录返回）
# ---------------------------------------------------------------------------

def _cms_access_status_handler() -> Dict[str, Any]:
    import json
    import os
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    directory = Path(os.environ.get('PRISM_RUNTIME_DATA_DIR', root / 'runtime-data')) / 'cms'
    def read(name):
        try:
            return json.loads((directory / name).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
    config = read('config.json')
    public = read('public.json')
    return {'success': True, 'data': {
        'mode': 'production' if os.environ.get('PRISM_RUNTIME_MODE') == 'production' else 'development',
        'password_configured': bool(read('auth.json').get('hash')),
        'public_enabled': bool(config.get('publicEnabled')),
        'security_reminder': config.get('securityReminder', True),
        'public_url': public.get('url') if config.get('publicEnabled') else None,
        'local_url': f"http://127.0.0.1:{os.environ.get('PRISM_CMS_PORT', '8441')}/cms",
    }}


_register(ToolSpec(
    name='cms_access_status', description='只读查询 CMS 的公网连接、密码配置状态和生产/开发模式，不返回密码或会话。',
    category='system', parameters={'type': 'object', 'properties': {}, 'additionalProperties': False},
    handler=_cms_access_status_handler,
))


async def _open_creator_publish_page_handler(account_id: str) -> Dict[str, Any]:
    from .creator_publish_targets import open_creator_publish_page
    return await open_creator_publish_page(account_id)


_register(ToolSpec(
    name="open_creator_publish_page",
    description="用所选抖音/B站账号已有登录态打开原生投稿模块，商业化选项由平台账号权限决定；不上传、不保存草稿、不提交作品。",
    category="publish",
    parameters={"type": "object", "properties": {"account_id": {"type": "string", "minLength": 1, "description": "已保存的抖音或B站账号ID"}}, "required": ["account_id"], "additionalProperties": False},
    handler=_open_creator_publish_page_handler,
))


# ---------------------------------------------------------------------------
# 访问与调用
# ---------------------------------------------------------------------------

def _sentiment_trash_summary_handler() -> Dict[str, Any]:
    from .sentiment_hub import SentimentHub

    return {"success": True, "data": {"trashed": SentimentHub().list_items(status="trashed", page_size=1)["total"]}}


_register(ToolSpec(
    name="sentiment_trash_summary",
    description="只读查看当前工作区舆情回收站记录总数；删除和恢复由人在舆情页面确认。",
    category="sentiment",
    parameters={"type": "object", "properties": {}},
    handler=_sentiment_trash_summary_handler,
))


def _sentiment_watch_summary_handler() -> Dict[str, Any]:
    from .sentiment_hub import SentimentHub

    keys = ("name", "watch_enabled", "watch_interval", "watch_next_at", "watch_last_status", "item_count")
    return {"success": True, "data": {"topics": [
        {key: topic.get(key) for key in keys} for topic in SentimentHub().list_topics()
    ]}}


_register(ToolSpec(
    name="sentiment_watch_summary",
    description="只读查看当前工作区各舆情主题的持续巡检状态、下一轮时间和入库帖数。",
    category="sentiment",
    parameters={"type": "object", "properties": {}},
    handler=_sentiment_watch_summary_handler,
))


def _sentiment_normalize_links_handler(text: str) -> Dict[str, Any]:
    from .sentiment_utilities import normalize_share_links

    return {"success": True, "data": {"items": normalize_share_links(text)}}


def _sentiment_keyword_suggestions_handler(seed: str) -> Dict[str, Any]:
    from .sentiment_utilities import expand_monitoring_keywords

    return {"success": True, "data": {"items": expand_monitoring_keywords(seed)}}


async def _sentiment_collect_handler(keyword: str, platforms: Optional[List[str]] = None,
                                     max_items_per_pair: Optional[int] = None) -> Dict[str, Any]:
    from .sentiment_hub import SentimentHub

    data = await SentimentHub().crawl(keyword=keyword, platforms=platforms,
                                     max_items_per_pair=max_items_per_pair, source_mode="browser_only")
    return {"success": True, "data": data}


_register(ToolSpec(
    name="sentiment_collect",
    description="按关键词执行一轮舆情直采并保存到当前工作区。不走付费备用、不删除数据。可选每词每平台的去重入库上限。",
    category="sentiment",
    parameters={"type": "object", "properties": {
        "keyword": {"type": "string", "minLength": 1},
        "platforms": {"type": "array", "items": {"type": "string",
                      "enum": ["douyin", "xiaohongshu", "bilibili", "kuaishou"]}},
        "max_items_per_pair": {"type": "integer", "minimum": 1},
    }, "required": ["keyword"], "additionalProperties": False},
    handler=_sentiment_collect_handler,
))


_register(ToolSpec(
    name="sentiment_normalize_links",
    description="识别公开作品与商业后台链接；只做本地标准化，不展开短链或访问网页。",
    category="sentiment",
    parameters={"type": "object", "properties": {"text": {"type": "string", "maxLength": 6000}}, "required": ["text"]},
    handler=_sentiment_normalize_links_handler,
))

_register(ToolSpec(
    name="sentiment_keyword_suggestions",
    description="根据品牌或型号生成口碑、售后、购买规则词，不访问平台或启动采集。",
    category="sentiment",
    parameters={"type": "object", "properties": {"seed": {"type": "string", "maxLength": 80}}, "required": ["seed"]},
    handler=_sentiment_keyword_suggestions_handler,
))


def get(name: str) -> Optional[ToolSpec]:
    return TOOLS.get(name)


def all_tools() -> List[ToolSpec]:
    return list(TOOLS.values())


async def invoke(name: str, /, **kwargs: Any) -> Dict[str, Any]:
    """统一调用入口：按需适配 async/sync handler，异常兜底为 {'error': ...}。"""
    spec = TOOLS.get(name)
    if spec is None:
        return {"error": f"unknown tool: {name}"}
    try:
        if inspect.iscoroutinefunction(spec.handler):
            result = await spec.handler(**kwargs)
        else:
            # Synchronous filesystem/SDK handlers must not serialize the API
            # event loop; this does not consume a publishing/AsyncTaskPool slot.
            result = await asyncio.to_thread(spec.handler, **kwargs)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, dict):
            return result
        return {"output": result}
    except Exception as exc:  # noqa: BLE001 - 工具失败的统一呈现
        return {"error": f"{type(exc).__name__}: {exc}"}


# 便捷：python -m fastapi_app.services.tool_catalog 可打印工具清单（自检用）
def _main() -> None:
    import json

    print(json.dumps([{"name": t.name, "category": t.category, "description": t.description} for t in all_tools()], ensure_ascii=False, indent=2))


# —— 自动遍历：扫描代码库里的 @prism_tool 函数并注册（手动登记优先）——
from .tool_auto_scanner import register_auto_tools  # noqa: E402

register_auto_tools()

# —— 每平台发布/登录/校验工具（每平台独立模块，自动暴露到 MCP + API + CLI）——
# 覆盖 8 个平台：publish_video_to_<p> / publish_note_to_<p> / login_to_<p> /
# check_account_<p>。每个平台一个模块（publish_tools/<platform>.py），改单平台
# 不影响其他平台。注册时跳过已存在同名（手动/自动登记优先）。
from .publish_tools import build_publish_tool_specs  # noqa: E402

for _publish_spec in build_publish_tool_specs():
    if _publish_spec.name not in TOOLS:
        TOOLS[_publish_spec.name] = _publish_spec


# ---------------------------------------------------------------------------
# 跨平台查询/发布工具（经后端 HTTP，供 AI 工具一并发现）
# 覆盖：list_accounts / list_history / publish_video / publish_article
# ---------------------------------------------------------------------------

async def _list_accounts_handler(count: int = 100, platform: Optional[str] = None, status: str = "active") -> Dict[str, Any]:
    from fastapi_app.services.platform_api import fetch_accounts
    return await fetch_accounts(count=count, platform=platform, status=status)


async def _list_history_handler(
    platform: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = 100,
) -> Dict[str, Any]:
    from fastapi_app.services.platform_api import fetch_history
    return await fetch_history(platform=platform, status=status, limit=limit)


async def _publish_video_handler(
    file_ids: List[int],
    accounts: List[str],
    title: str = "",
    platform: Optional[int] = None,
    description: Optional[str] = None,
    topics: Optional[List[str]] = None,
    scheduled_time: Optional[str] = None,
    platform_material_presets: Optional[Dict[str, str]] = None,
    platform_settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from fastapi_app.services.platform_api import publish_batch
    return await publish_batch(
        file_ids=file_ids,
        accounts=accounts,
        title=title,
        platform=platform,
        description=description,
        topics=topics,
        scheduled_time=scheduled_time,
        platform_material_presets=platform_material_presets,
        platform_settings=platform_settings,
    )


def _material_presets_store():
    # 必须返回 FileService：_read_cover_library 在发现 AI 封面时会调用 service._cover_rel_path。
    # 原先用 SimpleNamespace 只有 covers_dir，素材 1 这类有 AI 封面的条目会直接崩溃。
    from fastapi_app.api.v1.files.services import FileService

    return FileService()


async def _save_material_preset_handler(
    file_id: int,
    preset_id: str,
    preset_name: str,
    platform: str = "all",
    title: str = "",
    description: str = "",
    tags: Optional[List[str]] = None,
    cover_image: str = "",
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from fastapi_app.api.v1.files.router import COVER_PLATFORMS, _read_cover_library, _write_cover_library

    if platform not in COVER_PLATFORMS or not preset_id or len(preset_id) > 80:
        raise ValueError(f"预设参数无效；platform 可选：{sorted(COVER_PLATFORMS)}")
    store = _material_presets_store()
    store.covers_dir.mkdir(parents=True, exist_ok=True)
    library = _read_cover_library(store, file_id)
    library.setdefault("presets", {})[preset_id] = {
        "name": preset_name,
        "platform": platform,
        "data": {
            "form": {"title": title, "description": description, "tags": tags or [], "cover_image": cover_image},
            "settings": settings or {},
        },
    }
    _write_cover_library(store, file_id, library)
    return {"success": True, "file_id": file_id, "preset_id": preset_id, "platform": platform}


async def _list_material_presets_handler(file_id: int) -> Dict[str, Any]:
    from fastapi_app.api.v1.files.router import _read_cover_library

    return {"file_id": file_id, "presets": _read_cover_library(_material_presets_store(), file_id).get("presets", {})}


async def _save_note_preset_handler(
    preset_id: str,
    preset_name: str,
    platform: str = "all",
    title: str = "",
    note: str = "",
    tags: Optional[List[str]] = None,
    images: Optional[List[str]] = None,
    image_file_ids: Optional[List[int]] = None,
    declaration: str = "",
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from fastapi_app.services.note_presets import save_note_preset

    return save_note_preset(
        preset_id=preset_id,
        preset_name=preset_name,
        platform=platform,
        title=title,
        note=note,
        tags=tags,
        images=images,
        image_file_ids=image_file_ids,
        declaration=declaration,
        settings_data=settings,
    )


async def _list_note_presets_handler(platform: Optional[str] = None) -> Dict[str, Any]:
    from fastapi_app.services.note_presets import list_note_presets

    return list_note_presets(platform=platform)


async def _delete_note_preset_handler(preset_id: str) -> Dict[str, Any]:
    from fastapi_app.services.note_presets import delete_note_preset

    return delete_note_preset(preset_id)


async def _publish_article_handler(
    file_ids: List[int],
    accounts: List[str],
    title: str,
    content: str,
    platform: Optional[int] = None,
    scheduled_time: Optional[str] = None,
) -> Dict[str, Any]:
    from fastapi_app.services.platform_api import publish_batch
    return await publish_batch(
        file_ids=file_ids,
        accounts=accounts,
        title=title,
        platform=platform,
        description=content,
        scheduled_time=scheduled_time,
    )


def build_platform_api_tool_specs() -> List[ToolSpec]:
    """跨平台查询/发布能力（与 MCP 服务 mcp_server.py 同构）。"""
    return [
        ToolSpec(
            name="list_accounts",
            description=(
                "列出平台账号（account_id / 名称 / 平台 / 状态）。"
                "platform 可选 douyin、kuaishou、bilibili、xiaohongshu、channels、baijiahao、tiktok、youtube。"
                "status 默认 active，只返回 valid；inactive 表示 expired；all 不过滤。"
            ),
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "count": {"type": "integer", "default": 100, "description": "最多返回条数（默认 100，最大 1000）"},
                    "platform": {
                        "type": "string",
                        "description": "筛选平台（可选）：douyin, kuaishou, bilibili, xiaohongshu, channels, baijiahao, tiktok, youtube",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["active", "inactive", "all"],
                        "description": "筛选状态。active=valid（默认），inactive=expired，all=不过滤",
                        "default": "active",
                    },
                },
            },
            handler=_list_accounts_handler,
        ),
        ToolSpec(
            name="list_history",
            description="查询发布历史记录，可按平台/状态筛选。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "platform": {"type": "integer", "description": "平台代码（1 小红书/2 视频号/3 抖音/4 快手/5 B站/6 TikTok/7 YouTube/8 百家号）"},
                    "status": {"type": "string", "description": "状态过滤（success/failed/running/pending/cancelled/scheduled）"},
                    "limit": {"type": "integer", "default": 100, "description": "返回条数上限（默认 100，最大 500）"},
                },
            },
            handler=_list_history_handler,
        ),
        ToolSpec(
            name="publish_video",
            description="把素材批量发布到账号（视频/图文均可，平台为空则按账号分组）。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "file_ids": {"type": "array", "items": {"type": "integer"}, "description": "素材文件 id 列表（至少 1 个）"},
                    "accounts": {"type": "array", "items": {"type": "string"}, "description": "目标账号 id 列表"},
                    "title": {"type": "string", "description": "统一标题"},
                    "platform": {"type": "integer", "description": "平台代码（可选）"},
                    "description": {"type": "string", "description": "统一描述"},
                    "topics": {"type": "array", "items": {"type": "string"}, "description": "话题标签列表"},
                    "scheduled_time": {"type": "string", "description": "定时发布时间 YYYY-MM-DD HH:MM（可选）"},
                    "platform_settings": {"type": "object", "description": "每平台发布配置（封面、声明、分区等）；此工具会真正发布"},
                    "platform_material_presets": {"type": "object", "description": "素材级预设，按平台选择 preset id"},
                },
                "required": ["file_ids", "accounts", "title"],
            },
            handler=_publish_video_handler,
        ),
        ToolSpec(
            name="save_material_preset",
            description="新建或更新素材的平台预设：文案、话题、封面和该平台的发布配置（settings，字段同 platform_settings.<平台>）。只保存，不发布。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "file_id": {"type": "integer", "description": "素材文件 ID"},
                    "preset_id": {"type": "string", "description": "预设 ID（最多 80 字符），同 ID 覆盖"},
                    "preset_name": {"type": "string", "description": "预设名称"},
                    "platform": {"type": "string", "description": "douyin / bilibili / wechat（视频号）等，all 为全平台", "default": "all"},
                    "title": {"type": "string", "description": "标题"},
                    "description": {"type": "string", "description": "简介"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "话题"},
                    "cover_image": {"type": "string", "description": "封面路径"},
                    "settings": {"type": "object", "description": "发布配置，如 {\"is_only_self\": 1} 或 {\"whoCanSee\": \"仅自己可见\"}"},
                },
                "required": ["file_id", "preset_id", "preset_name"],
            },
            handler=_save_material_preset_handler,
        ),
        ToolSpec(
            name="list_material_presets",
            description="列出某素材已保存的平台预设。",
            category="publish",
            parameters={"type": "object", "properties": {"file_id": {"type": "integer", "description": "素材文件 ID"}}, "required": ["file_id"]},
            handler=_list_material_presets_handler,
        ),
        ToolSpec(
            name="save_note_preset",
            description="保存或更新各平台图文发布预设（支持多图顺序、标题、正文、话题、自主声明及平台专属配置，不触发发布）。可配合 preview_note_* / save_draft_note_to_* 使用。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "preset_id": {"type": "string", "description": "预设 ID（最多 80 字符），同 ID 覆盖"},
                    "preset_name": {"type": "string", "description": "预设名称"},
                    "platform": {"type": "string", "description": "douyin / xiaohongshu / kuaishou / bilibili / wechat_mp / all", "default": "all"},
                    "title": {"type": "string", "description": "图文标题"},
                    "note": {"type": "string", "description": "图文正文"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "话题列表"},
                    "images": {"type": "array", "items": {"type": "string"}, "description": "有序图片路径列表"},
                    "image_file_ids": {"type": "array", "items": {"type": "integer"}, "description": "有序图片素材 ID 列表"},
                    "declaration": {"type": "string", "description": "内容自主声明（如 AI生成 等）"},
                    "settings": {"type": "object", "description": "平台专属配置（如 bgm / location / collection / who_can_see / save_permission / hotspot）"},
                },
                "required": ["preset_id", "preset_name"],
            },
            handler=_save_note_preset_handler,
        ),
        ToolSpec(
            name="list_note_presets",
            description="列出已保存的各平台图文发布预设（可按 platform 筛选 douyin/xiaohongshu/kuaishou/bilibili/wechat_mp/all）。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "description": "可选：douyin / xiaohongshu / kuaishou / bilibili / wechat_mp / all"},
                },
            },
            handler=_list_note_presets_handler,
        ),
        ToolSpec(
            name="delete_note_preset",
            description="删除指定的图文发布预设（按 preset_id）。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "preset_id": {"type": "string", "description": "要删除的图文预设 ID"},
                },
                "required": ["preset_id"],
            },
            handler=_delete_note_preset_handler,
        ),
        ToolSpec(
            name="publish_article",
            description="把图文/素材作为内容发布（Prism 以文件为内容载体，content 写入描述）。",
            category="publish",
            parameters={
                "type": "object",
                "properties": {
                    "file_ids": {"type": "array", "items": {"type": "integer"}, "description": "素材文件 id 列表（图文用图片 id）"},
                    "accounts": {"type": "array", "items": {"type": "string"}, "description": "目标账号 id 列表"},
                    "title": {"type": "string", "description": "标题"},
                    "content": {"type": "string", "description": "正文/描述"},
                    "platform": {"type": "integer", "description": "平台代码（可选）"},
                    "scheduled_time": {"type": "string", "description": "定时发布时间 YYYY-MM-DD HH:MM（可选）"},
                },
                "required": ["file_ids", "accounts", "title", "content"],
            },
            handler=_publish_article_handler,
        ),
    ]


for _host_spec in build_platform_api_tool_specs():
    if _host_spec.name not in TOOLS:
        TOOLS[_host_spec.name] = _host_spec


from .agent_workflow_tools import build_workflow_tool_specs

for _workflow_spec in build_workflow_tool_specs():
    if _workflow_spec.name not in TOOLS:
        TOOLS[_workflow_spec.name] = _workflow_spec

def _dtk_routing_status_handler():
    from douyin_tiktok_api.routing import routing_status
    return routing_status()


def _dtk_set_api_mode_handler(api: str, mode: str):
    from douyin_tiktok_api.routing import set_api_mode
    return set_api_mode(api, mode)


_register(ToolSpec(
    name="dtk_routing_status", category="system",
    description="Read per-API V4/V5 rollout policy and whether V5 credentials are configured; never returns credentials.",
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
    handler=_dtk_routing_status_handler,
))
_register(ToolSpec(
    name="dtk_set_api_mode", category="system",
    description="Switch one read API: auto prefers V5 with transient V4 fallback; v4 pins rollback; v5 is strict. Other APIs are unchanged.",
    parameters={"type": "object", "properties": {"api": {"type": "string", "enum": ["douyin.video_detail", "tiktok.video_detail", "bilibili.video_detail"]}, "mode": {"type": "string", "enum": ["auto", "v4", "v5"]}}, "required": ["api", "mode"], "additionalProperties": False},
    handler=_dtk_set_api_mode_handler,
))


async def _account_browser_engine_handler(account_id: str, engine: Optional[str] = None):
    from fastapi_app.services.browser_engine import account_browser_engine
    return await account_browser_engine(account_id, engine)


_register(ToolSpec(
    name="account_browser_engine", category="accounts",
    description=(
        "Read or switch one account's browser engine. local = this machine's browser; "
        "patchright = Persona profile on Chromium; camoufox = Persona profile on Firefox with a "
        "fingerprint pinned to the account. Omit engine to read. Other accounts are unchanged."
    ),
    parameters={"type": "object", "properties": {
        "account_id": {"type": "string"},
        "engine": {"type": "string", "enum": ["local", "patchright", "camoufox"]},
    }, "required": ["account_id"], "additionalProperties": False},
    handler=_account_browser_engine_handler,
))


# ---------------------------------------------------------------------------
# 数据回收 / 官方数据中台（WS3：微博、公众号、巨量/星图/蒲公英/花火）
# handler 内延迟 import 重依赖：顶层只允许标准库 import。
# ---------------------------------------------------------------------------

async def _weibo_collect_handler(**kwargs: Any) -> Dict[str, Any]:
    """回收微博账号数据（TikHub Weibo Web V2）。"""
    from myUtils.video_collector import collector

    platform = str(kwargs.get("platform") or "weibo").strip().lower() or "weibo"
    if platform != "weibo":
        return {"success": False, "error": f"weibo_collect 仅支持 platform=weibo，收到：{platform}"}
    account_ids = kwargs.get("account_ids") or None
    return await collector.collect_all_accounts(platform_filter="weibo", account_ids=account_ids)


async def _wechat_mp_collect_handler(**kwargs: Any) -> Dict[str, Any]:
    """回收微信公众号文章数据（profile + 文章列表 + 逐篇 stats）。"""
    from myUtils.video_collector import collector

    username = str(kwargs.get("username") or "").strip()
    if not username:
        return {"success": False, "error": "username 不能为空（公众号 gh_… / 微信号 / 文章链接）"}
    max_articles = kwargs.get("max_articles")
    if max_articles is None:
        return await collector.collect_wechat_mp_articles(username)
    return await collector.collect_wechat_mp_articles(username, max_articles=int(max_articles))


async def _official_data_query_handler(**kwargs: Any) -> Dict[str, Any]:
    """查询官方数据（巨量/星图/蒲公英/花火），默认回收快照。"""
    from fastapi_app.services.official_data_hub import OfficialDataError, OfficialDataHub

    try:
        data = await OfficialDataHub().query(
            platform=str(kwargs.get("platform") or ""),
            action=str(kwargs.get("action") or ""),
            params=kwargs.get("params") or {},
            persist=bool(kwargs.get("persist", True)),
        )
    except OfficialDataError as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "data": data}


async def _official_data_history_handler(**kwargs: Any) -> Dict[str, Any]:
    """查询官方数据回收快照历史。"""
    from fastapi_app.services.official_data_hub import OfficialDataError, OfficialDataHub

    try:
        data = OfficialDataHub().history(
            platform=kwargs.get("platform") or None,
            limit=int(kwargs.get("limit") or 50),
        )
    except OfficialDataError as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "data": data}


_OFFICIAL_PLATFORM_KEYS = ["douyin_juliang", "xingtu", "xiaohongshu_pgy", "bilibili_huahuo"]

_register(ToolSpec(
    name="weibo_collect",
    description=(
        "回收微博账号数据（TikHub 微博 Web V2：用户信息/微博列表/视频列表），可选指定账号。"
        "微博账号需先在账号页完成浏览器登录并补填 uid（user_id）。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "account_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "要回收的微博账号 ID 列表；为空则回收全部微博账号",
            },
            "platform": {"type": "string", "default": "weibo", "description": "平台过滤，固定 weibo"},
        },
        "additionalProperties": False,
    },
    handler=_weibo_collect_handler,
    category="data",
    output_summary="返回 {success, data:{total, success, failed, errors, details}}",
))

_register(ToolSpec(
    name="wechat_mp_collect",
    description=(
        "回收微信公众号数据：先取公众号资料与文章列表，再逐篇取阅读/点赞/在看/分享/收藏等 stats，"
        "写入视频数据（platform=wechat_mp）并记录来源。username 支持 gh_…、gh_…@app、微信号或文章链接。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "username": {
                "type": "string",
                "minLength": 1,
                "description": "公众号 username（gh_… / gh_…@app / 微信号 / 文章 URL）",
            },
            "max_articles": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "default": 20,
                "description": "最多回收多少篇文章（每篇 1 次 stats 计费，默认 20）",
            },
        },
        "required": ["username"],
        "additionalProperties": False,
    },
    handler=_wechat_mp_collect_handler,
    category="data",
    output_summary="返回 {success, count, profile, articles, errors}",
))

_register(ToolSpec(
    name="official_data_query",
    description=(
        "查询官方数据中台（抖音巨量【巨量算数】/星图/小红书蒲公英/B站花火）的指定端点，归一化返回 items，"
        "默认 persist=true 把原始快照写入回收记录；无 TikHub Key 时返回中文错误。"
        "注意 TikHub 按 HTTP 200 计费（空结果也计费），每次查询会计费。"
        "platform/action 取值见 GET /api/v1/official-data/catalog。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "platform": {
                "type": "string",
                "enum": _OFFICIAL_PLATFORM_KEYS,
                "description": "平台 key",
            },
            "action": {
                "type": "string",
                "description": "动作 key（如 hot_words / search_creator / bloggers / popular_up_list）",
            },
            "params": {
                "type": "object",
                "description": "官方接口参数（按官方参数名原样透传，如 {keyword_list, start_date, end_date}）",
                "default": {},
            },
            "persist": {
                "type": "boolean",
                "default": True,
                "description": "是否持久化本次回收快照（默认 true）",
            },
        },
        "required": ["platform", "action"],
        "additionalProperties": False,
    },
    handler=_official_data_query_handler,
    category="official_data",
    output_summary="返回 {success, data:{platform, action, items, count, raw, snapshot_id, persisted, elapsed_ms}}",
))

_register(ToolSpec(
    name="official_data_history",
    description="查询官方数据中台的回收快照历史（可按平台过滤，按时间倒序）。",
    parameters={
        "type": "object",
        "properties": {
            "platform": {
                "type": "string",
                "enum": _OFFICIAL_PLATFORM_KEYS,
                "description": "平台 key；不传则返回全部平台",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "default": 50,
                "description": "返回条数上限（默认 50）",
            },
        },
        "additionalProperties": False,
    },
    handler=_official_data_history_handler,
    category="official_data",
    output_summary="返回 {success, data:{items:[{id,platform,action,params_summary,item_count,created_at}]}}",
))


# ---------------------------------------------------------------------------
# 封面素材 -> 视频封面（只读候选列表 + 挂载写操作）
# 实现唯一来源是 api/v1/files/router.py 的两个路由函数；这里只做适配，
# 不复制任何业务逻辑。两种执行方式：
#   1. MCP tools/call、prism_cli.py tool invoke、独立进程 —— 直接 import
#      路由模块，在本进程内复用路由函数（不依赖后端在线）。
#   2. 后端 API 进程内的工具目录接口 POST /api/v1/tool-catalog/<name> ——
#      再跑一遍路由函数会二次占用连接池和封面库锁，所以按"调用来自
#      api/v1/tool_catalog/router.py"判定，改走本机 HTTP 调同一路由。
# 数据库连接只在调用期间临时取用，不跨 await 持有连接。
# ---------------------------------------------------------------------------

async def _cover_material_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """把 file_id 从 MCP 的字符串标准化为 int，并拒绝明显非法的入参。"""
    raw = kwargs.get("file_id")
    try:
        file_id = int(raw)
    except (TypeError, ValueError):
        raise ValueError("file_id 必须是正整数")
    if file_id < 1:
        raise ValueError("file_id 必须是正整数")
    return {"file_id": file_id}


def _called_from_tool_catalog_api() -> bool:
    """True 表示这次调用来自后端进程内的工具目录接口（需要改走 HTTP）。"""
    import sys

    frame = sys._getframe(1)
    while frame is not None:
        filename = str(frame.f_code.co_filename).replace("\\", "/")
        if filename.endswith("api/v1/tool_catalog/router.py"):
            return True
        frame = frame.f_back
    return False


def _call_route_via_http(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """在后端进程内调用自身 HTTP 接口，避免复用连接池与封面库锁。"""
    import httpx

    from fastapi_app.core.runtime import get_backend_url

    url = str(get_backend_url()).rstrip("/") + path
    with httpx.Client(timeout=120) as client:
        response = client.request(method, url, json=body) if body is not None else client.request(method, url)
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not response.is_success:
        detail = payload.get("detail") if isinstance(payload, dict) else None
        raise RuntimeError(detail or f"HTTP {response.status_code}")
    return payload


async def _list_cover_materials_handler(**kwargs: Any) -> Dict[str, Any]:
    """只读：列出可挂成该视频封面的图片素材（封面素材 / 普通图片素材）。"""
    args = await _cover_material_kwargs(kwargs)
    source = str(kwargs.get("source") or "all").strip().lower() or "all"
    if source not in ("cover", "image", "all"):
        raise ValueError("source 只支持 cover / image / all")
    path = f"/api/v1/files/{args['file_id']}/covers/available-materials?source={source}"

    if _called_from_tool_catalog_api():
        payload = await asyncio.to_thread(_call_route_via_http, "GET", path)
        return {"success": True, **(payload.get("data") or {})}

    from fastapi_app.api.v1.files.router import get_db, get_file_service, list_available_cover_materials
    from fastapi_app.db.session import main_db_pool

    with main_db_pool.get_connection() as db:
        return await list_available_cover_materials(
            file_id=args["file_id"], source=source, db=db, service=get_file_service(),
        )


async def _attach_cover_material_handler(**kwargs: Any) -> Dict[str, Any]:
    """写：把一张图片素材复制进该视频的封面库并写成主封面（复用路由实现）。"""
    args = await _cover_material_kwargs(kwargs)
    raw_cover = kwargs.get("cover_file_id")
    try:
        cover_file_id = int(raw_cover)
    except (TypeError, ValueError):
        raise ValueError("cover_file_id 必须是正整数")
    if cover_file_id < 1:
        raise ValueError("cover_file_id 必须是正整数")
    if cover_file_id == args["file_id"]:
        raise ValueError("cover_file_id 不能等于 file_id")

    path = f"/api/v1/files/{args['file_id']}/covers/attach-material"
    if _called_from_tool_catalog_api():
        payload = await asyncio.to_thread(_call_route_via_http, "POST", path, {"cover_file_id": cover_file_id})
        return {"success": True, "data": payload.get("data"), "cover_image": payload.get("cover_image")}

    from fastapi_app.api.v1.files.router import AttachMaterialCover, attach_material_cover, get_db, get_file_service
    from fastapi_app.db.session import main_db_pool

    with main_db_pool.get_connection() as db:
        result = await attach_material_cover(
            file_id=args["file_id"],
            request=AttachMaterialCover(cover_file_id=cover_file_id),
            db=db,
            service=get_file_service(),
        )
    return {"success": True, "data": result.get("data"), "cover_image": result.get("cover_image")}


_register(ToolSpec(
    name="list_cover_materials",
    description=(
        "只读：列出素材库中可用作某个视频封面的图片素材（封面素材 kind=cover、普通图片素材 kind=image），"
        "含尺寸与当前封面，方便先挑图再调用 attach_cover_material 挂载。不写任何数据。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_id": {"type": "integer", "minimum": 1, "description": "目标视频素材 ID"},
            "source": {
                "type": "string",
                "enum": ["cover", "image", "all"],
                "default": "all",
                "description": "cover=只看封面素材，image=只看普通图片素材，all=两者都返回（默认）",
            },
        },
        "required": ["file_id"],
        "additionalProperties": False,
    },
    handler=_list_cover_materials_handler,
    category="covers",
    output_summary="返回 {success, items:[{id,filename,filesize,width,height,kind,cover_image}], total, file_id, source}",
))

_register(ToolSpec(
    name="attach_cover_material",
    description=(
        "写操作：把一张图片素材（封面素材或普通图片素材）复制进该视频的封面库、登记为该横/竖封面并写入主封面 cover_image。"
        "复制语义：源素材之后删除不影响已绑定的封面。不会删除任何素材，也不会发布。"
        "先用 list_cover_materials 取可选的 cover_file_id。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_id": {"type": "integer", "minimum": 1, "description": "目标视频素材 ID"},
            "cover_file_id": {"type": "integer", "minimum": 1, "description": "要挂成封面的图片素材 ID（与 file_id 不能相同）"},
        },
        "required": ["file_id", "cover_file_id"],
        "additionalProperties": False,
    },
    handler=_attach_cover_material_handler,
    category="covers",
    output_summary="返回 {success, cover_image, data:{items:[...], selected:{...}}}",
))


if __name__ == "__main__":
    _main()


# douyin_preview 的参数名集合（封面类未知参数校验用）
_DOUYIN_PREVIEW_PROPS = set(TOOLS["douyin_preview"].parameters["properties"])
