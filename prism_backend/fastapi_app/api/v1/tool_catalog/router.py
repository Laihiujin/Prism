"""Canonical full tool view, identical to MCP and CLI (including legacy BaseTools)."""
import asyncio
import json
import uuid
from typing import Any, Dict
from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi_app.services import tool_catalog

router = APIRouter(prefix="/tool-catalog", tags=["工具目录"])
mcp_http_router = APIRouter(prefix="/mcp", tags=["MCP Streamable HTTP"])


def _public_spec(name: str, tools=None) -> Dict[str, Any]:
    from fastapi_app.agent.mcp_server import _collect_tools
    tool = (tools if tools is not None else _collect_tools()).get(name)
    if tool is None:
        raise HTTPException(status_code=404, detail=f"未知工具: {name}")
    spec = tool_catalog.get(name)
    return {"name": name, "description": tool["description"],
            "category": spec.category if spec else "mcp", "parameters": tool["inputSchema"],
            "inputSchema": tool["inputSchema"], "output_summary": spec.output_summary if spec else ""}


@router.get("")
async def list_tools() -> Dict[str, Any]:
    from fastapi_app.agent.mcp_server import _refresh_tools
    tools = await asyncio.to_thread(_refresh_tools)
    items = [_public_spec(name, tools) for name in tools]
    return {"status": "success", "result": {"tools": items, "total": len(items)}}


@router.get("/{name}")
async def tool_detail(name: str) -> Dict[str, Any]:
    return {"status": "success", "result": await asyncio.to_thread(_public_spec, name)}


@router.post("/{name}")
async def call_tool(name: str, arguments: Dict[str, Any] = Body(default={})):
    from fastapi_app.agent.mcp_server import _collect_tools, _call_tool
    tools = await asyncio.to_thread(_collect_tools)
    if name not in tools:
        raise HTTPException(status_code=404, detail=f"未知工具: {name}")
    outcome = await _call_tool(tools[name], arguments)
    text = outcome["content"][0]["text"]
    if outcome.get("isError"):
        raise HTTPException(status_code=400, detail=text)
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    return {"status": "success", "result": value}


_MCP_TOOLS_CACHE: Dict[str, Any] | None = None


def _get_mcp_tools() -> Dict[str, Any]:
    global _MCP_TOOLS_CACHE
    if _MCP_TOOLS_CACHE is None:
        from fastapi_app.agent.mcp_server import _collect_tools
        _MCP_TOOLS_CACHE = _collect_tools()
    return _MCP_TOOLS_CACHE


@mcp_http_router.post("")
async def mcp_streamable_http(request: Request):
    """MCP Streamable HTTP (JSON-RPC 2.0) 入口，供 ProkBot 等外部 Agent 直连调用 Prism 工具。"""
    from fastapi_app.agent.mcp_server import (
        PROTOCOL_VERSION,
        SERVER_NAME,
        SERVER_VERSION,
        _call_tool,
    )

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}},
        )

    session_id = request.headers.get("mcp-session-id") or str(uuid.uuid4())
    headers = {"Mcp-Session-Id": session_id}

    async def _handle_one(msg: Dict[str, Any]):
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") or {}

        # JSON-RPC notification (no id)
        if req_id is None and method.startswith("notifications/"):
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or PROTOCOL_VERSION)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_proto or PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            tools = await asyncio.to_thread(_get_mcp_tools)
            items = [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "inputSchema": t["inputSchema"],
                }
                for t in tools.values()
            ]
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": items}}

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            tools = await asyncio.to_thread(_get_mcp_tools)
            if tool_name not in tools:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"},
                }
            outcome = await _call_tool(tools[tool_name], arguments)
            return {"jsonrpc": "2.0", "id": req_id, "result": outcome}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    if isinstance(body, list):
        responses = []
        for item in body:
            if isinstance(item, dict):
                res = await _handle_one(item)
                if res is not None:
                    responses.append(res)
        if not responses:
            return Response(status_code=202, headers=headers)
        return JSONResponse(content=responses, headers=headers)

    if isinstance(body, dict):
        res = await _handle_one(body)
        if res is None:
            return Response(status_code=202, headers=headers)
        return JSONResponse(content=res, headers=headers)

    return JSONResponse(
        status_code=400,
        content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
        headers=headers,
    )


@mcp_http_router.delete("")
async def mcp_streamable_http_delete():
    return Response(status_code=200)
