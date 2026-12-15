"""Live external-agent capability view. No account data or credentials are exported."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from .tool_catalog import prism_tool

ROOT = Path(__file__).resolve().parents[3]
SKILL_ROOT = ROOT / "docs" / "hermes-skills"


def skill_inventory() -> list[dict[str, Any]]:
    items = []
    if not SKILL_ROOT.is_dir():
        return items
    for file in sorted(SKILL_ROOT.glob("*/SKILL.md")):
        data = file.read_text(encoding="utf-8-sig")
        description = re.search(r"^description:\s*(.+)$", data, flags=re.MULTILINE)
        items.append({"name": file.parent.name,
                      "description": description.group(1).strip().strip('\"\'') if description else file.parent.name,
                      "uri": "prism://skills/" + file.parent.name,
                      "path": str(file), "sha256": hashlib.sha256(file.read_bytes()).hexdigest()})
    return items


def read_skill(name: str) -> dict[str, Any]:
    # Match inventory identifiers, never join a caller-controlled filesystem path.
    match = next((item for item in skill_inventory() if item["name"] == name), None)
    if match is None:
        raise ValueError("Unknown project skill: " + name)
    return {**match, "content": Path(match["path"]).read_text(encoding="utf-8-sig")}


def capability_manifest(include_schemas: bool = True) -> dict[str, Any]:
    from fastapi_app.agent.mcp_server import _refresh_tools
    from fastapi_app.core.runtime import get_backend_url
    tools = _refresh_tools()
    public = [{"name": tool["name"], "description": tool["description"],
               **({"inputSchema": tool["inputSchema"]} if include_schemas else {})}
              for tool in tools.values()]
    skills = skill_inventory()
    return {"name": "Prism", "schema_version": 1,
            "backend_url": get_backend_url(), "transport": "stdio",
            "tools": public, "tool_count": len(public), "skills": skills,
            "skill_count": len(skills),
            "catalog_sha256": hashlib.sha256(json.dumps(public, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            "cli": {"command": [sys.executable, str(ROOT / "prism_cli.py")],
                    "list": "tool list", "invoke": "tool invoke NAME --json-file PARAMS.json",
                    "skills": "skill list / skill show NAME", "refresh": "capabilities"},
            "evolution": {"tool_source": "tool_catalog + compatible BaseTool union",
                          "new_tools": "ToolSpec / @prism_tool: refreshed on MCP tools/list; CLI starts fresh",
                          "skills": "docs/hermes-skills/*/SKILL.md: live inventory, resources, prompts"}}


@prism_tool(name="prism_capabilities", category="system", description="完整动态能力清单：所有MCP/CLI工具参数schema、项目skills及唯一后端地址；不含账号密钥。", parameters={"type":"object","properties":{"include_schemas":{"type":"boolean","default":True}}})
async def prism_capabilities(include_schemas: bool = True) -> dict[str, Any]:
    return await asyncio.to_thread(capability_manifest, include_schemas)


@prism_tool(name="prism_skill_read", category="system", description="按skill list中的精确名称读取Prism项目技能；不能读取任意文件。", parameters={"type":"object","properties":{"name":{"type":"string"}},"required":["name"],"additionalProperties":False})
async def prism_skill_read(name: str) -> dict[str, Any]:
    return await asyncio.to_thread(read_skill, name)


def export_integrations(destination: Path) -> dict[str, Any]:
    """Write opt-in snippets only; never overwrite a user's global agent config."""
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    entry = {"command": sys.executable, "args": [str(ROOT / "prism_cli.py"), "mcp"],
             "env": {"PRISM_APP_ROOT": str(ROOT), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}}
    configs = {"claude.mcp.json": {"mcpServers": {"prism": entry}},
               "generic.mcp.json": {"mcpServers": {"prism": entry}},
               "hermes.config.yaml": {"mcp_servers": {"prism": entry}}}
    for name, value in configs.items():
        (destination / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["[mcp_servers.prism]", "command = " + json.dumps(entry["command"]),
             "args = " + json.dumps(entry["args"]), "startup_timeout_sec = 30", "tool_timeout_sec = 180", "",
             "[mcp_servers.prism.env]"]
    lines += [key + " = " + json.dumps(value) for key, value in entry["env"].items()]
    (destination / "codex.config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (destination / "capabilities.json").write_text(json.dumps(capability_manifest(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"output_dir": str(destination), "files": [str(destination / name) for name in [*configs, "codex.config.toml", "capabilities.json"]],
            "installed_globally": False}


@prism_tool(name="prism_invoke_tool", category="system", description="按实时工具名调用新增能力，供宿主仍缓存旧MCP schema时使用；保留原工具授权语义，拒绝递归调用自身。",parameters={"type":"object","properties":{"name":{"type":"string"},"arguments":{"type":"object"}},"required":["name"],"additionalProperties":False})
async def prism_invoke_tool(name: str, arguments: dict | None = None):
    if name == "prism_invoke_tool":
        raise ValueError("Recursive dispatcher invocation rejected")
    from fastapi_app.agent.mcp_server import _refresh_tools, _call_tool
    tools = await asyncio.to_thread(_refresh_tools)
    if name not in tools:
        raise ValueError("Unknown project tool")
    return await _call_tool(tools[name], arguments or {})
