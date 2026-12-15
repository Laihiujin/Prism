"""Full external-agent surfaces, dynamic evolution and same-session concurrency."""
import argparse
import asyncio
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "prism_backend"))
from fastapi_app.agent import mcp_server as mcp
from fastapi_app.services import agent_capabilities as cap, tool_catalog as catalog, tool_auto_scanner as scanner
import prism_cli


def cli(*args):
    result = subprocess.run([sys.executable, str(ROOT / "prism_cli.py"), *args], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", timeout=30,
                            env={**os.environ,"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8"})
    if result.returncode: raise AssertionError(result.stderr)
    return result.stdout


class ExternalCapabilityTests(unittest.TestCase):
    def test_real_stdio_full_handshake_resources_prompts_and_call(self):
        messages = [{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}}},
                    {"jsonrpc":"2.0","method":"notifications/initialized"},
                    {"jsonrpc":"2.0","id":2,"method":"tools/list"},
                    {"jsonrpc":"2.0","id":3,"method":"resources/list"},
                    {"jsonrpc":"2.0","id":4,"method":"prompts/list"},
                    {"jsonrpc":"2.0","id":5,"method":"resources/read","params":{"uri":"prism://skills/prism-project-layout"}},
                    {"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"echo","arguments":{"message":"external-fixture"}}}]
        result = subprocess.run([sys.executable,str(ROOT/"prism_cli.py"),"mcp"],input="".join(json.dumps(x)+"\n" for x in messages),cwd=ROOT,capture_output=True,text=True,encoding="utf-8",timeout=30,env={**os.environ,"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8"})
        self.assertEqual(result.returncode,0,result.stderr)
        rows={x["id"]:x for x in map(json.loads,result.stdout.splitlines())}
        self.assertEqual(set(rows),set(range(1,7)))
        self.assertIn("resources", rows[1]["result"]["capabilities"])
        names={x["name"] for x in rows[2]["result"]["tools"]}
        self.assertEqual(names,set(mcp._collect_tools()))
        self.assertTrue({"prism_capabilities","prism_skill_read","echo"}.issubset(names))
        self.assertEqual(len(rows[3]["result"]["resources"]),len(cap.skill_inventory())+1)
        self.assertEqual(len(rows[4]["result"]["prompts"]),len(cap.skill_inventory()))
        self.assertIn("Prism",rows[5]["result"]["contents"][0]["text"])
        self.assertEqual(json.loads(rows[6]["result"]["content"][0]["text"])["output"]["message"],"external-fixture")

    def test_cli_and_mcp_schema_parity(self):
        exported={x["name"]:x["inputSchema"] for x in json.loads(cli("tool","list"))}
        self.assertEqual(exported,{name:x["inputSchema"] for name,x in mcp._collect_tools().items()})

    def test_cli_manifest_and_skills_match_live_inventory(self):
        manifest=json.loads(cli("capabilities"))
        self.assertEqual({x["name"] for x in manifest["tools"]},set(mcp._collect_tools()))
        self.assertEqual(json.loads(cli("skill","list")),cap.skill_inventory())
        self.assertEqual(cli("skill","show","prism-project-layout").rstrip(),cap.read_skill("prism-project-layout")["content"].rstrip())

    def test_skill_read_rejects_traversal(self):
        with self.assertRaises(ValueError): cap.read_skill("../../.env")
        result=mcp._resource_request("resources/read",{"uri":"prism://skills/../../.env"},3)
        self.assertEqual(result["error"]["code"],-32602)

    def test_generated_configs_are_parseable_and_no_global_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            exported=cap.export_integrations(Path(tmp))
            self.assertFalse(exported["installed_globally"])
            toml=tomllib.loads((Path(tmp)/"codex.config.toml").read_text())
            entry=toml["mcp_servers"]["prism"]
            self.assertEqual(entry["command"],sys.executable)
            self.assertEqual(entry["args"][-1],"mcp")
            self.assertEqual(json.loads((Path(tmp)/"claude.mcp.json").read_text())["mcpServers"]["prism"]["args"],entry["args"])
            self.assertIn("mcp_servers",json.loads((Path(tmp)/"hermes.config.yaml").read_text()))

    def test_new_decorated_feature_appears_without_mcp_cli_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"fixture_evolved_feature.py").write_text('from fastapi_app.services.tool_catalog import prism_tool\n@prism_tool(description="fixture new feature")\nasync def fixture_evolved(value: int = 1):\n return {"value": value}\n')
            with patch.object(scanner,"BACKEND_ROOT",root),patch.object(scanner,"SCAN_ROOTS",[root]):
                refreshed=mcp._refresh_tools()
            try:
                self.assertIn("fixture_evolved",refreshed)
                stream=io.StringIO()
                with contextlib.redirect_stdout(stream): asyncio.run(prism_cli.dispatch_tool(argparse.Namespace(action="list")))
                self.assertIn("fixture_evolved",{x["name"] for x in json.loads(stream.getvalue())})
            finally: catalog.TOOLS.pop("fixture_evolved",None)

    def test_new_skill_appears_without_static_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); folder=root/"fixture-skill";folder.mkdir(); (folder/"SKILL.md").write_text("---\nname: fixture-skill\ndescription: fixture\n---\nNew skill")
            with patch.object(cap,"SKILL_ROOT",root):
                self.assertEqual(cap.skill_inventory()[0]["name"],"fixture-skill")
                self.assertEqual(mcp._resource_request("prompts/list",{},1)["result"]["prompts"][0]["name"],"fixture-skill")

    def test_same_session_runs_tools_concurrently(self):
        state={"active":0,"peak":0}
        class SlowTool:
            async def execute(self,**kwargs):
                state["active"]+=1;state["peak"]=max(state["peak"],state["active"])
                await asyncio.sleep(.08)
                state["active"]-=1
                return {"success":True}
        tools={"slow":{"_cls":SlowTool}}
        reader=io.StringIO("".join(json.dumps({"jsonrpc":"2.0","id":i,"method":"tools/call","params":{"name":"slow","arguments":{}}})+"\n" for i in range(64)))
        writer=io.StringIO(); started=time.monotonic()
        with patch.object(mcp,"_collect_tools",return_value=tools): asyncio.run(mcp.serve_stdio(reader,writer))
        elapsed=time.monotonic()-started
        self.assertEqual(len(writer.getvalue().splitlines()),64)
        self.assertGreater(state["peak"],16)
        self.assertLess(elapsed,2)
        print("MCP concurrency: requests=64 peak="+str(state["peak"])+" elapsed="+str(round(elapsed,3)))

    def test_malformed_messages_do_not_break_session(self):
        reader=io.StringIO('[]\n{bad\n'+json.dumps({"jsonrpc":"2.0","method":"notifications/cancelled","params":"bad"})+'\n'+json.dumps({"jsonrpc":"2.0","id":9,"method":"ping"})+'\n')
        writer=io.StringIO()
        asyncio.run(mcp.serve_stdio(reader,writer))
        rows=list(map(json.loads,writer.getvalue().splitlines()))
        self.assertTrue(any(row.get("id")==9 and row.get("result")=={} for row in rows))

    def test_auto_sync_handlers_do_not_block_event_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"fixture_sync_handler.py").write_text('import time\ndef slow():\n time.sleep(.05)\n return {"success":True}\n')
            sys.path.insert(0,tmp)
            try:
                handler=scanner._make_handler("fixture_sync_handler","slow")
                async def run(): return await asyncio.gather(*(handler() for _ in range(16)))
                started=time.monotonic(); results=asyncio.run(run())
                self.assertEqual(len(results),16);self.assertLess(time.monotonic()-started,.5)
            finally:
                sys.path.remove(tmp); sys.modules.pop("fixture_sync_handler",None)

    def test_catalog_change_notification_emitted_in_live_session(self):
        class Reader:
            count = 0
            def readline(self):
                self.count += 1
                if self.count == 1:return json.dumps({"jsonrpc":"2.0","id":1,"method":"initialize"})+"\n"
                time.sleep(2.3)
                return ""
        writer=io.StringIO()
        fresh={"fixture_new":{"name":"fixture_new","description":"new","inputSchema":{"type":"object"}}}
        with patch.object(mcp,"_collect_tools",return_value={}),patch.object(mcp,"_refresh_tools",return_value=fresh):
            asyncio.run(mcp.serve_stdio(Reader(),writer))
        rows=list(map(json.loads,writer.getvalue().splitlines()))
        self.assertTrue(rows[0]["result"]["capabilities"]["tools"]["listChanged"])
        self.assertTrue(any(row.get("method")=="notifications/tools/list_changed" for row in rows))

    def test_named_tool_arguments_do_not_collide_with_dispatcher_name(self):
        result=asyncio.run(catalog.invoke("prism_skill_read",name="prism-project-layout"))
        self.assertNotIn("error",result)
        self.assertEqual(result["name"],"prism-project-layout")
        wrapped=asyncio.run(catalog.invoke("prism_invoke_tool",name="echo",arguments={"message":"fixture"}))
        self.assertFalse(wrapped["isError"])

    def test_generic_dispatcher_calls_live_tool_and_refuses_self_recursion(self):
        result=asyncio.run(cap.prism_invoke_tool("echo",{"message":"dynamic-fixture"}))
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["output"]["message"],"dynamic-fixture")
        with self.assertRaises(ValueError):asyncio.run(cap.prism_invoke_tool("prism_invoke_tool",{}))

if __name__ == "__main__": unittest.main(verbosity=2)
