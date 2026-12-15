import asyncio
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi_app.services import douyin_identity_sync as sync


def cookie(name,value):return {'name':name,'value':value,'domain':'.douyin.com','path':'/','expires':-1}

class Manager:
    def __init__(self,path):self.path=path;self.accounts={}
    def add(self,ident):
        self.accounts[ident]={'account_id':ident,'platform':'douyin','user_id':ident,'cookie_file':ident+'.json'}
        data={'cookies':[cookie('sessionid','login-'+ident),cookie('uid_tt','uid-'+ident)],'origins':[{'origin':'https://creator.douyin.com','localStorage':[{'name':'onboarding','value':'retained'}]}],'user_info':{'user_id':ident},'metadata':'retained'}
        (self.path/(ident+'.json')).write_text(json.dumps(data),encoding='utf-8')
    def get_account_by_id(self,ident):return self.accounts.get(ident)
    def list_flat_accounts(self):return list(self.accounts.values())
    def get_account_binding(self,ident):return {'persona_profile_id':'profile-'+ident}
    def _resolve_cookie_path(self,name):return self.path/name
    def _build_cookie_filename(self,p,u):return u+'.json'
    def _read_cookie_file(self,name):return json.loads((self.path/name).read_text(encoding='utf-8'))

class Context:
    def __init__(self,ident):
        self.jar=[cookie('sessionid','profile-login-'+ident),cookie('uid_tt','uid-'+ident),cookie('UIFID_TEMP','own-uifid-'+ident),cookie('s_v_web_id','own-fp-'+ident),cookie('msToken','own-token-'+ident)]
        self.new_page=AsyncMock(side_effect=AssertionError('No navigation needed for existing UIFID'))
        self.add_init_script=AsyncMock()
    async def cookies(self):return list(self.jar)
    async def add_cookies(self,cookies):self.jar.extend(cookies)

class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        sync._locks.clear();sync._attempts.clear()
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.manager=Manager(Path(self.temp.name));self.manager.add('A');self.manager.add('B')
        self.contexts={x:Context(x) for x in ('A','B')}
        self.client=types.SimpleNamespace(get_profile_required=AsyncMock(return_value={'status':'running'}),attach=AsyncMock(side_effect=lambda pid,**kw:{'wsUrl':pid}))
        async def connect(ws):return types.SimpleNamespace(contexts=[self.contexts[ws.removeprefix('profile-')]])
        self.pw=types.SimpleNamespace(chromium=types.SimpleNamespace(connect_over_cdp=AsyncMock(side_effect=connect)),stop=AsyncMock())
        driver=types.SimpleNamespace(start=AsyncMock(return_value=self.pw))
        for target,value in [('fastapi_app.services.persona_client.PersonaClient',lambda:self.client),('playwright.async_api.async_playwright',lambda:driver),('fastapi_app.services.douyin_identity_sync._BACKUP_ROOT',Path(self.temp.name)/'backups')]:
            p=patch(target,value);p.start();self.addCleanup(p.stop)

    async def test_existing_profile_saved_without_navigation_or_auth_overwrite(self):
        result=await sync.sync_account_http_identity('A',automatic=True,manager=self.manager)
        self.assertTrue(result['ready']);self.assertTrue(result['changed'])
        data=self.manager._read_cookie_file('A.json');jar={c['name']:c['value'] for c in data['cookies']}
        self.assertEqual(jar['UIFID_TEMP'],'own-uifid-A');self.assertEqual(jar['sessionid'],'login-A')
        self.assertEqual(data['metadata'],'retained');self.assertEqual(data['origins'][0]['localStorage'][0]['value'],'retained')
        self.contexts['A'].new_page.assert_not_awaited();self.pw.stop.assert_awaited_once()
        result=await sync.sync_account_http_identity('A',automatic=True,manager=self.manager)
        self.assertEqual(result['reason'],'already_saved');self.client.attach.assert_awaited_once()

    async def test_64_same_account_requests_sync_once(self):
        results=await asyncio.gather(*(sync.sync_account_http_identity('A',automatic=True,manager=self.manager) for _ in range(64)))
        self.assertTrue(all(r['ready'] for r in results));self.client.attach.assert_awaited_once()

    async def test_different_accounts_are_not_globally_serialized(self):
        state={'active':0,'peak':0}
        async def connect(ws):
            state['active']+=1;state['peak']=max(state['peak'],state['active']);await asyncio.sleep(.02)
            state['active']-=1;return types.SimpleNamespace(contexts=[self.contexts[ws.removeprefix('profile-')]])
        self.pw.chromium.connect_over_cdp.side_effect=connect
        await asyncio.gather(*(sync.sync_account_http_identity(x,automatic=True,manager=self.manager) for x in ('A','B')))
        self.assertEqual(state['peak'],2)
        for x in ('A','B'):
            self.assertIn('own-uifid-'+x,json.dumps(self.manager._read_cookie_file(x+'.json')))

    async def test_missing_identity_has_cooldown_and_no_fake_cookie(self):
        self.contexts['A'].jar=[c for c in self.contexts['A'].jar if c['name']!='UIFID_TEMP']
        old=(self.manager.path/'A.json').read_bytes()
        with patch.object(sync,'capture_douyin_web_identity',new=AsyncMock(return_value=False)) as visit:
            first=await sync.sync_account_http_identity('A',automatic=True,manager=self.manager)
            second=await sync.sync_account_http_identity('A',automatic=True,manager=self.manager)
        self.assertFalse(first['ready']);self.assertTrue(second['cooldown']);visit.assert_awaited_once()
        self.client.attach.assert_awaited_once();self.assertEqual(old,(self.manager.path/'A.json').read_bytes())

    async def test_mismatched_profile_fails_closed(self):
        self.contexts['A'].jar=[cookie('uid_tt','foreign-user')]
        old=(self.manager.path/'A.json').read_bytes()
        result=await sync.sync_account_http_identity('A',automatic=True,manager=self.manager)
        self.assertEqual(result['reason'],'profile_identity_mismatch');self.assertEqual(old,(self.manager.path/'A.json').read_bytes())

    async def test_no_bound_profile_does_not_create_new_identity(self):
        self.manager.get_account_binding=lambda _:{}
        result=await sync.sync_account_http_identity('A',manager=self.manager)
        self.assertEqual(result['reason'],'existing_profile_required');self.client.attach.assert_not_awaited()

    async def test_concurrent_login_file_change_not_overwritten(self):
        path=self.manager.path/'A.json'
        async def connect(ws):
            path.write_text('{"new_login":"must-retain"}',encoding='utf-8')
            return types.SimpleNamespace(contexts=[self.contexts['A']])
        self.pw.chromium.connect_over_cdp.side_effect=connect
        result=await sync.sync_account_http_identity('A',manager=self.manager)
        self.assertFalse(result['ready']);self.assertEqual(json.loads(path.read_text()),{'new_login':'must-retain'})

    async def test_common_tool_schema_and_invocation(self):
        from fastapi_app.services.analytics_tools import sync_douyin_http_login_state
        from fastapi_app.services.tool_catalog import get
        spec=get('sync_douyin_http_login_state')
        self.assertIn('account_ids',spec.parameters['properties'])
        self.assertIn('visit_main_site',spec.parameters['properties'])
        with patch('myUtils.cookie_manager.cookie_manager',self.manager):
            result=await sync_douyin_http_login_state(account_ids=['A'],visit_main_site=False)
        self.assertTrue(result['success']);self.assertEqual(result['total'],1);self.assertEqual(result['changed'],1)


if __name__=='__main__':unittest.main(verbosity=2)
