import asyncio,hashlib,json,os,sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi import FastAPI
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi_app.api.v1.verification.router import router
from fastapi_app.services import verification_callback as callback
from platforms.verification import verification_manager as manager

class CallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:manager.redis.ping()
        except Exception:self.skipTest('Redis unavailable')
        self.old_prefix=manager.prefix;self.old_index=manager.index_key
        self.prefix='prism:verification:callback-fixture:'+uuid.uuid4().hex+':'
        manager.prefix=self.prefix;manager.index_key=self.prefix+'pending'
        self.app=FastAPI();self.app.include_router(router,prefix='/api/v1')
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://fixture')
        self.token='fixture-callback-authentication-token-32bytes'
        self.patcher=patch.object(callback,'settings',return_value={'PRISM_VERIFICATION_CALLBACK_TOKEN':self.token})
        self.patcher.start()
    async def asyncTearDown(self):
        if hasattr(self,'client'):await self.client.aclose();self.patcher.stop()
        if hasattr(self,'prefix'):
            keys=list(manager.redis.scan_iter(self.prefix+'*'))
            if keys:manager.redis.delete(*keys)
            manager.prefix=self.old_prefix;manager.index_key=self.old_index
    def event(self):
        e=manager.request_verification('fixture-request','channels',code_length=6)
        ref=hashlib.sha256((e['id']+e['timestamp']).encode()).hexdigest()[:20]
        return e,ref
    async def post(self,ref,code='123456',authorized=True):
        headers={'Authorization':'Bearer '+self.token} if authorized else {}
        return await self.client.post('/api/v1/verification/callback',json={'event_ref':ref,'code':code},headers=headers)
    async def test_authenticated_callback_delivers_once_to_original_waiter(self):
        event,ref=self.event();response=await self.post(ref)
        self.assertEqual(response.status_code,200);self.assertNotIn('123456',response.text)
        self.assertEqual((await self.post(ref)).status_code,410)
        self.assertEqual(await manager.wait_for_code(event['id'],timeout=1),'123456')
    async def test_missing_auth_cannot_submit(self):
        event,ref=self.event();self.assertEqual((await self.post(ref,authorized=False)).status_code,401)
        self.assertEqual(len(manager.get_pending_events()),1)
    async def test_invalid_code_not_echoed_and_request_survives(self):
        _,ref=self.event();response=await self.post(ref,'SENSITIVE_INVALID_CODE')
        self.assertEqual(response.status_code,400);self.assertNotIn('SENSITIVE_INVALID_CODE',response.text)
        self.assertEqual(len(manager.get_pending_events()),1)
    async def test_parallel_replies_accept_exactly_one(self):
        _,ref=self.event();results=await asyncio.gather(*(self.post(ref) for _ in range(16)))
        self.assertEqual(sum(r.status_code==200 for r in results),1)
        self.assertEqual(manager.redis.llen(manager._key('fixture-request','code')),1)

if __name__=='__main__':unittest.main(verbosity=2)
