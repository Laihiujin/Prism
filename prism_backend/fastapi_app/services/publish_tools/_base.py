"""publish_tools 包共享基座 —— 只放**稳定、真正跨平台通用**的辅助。

平台相关的一切（参数 schema、handler、SPECS）都放在各自的平台模块里
（douyin.py / kuaishou.py ...），这样改一个平台不会碰到其他平台的代码。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

# 直接取自轻量模块：tool_catalog 导入期会反过来 import publish_tools，
# 这里若从 tool_catalog 取 ToolSpec 会形成循环导入。
from ..tool_spec import ToolSpec  # noqa: F401  (re-export so 平台模块统一从此导入)


_SCHEDULE_FORMAT = "%Y-%m-%d %H:%M"

# 平台展示名（仅展示用；改它不影响任何平台逻辑）
_DISPLAY_NAMES = {
    "douyin": "抖音", "kuaishou": "快手", "xiaohongshu": "小红书",
    "bilibili": "B站", "channels": "视频号", "baijiahao": "百家号",
    "tiktok": "TikTok", "youtube": "YouTube", "twitter": "推特",
}


def display_name(platform: str) -> str:
    return _DISPLAY_NAMES.get(platform, platform)


_SCHEDULE_FORMATS = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
)


def parse_schedule(schedule: Optional[str]) -> Any:
    """解析定时发布时间。

    空 / None / 0 → 0（立即发布）。
    支持 'YYYY-MM-DD HH:MM'、带秒，以及 ISO（含 T、可选 Z 或时区偏移）。
    无法解析时抛出 ValueError，绝不静默改成立即发布。
    """
    if schedule is None:
        return 0
    if isinstance(schedule, datetime):
        return schedule
    if isinstance(schedule, (int, float)):
        if not schedule:
            return 0
        return datetime.fromtimestamp(schedule)

    raw = str(schedule).strip()
    if not raw or raw == "0":
        return 0

    iso = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        pass

    text = iso.replace("T", " ").strip()
    if len(text) >= 6 and text[-3] == ":" and text[-6] in "+-":
        text = text[:-6].strip()
    elif len(text) >= 5 and text[-5] in "+-" and text[-4:].isdigit():
        text = text[:-5].strip()

    for fmt in _SCHEDULE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(
        f"定时发布时间格式无效：{schedule!r}。"
        "请使用 'YYYY-MM-DD HH:MM' 或 ISO 格式；无法解析时不会按立即发布处理。"
    )


def clean_tags(tags: Any) -> List[str]:
    if not tags:
        return []
    if isinstance(tags, str):
        items = tags.replace("，", ",").replace(" ", ",").split(",")
    else:
        items = tags
    return [str(t).strip().lstrip("#") for t in items if str(t).strip()]


def require_video_args(kwargs: Dict[str, Any]) -> tuple[str, str, str]:
    """校验视频发布必填项并返回 (account_file, file_path, title)。跨平台通用。"""
    from pathlib import Path

    account_file = str(kwargs.get("account_file") or "").strip()
    file_path = str(kwargs.get("file_path") or "").strip()
    title = str(kwargs.get("title") or "").strip()
    if not account_file or not file_path or not title:
        raise ValueError("account_file / file_path / title 均为必填")
    if not Path(file_path).is_file():
        raise FileNotFoundError(file_path)
    return account_file, file_path, title


def require_note_args(kwargs: Dict[str, Any]) -> tuple[str, str, list]:
    """校验图文发布必填项并返回 (account_file, title, images)。跨平台通用。"""
    from pathlib import Path

    account_file = str(kwargs.get("account_file") or "").strip()
    title = str(kwargs.get("title") or "").strip()
    images = [str(x) for x in (kwargs.get("images") or []) if str(x).strip()]
    if not account_file or not title or not images:
        raise ValueError("account_file / title / images 均为必填")
    for img in images:
        if not Path(img).is_file():
            raise FileNotFoundError(img)
    return account_file, title, images


def _common_video_params() -> Dict[str, Any]:
    """视频发布通用参数（跨平台）；平台模块在其上追加专属参数。"""
    return {
        "account_file": {"type": "string", "description": "账号 cookie json 路径（相对 prism_backend/ 或绝对路径）"},
        "file_path": {"type": "string", "description": "本地视频文件绝对路径"},
        "title": {"type": "string", "description": "作品标题"},
        "description": {"type": "string", "description": "作品简介/描述", "default": ""},
        "tags": {"type": "array", "items": {"type": "string"}, "description": "话题标签列表", "default": []},
        "schedule": {"type": "string", "description": "定时发布时间 'YYYY-MM-DD HH:MM'；留空立即发布", "default": ""},
        "thumbnail": {"type": "string", "description": "封面图片路径（可选）", "default": ""},
        "debug": {"type": "boolean", "description": "debug 日志", "default": False},
        "headless": {"type": "boolean", "description": "无头浏览器；false 开可见窗口便于观察", "default": True},
    }


def _common_note_params() -> Dict[str, Any]:
    """图文/笔记发布通用参数；平台模块在其上追加专属参数。"""
    return {
        "account_file": {"type": "string", "description": "账号 cookie json 路径（相对 prism_backend/ 或绝对路径）"},
        "images": {"type": "array", "items": {"type": "string"}, "description": "本地图片绝对路径列表"},
        "title": {"type": "string", "description": "图文/笔记标题"},
        "note": {"type": "string", "description": "笔记正文", "default": ""},
        "tags": {"type": "array", "items": {"type": "string"}, "description": "话题标签列表", "default": []},
        "schedule": {"type": "string", "description": "定时发布时间 'YYYY-MM-DD HH:MM'；留空立即发布", "default": ""},
        "debug": {"type": "boolean", "description": "debug 日志", "default": False},
        "headless": {"type": "boolean", "description": "无头浏览器；false 开可见窗口", "default": True},
    }


def login_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "登录后 cookie json 要写入的路径（相对 prism_backend/ 或绝对路径）"},
            "headless": {"type": "boolean", "description": "无头浏览器；扫码登录建议 false", "default": False},
        },
        "required": ["account_file"],
    }


def check_params() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "account_file": {"type": "string", "description": "账号 cookie json 路径"},
        },
        "required": ["account_file"],
    }


async def run_main(app: Any) -> Any:
    """调用上传器 main()（async 或 sync），返回其结果。在 async handler 内 await 它。"""
    import inspect

    result = app.main()
    if inspect.isawaitable(result):
        result = await result
    return result


# ---------------------------------------------------------------------------
# 统一发布接口：封面 / 声明（四个平台共用同一组参数名，各平台模块翻译成自己的原生参数）
# ---------------------------------------------------------------------------

# 参数名里带这些字样就算「封面类参数」：不在工具 schema 里的一律报错，不再静默忽略。
_COVER_KEY_RE = re.compile(r"cover|thumbnail|thumb|poster|封面", re.I)


def unified_cover_params(landscape: str, portrait: str) -> Dict[str, Any]:
    """统一封面参数 schema；landscape/portrait 是各平台对应关系的说明文字。"""
    return {
        "cover_landscape": {"type": "string", "default": "",
                            "description": f"横版封面本地路径（统一参数）。本平台对应：{landscape}"},
        "cover_portrait": {"type": "string", "default": "",
                           "description": f"竖版封面本地路径（统一参数）。本平台对应：{portrait}"},
    }


def unified_declaration_params(platform_note: str, *, explicit_applies: bool = True) -> Dict[str, Any]:
    """统一声明参数 schema：显式 declaration 优先，否则按素材内容标记自动选。

    explicit_applies=False：本平台工具不能把声明写进页面。发布时传入非空 declaration 应直接报错。
    """
    if explicit_applies:
        declaration_desc = f"平台声明原文（统一参数，显式给出时覆盖自动选择）。{platform_note}"
    else:
        declaration_desc = (
            f"本平台工具不能把声明写进页面。发布时传入非空会直接报错；预览只记警告、不会当成已设置。{platform_note}"
        )
    return {
        "declaration": {"type": "string", "default": "",
                        "description": declaration_desc},
        "auto_declaration": {"type": "boolean", "default": True,
                             "description": "没给 declaration 时，按素材管理的内容标记（content_labels）自动选本平台声明"},
        "content_labels": {"type": "array", "items": {"type": "string", "enum": ["ai_generated", "fiction", "marketing", "opinion"]},
                           "description": "可选：直接给内容标记，代替查素材库", "default": []},
        "file_id": {"type": "integer", "description": "素材 ID（可选）；不给时按 file_path 文件名在素材库里查内容标记"},
    }


def reject_unknown_params(kwargs: Dict[str, Any], allowed: Any, tool: str) -> None:
    """Schema 之外的参数直接报错。封面类参数另有 check_cover_keys 的专用说明。"""
    names = set(allowed)
    unknown = sorted(str(key) for key in kwargs if key not in names)
    if unknown:
        raise ValueError(f"{tool} 不认识参数 {unknown}（不会静默丢弃）。可用参数：{sorted(names)}")


def material_label_params(note: str) -> Dict[str, Any]:
    """还不能把声明写进页面的平台：只接收查标记所需参数，不提供假的 declaration 字段。"""
    return {
        "file_id": {"type": "integer",
                    "description": f"素材 ID，用于查内容标记。{note} 查标记失败会直接报错，不会按无标记放行"},
        "content_labels": {
            "type": "array",
            "items": {"type": "string", "enum": ["ai_generated", "fiction", "marketing", "opinion"]},
            "description": "直接给内容标记，代替查素材库。含 ai_generated 且本工具不能设置声明时会拒绝",
            "default": [],
        },
        "auto_declaration": {
            "type": "boolean",
            "default": True,
            "description": "与其他平台同名。对本工具，false 不能跳过 AI 素材拦截",
        },
    }


def check_cover_keys(kwargs: Dict[str, Any], allowed: Any, platform: str) -> None:
    """有值的封面类参数名必须是本工具认识的；否则报错并列出可用参数名。"""
    allowed = set(allowed)
    unknown = sorted(key for key, value in kwargs.items()
                     if _COVER_KEY_RE.search(str(key)) and key not in allowed and value not in (None, "", [], {}))
    if unknown:
        known = sorted(key for key in allowed if _COVER_KEY_RE.search(key))
        raise ValueError(f"{display_name(platform)} 不认识封面参数 {unknown}（不会静默忽略）；"
                         f"请用统一参数 cover_landscape / cover_portrait，或本平台参数：{known}")


def pick_alias(kwargs: Dict[str, Any], *names: str) -> str:
    """按顺序取第一个有值的同义参数；多个同义参数给了不同值时报错。"""
    values = {name: str(kwargs.get(name)).strip() for name in names if str(kwargs.get(name) or "").strip()}
    distinct = set(values.values())
    if len(distinct) > 1:
        raise ValueError(f"同义参数取值冲突：{values}；只给一个即可")
    return next(iter(distinct), "")


def image_aspect(path: str) -> Optional[float]:
    """图片宽高比（宽/高）；读不到返回 None。"""
    try:
        from PIL import Image
        with Image.open(path) as image:
            return image.width / image.height
    except Exception:
        return None


def auto_declaration_enabled(kwargs: Dict[str, Any]) -> bool:
    value = kwargs.get("auto_declaration", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off")
    return value is None or bool(value)


def block_unsupported_ai_declaration(platform: str, kwargs: Dict[str, Any]) -> None:
    """本平台工具还不能设置 AI 声明：素材标为 AI 生成时在开浏览器前拒绝，不发出缺声明的作品。"""
    from fastapi_app.services.material_labels import resolve_platform_declaration_labels
    labels = resolve_platform_declaration_labels(file_id=kwargs.get("file_id"),
                                                 file_path=str(kwargs.get("file_path") or ""),
                                                 labels=kwargs.get("content_labels") or None)
    if "ai_generated" in labels:
        raise ValueError(f"素材已标记 AI 生成，但 {display_name(platform)} 工具暂不能设置 AI 内容声明，已拒绝发布；"
                         "请在平台页面手动发布并选择声明，或先在素材管理里核对标记")


def resolve_declaration(platform: str, kwargs: Dict[str, Any], explicit: str = "") -> tuple:
    """返回 (声明原文或 None, 来源说明)。

    无论是否显式给了声明、是否关了 auto_declaration，都会先查素材内容标记：
    - 素材标为 AI 生成而本平台有 AI 声明原文时，显式给了别的声明 → 报错（不替换、不静默忽略）；
      auto_declaration=false 且没给声明 → 报错（关自动选择不能用来跳过 AI 声明）；
    - 显式声明与其余标记不同（非 AI）时照用显式值，并在 unrepresented_labels 里写明没体现的标记；
    - 一个稿件只能选一项声明：多个标记按平台优先级取第一个，其余写进 unrepresented_labels。
    """
    from fastapi_app.services.material_labels import declaration_for, resolve_platform_declaration
    explicit = str(explicit or "").strip()
    if explicit == "auto":
        explicit = ""
    auto = auto_declaration_enabled(kwargs)
    info = dict(resolve_platform_declaration(platform, file_id=kwargs.get("file_id"),
                                             file_path=str(kwargs.get("file_path") or ""),
                                             labels=kwargs.get("content_labels") or None))
    labels = list(info.get("labels") or [])
    ai_text = declaration_for(platform, ["ai_generated"]) if "ai_generated" in labels else None
    if ai_text and ai_text == declaration_for(platform, []):
        ai_text = None  # 平台没有专门的 AI 声明原文（只剩默认值）
    if ai_text:
        if explicit and explicit != ai_text:
            raise ValueError(f"素材已标记 AI 生成，{platform} 需要声明「{ai_text}」，与显式声明「{explicit}」冲突；"
                             "平台一个稿件只能选一项声明，请改用 AI 声明或先在素材管理里改标记")
        if not explicit and not auto:
            raise ValueError(f"素材已标记 AI 生成：auto_declaration=false 不能用来跳过 {platform} 的 AI 声明「{ai_text}」；"
                             "请去掉 auto_declaration=false 或显式传 declaration")
    if explicit:
        chosen = explicit
        source = "explicit"
    elif auto:
        chosen = info.get("declaration")
        source = info.get("source")
    else:
        chosen, source = None, "auto_declaration_off"
    represented = [label for label in labels if chosen and declaration_for(platform, [label]) == chosen]
    info.update({"source": source, "declaration": chosen, "labels": labels,
                 "unrepresented_labels": [label for label in labels if label not in represented]})
    return chosen, info
