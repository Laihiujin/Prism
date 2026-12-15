"""Offline HTTP protocol fixtures, not claims of live platform acceptance."""
import asyncio
import hashlib
import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'douyin_tiktok_api'))
from crawlers.douyin.web import websign
from crawlers.douyin.web.web_crawler import DouyinWebCrawler, DouyinLoginStateRequired


class NativeSignatureTests(unittest.TestCase):
    def test_deterministic_upstream_vector(self):
        query, signature, headers = websign.sign([('aid', '6383'), ('a_bogus', 'a+/=')], 'own-fixture', timestamp=123)
        covered = 'aid=6383&a_bogus=a%2B%2F%3D&uifid=own-fixture&timestamp=123'
        expected = hashlib.md5(('own-fixture_123_'+websign.SALT+'_'+covered).encode()).hexdigest()
        self.assertEqual(signature, expected)
        self.assertEqual(query, covered+'&x-secsdk-web-signature='+expected)
        self.assertEqual(headers['x-secsdk-web-expire'], '123')

    def test_all_official_uifid_spellings(self):
        for name in websign.UIFID_COOKIE_NAMES:
            with self.subTest(name=name):
                self.assertEqual(websign.pick_uifid({name:'own-fixture'}), 'own-fixture')
        self.assertIsNone(websign.pick_uifid({'sessionid':'not-uifid'}))

    def test_uifid_not_duplicated(self):
        query, _, _ = websign.sign([('uifid', 'own-fixture')], 'own-fixture', timestamp=1)
        self.assertEqual([k for k,v in parse_qsl(query)].count('uifid'), 1)

    def test_selected_jar_overrides_shared_token_and_no_double_encoding(self):
        params={'aid':'6383','msToken':'shared-must-not-leak'}
        headers={'User-Agent':'fixture-UA','Cookie':'sessionid=own; UIFID_TEMP=own-id; s_v_web_id=own-fp; msToken=own-token'}
        with patch('crawlers.douyin.web.web_crawler.BogusManager.ab_model_2_endpoint', return_value='a%2B%2F%3D'):
            endpoint, signed = DouyinWebCrawler._signed_web_endpoint('https://www.douyin.com/fixture',params,headers)
        values=dict(parse_qsl(urlsplit(endpoint).query,keep_blank_values=True))
        self.assertEqual(values['a_bogus'],'a+/=')
        self.assertEqual(values['msToken'],'own-token')
        self.assertEqual(values['verifyFp'],'own-fp');self.assertEqual(values['fp'],'own-fp')
        self.assertEqual(values['uifid'],signed['uifid'])
        self.assertEqual(values['x-secsdk-web-signature'],signed['x-secsdk-web-signature'])
        self.assertEqual(params['msToken'],'shared-must-not-leak');self.assertNotIn('uifid',headers)

    def test_no_shared_or_fabricated_identity(self):
        with self.assertRaises(DouyinLoginStateRequired) as raised:
            DouyinWebCrawler._signed_web_endpoint('https://www.douyin.com/fixture',{}, {'User-Agent':'fixture','Cookie':'sessionid=own'})
        self.assertEqual(raised.exception.code, 'login_state_incomplete')
        self.assertEqual(raised.exception.recovery['collector'],'http')

    def test_absent_token_is_empty_not_generated(self):
        with patch('crawlers.douyin.web.web_crawler.BogusManager.ab_model_2_endpoint',return_value='fixture'):
            url,_ = DouyinWebCrawler._signed_web_endpoint('https://www.douyin.com/fixture',{'msToken':'global'}, {'User-Agent':'fixture','Cookie':'uifid=own'})
        self.assertEqual(dict(parse_qsl(urlsplit(url).query,keep_blank_values=True))['msToken'],'')

    def test_models_import_does_not_generate_network_token(self):
        from crawlers.douyin.web.utils import TokenManager
        with patch.object(TokenManager,'gen_real_msToken',side_effect=AssertionError('import-time network forbidden')):
            models=importlib.reload(importlib.import_module('crawlers.douyin.web.models'))
        self.assertEqual(models.BaseRequestModel().msToken,'')


class HttpTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_signature_headers_reach_http_transport(self):
        captured=[]
        class Transport:
            def __init__(self,**kwargs):captured.append(kwargs['crawler_headers'])
            async def __aenter__(self):return self
            async def __aexit__(self,*args):return False
            async def fetch_get_json(self,url):captured.append(url);return {'status_code':0,'aweme_list':[]}
        c=DouyinWebCrawler();await c.set_account_cookie('sessionid=own; UIFID_TEMP=own-id')
        with patch('crawlers.douyin.web.web_crawler.BaseCrawler',Transport):
            self.assertEqual((await c.fetch_user_post_videos('MS4fixture',0,20))['status_code'],0)
            self.assertEqual((await c.fetch_one_video('fixture'))['status_code'],0)
        for headers,url in zip(captured[::2],captured[1::2]):
            self.assertEqual(headers['uifid'],'own-id')
            self.assertIn('x-secsdk-web-signature=',url)

    async def test_missing_identity_never_opens_http_or_browser(self):
        c=DouyinWebCrawler();await c.set_account_cookie('sessionid=own')
        with patch('crawlers.douyin.web.web_crawler.BaseCrawler',side_effect=AssertionError('must preflight')):
            with self.assertRaises(DouyinLoginStateRequired):await c.fetch_user_post_videos('MS4fixture',0,20)

    async def test_64_accounts_keep_independent_signatures_and_concurrency(self):
        state={'active':0,'peak':0};records=[]
        class Transport:
            def __init__(self,**kwargs):self.headers=kwargs['crawler_headers']
            async def __aenter__(self):return self
            async def __aexit__(self,*args):return False
            async def fetch_get_json(self,url):
                state['active']+=1;state['peak']=max(state['peak'],state['active'])
                await asyncio.sleep(.02)
                records.append((self.headers,dict(parse_qsl(urlsplit(url).query))))
                state['active']-=1
                return {'status_code':0,'aweme_list':[]}
        async def one(i):
            c=DouyinWebCrawler();await c.set_account_cookie(f'sessionid=account-{i}; UIFID_TEMP=id-{i}; msToken=token-{i}')
            await c.fetch_user_post_videos(f'MS4fixture-{i}',0,20)
        with patch('crawlers.douyin.web.web_crawler.BaseCrawler',Transport):await asyncio.gather(*(one(i) for i in range(64)))
        self.assertEqual(state['peak'],64);self.assertEqual(len(records),64)
        for headers,params in records:
            identity=params['sec_user_id'].rsplit('-',1)[1]
            self.assertEqual(headers['uifid'],f'id-{identity}')
            self.assertEqual(params['msToken'],f'token-{identity}')
        print('HTTP fixture: accounts=64 peak_inflight=64 isolated_jars=64')


if __name__=='__main__':unittest.main(verbosity=2)
