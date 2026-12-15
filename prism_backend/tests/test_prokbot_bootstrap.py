import importlib.util,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
P=Path(__file__).resolve().parents[2]/'deploy/docker/prokbot-bootstrap.py'
spec=importlib.util.spec_from_file_location('prok_bootstrap_test',P);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Tests(unittest.TestCase):
 def test_invalid_revision(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'PROKBOT_BRIDGE_DIR':'','PROKBOT_BRIDGE_REVISION':'main'}):
   with self.assertRaisesRegex(RuntimeError,'pinned_commit'):m.prepare_bridge(d)
 def test_missing_override(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'PROKBOT_BRIDGE_DIR':d}):
   with self.assertRaisesRegex(RuntimeError,'source_missing'):m.prepare_bridge(d)
 def test_read_only_checkout(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'PROKBOT_BRIDGE_DIR':d}):
   (Path(d)/'prok_feishu_bridge.py').write_text('pass');self.assertEqual(m.prepare_bridge(d),Path(d).resolve())
 def test_incomplete_cache(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'PROKBOT_BRIDGE_DIR':'','PROKBOT_BRIDGE_REVISION':m.DEFAULT_REVISION}):
   (Path(d)/'prokbot/code'/m.DEFAULT_REVISION).mkdir(parents=True)
   with self.assertRaisesRegex(RuntimeError,'incomplete'):m.prepare_bridge(d)
 def test_wrong_cache_revision(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'PROKBOT_BRIDGE_DIR':'','PROKBOT_BRIDGE_REVISION':m.DEFAULT_REVISION}):
   p=Path(d)/'prokbot/code'/m.DEFAULT_REVISION;p.mkdir(parents=True);(p/'prok_feishu_bridge.py').write_text('pass')
   with patch.object(m.subprocess,'check_output',return_value='0'*40):
    with self.assertRaisesRegex(RuntimeError,'revision_mismatch'):m.prepare_bridge(d)
 def test_no_legacy_entry(self):
  s=(P.parent/'run-prokbot.sh').read_text();self.assertNotIn('/app/tools/prokbot-bridge/',s);self.assertIn('prokbot-bootstrap.py',s)
 def test_source_fixed(self):self.assertEqual(m.REPOSITORY,'https://gitee.com/laihiujin/ProkBot.git')
if __name__=='__main__':unittest.main(verbosity=2)
