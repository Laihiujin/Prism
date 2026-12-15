import asyncio
import unittest
from unittest.mock import AsyncMock, patch
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from automation_worker import worker
from fastapi_app.services.creator_runtime import seed_empty_profile

class Page:
    def is_closed(self): return False
    async def goto(self,*a,**k): raise AssertionError('same session must not navigate again')

class CreatorPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old=worker.sessions.copy();worker.sessions.clear();worker._creator_account_locks.clear()
    async def asyncTearDown(self):
        worker.sessions.clear();worker.sessions.update(self.old);worker._creator_account_locks.clear()
    async def test_same_account_100_requests_one_launch_same_session(self):
        count=0
        async def launch(req):
            nonlocal count;count+=1;await asyncio.sleep(.01)
            worker.sessions['fixture']={'type':'creator_center','account_id':req.account_id,'platform':req.platform,'page':Page(),'persistent':True,'profile_url':'https://fixture.test/','browser_id':'same'}
            return {'success':True,'data':{'session_id':'fixture'}}
        req=worker.OpenCreatorCenterRequest(platform='xiaohongshu',account_id='fixture',storage_state={},url='https://fixture.test/')
        with patch.object(worker,'_current_creator_browser_id',return_value='same'), patch.object(worker,'_open_creator_center',side_effect=launch):
            rows=await asyncio.gather(*(worker.open_creator_center(req) for _ in range(100)))
        self.assertEqual(count,1);self.assertTrue(all(r['data']['session_id']=='fixture' for r in rows))
    async def test_different_accounts_launch_concurrently(self):
        active=peak=0
        async def launch(req):
            nonlocal active,peak;active+=1;peak=max(peak,active);await asyncio.sleep(.02);active-=1
            return {'success':True,'data':{'session_id':req.account_id}}
        with patch.object(worker,'_open_creator_center',side_effect=launch):
            rows=await asyncio.gather(*(worker.open_creator_center(worker.OpenCreatorCenterRequest(platform='xiaohongshu',account_id=str(n),storage_state={})) for n in range(100)))
        self.assertEqual(len(rows),100);self.assertGreater(peak,20)
        print('CONCURRENT_CREATOR launches=100 peak='+str(peak))
    async def test_seed_never_overwrites_existing_cookies_or_origin(self):
        context=AsyncMock();context.cookies.return_value=[{'name':'current','value':'fresh'}]
        await seed_empty_profile(context,{'cookies':[{'name':'current','value':'stale'}],'origins':[]})
        context.add_cookies.assert_not_called();context.add_init_script.assert_not_called()
    async def test_seed_local_storage_does_not_inject_init_script(self):
        page = AsyncMock()
        context = AsyncMock()
        context.cookies.return_value = []
        context.new_page.return_value = page
        await seed_empty_profile(context, {
            'cookies': [{'name': 'session', 'value': '1', 'domain': '.example.com', 'path': '/'}],
            'origins': [{'origin': 'https://example.com', 'localStorage': [{'name': 'k', 'value': 'v'}]}],
        })
        context.add_init_script.assert_not_called()
        context.add_cookies.assert_awaited()
        page.evaluate.assert_awaited()
        page.goto.assert_awaited()
    async def test_creator_browser_switch_does_not_reuse_the_old_session(self):
        closed = []
        async def cleanup(sid, session):
            closed.append(sid)
        async def launch(req):
            return {'success': True, 'data': {'session_id': 'new'}}
        worker.sessions['old'] = {
            'type': 'creator_center', 'account_id': 'fixture', 'platform': 'xiaohongshu',
            'page': Page(), 'browser_id': 'old-browser', 'profile_url': 'https://fixture.test/',
        }
        req = worker.OpenCreatorCenterRequest(platform='xiaohongshu', account_id='fixture', storage_state={}, url='https://fixture.test/')
        with patch.object(worker, '_current_creator_browser_id', return_value='new-browser'), \
             patch.object(worker, '_cleanup_session', side_effect=cleanup), \
             patch.object(worker, '_open_creator_center', side_effect=launch):
            result = await worker.open_creator_center(req)
        self.assertEqual(closed, ['old'])
        self.assertEqual(result['data']['session_id'], 'new')
        self.assertNotIn('old', worker.sessions)
    async def test_close_all_creator_sessions_keeps_login_sessions(self):
        worker.sessions['a'] = {'type': 'creator_center'}
        worker.sessions['b'] = {'type': 'creator_center'}
        worker.sessions['login'] = {'type': 'login'}
        async def cleanup(sid, session):
            if sid == 'a':
                raise RuntimeError('boom')
        with patch.object(worker, '_cleanup_session', side_effect=cleanup):
            result = await worker.close_all_creator_centers()
        self.assertTrue(result['success'])
        self.assertEqual(result['closed'], 1)
        self.assertIn('a', worker.sessions)
        self.assertNotIn('b', worker.sessions)
        self.assertIn('login', worker.sessions)
    async def test_seed_only_into_empty_profile(self):
        context=AsyncMock();context.cookies.return_value=[]
        await seed_empty_profile(context,{'cookies':[{'name':'legacy'}],'origins':[]})
        context.add_cookies.assert_awaited_once()
    async def test_seed_replaces_weibo_visitor_cookies_with_auth_cookies(self):
        context = AsyncMock()
        context.cookies.return_value = [
            {'name': 'SUB', 'value': '_2AkM_visitor_token', 'domain': '.weibo.com', 'path': '/'},
            {'name': 'SUBP', 'value': 'visitor_subp', 'domain': '.weibo.com', 'path': '/'},
            {'name': 'other', 'value': 'keep', 'domain': '.weibo.com', 'path': '/'},
        ]
        incoming = [
            {'name': 'SUB', 'value': '_2A25_real_user_token', 'domain': '.weibo.com', 'path': '/'},
            {'name': 'SUBP', 'value': 'real_subp', 'domain': '.weibo.com', 'path': '/'},
            {'name': 'other', 'value': 'stale', 'domain': '.weibo.com', 'path': '/'},
        ]
        await seed_empty_profile(context, {'cookies': incoming, 'origins': []})
        context.add_cookies.assert_awaited_once()
        seeded = context.add_cookies.call_args.args[0]
        seeded_names = [c['name'] for c in seeded]
        self.assertEqual(seeded_names, ['SUB', 'SUBP'])
    async def test_seed_does_not_overwrite_existing_weibo_auth_sub(self):
        context = AsyncMock()
        context.cookies.return_value = [
            {'name': 'SUB', 'value': '_2A25_live_user', 'domain': '.weibo.com', 'path': '/'},
        ]
        incoming = [
            {'name': 'SUB', 'value': '_2A25_older_file', 'domain': '.weibo.com', 'path': '/'},
        ]
        await seed_empty_profile(context, {'cookies': incoming, 'origins': []})
        context.add_cookies.assert_not_called()
    async def test_cleanup_uses_profile_owner_and_preserves_profile(self):
        backend=AsyncMock();session=object()
        await worker._cleanup_session('fixture',{'type':'creator_center','owned_backend':backend,'owned_browser_session':session})
        backend.stop.assert_awaited_once_with(session)

class PersonaIdentityUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_engine_update_preserves_generated_identity(self):
        from fastapi_app.services.persona_client import PersonaClient
        client=PersonaClient(enabled=True)
        generated={'id':'fixture','name':'fixture','userAgent':'coherent-UA','screen':'1920x1080'}
        http=AsyncMock();response=__import__('unittest').mock.Mock(status_code=200)
        response.json.return_value=generated
        http.post.return_value=response;http.put.return_value=response
        http.__aenter__.return_value=http
        with patch.object(client,'get_profile_required',AsyncMock(return_value=generated)), patch('fastapi_app.services.persona_client.httpx.AsyncClient',return_value=http):
            await client.create_profile('fixture',engine='playwright')
        payload=http.put.call_args.kwargs['json']
        self.assertEqual(payload['userAgent'],'coherent-UA');self.assertEqual(payload['name'],'fixture')
        self.assertEqual(payload['engine'],'playwright')
    async def test_update_preserves_fingerprint_and_profile_name(self):
        from fastapi_app.services.persona_client import PersonaClient
        client=PersonaClient(enabled=True);generated={'id':'fixture','name':'fixture','userAgent':'coherent-UA'}
        http=AsyncMock();response=__import__('unittest').mock.Mock(status_code=200)
        response.json.return_value=generated;http.put.return_value=response;http.__aenter__.return_value=http
        with patch.object(client,'get_profile_required',AsyncMock(return_value=generated)), patch('fastapi_app.services.persona_client.httpx.AsyncClient',return_value=http):
            await client.update_profile('fixture',engine='playwright')
        self.assertEqual(http.put.call_args.kwargs['json'],{**generated,'engine':'playwright'})

if __name__=='__main__':unittest.main(verbosity=2)
