"""批量 / 预设入口的 AI 声明守卫：素材标为 AI 生成时，不允许缺声明、冲突声明或走不能设置声明的平台。

与专用工具（publish_tools/_base.resolve_declaration）同一规则：
- 抖音 / 视频号 / B站：没给声明时按素材标记补上本平台 AI 声明原文（并在 task_data 里写明来源）；
  给了别的声明（含视频号营销标注）→ 报错，不替换；
- 小红书及其余平台：本仓库还不能设置 AI 声明 → 报错，拒绝创建发布任务。
查素材标记失败时与专用工具一样直接报错，不再按「无标记」放行。
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

AI_LABEL = "ai_generated"
_PLATFORM_NAMES = {1: "xiaohongshu", 2: "channels", 3: "douyin", 4: "kuaishou", 5: "bilibili",
                   6: "tiktok", 7: "youtube", 8: "baijiahao", 9: "twitter"}


class DeclarationConflict(ValueError):
    """素材 AI 标记与请求的声明冲突，或平台不能设置所需声明。"""


def enforce_batch_ai_declaration(platform_code: int, file_id: Any, declaration: Optional[str],
                                 platform_settings: Optional[Dict[str, Any]], *,
                                 labels: Any = None) -> Tuple[Optional[str], Dict[str, Any], Dict[str, Any]]:
    """返回 (任务级 declaration, platform_settings 副本, 来源说明)；冲突或不支持时抛 DeclarationConflict。"""
    from fastapi_app.services.material_labels import declaration_for, resolve_platform_declaration_labels

    found = resolve_platform_declaration_labels(file_id=file_id, labels=labels)
    settings = {key: (dict(value) if isinstance(value, dict) else value)
                for key, value in (platform_settings or {}).items()}
    info: Dict[str, Any] = {"labels": found, "source": "material_labels"}
    if AI_LABEL not in found:
        return declaration, settings, info

    code = int(platform_code)
    name = _PLATFORM_NAMES.get(code, str(code))
    if code == 3:
        required = declaration_for("douyin", [AI_LABEL])
        sub = settings.get("douyin") if isinstance(settings.get("douyin"), dict) else {}
        current = str(declaration or sub.get("declaration") or "").strip()
        if current and current != required:
            raise DeclarationConflict(f"素材已标记 AI 生成，抖音需声明「{required}」，与请求的声明「{current}」冲突")
        info.update({"declaration": required, "source": "explicit" if current else "material_labels_auto"})
        return required, settings, info
    if code == 2:
        required = declaration_for("channels", [AI_LABEL])
        sub = dict(settings.get("channels") or {}) if isinstance(settings.get("channels"), dict) else {}
        current = str(sub.get("video_mark") or "").strip()
        if sub.get("marketing_mark") or (current and current != required):
            raise DeclarationConflict(f"素材已标记 AI 生成，视频号需标注「{required}」，与请求的标注"
                                      f"「{current or '内容包含营销广告'}」冲突（视频标注只能选一项）")
        sub["video_mark"] = required
        settings["channels"] = sub
        info.update({"declaration": required, "source": "explicit" if current else "material_labels_auto"})
        return declaration, settings, info
    if code == 5:
        required = declaration_for("bilibili", [AI_LABEL])
        sub = dict(settings.get("bilibili") or {}) if isinstance(settings.get("bilibili"), dict) else {}
        current = str(sub.get("creation_statement") or "").strip()
        if current not in ("", "auto") and current != required:
            raise DeclarationConflict(f"素材已标记 AI 生成，B站需声明「{required}」，与请求的创作声明「{current}」冲突")
        if str(sub.get("copyright") or "1") == "2":
            raise DeclarationConflict("素材已标记 AI 生成，但B站转载稿件在本仓库不会设置创作声明，已拒绝；请改为自制或在页面手动发布")
        sub["creation_statement"] = required
        settings["bilibili"] = sub
        info.update({"declaration": required, "source": "explicit" if current not in ("", "auto") else "material_labels_auto"})
        return declaration, settings, info
    raise DeclarationConflict(f"素材已标记 AI 生成，但 {name} 的批量发布还不能设置 AI 内容声明，已拒绝创建发布任务；"
                              "请在平台页面手动发布并选择声明")
