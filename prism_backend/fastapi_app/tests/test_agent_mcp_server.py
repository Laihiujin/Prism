"""Discovery and sandbox tests for the Prism-only agent MCP server."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _run(lines, app_root=ROOT):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "prism_backend"), PRISM_APP_ROOT=str(app_root), PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "fastapi_app.agent.agent_mcp_server"],
        input="\n".join(json.dumps(line) for line in lines) + "\n",
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
    )
    return proc.returncode, [json.loads(out) for out in proc.stdout.splitlines() if out.strip()]


def test_lists_only_agent_tools():
    rc, replies = _run([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ])
    assert rc == 0
    assert replies[0]["result"]["serverInfo"]["name"] == "prism-agent"
    assert {t["name"] for t in replies[1]["result"]["tools"]} == {"prism_agent_run", "prism_agent_status"}


def test_rejects_path_context():
    _, replies = _run([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "prism_agent_run", "arguments": {"goal": "x", "context": {"cwd": "C:\\"}}}}])
    assert replies[0]["result"]["isError"] is True
    assert "cwd" in replies[0]["result"]["content"][0]["text"]


def test_refuses_non_prism_root(tmp_path):
    rc, replies = _run([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}], app_root=tmp_path)
    assert rc == 2
    assert replies == []
