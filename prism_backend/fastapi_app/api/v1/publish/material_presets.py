"""Resolve material presets without dispatching publishing tasks."""
import json
import re
from pathlib import Path

PLATFORM_KEYS = {1: "xiaohongshu", 2: "wechat", 3: "douyin", 4: "kuaishou", 5: "bilibili", 6: "tiktok", 7: "youtube", 9: "twitter"}


def resolve_material_preset(video_dir, file_id, platform, selections):
    key = PLATFORM_KEYS.get(int(platform), str(platform))
    preset_id = (selections or {}).get(str(platform)) or (selections or {}).get(key)
    if not preset_id and key == "wechat":
        preset_id = (selections or {}).get("channels")
    if not preset_id:
        return None
    library = json.loads((Path(video_dir) / "covers" / f"library_{file_id}.json").read_text(encoding="utf-8"))
    preset = library.get("presets", {}).get(preset_id)
    if not preset:
        raise ValueError(f"素材 {file_id} 的预设不存在，请重新选择")
    if preset.get("platform", "all") not in ("all", key):
        raise ValueError(f"素材 {file_id} 的预设与发布平台不匹配")
    form = preset.get("data", {}).get("form", {})
    tags = form.get("tags") or []
    topics = tags if isinstance(tags, list) else [part.lstrip("#") for part in re.split(r"[\s,，]+", tags) if part.lstrip("#")]
    data = preset.get("data", {}) or {}
    return {"title": form.get("title") or "", "description": form.get("description") or "", "topics": topics, "cover": form.get("cover_image") or "", "cover_aspect": data.get("coverAspect") or "", "settings": data.get("settings") or {}}


SETTINGS_KEYS = {**PLATFORM_KEYS, 2: "channels"}


def _cover_orientation(cover_path, cover_aspect):
    """素材预设封面是横(4:3)还是竖(3:4)：优先用预设里选的比例，否则看图片宽高。"""
    if cover_aspect == "4:3":
        return "landscape"
    if cover_aspect == "3:4":
        return "portrait"
    try:
        from PIL import Image
        with Image.open(cover_path) as img:
            return "landscape" if img.width > img.height else "portrait"
    except Exception:
        return "portrait"


def merge_preset_settings(request_settings, platform, material_preset):
    """Preset config applies to its platform; settings in the request take priority.

    抖音：素材预设里指定的封面比平台配置的通用横/竖封面更具体，
    按其朝向写入 cover_landscape / cover_portrait（覆盖同朝向的平台配置），
    另一朝向仍沿用平台配置。否则存草稿/仅自己可见流程只认平台配置，预设封面会被丢掉。
    """
    merged = dict(request_settings or {})
    preset_settings = (material_preset or {}).get("settings") or {}
    key = SETTINGS_KEYS.get(int(platform), str(platform))
    if preset_settings:
        merged[key] = {**preset_settings, **(merged.get(key) or {})}
        # 预设里逐张指定的封面（同一平台两张）比平台配置更具体，覆盖同名封面
        slots = {k: v for k, v in preset_settings.items() if k in DUAL_COVER_KEYS and v}
        if slots:
            merged[key] = {**merged[key], **slots}
    cover = (material_preset or {}).get("cover")
    if cover and key == "douyin":
        slot = "cover_landscape" if _cover_orientation(cover, material_preset.get("cover_aspect")) == "landscape" else "cover_portrait"
        # 单张预设封面只填该朝向；若预设已逐张指定该位置，以逐张指定为准
        if not (preset_settings.get(slot)):
            merged[key] = {**(merged.get(key) or {}), slot: cover}
    return merged


DUAL_COVER_KEYS = {"cover_landscape", "cover_portrait", "cover_4x3", "cover_16x9", "cover_3x4"}
