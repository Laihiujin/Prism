import sys,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi_app.agent import hermes_config as c

class RuntimeIsolationTests(unittest.TestCase):
    def test_disable_inherited_messaging_preserves_models_mcp_and_original_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);home=root/'runtime-data/hermes-home';home.mkdir(parents=True)
            initial={'model':{'default':'fixture-model'},'mcp_servers':{'prism':{'command':'fixture-python'}},'platforms':{'dingtalk':{'enabled':True,'extra':{'fixture':'retained'}},'webhook':{'enabled':True}}}
            path=home/'config.yaml';path.write_text(yaml.safe_dump(initial));original=path.read_bytes()
            with patch.object(c,'get_repo_root',return_value=root),patch.object(c,'get_source_repo_root',return_value=root):
                self.assertTrue(c.isolate_embedded_messaging(home));after=yaml.safe_load(path.read_text())
                self.assertFalse(c.isolate_embedded_messaging(home))
            self.assertEqual(initial['model'],after['model']);self.assertEqual(initial['mcp_servers'],after['mcp_servers'])
            self.assertTrue(all(v['enabled'] is False for v in after['platforms'].values()))
            self.assertTrue(all(v['enabled'] is False for v in after['gateway']['platforms'].values()))
            backups=list((root/'runtime-data/private-backups/hermes-embedded-config').glob('*.yaml'))
            self.assertEqual(len(backups),1);self.assertEqual(backups[0].read_bytes(),original)
    def test_desktop_outside_project_is_not_modified(self):
        with tempfile.TemporaryDirectory() as project,tempfile.TemporaryDirectory() as desktop:
            root=Path(project);home=Path(desktop);p=home/'config.yaml';p.write_text('platforms: {}');before=p.read_bytes()
            with patch.object(c,'get_repo_root',return_value=root),patch.object(c,'get_source_repo_root',return_value=root):
                with self.assertRaises(ValueError):c.isolate_embedded_messaging(home)
            self.assertEqual(p.read_bytes(),before)
    def test_skills_reach_actual_active_home_not_just_legacy_locations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);home=root/'runtime-data/hermes-home'
            with patch.object(c,'get_repo_root',return_value=root),patch.object(c,'get_hermes_home_path',return_value=home):
                c.sync_prism_project_skill()
            for category,name in [('software-development','prism-project-layout'),('creative','prism-cover-studio')]:
                live=home/'skills'/category/name/'SKILL.md'
                self.assertTrue(live.is_file())
                self.assertEqual(live.read_bytes(),(c.get_source_repo_root()/'docs/hermes-skills'/name/'SKILL.md').read_bytes())

if __name__=='__main__':unittest.main(verbosity=2)
