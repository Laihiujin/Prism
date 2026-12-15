"""素材内容标记（content_labels）：在素材管理里给素材预先打标，发布/存草稿时据此自动选平台声明。

标记存在素材封面库 ``library_<file_id>.json`` 的顶层 ``content_labels``（与素材平台预设同一文件），
不改数据库表结构。目前接到B站创作声明；抖音自主声明、视频号视频标注可以复用同一份标记。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi_app.services.tool_catalog import prism_tool

# 标记 → 中文说明
CONTENT_LABELS: Dict[str, str] = {
    "ai_generated": "含 AI 生成内容",
    "fiction": "含虚构演绎内容",
    "marketing": "含营销信息",
    "opinion": "个人观点",
}
# B站创作声明原文（投稿页实读）。多个标记时按顺序取第一个：B站一个稿件只能选一项声明。
BILIBILI_STATEMENTS = (
    ("ai_generated", "含AI生成内容"),
    ("fiction", "含虚构演绎内容"),
    ("marketing", "内容含营销信息"),
    ("opinion", "个人观点，仅供参考"),
)
BILIBILI_DEFAULT_STATEMENT = "内容无需标注"

# 各平台声明原文（页面实读）。顺序 = 优先级：一个稿件只能选一项，多个标记取第一个命中。
# 默认值 None 表示「没有标记时不替用户选」；B站自制稿件必须选一项，所以默认「内容无需标注」。
PLATFORM_DECLARATIONS: Dict[str, Dict[str, Any]] = {
    "bilibili": {"options": BILIBILI_STATEMENTS, "default": BILIBILI_DEFAULT_STATEMENT},
    "douyin": {"options": (
        ("ai_generated", "内容由AI生成"),
        ("fiction", "虚构演绎，仅供娱乐"),
        ("marketing", "内容含营销推广信息"),
        ("opinion", "内容为个人观点或见解"),
    ), "default": None},
    "channels": {"options": (
        ("ai_generated", "含AI生成内容"),
        ("fiction", "内容为虚构剧情，仅供娱乐"),
        ("marketing", "内容包含营销广告"),
        ("opinion", "个人观点，仅供参考"),
    ), "default": None},
    # 小红书「内容类型声明」目前只回读不设置：这里只给出提示用的标记，不映射页面原文。
    "xiaohongshu": {"options": (), "default": None},
}


def normalize_labels(labels: Any) -> List[str]:
    if isinstance(labels, str):
        labels = [item for item in re.split(r"[,，\s]+", labels) if item]
    result: List[str] = []
    for label in labels or []:
        key = str(label).strip().lower()
        if key not in CONTENT_LABELS:
            raise ValueError(f"未知内容标记 {label!r}；可选：{sorted(CONTENT_LABELS)}")
        if key not in result:
            result.append(key)
    return result


def bilibili_statement_for(labels: List[str]) -> str:
    for label, statement in BILIBILI_STATEMENTS:
        if label in labels:
            return statement
    return BILIBILI_DEFAULT_STATEMENT


def declaration_for(platform: str, labels: List[str]) -> Optional[str]:
    """按平台把内容标记换成该平台声明原文；没有命中返回平台默认（可能是 None）。"""
    table = PLATFORM_DECLARATIONS.get(platform)
    if table is None:
        raise ValueError(f"未知平台 {platform!r}；可选：{sorted(PLATFORM_DECLARATIONS)}")
    for label, text in table["options"]:
        if label in labels:
            return text
    return table["default"]


def resolve_platform_declaration(platform: str, file_id: Any = None, file_path: str = "",
                                 labels: Any = None) -> Dict[str, Any]:
    """平台声明自动选择。labels 显式给出时直接用（不查素材库）；否则按 file_id / 视频文件名查素材标记。

    没有 file_id、文件名也对不上素材时，按「无标记」返回（source=default_no_material）。
    查素材库失败（库不可读、查询异常）直接报错，不再按无标记放行。
    """
    if labels not in (None, ""):
        clean = normalize_labels(labels)
        return {"source": "explicit_labels", "file_id": None, "labels": clean,
                "declaration": declaration_for(platform, clean)}
    try:
        resolved = int(file_id) if file_id not in (None, "") else file_id_for_path(file_path)
        found = read_content_labels(resolved) if resolved else []
        source = "material_labels" if resolved else "default_no_material"
    except Exception as exc:  # noqa: BLE001 - 失败必须拦住，不能当成无标记
        raise ValueError(
            f"查素材内容标记失败（{type(exc).__name__}），已拒绝按「无标记」继续。"
            "请确认素材库可读，或显式传入 content_labels。"
        ) from exc
    return {"source": source, "file_id": resolved, "labels": found,
            "declaration": declaration_for(platform, found)}


def resolve_platform_declaration_labels(file_id: Any = None, file_path: str = "", labels: Any = None) -> List[str]:
    """只取素材内容标记（不映射声明原文），给还没有声明写入能力的平台做拦截用。

    找不到素材返回空列表。查询异常与 resolve_platform_declaration 一样直接报错。
    """
    if labels not in (None, ""):
        return normalize_labels(labels)
    try:
        resolved = int(file_id) if file_id not in (None, "") else file_id_for_path(file_path)
        return read_content_labels(resolved) if resolved else []
    except Exception as exc:  # noqa: BLE001 - 失败必须拦住，不能当成无标记
        raise ValueError(
            f"查素材内容标记失败（{type(exc).__name__}），已拒绝按「无标记」继续。"
            "请确认素材库可读，或显式传入 content_labels。"
        ) from exc


def _connect() -> sqlite3.Connection:
    from fastapi_app.core.config import settings
    return sqlite3.connect(f"file:{Path(settings.DATABASE_PATH).as_posix()}?mode=ro", uri=True, timeout=5)


def material_exists(file_id: int) -> bool:
    with _connect() as conn:
        return conn.execute("SELECT 1 FROM file_records WHERE id = ?", (int(file_id),)).fetchone() is not None


def file_id_for_path(file_path: str) -> Optional[int]:
    """按视频文件名在素材库里找素材 ID（素材库 file_path 存的是 videoFile 下的文件名）。"""
    name = Path(str(file_path or "")).name
    if not name:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT id FROM file_records WHERE file_path = ? OR file_path LIKE ? OR file_path LIKE ? ORDER BY id DESC LIMIT 1",
            (name, f"%/{name}", f"%\\{name}"),
        ).fetchone()
    return int(row[0]) if row else None


def _store():
    from fastapi_app.services.tool_catalog import _material_presets_store
    return _material_presets_store()


def read_content_labels(file_id: int) -> List[str]:
    from fastapi_app.api.v1.files.router import _read_cover_library
    return list(_read_cover_library(_store(), int(file_id)).get("content_labels") or [])


def write_content_labels(file_id: int, labels: List[str]) -> List[str]:
    from fastapi_app.api.v1.files.router import _read_cover_library, _write_cover_library
    store = _store()
    store.covers_dir.mkdir(parents=True, exist_ok=True)
    library = _read_cover_library(store, int(file_id))
    library["content_labels"] = labels
    _write_cover_library(store, int(file_id), library)
    return labels


def resolve_bilibili_statement(file_id: Any = None, file_path: str = "") -> Dict[str, Any]:
    """按素材标记得出B站创作声明；找不到素材时用默认「内容无需标注」并如实说明。"""
    resolved = int(file_id) if file_id not in (None, "") else file_id_for_path(file_path)
    labels = read_content_labels(resolved) if resolved else []
    return {
        "source": "material_labels" if resolved else "default_no_material",
        "file_id": resolved,
        "labels": labels,
        "statement": bilibili_statement_for(labels),
    }


@prism_tool(name="set_material_content_labels", category="system",
            description="给素材打内容标记（素材管理备注），发布/存草稿时据此自动选平台声明。labels 整体替换，传 [] 清空。可选：ai_generated（含AI生成内容）/ fiction（虚构演绎）/ marketing（营销信息）/ opinion（个人观点）。",
            parameters={"type": "object", "properties": {
                "file_id": {"type": "integer", "description": "素材 file_id"},
                "labels": {"type": "array", "items": {"type": "string", "enum": ["ai_generated", "fiction", "marketing", "opinion"]},
                           "description": "内容标记列表"}},
                "required": ["file_id", "labels"]})
async def set_material_content_labels(file_id: int, labels: List[str]) -> Dict[str, Any]:
    if not material_exists(file_id):
        raise ValueError(f"素材不存在：{file_id}")
    clean = normalize_labels(labels)
    before = read_content_labels(file_id)
    write_content_labels(file_id, clean)
    return {"success": True, "file_id": int(file_id), "before": before, "labels": clean,
            "bilibili_statement": bilibili_statement_for(clean)}


@prism_tool(name="get_material_content_labels", category="system",
            description="查看素材的内容标记，以及据此各平台会自动选的声明（抖音自主声明 / 视频号视频标注 / B站创作声明；小红书只提示）。",
            parameters={"type": "object", "properties": {
                "file_id": {"type": "integer", "description": "素材 file_id"}},
                "required": ["file_id"]})
async def get_material_content_labels(file_id: int) -> Dict[str, Any]:
    if not material_exists(file_id):
        raise ValueError(f"素材不存在：{file_id}")
    labels = read_content_labels(file_id)
    return {"success": True, "file_id": int(file_id), "labels": labels,
            "label_names": [CONTENT_LABELS[item] for item in labels if item in CONTENT_LABELS],
            "bilibili_statement": bilibili_statement_for(labels),
            "platform_declarations": {name: declaration_for(name, labels) for name in PLATFORM_DECLARATIONS}}
