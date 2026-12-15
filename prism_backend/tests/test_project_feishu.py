"""Dedicated bot isolation, explicit-recipient consent, and OTP routing."""
import asyncio,json,os,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"prism_backend"))
from fastapi_app.services import feishu_project as f
from platforms.verification import verification_manager

class FeishuTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.path=Path(self.tmp.name)/"feishu.env"
  for p in (patch.object(f,"config_path",return_value=self.path),patch.dict(os.environ,{},clear=True)):
   p.start();self.addCleanup(p.stop)
 def configure(self,**updates):
  values={"PRISM_FEISHU_APP_ID":"fixture_dedicated_app", "PRISM_FEISHU_APP_SECRET":"fixture_secret", "PRISM_FEISHU_RECIPIENT_OPEN_ID":"ou_fixture", "PRISM_FEISHU_NOTIFY_VERIFICATION":"1",**updates}
  self.path.write_text("\n".join(k+"="+v for k,v in values.items()))
 def test_no_inheritance_no_false_connection(self):
  with patch.dict(os.environ,{"FEISHU_APP_ID":"desktop", "FEISHU_APP_SECRET":"desktop-secret"}):
   s=f.prism_feishu_status()
  self.assertFalse(s["configured"]);self.assertFalse(s["connected"]);self.assertEqual(len(s["missing"]),3)
 def test_status_never_exposes_secrets_or_recipient(self):
  self.configure();s=f.prism_feishu_status();self.assertTrue(s["configured"])
  self.assertNotIn("fixture_secret",json.dumps(s));self.assertNotIn("ou_fixture",json.dumps(s))
 def test_group_recipient_is_rejected(self):
  self.configure(PRISM_FEISHU_RECIPIENT_OPEN_ID="oc_group");self.assertFalse(f.prism_feishu_status()["configured"])
 def test_group_requires_explicit_mode_and_optin(self):
  self.configure(PRISM_FEISHU_RECIPIENT_TYPE='chat_id',PRISM_FEISHU_RECIPIENT_CHAT_ID='oc_fixture',PRISM_FEISHU_ALLOW_GROUP='0')
  self.assertFalse(f.prism_feishu_status()['configured'])
  self.configure(PRISM_FEISHU_RECIPIENT_TYPE='chat_id',PRISM_FEISHU_RECIPIENT_CHAT_ID='oc_fixture',PRISM_FEISHU_ALLOW_GROUP='1')
  status=f.prism_feishu_status();self.assertTrue(status['configured']);self.assertEqual(status['recipient_mode'],'chat_id')
  self.assertNotIn('oc_fixture',json.dumps(status))
 def test_verify_without_credentials_makes_no_network_call(self):
  result=asyncio.run(f.prism_feishu_verify());self.assertFalse(result["connected"])
 def test_unconfigured_otp_stays_pending_and_does_not_leak_payload(self):
  events=[{"id":"fixture_account","timestamp":"now","expires_at":time.time()+100,"platform":"channels","cookie":"secret-cookie","code":"123456","message":"secret-message"}]
  with patch.object(verification_manager,"get_pending_events",return_value=events):result=asyncio.run(f.prism_route_verification_events(send=True))
  self.assertEqual(result["pending"],1);self.assertEqual(result["delivered"],0)
  for value in ["fixture_account","secret-cookie","123456","secret-message"]:self.assertNotIn(value,json.dumps(result))
 def test_consent_required_even_when_configured(self):
  self.configure(PRISM_FEISHU_NOTIFY_VERIFICATION="0")
  with patch.object(verification_manager,"get_pending_events",return_value=[]):result=asyncio.run(f.prism_route_verification_events(send=True))
  self.assertEqual(result["delivery"],"local_pending")
 def test_no_send_is_default(self):
  self.configure()
  with patch.object(verification_manager,"get_pending_events",return_value=[]):result=asyncio.run(f.prism_route_verification_events())
  self.assertEqual(result["delivery"],"local_pending")

 def test_gateway_no_credentials_fails_closed(self):
  with self.assertRaises(ValueError): f.prepare_gateway()
 def test_gateway_isolated_home_and_clean_platform_environment(self):
  self.configure()
  from fastapi_app.agent import hermes_config as hc
  project=Path(self.tmp.name)/"project-hermes";project.mkdir()
  (project/"config.yaml").write_text("model: fixture-model\nplatforms:\n  telegram:\n    enabled: true\n")
  with patch.object(hc,"get_hermes_home_path",return_value=project),patch.object(hc,"get_hermes_source_path",return_value=Path(self.tmp.name)/"source"),patch.object(hc,"get_hermes_python_path",return_value=Path(sys.executable)),patch.object(hc,"get_hermes_dependency_store_path",return_value=project/"tools"),patch.dict(os.environ,{"FEISHU_APP_SECRET":"inherited-desktop-secret","TELEGRAM_BOT_TOKEN":"inherited-other-platform"}):
   command,env,home=f.prepare_gateway()
  self.assertNotEqual(home,project)
  self.assertEqual(env["FEISHU_APP_SECRET"],"fixture_secret")
  self.assertNotIn("TELEGRAM_BOT_TOKEN",env)
  self.assertEqual(env["FEISHU_ALLOWED_USERS"],"ou_fixture")
  self.assertEqual(env["HERMES_GATEWAY_LOCK_DIR"],str(home/"gateway-locks"))
  self.assertTrue((home/"skills/prism-project-layout/SKILL.md").exists())
  import yaml
  config=yaml.safe_load((home/"config.yaml").read_text(encoding="utf-8"))
  self.assertTrue(config["platforms"]["feishu"]["enabled"])
  self.assertFalse(config["platforms"]["telegram"]["enabled"])

if __name__=="__main__":unittest.main(verbosity=2)
