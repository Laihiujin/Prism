import sys,unittest,tempfile,subprocess,os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi_app.agent import hermes_agent as h,mcp_server
from fastapi_app.services import tool_catalog

class DynamicInventoryTests(unittest.TestCase):
    def test_cold_process_prompt_has_no_scanner_catalog_import_cycle(self):
        code='from fastapi_app.agent.hermes_agent import _build_prompt; text=_build_prompt("readonly",None); assert "prism_verification_delivery_status" in text; print("cold_prompt_ready")'
        result=subprocess.run([sys.executable,'-c',code],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,encoding='utf-8',env={**os.environ,'PYTHONIOENCODING':'utf-8'},timeout=30)
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn('cold_prompt_ready',result.stdout)
    def test_same_process_new_registration_is_visible_next_prompt(self):
        first={x['name'] for x in h._collect_project_tool_catalog()}
        name='fixture_hermes_dynamic_inventory'
        self.assertNotIn(name,first)
        from fastapi_app.services import tool_auto_scanner as scanner
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                (root/'dynamic_feature.py').write_text('from fastapi_app.services.tool_catalog import prism_tool\n@prism_tool(description="fixture dynamic tool")\ndef '+name+'(value: str=""):\n return {"value":value}\n')
                with patch.object(scanner,'BACKEND_ROOT',root),patch.object(scanner,'SCAN_ROOTS',[root]):
                    second={x['name']:x for x in h._collect_project_tool_catalog()}
                    self.assertIn(name,second);self.assertEqual(second[name]['parameters'],['value'])
                    self.assertIn(name,h._build_prompt('readonly fixture',None))
        finally:tool_catalog.TOOLS.pop(name,None)
    def test_prompt_inventory_matches_full_mcp_and_new_maintenance_tools(self):
        names={x['name'] for x in h._collect_project_tool_catalog()}
        self.assertEqual(names,set(mcp_server._refresh_tools()))
        self.assertTrue({'sync_douyin_http_login_state','prism_verification_delivery_status','prism_capabilities'}.issubset(names))

if __name__=='__main__':unittest.main(verbosity=2)
