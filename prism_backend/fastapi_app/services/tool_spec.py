"""``ToolSpec`` 的定义单独放这里，避免 ``tool_catalog`` 与 ``publish_tools`` 互相循环导入。

``tool_catalog`` 在导入期会 ``from .publish_tools import build_publish_tool_specs``，
而 ``publish_tools`` 的每个平台模块都要用 ``ToolSpec`` 构造 SPECS。若 ``ToolSpec``
定义在 ``tool_catalog`` 里，任何「先导入 publish_tools」的入口都会循环导入失败。

本模块只依赖标准库，谁都可以安全导入；``tool_catalog.ToolSpec`` 继续 re-export，
现有 ``from fastapi_app.services.tool_catalog import ToolSpec`` 无需改动。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[..., Any]
    category: str = ""
    output_summary: str = ""


__all__ = ["ToolSpec"]
