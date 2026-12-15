import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import httpx
from douyin_tiktok_api.routing import APIS, VersionGateway, read_modes, routing_status, set_api_mode


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {
            'PRISM_DTK_ROUTING_FILE': str(Path(self.tmp.name) / 'routing.json'),
            'PRISM_DTK_V5_API_KEY': 'fixture-service-key',
            'PRISM_DTK_V5_BASE_URL': 'http://v5.fixture',
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.v4_calls, self.v5_calls = [], []
        self.status = 200
        self.bad_shape = False
        self.mismatched_id = False
        self.clock = 100
        v4, v5 = FastAPI(), FastAPI()

        @v4.api_route('/{path:path}', methods=['GET', 'POST'])
        async def legacy(request: Request, path: str):
            self.v4_calls.append((request.method, path, request.url.query, await request.body()))
            return {'code': 200, 'data': {'fixture': 'v4'}}

        @v5.get('/api/v1/{platform}/video')
        async def modern(request: Request, platform: str):
            self.v5_calls.append(request)
            if self.status != 200:
                return JSONResponse({'success': False, 'error': {'code': 'fixture'}}, status_code=self.status)
            if self.bad_shape:
                return {'success': True, 'data': {}, 'error': None}
            content_id = request.query_params['aweme_id']
            key = {'douyin': 'aweme_id', 'tiktok': 'id', 'bilibili': 'bvid'}[platform]
            raw = {key: 'different' if self.mismatched_id else content_id, 'desc': 'fixture'}
            return {'success': True, 'data': {'platform': platform, 'content_id': content_id, 'raw': raw}, 'error': None}

        self.gateway = VersionGateway(v4, transport=httpx.ASGITransport(app=v5), clock=lambda: self.clock)
        host = FastAPI()
        host.mount('/api/v1/douyin-tiktok', self.gateway)
        self.client = TestClient(host)
        self.addCleanup(self.client.close)
        for api in APIS:
            set_api_mode(api, 'auto')

    def get(self, api='douyin.video_detail', value='123', **kwargs):
        path, parameter, _ = APIS[api]
        return self.client.get('/api/v1/douyin-tiktok' + path, params={parameter: value}, **kwargs)

    def test_v5_success_preserves_v4_envelope_and_credentials_are_not_forwarded(self):
        response = self.get(headers={'Cookie': 'fixture-account-secret', 'Authorization': 'Bearer caller-secret'})
        self.assertEqual(response.headers['X-Prism-DTK-Version'], 'v5')
        self.assertEqual(response.json()['data']['aweme_detail']['aweme_id'], '123')
        self.assertEqual(response.json()['code'], 200)
        request = self.v5_calls[0]
        self.assertEqual(request.headers['X-API-Key'], 'fixture-service-key')
        self.assertNotIn('Cookie', request.headers)
        self.assertNotIn('Authorization', request.headers)
        self.assertEqual(request.query_params['include_raw'], 'true')
        self.assertEqual(self.v4_calls, [])

    def test_each_platform_has_a_contract_adapter(self):
        tiktok = self.get('tiktok.video_detail').json()['data']
        self.assertEqual(tiktok['itemInfo']['itemStruct']['id'], '123')
        bili = self.get('bilibili.video_detail', 'BVfixture').json()['data']
        self.assertEqual(bili['data']['bvid'], 'BVfixture')

    def test_transient_failure_falls_back_once_with_per_api_cooldown(self):
        self.status = 503
        response = self.get()
        self.assertEqual(response.headers['X-Prism-DTK-Version'], 'v4')
        self.assertEqual(response.headers['X-Prism-DTK-Fallback'], 'upstream_unavailable')
        response = self.get()
        self.assertEqual(response.headers['X-Prism-DTK-Fallback'], 'cooldown')
        self.assertEqual(len(self.v5_calls), 1)
        self.assertEqual(len(self.v4_calls), 2)
        self.status = 200
        self.assertEqual(self.get('tiktok.video_detail').headers['X-Prism-DTK-Version'], 'v5')
        self.clock += 31
        self.assertEqual(self.get().headers['X-Prism-DTK-Version'], 'v5')

    def test_per_api_manual_rollback_does_not_change_other_apis(self):
        set_api_mode('douyin.video_detail', 'v4')
        self.assertEqual(self.get().headers['X-Prism-DTK-Version'], 'v4')
        self.assertEqual(self.get('tiktok.video_detail').headers['X-Prism-DTK-Version'], 'v5')
        set_api_mode('douyin.video_detail', 'auto')
        self.assertEqual(self.get().headers['X-Prism-DTK-Version'], 'v5')

    def test_auth_and_input_errors_are_not_silently_retried(self):
        for status in (400, 401, 403, 404, 422):
            self.status = status
            self.assertEqual(self.get().status_code, status)
        self.assertEqual(self.v4_calls, [])

    def test_pending_rate_limit_bad_shape_and_mismatch_fall_back(self):
        for status in (202, 429, 502):
            self.gateway.cooldowns.clear()
            self.status = status
            self.assertEqual(self.get().headers['X-Prism-DTK-Version'], 'v4')
        self.status = 200
        for name in ('bad_shape', 'mismatched_id'):
            self.gateway.cooldowns.clear()
            setattr(self, name, True)
            self.assertEqual(self.get().headers['X-Prism-DTK-Version'], 'v4')
            setattr(self, name, False)

    def test_timeout_fallback_and_strict_v5_mode(self):
        async def timeout(request):
            raise httpx.ReadTimeout('fixture timeout', request=request)
        self.gateway.transport = httpx.MockTransport(timeout)
        self.assertEqual(self.get().headers['X-Prism-DTK-Version'], 'v4')
        set_api_mode('douyin.video_detail', 'v5')
        self.assertEqual(self.get().status_code, 503)
        self.assertEqual(len(self.v4_calls), 1)

    def test_no_mutations_or_account_bound_queries_are_migrated(self):
        path = '/api/v1/douyin-tiktok/api/douyin/web/fetch_one_video'
        response = self.client.post(path, content=b'fixture-body')
        self.assertEqual(response.headers['X-Prism-DTK-Version'], 'v4')
        self.assertEqual(self.v4_calls[0][-1], b'fixture-body')
        self.client.get(path + '?aweme_id=123&identity=fixture')
        self.client.get(path + '?aweme_id=123&aweme_id=456')
        self.client.get('/api/v1/douyin-tiktok/api/download?url=fixture')
        self.assertEqual(self.v5_calls, [])

    def test_policy_validation_and_missing_credentials(self):
        with self.assertRaises(ValueError):
            set_api_mode('unknown', 'auto')
        with self.assertRaises(ValueError):
            set_api_mode('douyin.video_detail', 'unknown')
        with patch.dict(os.environ, {'PRISM_DTK_V5_API_KEY': ''}):
            self.assertEqual(self.get().headers['X-Prism-DTK-Fallback'], 'not_configured')
            self.assertFalse(routing_status()['data']['v5_configured'])
        Path(os.environ['PRISM_DTK_ROUTING_FILE']).write_text('{bad')
        self.assertTrue(all(mode == 'v4' for mode in read_modes().values()))
        self.assertNotIn('fixture-service-key', json.dumps(routing_status()))


class ToolDiscoveryTests(unittest.TestCase):
    def test_shared_catalog_mcp_and_api_can_discover_and_execute(self):
        from fastapi_app.services import tool_catalog
        from fastapi_app.agent import mcp_server
        from fastapi_app.api.v1.tool_catalog.router import router
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PRISM_DTK_ROUTING_FILE': str(Path(tmp) / 'routing.json')}):
            for name in ('dtk_routing_status', 'dtk_set_api_mode'):
                self.assertIsNotNone(tool_catalog.get(name))
                self.assertIn(name, mcp_server._collect_tools())
            host = FastAPI()
            host.include_router(router, prefix='/api/v1')
            with TestClient(host) as client:
                result = client.post('/api/v1/tool-catalog/dtk_set_api_mode', json={'api': 'douyin.video_detail', 'mode': 'v4'})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(read_modes()['douyin.video_detail'], 'v4')
                self.assertEqual(client.get('/api/v1/tool-catalog/dtk_routing_status').status_code, 200)
            tools = mcp_server._collect_tools()
            result = asyncio.run(mcp_server._call_tool(tools['dtk_set_api_mode'], {'api': 'tiktok.video_detail', 'mode': 'auto'}))
            self.assertFalse(result['isError'])
            self.assertEqual(read_modes()['tiktok.video_detail'], 'auto')


if __name__ == '__main__':
    unittest.main()
