"""Prism-only "agent as MCP server": expose Prism's built-in Hermes agent over MCP.

Run as (project root)::

    python prism_cli.py agent-mcp
    # or
    python -m fastapi_app.agent.agent_mcp_server      # PYTHONPATH=prism_backend

Unlike ``mcp_server.py`` (which exposes Prism's ~100 business *tools*), this
server exposes the *agent itself*: an external MCP client (DSH, Claude Code,
Codex, Cursor ...) hands it a natural-language goal and Prism's own Hermes
runtime (``runtime-data/hermes-home`` + ``runtime-data/envs/components/hermes``)
carries it out with Prism's skills and the ``prism`` MCP tools.

Sandbox contract (the reason this is "Prism-only"):

- The server refuses to start unless ``PRISM_APP_ROOT`` (or the source tree it
  lives in) is a real Prism checkout (``prism_backend/fastapi_app`` exists).
- The agent's working directory is pinned to that root by forcing
  ``PRISM_HERMES_WORKSPACE``; callers cannot pass a cwd, workspace or home.
- It always uses Prism's dedicated ``HERMES_HOME``, never the user's global
  ``~/.hermes`` / ``%LOCALAPPDATA%\\hermes`` multi-project install.
- Goals run one at a time with a hard timeout.

Do NOT register this server in Hermes' own ``mcp_servers``: Hermes would then
be able to call itself recursively. It is for clients *outside* Prism.

Stdlib-only newline-delimited JSON-RPC 2.0 over stdio, same transport as
``mcp_server.py``. Protocol stdout is reserved; all logging goes to stderr.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "prism-agent"
SERVER_VERSION = "1.0.0"

DEFAULT_TIMEOUT_S = 600
MAX_TIMEOUT_S = 1800
MAX_GOAL_CHARS = 20000

# Context keys that would let a caller steer the agent outside the sandbox.
_FORBIDDEN_CONTEXT_KEYS = {"cwd", "workspace", "workspace_root", "hermes_home", "home", "env"}

SERVER_INSTRUCTIONS = (
    "Prism 专用 agent。调用 prism_agent_run 把自然语言目标交给 Prism 内置的 Hermes agent，"
    "它只在 Prism 项目内工作（账号、素材、发布、标题话题、封面等），工作目录固定为 Prism 仓库根，"
    "使用 Prism 独立的 Hermes 运行时，不会访问其他项目。一次只运行一个目标，长任务可能需要数分钟。"
    "先用 prism_agent_status 确认运行时已就绪。"
)


class SandboxError(RuntimeError):
    """Raised when the server is not running inside a Prism checkout."""


def _resolve_prism_root() -> Path:
    raw = (os.getenv("PRISM_APP_ROOT") or "").strip()
    root = Path(raw).expanduser().resolve() if raw else Path(__file__).resolve().parents[3]
    if not (root / "prism_backend" / "fastapi_app").is_dir():
        raise SandboxError(f"not a Prism checkout: {root} (missing prism_backend/fastapi_app)")
    return root


def _pin_sandbox(root: Path) -> None:
    """Force every Prism/Hermes path resolver onto the Prism root before import."""
    # Load the provisioned runtime env (HERMES_HOME=runtime-data/hermes-home,
    # PRISM_HERMES_PYTHON, ...) so an external client that only sets
    # PRISM_APP_ROOT still gets Prism's dedicated Hermes, not the template home.
    manifest = root / "runtime-data" / "runtime-manifest.json"
    try:
        environment = json.loads(manifest.read_text(encoding="utf-8")).get("environment") or {}
    except (OSError, ValueError):
        environment = {}
    for key, value in environment.items():
        if isinstance(value, str) and value:
            os.environ[key] = value
    os.environ["PRISM_APP_ROOT"] = str(root)
    os.environ["PRISM_HERMES_WORKSPACE"] = str(root)
    backend = str(root / "prism_backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)


TOOLS: Dict[str, Dict[str, Any]] = {
    "prism_agent_run": {
        "name": "prism_agent_run",
        "description": (
            "把一个自然语言目标交给 Prism 内置 Hermes agent 执行并返回它的最终输出。"
            "agent 只在 Prism 项目内工作（可调用 Prism 的账号/素材/发布/标题话题/封面等工具），"
            "工作目录固定为 Prism 仓库根。会真实执行操作（例如发布），请在 goal 里写清楚是否允许发布。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "自然语言目标，例如“列出所有有效的抖音账号”"},
                "context": {
                    "type": "object",
                    "description": "可选的补充上下文（键值对），会附加到提示词里；不能包含 cwd/workspace/env 等路径类字段",
                },
                "timeout_s": {
                    "type": "integer",
                    "description": f"超时秒数，默认 {DEFAULT_TIMEOUT_S}，上限 {MAX_TIMEOUT_S}",
                    "minimum": 10,
                    "maximum": MAX_TIMEOUT_S,
                },
            },
            "required": ["goal"],
            "additionalProperties": False,
        },
    },
    "prism_agent_status": {
        "name": "prism_agent_status",
        "description": "只读：返回 Prism 内置 Hermes agent 的运行时状态（是否安装、模型是否配置、沙箱根目录、Hermes home）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}


def _status() -> Dict[str, Any]:
    from fastapi_app.agent.hermes_config import get_runtime_summary, read_agent_config

    summary = get_runtime_summary()
    llm = (read_agent_config() or {}).get("llm") or {}
    return {
        "sandbox_root": os.environ["PRISM_HERMES_WORKSPACE"],
        "workspace_root": summary.get("workspace_root"),
        "hermes_home": summary.get("home_path"),
        "hermes_python": summary.get("python_path"),
        "agent_installed": bool(summary.get("agent_installed")),
        "model_configured": bool(llm.get("model")),
        "model": llm.get("model") or None,
    }


async def _run(arguments: Dict[str, Any]) -> Dict[str, Any]:
    goal = str(arguments.get("goal") or "").strip()
    if not goal:
        raise ValueError("goal is required")
    if len(goal) > MAX_GOAL_CHARS:
        raise ValueError(f"goal too long ({len(goal)} > {MAX_GOAL_CHARS} chars)")

    context = arguments.get("context")
    if context is not None:
        if not isinstance(context, dict):
            raise ValueError("context must be an object")
        blocked = sorted(k for k in context if str(k).lower() in _FORBIDDEN_CONTEXT_KEYS)
        if blocked:
            raise ValueError(f"context keys not allowed in the Prism sandbox: {', '.join(blocked)}")

    timeout_s = int(arguments.get("timeout_s") or DEFAULT_TIMEOUT_S)
    timeout_s = max(10, min(timeout_s, MAX_TIMEOUT_S))

    from fastapi_app.agent.hermes_agent import run_hermes_goal

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    timed_out = False

    def should_stop() -> bool:
        nonlocal timed_out
        if loop.time() >= deadline:
            timed_out = True
        return timed_out

    async def on_event(_event: Dict[str, Any]) -> None:
        return None

    # The streaming path polls should_stop and kills the Hermes process on
    # timeout, so a runaway goal never outlives the call.
    result = await run_hermes_goal(goal=goal, context=context, event_handler=on_event, should_stop=should_stop)
    if timed_out:
        result["error"] = f"timed out after {timeout_s}s"
    return result


def _call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if name == "prism_agent_status":
            payload: Any = _status()
            is_error = False
        else:
            payload = asyncio.run(_run(arguments))
            is_error = not payload.get("success", False)
            if not is_error:
                payload = payload.get("result") or ""
    except Exception as exc:  # noqa: BLE001 - surface failures to the client
        return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, default=str)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _reply(out: TextIO, req_id: Any, result: Optional[Dict[str, Any]] = None, error: Optional[Dict[str, Any]] = None) -> None:
    message: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    out.write(json.dumps(message, ensure_ascii=False) + "\n")
    out.flush()


def main() -> int:
    protocol_out = sys.stdout
    # Anything else that prints (loguru, Hermes bootstrap) must not corrupt the
    # JSON-RPC stream, so ordinary stdout is pointed at stderr.
    sys.stdout = sys.stderr
    try:
        root = _resolve_prism_root()
    except SandboxError as exc:
        print(f"prism-agent MCP refused to start: {exc}", file=sys.stderr)
        return 2
    _pin_sandbox(root)
    print(f"prism-agent MCP ready (sandbox root: {root})", file=sys.stderr)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = message.get("id")
        if req_id is None:
            continue  # notifications
        method = str(message.get("method") or "")
        params = message.get("params")
        if method == "initialize":
            _reply(protocol_out, req_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": SERVER_INSTRUCTIONS,
            })
        elif method == "tools/list":
            _reply(protocol_out, req_id, {"tools": list(TOOLS.values())})
        elif method == "tools/call":
            if not isinstance(params, dict) or str(params.get("name") or "") not in TOOLS:
                _reply(protocol_out, req_id, error={"code": -32602, "message": f"unknown tool: {(params or {}).get('name') if isinstance(params, dict) else params}"})
                continue
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                _reply(protocol_out, req_id, error={"code": -32602, "message": "arguments must be an object"})
                continue
            _reply(protocol_out, req_id, _call(str(params["name"]), arguments))
        elif method == "ping":
            _reply(protocol_out, req_id, {})
        else:
            _reply(protocol_out, req_id, error={"code": -32601, "message": f"method not found: {method}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
