"""Stdlib MCP (Model Context Protocol) stdio server exposing Prism's tool catalog.

Run as::

    python -m fastapi_app.agent.mcp_server

This makes the ~30 ``BaseTool`` classes in ``hermes_tools*.py`` / ``tikhub_tools.py``
callable by the Hermes agent as structured MCP tools (``tools/list`` +
``tools/call``) instead of the free-form HTTP/CLI guesses the text-only prompt
inventory currently relies on.

Stdlib-only: newline-delimited JSON-RPC 2.0 over stdio, matching the official
MCP stdio transport used by Hermes's ``mcp.client.stdio`` client. No ``mcp``
package dependency is required on the server side.

Register it in ``tools/hermes-home/config.yaml``::

    mcp_servers:
      prism:
        command: "<python>"
        args: ["-m", "fastapi_app.agent.mcp_server"]
        env: { "PRISM_APP_ROOT": "<repo root>" }
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# 当 Hermes/外部进程以仓库根目录（如 cwd=/app）启动 `python -m fastapi_app.agent.mcp_server` 时，
# sys.path[0] 可能是 `/app`，导致 `import config.conf` 命中旧的 `/app/config/conf.py`（缺 APP_ROOT）
# 而遮蔽真正的 `/app/prism_backend/config/conf.py`。启动期把 prism_backend 置顶消除遮蔽。
_PRISM_BACKEND_DIR = str(Path(__file__).resolve().parents[2])
if sys.path[:1] != [_PRISM_BACKEND_DIR]:
    sys.path[:] = [_PRISM_BACKEND_DIR, *[p for p in sys.path if p != _PRISM_BACKEND_DIR]]

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "prism"
SERVER_VERSION = "1.0.0"


def _refresh_tools() -> Dict[str, Any]:
    # AST-only registration discovers newly added @prism_tool functions without
    # importing browser/upload dependencies. Existing handlers remain untouched.
    # Catalog bootstraps the scanner at its end. Initialize it first so a
    # cold embedded-Hermes prompt cannot enter scanner -> catalog -> scanner.
    from fastapi_app.services import tool_catalog
    from fastapi_app.services.tool_auto_scanner import register_auto_tools
    register_auto_tools()
    return _collect_tools()


# 与 tool_catalog 同名、被统一工具取代的手写工具（名字 → 手写类），供核对与测试
SHADOWED_HANDWRITTEN_TOOLS: Dict[str, Any] = {}
# 所有同名冲突（含仍保留手写工具的）：名字 → 双方独有参数
TOOL_NAME_COLLISIONS: Dict[str, Any] = {}


def _collect_tools() -> Dict[str, Any]:
    from . import hermes_tools, hermes_tools_extended, hermes_tools_social_api, hermes_tools_proxy_gateway, tikhub_tools
    from fastapi_app.services.tool_catalog import all_tools as _catalog_all_tools, invoke as _catalog_invoke
    from .tool_runtime import BaseTool

    tools: Dict[str, Any] = {}
    # 每次重建，避免上一次收集（含测试里的临时规格）把冲突结果留在全局字典里
    SHADOWED_HANDWRITTEN_TOOLS.clear()
    TOOL_NAME_COLLISIONS.clear()
    for module in (hermes_tools, hermes_tools_extended, hermes_tools_social_api, hermes_tools_proxy_gateway, tikhub_tools):
        for value in vars(module).values():
            if not inspect.isclass(value):
                continue
            if not issubclass(value, BaseTool) or value is BaseTool:
                continue
            name = str(getattr(value, "name", "")).strip()
            if not name:
                continue
            if name in tools:
                continue  # first module wins (hermes_tools precedes extended aliases)

            parameters = getattr(value, "parameters", {}) or {}
            if not isinstance(parameters, dict):
                parameters = {"type": "object", "properties": {}}
            parameters.setdefault("type", "object")
            parameters.setdefault("properties", {})

            tools[name] = {
                "name": name,
                "description": " ".join(str(getattr(value, "description", "")).split()),
                "inputSchema": parameters,
                "_cls": value,
            }

    # —— 声明式工具注册中心（tool_catalog）：为每条 ToolSpec 动态包一个 BaseTool 子类 ——
    # 同名时：统一规格的参数覆盖手写工具全部参数（更完整）→ 用统一工具，手写工具不得顶掉它；
    # 否则保留手写工具（避免丢掉手写独有的参数），并记进 TOOL_NAME_COLLISIONS 待人工合并
    for spec in _catalog_all_tools():
        if spec.name in tools:
            hand_props = set(((tools[spec.name].get("inputSchema") or {}).get("properties") or {}))
            spec_props = set(((spec.parameters or {}).get("properties") or {}))
            TOOL_NAME_COLLISIONS[spec.name] = {
                "handwritten_only": sorted(hand_props - spec_props),
                "catalog_only": sorted(spec_props - hand_props),
            }
            if not hand_props <= spec_props:
                continue
            SHADOWED_HANDWRITTEN_TOOLS[spec.name] = tools[spec.name]["_cls"]

        def bind_execute(tool_name):
            async def execute(self, **kw: Any) -> Any:
                return await _catalog_invoke(tool_name, **kw)
            return execute

        cls = type(
            f"{spec.name.title().replace('_', '')}Tool",
            (BaseTool,),
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
                "execute": bind_execute(spec.name),
            },
        )
        parameters = spec.parameters or {}
        parameters.setdefault("type", "object")
        parameters.setdefault("properties", {})
        tools[spec.name] = {
            "name": spec.name,
            "description": " ".join(str(spec.description).split()),
            "inputSchema": parameters,
            "_cls": cls,
        }
    return tools


def _result(payload: Any, req_id: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": payload}


def _error(code: int, message: str, req_id: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def _call_tool(tool: Dict[str, Any], arguments: Dict[str, Any]) -> Dict[str, Any]:
    cls = tool["_cls"]
    try:
        instance = cls()
        result = await instance.execute(**(arguments or {}))
    except Exception as exc:  # noqa: BLE001 - surface any tool failure to the model
        return {
            "content": [{"type": "text", "text": f"tool error: {type(exc).__name__}: {exc}"}],
            "isError": True,
        }

    if isinstance(result, dict):
        text = json.dumps(result, ensure_ascii=False, default=str)
    else:
        text = str(result)
    return {"content": [{"type": "text", "text": text}], "isError": bool(result.get("error") or result.get("ok") is False or result.get("success") is False) if isinstance(result, dict) else False}


def _handle_request(method: str, params: Any, req_id: Any, tools: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if method == "initialize":
        return _result(
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": True}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
            req_id,
        )
    if method == "tools/list":
        return _result(
            {
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "inputSchema": t["inputSchema"],
                    }
                    for t in tools.values()
                ]
            },
            req_id,
        )
    if method == "tools/call":
        if not isinstance(params, dict):
            return _error(-32602, "invalid params", req_id)
        name = params.get("name")
        tool = tools.get(str(name or ""))
        if tool is None:
            return _error(-32602, f"unknown tool: {name}", req_id)
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(-32602, "arguments must be an object", req_id)
        try:
            payload = asyncio.run(_call_tool(tool, arguments))
        except Exception as exc:  # noqa: BLE001
            return _error(-32603, f"tool execution failed: {exc}", req_id)
        return _result(payload, req_id)
    if method == "ping":
        return _result({}, req_id)
    if method in {"resources/list", "resources/read", "prompts/list", "prompts/get"}:
        return _resource_request(method, params, req_id)
    # Unknown method → respond with method-not-found (only for requests, not notifications).
    return _error(-32601, f"method not found: {method}", req_id)


def _resource_request(method: str, params: Any, req_id: Any) -> Dict[str, Any]:
    from fastapi_app.services.agent_capabilities import capability_manifest, skill_inventory, read_skill
    if method == "resources/list":
        resources = [{"uri": "prism://capabilities", "name": "Prism live capabilities", "mimeType": "application/json"}]
        resources += [{"uri": s["uri"], "name": s["name"], "description": s["description"], "mimeType": "text/markdown"} for s in skill_inventory()]
        return _result({"resources": resources}, req_id)
    if method == "prompts/list":
        return _result({"prompts": [{"name": s["name"], "description": s["description"]} for s in skill_inventory()]}, req_id)
    if not isinstance(params, dict):
        return _error(-32602, "invalid params", req_id)
    try:
        if method == "resources/read":
            uri = params.get("uri", "")
            if uri == "prism://capabilities":
                text = json.dumps(capability_manifest(), ensure_ascii=False)
                mime = "application/json"
            elif isinstance(uri, str) and uri.startswith("prism://skills/"):
                text = read_skill(uri[len("prism://skills/"):])["content"]
                mime = "text/markdown"
            else:
                return _error(-32602, "unknown resource", req_id)
            return _result({"contents": [{"uri": uri, "mimeType": mime, "text": text}]}, req_id)
        skill = read_skill(str(params.get("name", "")))
        return _result({"description": skill["description"], "messages": [{"role": "user", "content": {"type": "text", "text": skill["content"]}}]}, req_id)
    except ValueError as exc:
        return _error(-32602, str(exc), req_id)


async def serve_stdio(reader=None, writer=None) -> int:
    """One persistent loop, bounded concurrent requests; no global tool lock."""
    reader, writer = reader or sys.stdin, writer or sys.stdout
    try:
        limit = max(1, min(512, int(os.getenv("PRISM_MCP_MAX_IN_FLIGHT", "64"))))
    except ValueError:
        limit = 64
    slots = asyncio.Semaphore(limit)
    # The only lock protects JSON line framing, never business execution.
    output_lock = asyncio.Lock()
    pending: Dict[Any, asyncio.Task] = {}
    tools = await asyncio.to_thread(_collect_tools)

    async def emit(response):
        def write():
            writer.write(json.dumps(response, ensure_ascii=False) + "\n")
            writer.flush()
        async with output_lock:
            await asyncio.to_thread(write)

    async def execute(message):
        nonlocal tools
        req_id, method, params = message["id"], str(message.get("method", "")), message.get("params")
        try:
            if method == "tools/list":
                tools = await asyncio.to_thread(_refresh_tools)
            if method == "tools/call":
                if not isinstance(params, dict) or not isinstance(params.get("arguments", {}), dict):
                    response = _error(-32602, "invalid tool arguments", req_id)
                else:
                    tool = tools.get(str(params.get("name", "")))
                    if tool is None:
                        tools = await asyncio.to_thread(_refresh_tools)
                        tool = tools.get(str(params.get("name", "")))
                    response = (_result(await _call_tool(tool, params.get("arguments") or {}), req_id)
                                if tool else _error(-32602, "unknown tool", req_id))
            elif method in {"resources/list", "resources/read", "prompts/list", "prompts/get"}:
                response = await asyncio.to_thread(_resource_request, method, params, req_id)
            else:
                response = _handle_request(method, params, req_id, tools)
            if response is not None:
                await emit(response)
        except asyncio.CancelledError:
            await emit(_error(-32800, "request cancelled", req_id))
        except Exception as exc:
            await emit(_error(-32603, f"request failed: {type(exc).__name__}: {exc}", req_id))

    def signature(current):
        return json.dumps([{k: tool[k] for k in ("name", "description", "inputSchema") if k in tool}
                           for name, tool in sorted(current.items())], sort_keys=True, ensure_ascii=False)

    def _catalog_mtime() -> float:
        base = Path(_PRISM_BACKEND_DIR) / "fastapi_app"
        latest = 0.0
        for sub in ("agent", "services", "api"):
            root = base / sub
            if not root.exists():
                continue
            for py in root.rglob("*.py"):
                try:
                    mt = py.stat().st_mtime
                    if mt > latest:
                        latest = mt
                except OSError:
                    continue
        return latest

    async def watch_catalog():
        nonlocal tools
        try:
            interval = float(os.getenv("PRISM_MCP_WATCH_INTERVAL", "30"))
        except ValueError:
            interval = 30.0
        if interval <= 0:
            return
        previous = signature(tools)
        last_mtime = await asyncio.to_thread(_catalog_mtime)
        while True:
            await asyncio.sleep(interval)
            cur_mtime = await asyncio.to_thread(_catalog_mtime)
            if cur_mtime <= last_mtime:
                continue
            last_mtime = cur_mtime
            refreshed = await asyncio.to_thread(_refresh_tools)
            current = signature(refreshed)
            if current != previous:
                tools, previous = refreshed, current
                await emit({"jsonrpc":"2.0", "method":"notifications/tools/list_changed"})

    watcher = asyncio.create_task(watch_catalog())
    try:
        while True:
            line = await asyncio.to_thread(reader.readline)
            if not line:
                break
            try:
                message = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                await emit(_error(-32700, "parse error", None))
                continue
            if not isinstance(message, dict):
                await emit(_error(-32600, "invalid request", None))
                continue
            if "id" not in message:
                if message.get("method") == "notifications/cancelled":
                    params = message.get("params")
                    target = params.get("requestId") if isinstance(params, dict) else None
                    if target in pending:
                        pending[target].cancel()
                continue
            req_id = message["id"]
            if not isinstance(req_id, (str, int)) or req_id in pending:
                await emit(_error(-32600, "invalid or duplicate request id", req_id if isinstance(req_id, (str, int)) else None))
                continue
            await slots.acquire()
            task = asyncio.create_task(execute(message))
            pending[req_id] = task
            def finished(done, request_id=req_id):
                pending.pop(request_id, None)
                slots.release()
            task.add_done_callback(finished)
        if pending:
            await asyncio.gather(*list(pending.values()), return_exceptions=True)
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        for task in list(pending.values()):
            task.cancel()
        if pending:
            await asyncio.gather(*list(pending.values()), return_exceptions=True)
    return 0


def main() -> int:
    return asyncio.run(serve_stdio())


if __name__ == "__main__":
    raise SystemExit(main())
