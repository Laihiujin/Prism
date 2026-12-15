"""浏览器组件工具（MCP / CLI / tool-catalog 共用）。

项目规则：只允许项目内嵌浏览器组件，禁止本机安装浏览器，Chrome for Testing 已禁用。
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi_app.services.tool_catalog import prism_tool


@prism_tool(
    name="list_available_browsers",
    category="browser",
    description="列出已安装的项目内嵌浏览器组件、各平台当前选择与禁用项；系统浏览器与 Chrome for Testing 已禁用。",
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
)
async def list_available_browsers() -> Dict[str, Any]:
    from tools import project_browsers

    return {"success": True, **project_browsers.available_browsers()}


@prism_tool(
    name="apply_browser_provider",
    category="browser",
    description="把已安装的项目内嵌浏览器组件设为全局生效；provider_id 取 list_available_browsers 返回的 provider（如 hibbiki-chromium-win64）。Chrome for Testing 已禁用。",
    parameters={
        "type": "object",
        "properties": {"provider_id": {"type": "string", "minLength": 1}},
        "required": ["provider_id"],
        "additionalProperties": False,
    },
)
async def apply_browser_provider(provider_id: str) -> Dict[str, Any]:
    from tools import browser_components

    target = str(provider_id).strip().lower()
    if target in {"chrome-for-testing", "chromium"}:
        raise ValueError("chrome_for_testing_disabled：Chrome for Testing 已禁用，请改用 hibbiki-chromium-win64 / winchrome 等组件。")
    result = browser_components.apply_provider(target)
    if not result.get("success"):
        raise ValueError(result.get("message") or result.get("error") or "浏览器组件应用失败")
    return result
