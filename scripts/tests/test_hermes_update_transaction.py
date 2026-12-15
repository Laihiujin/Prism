"""Transactional Hermes update guards; does not download or touch Desktop."""
import importlib.util,json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'prism_backend'))
from fastapi_app.agent import hermes_update as u
from fastapi_app.agent import hermes_config as c
class UpdateTests(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);self.home=self.root/'home';self.home.mkdir();self.source=self.root/'live';self.source.mkdir();self.manifest=self.root/'runtime-data/runtime-manifest.json';self.manifest.parent.mkdir();self.manifest.write_text('{"preserved":true,"environment":{"old":"keep"}}')
  for manager in [patch.object(u,'get_repo_root',return_value=self.root),patch.object(u,'get_hermes_home_path',return_value=self.home),patch.object(u,'get_hermes_source_path',return_value=self.source),patch.object(u,'get_hermes_python_path',return_value=Path(sys.executable)),patch.object(c,'get_hermes_dependency_store_path',return_value=self.home/'tools'),patch.dict(os.environ,{'PRISM_RUNTIME_DATA_DIR':str(self.root/'runtime-data')})]:manager.start();self.addCleanup(manager.stop)
  self.calls=[]
 def runner(self,args,*,cwd,env,timeout=1800):
  self.calls.append((args,env))
  self.assertEqual(env['HERMES_RUNTIME_DIR'],str(self.home/'tools'));self.assertNotIn('HERMES_INSTALL_ROOT',env)
  if 'clone' in args:Path(args[-1]).mkdir()
  return 'a'*40 if 'rev-parse' in args else ''
 def test_commits_only_after_pm_repair_and_cli_validation(self):
  with patch.object(u,'_run_update_command',side_effect=self.runner):result=u.apply_update()
  self.assertFalse(result['updating']);self.assertIsNone(result['last_error'])
  data=json.loads(self.manifest.read_text());self.assertTrue(data['preserved']);self.assertEqual(data['environment']['old'],'keep')
  self.assertIn('a'*40,data['environment']['PRISM_HERMES_SOURCE']);self.assertEqual(self.calls[3][0][-2:],['pm','repair']);self.assertEqual(self.calls[4][0][-1],'--help');self.assertTrue(self.source.exists())
 def test_failed_repair_leaves_manifest_and_live_source_unchanged(self):
  original=self.manifest.read_bytes()
  def fail(args,**kw):
   if args[-2:]==['pm','repair']:raise RuntimeError('fixture dependency failure')
   return self.runner(args,**kw)
  with patch.object(u,'_run_update_command',side_effect=fail),self.assertRaisesRegex(RuntimeError,'fixture'):u.apply_update()
  self.assertEqual(self.manifest.read_bytes(),original);self.assertTrue(self.source.exists());self.assertFalse((self.home/'.prism-update.lock').exists())
 def test_failed_dashboard_build_does_not_publish_manifest(self):
  before=self.manifest.read_bytes()
  with patch.object(u,'_run_update_command',side_effect=self.runner),patch.object(u,'_build_dashboard',side_effect=RuntimeError('fixture web build failed')),self.assertRaisesRegex(RuntimeError,'web build'):u.apply_update()
  self.assertEqual(self.manifest.read_bytes(),before)
 def test_concurrent_update_rejected_without_touching_business_pool(self):
  (self.home/'.prism-update.lock').write_text('fixture')
  with patch.object(u,'_run_update_command') as command,self.assertRaisesRegex(RuntimeError,'already active'):u.apply_update()
  command.assert_not_called()
 def test_project_dependency_store_ignores_desktop_override(self):
  with patch.object(c,'get_hermes_home_path',return_value=self.home),patch.dict(os.environ,{'HERMES_RUNTIME_DIR':'desktop-store'}):self.assertEqual(c.get_hermes_dependency_store_path(),self.home/'tools')
if __name__=='__main__':unittest.main(verbosity=2)
