import asyncio,json,sys,time,types,unittest
from pathlib import Path
from unittest.mock import AsyncMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi_app.services import feishu_project as f
from platforms.verification import verification_manager

class Redis:
    def __init__(self):self.values={}
    def set(self,key,value,nx=False,ex=None):
        if nx and key in self.values:return False
        self.values[key]=value;return True
    def get(self,key):return self.values.get(key)
    def delete(self,key):self.values.pop(key,None)

class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis=Redis()
        p=patch.object(verification_manager,'_redis',self.redis);p.start();self.addCleanup(p.stop)
        self.status={'configured':True,'notifications_enabled':True,'connected':False}
        p=patch.object(f,'binding_status',return_value=self.status);p.start();self.addCleanup(p.stop)
        self.event={'id':'fixture-private-request','timestamp':'fixture-time','platform':'channels','expires_at':time.time()+120,'cookie':'never-send','code':'123456','message':'never-forward-arbitrary-message'}
        p=patch.object(verification_manager,'get_pending_events',return_value=[self.event]);p.start();self.addCleanup(p.stop)
    async def asyncTearDown(self):await f.stop_verification_notification_relay()

    async def test_private_delivery_deduplicated_without_frontend_poll(self):
        posts=[]
        class Response:
            def raise_for_status(self):pass
            def json(self):return {'code':0,'tenant_access_token':'fixture-token'}
        class Client:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            async def post(self,url,**kwargs):posts.append((url,kwargs));return Response()
        cfg={'PRISM_FEISHU_APP_ID':'fixture-app','PRISM_FEISHU_APP_SECRET':'fixture-secret','PRISM_FEISHU_RECIPIENT_OPEN_ID':'ou_fixture'}
        with patch.object(f,'settings',return_value=cfg),patch('httpx.AsyncClient',return_value=Client()):
            task=asyncio.create_task(f._verification_notification_relay(interval=.01))
            try:
                for _ in range(100):
                    if self.redis.get(f._relay_heartbeat_key):break
                    await asyncio.sleep(.005)
                await asyncio.sleep(.04)
            finally:task.cancel();await asyncio.gather(task,return_exceptions=True)
        self.assertEqual(len(posts),2) # One auth + one DM, not auth on every poll.
        url,request=posts[1];self.assertIn('receive_id_type=open_id',url)
        self.assertEqual(request['json']['receive_id'],'ou_fixture')
        content=request['json']['content']
        for private in ['never-send','123456','fixture-private-request','never-forward-arbitrary-message']:
            self.assertNotIn(private,content)
        self.assertIn('Prism',content)
        result=await f.prism_verification_delivery_status()
        self.assertTrue(result['relay_heartbeat_recent']);self.assertFalse(result['binding']['connected'])

    async def test_no_events_never_requests_auth(self):
        with patch.object(verification_manager,'get_pending_events',return_value=[]),patch('httpx.AsyncClient',side_effect=AssertionError('idle must not call network')):
            result=await f.prism_route_verification_events(send=True)
        self.assertEqual(result['delivery'],'idle')

    async def test_unconfigured_notifications_leave_event_pending(self):
        self.status['configured']=False
        with patch('httpx.AsyncClient',side_effect=AssertionError('no explicit binding')):
            result=await f.prism_route_verification_events(send=True)
        self.assertEqual(result['pending'],1);self.assertEqual(result['delivery'],'local_pending')
        self.assertEqual(self.redis.values,{})

    async def test_start_idempotent_stop_cancels(self):
        with patch.object(f,'prism_route_verification_events',new=AsyncMock(return_value={'pending':0,'delivered':0,'delivery':'idle'})):
            one=f.start_verification_notification_relay();two=f.start_verification_notification_relay()
            self.assertIs(one,two);await asyncio.sleep(.01)
            await f.stop_verification_notification_relay();self.assertTrue(one.cancelled())

    async def test_failure_retries_next_tick_without_erasing_pending(self):
        calls=AsyncMock(side_effect=[RuntimeError('fixture transient failure'),{'pending':1,'delivered':0,'delivery':'local_pending'}])
        with patch.object(f,'prism_route_verification_events',new=calls):
            task=asyncio.create_task(f._verification_notification_relay(interval=.01))
            try:
                for _ in range(100):
                    if self.redis.get(f._relay_heartbeat_key):break
                    await asyncio.sleep(.005)
            finally:task.cancel();await asyncio.gather(task,return_exceptions=True)
        self.assertGreaterEqual(calls.await_count,2)
        self.assertEqual(json.loads(self.redis.get(f._relay_heartbeat_key))['pending'],1)

if __name__=='__main__':unittest.main(verbosity=2)
