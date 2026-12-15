import ast,sys,os,unittest,socket,types
from pathlib import Path
from unittest.mock import patch,MagicMock
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'prism_backend'))
class Tests(unittest.TestCase):
 def test_google_catalog(self):
  from tools.browser_provider_registry import get_provider
  p=get_provider('google-chrome-linux');self.assertTrue(p['installable']);self.assertIn('linux-x64',p['assets']);self.assertNotIn('linux-arm64',p['assets'])
 def test_installer_dispatch(self):
  from tools import browser_components as c
  with patch('tools.google_chrome_linux.install',return_value={'success':True}),patch.object(c,'browser_runtime_info',return_value={}):
   self.assertTrue(c.install_component('google-chrome-linux')['success'])
 def test_unsupported_platform(self):
  from tools import google_chrome_linux as c
  with patch.object(c.platform,'system',return_value='Darwin'):self.assertFalse(c.install()['success'])
 def test_no_display(self):
  from tools import google_chrome_linux as c
  with patch.dict(os.environ,{'DISPLAY':''}):self.assertFalse(c.launch()['success'])
 @unittest.skipUnless(sys.platform == "linux", "Linux desktop component")
 def test_stale_managed_profile_lock_recovered(self):
  import tempfile,json,subprocess
  from tools import google_chrome_linux as c
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'DISPLAY':':99'}),patch.object(c,'runtime_data_root',return_value=Path(d)),patch('tools.project_browsers.installed_browsers',return_value=[{'provider':c.PROVIDER,'executablePath':'/fake/chrome'}]),patch.object(c,'_PROCESS',None),patch.object(c,'_PROFILE_GUARD',None):
   profile=Path(d)/'devtools/google-chrome-profile';profile.mkdir(parents=True)
   (profile/'SingletonLock').symlink_to('old-container-999999')
   (profile/'.prism-owner.json').write_text(json.dumps({'host':'old-container','profile':str(profile)}))
   process=MagicMock();process.wait.side_effect=subprocess.TimeoutExpired('chrome',2)
   with patch.object(c.subprocess,'Popen',return_value=process):
    try:
     self.assertTrue(c.launch()['success']);self.assertFalse((profile/'SingletonLock').is_symlink());self.assertEqual(len(list(profile.glob('SingletonLock.stale-*'))),1)
    finally:
     if c._PROFILE_GUARD:c._PROFILE_GUARD.close();c._PROFILE_GUARD=None
 def helpers(self):
  p=ROOT/'prism_backend/fastapi_app/agent/hermes_agent.py';t=ast.parse(p.read_text());ns={'os':os,'socket':socket}
  nodes=[n for n in t.body if isinstance(n,ast.FunctionDef) and n.name in {'_dashboard_url','_get_runtime_port','_is_local_port_open'}];exec(compile(ast.Module(body=nodes,type_ignores=[]),str(p),'exec'),ns);return ns
 def test_public_ports(self):
  ns=self.helpers()
  with patch.dict(os.environ,{'PRISM_HERMES_DASHBOARD_PUBLIC_URL':'http://127.0.0.1:19119','PRISM_HERMES_WEBUI_PUBLIC_URL':'http://127.0.0.1:19131','PRISM_HERMES_WEBUI_PORT':'9131'}):
   self.assertEqual(ns['_dashboard_url'](9119),'http://127.0.0.1:19119');self.assertEqual(ns['_dashboard_url'](9131),'http://127.0.0.1:19131')
 def test_invalid_public_url(self):
  ns=self.helpers()
  with patch.dict(os.environ,{'PRISM_HERMES_DASHBOARD_PUBLIC_URL':'javascript:alert(1)'}):self.assertEqual(ns['_dashboard_url'](9119),'http://127.0.0.1:9119')
 def test_internal_dns_failure_safe(self):
  ns=self.helpers();sock=MagicMock();sock.__enter__.return_value=sock;sock.connect_ex.side_effect=OSError('dns')
  with patch.object(socket,'socket',return_value=sock):self.assertFalse(ns['_is_local_port_open'](9119))
 def test_worker_endpoint_before_main(self):
  s=(ROOT/'prism_backend/automation_worker/worker.py').read_text();self.assertLess(s.index('app.include_router(chrome_component_router)'),s.index('if __name__ == "__main__":'))
if __name__ == '__main__': unittest.main(verbosity=2)
