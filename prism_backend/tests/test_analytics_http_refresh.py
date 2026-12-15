"""Douyin/Bilibili analytics remain HTTP-only; failures cannot become empty success."""
import ast
import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import importlib
api=importlib.import_module('fastapi_app.api.v1.analytics.router')

class HttpCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def run_fixture(self, responses):
        crawler=types.SimpleNamespace(set_account_cookie=AsyncMock(), fetch_user_post_videos=AsyncMock(side_effect=responses))
        module=types.SimpleNamespace(DouyinWebCrawler=lambda:crawler)
        with patch.dict(sys.modules,{'crawlers.douyin.web.web_crawler':module}):
            result=await api._collect_douyin_api_posts('sessionid=own-account-fixture','MS4fixture',5,20)
        return result,crawler
    async def test_uses_library_with_isolated_account_cookie(self):
        result,crawler=await self.run_fixture([{'status_code':0,'aweme_list':[{'aweme_id':'fixture'}],'has_more':0}])
        self.assertEqual(result['source'],'douyin_tiktok_api');self.assertEqual(len(result['aweme_list']),1)
        crawler.set_account_cookie.assert_awaited_once_with('sessionid=own-account-fixture')
    async def test_403_is_propagated_not_browser_fallback(self):
        with self.assertRaisesRegex(RuntimeError,'403'):
            await self.run_fixture([RuntimeError('HTTP 403 fixture')])
    async def test_missing_list_is_not_empty_success(self):
        with self.assertRaisesRegex(RuntimeError,'字段缺失'):
            await self.run_fixture([{'status_code':0,'has_more':0}])
    async def test_invalid_platform_status_is_not_success(self):
        with self.assertRaisesRegex(RuntimeError,'有效作品'):
            await self.run_fixture([{'status_code':8,'aweme_list':[]}])
    async def test_confirmed_empty_list_is_valid(self):
        result,_=await self.run_fixture([{'status_code':0,'aweme_list':[],'has_more':0}])
        self.assertEqual(result['aweme_list'],[])
    async def test_repeated_cursor_is_bounded_failure(self):
        with self.assertRaisesRegex(RuntimeError,'游标未推进'):
            await self.run_fixture([{'status_code':0,'aweme_list':[],'has_more':1,'max_cursor':0}])

class ContractTests(unittest.TestCase):
    def test_all_failed_is_failure(self):
        value=api._douyin_collection_response({'success':0,'failed':2,'total':2,'errors':[{'error':'fixture'}]})
        self.assertFalse(value['success']);self.assertEqual(value['error'],'fixture')
    def test_partial_success_is_explicit(self):
        value=api._douyin_collection_response({'success':1,'failed':1,'total':2,'errors':[{'error':'fixture'}]})
        self.assertTrue(value['success']);self.assertIn('部分',value['message'])
    def test_video_payload_collection_has_no_browser_fallback(self):
        tree=ast.parse(Path(api.__file__).read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node,ast.AsyncFunctionDef) and node.name in {'_collect_douyin_tiktok_accounts','_collect_bilibili_accounts','_resolve_douyin_sec_uid'}:
                body=ast.unparse(node)
                for forbidden in ('collect_browser_posts','async_playwright','start_creator_browser','resolve_browser_self_sec_uid'):
                    self.assertNotIn(forbidden,body)

class AutomaticRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def scenario(self, complete, responses, changed=True):
        account={'account_id':'fixture-account','platform':'douyin','user_id':'fixture-owner'}
        cookie={'name':'UIFID_TEMP','value':'fixture-uifid','domain':'.douyin.com'}
        old=({},'old-own-cookie',{'cookies':[cookie] if complete else []})
        new=({},'updated-own-cookie',{'cookies':[cookie]})
        with patch.object(api.cookie_manager,'list_flat_accounts',return_value=[account]), \
             patch('fastapi_app.api.v1.analytics.douyin_account_session.load_douyin_account_session',side_effect=[old,new]), \
             patch.object(api,'_extract_sec_uid_from_cookie',return_value='MS4fixture'), \
             patch('fastapi_app.services.douyin_identity_sync.sync_account_http_identity',new=AsyncMock(return_value={'ready':True,'changed':changed})) as repair, \
             patch.object(api,'_collect_douyin_api_posts',new=AsyncMock(side_effect=responses)) as collect:
            result=await api._collect_douyin_tiktok_accounts()
        return result,repair,collect

    async def test_missing_identity_syncs_before_first_http_request(self):
        result,repair,collect=await self.scenario(False,[{'status_code':0,'aweme_list':[]}])
        self.assertEqual(result['success'],1);self.assertEqual(result['login_states_synced'],1)
        repair.assert_awaited_once();self.assertEqual(collect.call_args.args[0],'updated-own-cookie')

    async def test_complete_identity_does_not_touch_profile(self):
        result,repair,collect=await self.scenario(True,[{'status_code':0,'aweme_list':[]}])
        repair.assert_not_awaited();collect.assert_awaited_once()
        self.assertEqual(result['login_states_synced'],0)

    async def test_403_retries_once_only_after_credentials_change(self):
        result,repair,collect=await self.scenario(True,[RuntimeError('HTTP403 fixture'),{'status_code':0,'aweme_list':[]}])
        self.assertEqual(result['success'],1);self.assertEqual(collect.await_count,2)
        repair.assert_awaited_once();self.assertTrue(repair.call_args.kwargs['force'])
        self.assertEqual(collect.call_args_list[1].args[0],'updated-own-cookie')

    async def test_403_unchanged_identity_not_retried(self):
        result,repair,collect=await self.scenario(True,[RuntimeError('HTTP403 fixture')],changed=False)
        self.assertEqual(result['failed'],1);collect.assert_awaited_once();repair.assert_awaited_once()

    async def test_failed_retry_does_not_loop(self):
        result,repair,collect=await self.scenario(True,[RuntimeError('HTTP403 first'),RuntimeError('HTTP403 still refused')])
        self.assertEqual(result['failed'],1);self.assertEqual(collect.await_count,2);repair.assert_awaited_once()

if __name__=='__main__':unittest.main(verbosity=2)
