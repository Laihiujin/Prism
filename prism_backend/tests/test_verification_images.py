import asyncio,base64,json,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from platforms import verification_images as images
from platforms.verification import verification_manager
from fastapi_app.services import feishu_project as f
from test_verification_notification_relay import Redis

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a6u0AAAAASUVORK5CYII=')

class ImageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        p=patch.object(images,'IMAGE_ROOT',Path(self.temp.name));p.start();self.addCleanup(p.stop)
        self.event={'id':'fixture-image-request','timestamp':'fixture-time','expires_at':time.time()+100,'platform':'channels'}
        self.redis=Redis();p=patch.object(verification_manager,'_redis',self.redis);p.start();self.addCleanup(p.stop)
        p=patch.object(verification_manager,'get_pending_events',return_value=[self.event]);p.start();self.addCleanup(p.stop)
    async def test_image_bound_to_request_rejects_traversal_expiry_and_oversize(self):
        self.event['image_ref']=images.save_image(self.event,PNG)
        self.assertEqual(images.read_image(self.event),PNG)
        for altered in [{**self.event,'image_ref':'../secret'},{**self.event,'id':'other-request'}, {**self.event,'expires_at':0}]:
            with self.assertRaises(ValueError):images.read_image(altered)
        with self.assertRaises(ValueError):images.save_image(self.event,images.PNG_HEADER+b'x'*images.MAX_IMAGE_BYTES)
        images.delete_image(self.event);self.assertEqual(list(Path(self.temp.name).iterdir()),[])

    async def send_fixture(self,mode):
        self.event.update(image_ref=images.save_image(self.event,PNG),image_status='ready')
        cfg={'PRISM_FEISHU_APP_ID':'fixture-app','PRISM_FEISHU_APP_SECRET':'fixture-secret',
             'PRISM_FEISHU_RECIPIENT_TYPE':mode,'PRISM_FEISHU_RECIPIENT_OPEN_ID':'ou_fixture',
             'PRISM_FEISHU_RECIPIENT_CHAT_ID':'oc_fixture','PRISM_FEISHU_ALLOW_GROUP':'1'}
        posts=[]
        class Response:
            def __init__(self,data):self.data=data
            def raise_for_status(self):pass
            def json(self):return self.data
        class Client:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            async def post(self,url,**kwargs):
                posts.append((url,kwargs))
                if '/auth/' in url:return Response({'code':0,'tenant_access_token':'fixture-token'})
                if url.endswith('/images'):return Response({'code':0,'data':{'image_key':'fixture-image-key'}})
                return Response({'code':0})
        with patch.object(f,'settings',return_value=cfg),patch.object(f,'binding_status',return_value={'configured':True,'notifications_enabled':True}),patch('httpx.AsyncClient',return_value=Client()):
            result=await f.prism_route_verification_events(send=True)
        self.assertEqual(result['images_delivered'],1);self.assertEqual(len(posts),3)
        self.assertEqual(posts[1][1]['files']['image'][1],PNG)
        url,request=posts[2];self.assertTrue(url.endswith('receive_id_type='+mode))
        self.assertEqual(request['json']['msg_type'],'image')
        self.assertEqual(request['json']['receive_id'],'oc_fixture' if mode=='chat_id' else 'ou_fixture')
        self.assertEqual(json.loads(request['json']['content']),{'image_key':'fixture-image-key'})
        self.assertNotIn('fixture-image-request',json.dumps(result))
        return result

    async def test_upload_and_send_image_to_explicit_private_recipient(self):
        self.assertEqual((await self.send_fixture('open_id'))['delivery'],'private_dm')
    async def test_upload_and_send_image_to_explicit_group(self):
        self.assertEqual((await self.send_fixture('chat_id'))['delivery'],'group')
    async def test_pending_capture_does_not_send_text_before_image_ready(self):
        self.event['image_status']='pending'
        with patch.object(f,'binding_status',return_value={'configured':True,'notifications_enabled':True}),patch('httpx.AsyncClient',side_effect=AssertionError('image still pending')):
            result=await f.prism_route_verification_events(send=True)
        self.assertEqual(result['delivered'],0)

if __name__=='__main__':unittest.main(verbosity=2)
