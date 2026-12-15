"""Read-only desktop identity, failure isolation and real concurrent I/O tests."""
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(os.environ.get('PRISM_TEST_ROOT',Path(__file__).resolve().parents[2]))
SOURCE=Path(os.environ.get('PRISM_HANDSHAKE_SOURCE_ROOT',ROOT))
sys.path.insert(0,str(ROOT/'prism_backend'))
def load(name,rel):
    spec=importlib.util.spec_from_file_location(name,SOURCE/rel)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module);return module
config=load('fastapi_app.agent.hermes_config','prism_backend/fastapi_app/agent/hermes_config.py')
desktop=load('fastapi_app.agent.hermes_desktop','prism_backend/fastapi_app/agent/hermes_desktop.py')

class ConfigIsolationTests(unittest.TestCase):
    def test_manifest_snapshot_wins_over_old_inherited_default_source(self):
        root=Path(tempfile.gettempdir())/'prism-source-test'
        recorded=str(root/'runtime-data/components/hermes-agent/versions'/'a')
        with patch.object(config,'get_repo_root',return_value=root),patch.object(config,'_runtime_manifest_environment',return_value={'PRISM_HERMES_SOURCE':recorded}),patch.dict(os.environ,{'PRISM_HERMES_SOURCE':str(root/'tools/hermes-agent')},clear=True):
            self.assertEqual(str(config.get_hermes_source_path()),recorded)
    def test_next_managed_update_wins_over_previous_managed_environment(self):
        root=Path(tempfile.gettempdir())/'prism-source-test'
        versions=root/'runtime-data/components/hermes-agent/versions'
        with patch.object(config,'get_repo_root',return_value=root),patch.object(config,'_runtime_manifest_environment',return_value={'PRISM_HERMES_SOURCE':str(versions/'new')}),patch.dict(os.environ,{'PRISM_HERMES_SOURCE':str(versions/'old')},clear=True):
            self.assertEqual(config.get_hermes_source_path(),versions/'new')
    def test_explicit_nondefault_source_retains_priority(self):
        with patch.object(config,'_runtime_manifest_environment',return_value={'PRISM_HERMES_SOURCE':'snapshot'}),patch.dict(os.environ,{'PRISM_HERMES_SOURCE':'custom-independent'},clear=True):
            self.assertEqual(str(config.get_hermes_source_path()),'custom-independent')
    def test_gateway_lock_is_not_user_global_namespace(self):
        with patch.object(config,'get_hermes_home_path',return_value=Path('/prism/home')),patch.dict(os.environ,{'HERMES_GATEWAY_LOCK_DIR':'/desktop/global'},clear=True):
            self.assertEqual(config.get_hermes_gateway_lock_path(),Path('/prism/home/gateway-locks'))

class DesktopHandshakeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name);self.token='fixture-temporary-rendezvous-token'
        self.active=0;self.peak=0;self.delay=.02;self.wrong=False;self.reject=False
        self.received=[]
        self.server=await asyncio.start_server(self.handler,'127.0.0.1',0)
        self.port=self.server.sockets[0].getsockname()[1]
        self.write_record()
        self.env=patch.dict(os.environ,{'PRISM_HERMES_DESKTOP_LOCK_DIR':str(self.dir)});self.env.start();self.addCleanup(self.env.stop)
        self.private=patch.object(desktop,'get_hermes_gateway_lock_path',return_value=self.dir/'private');self.private.start();self.addCleanup(self.private.stop)
    async def asyncTearDown(self):
        await desktop.close_desktop_handshake_client()
        self.server.close();await self.server.wait_closed()
    def write_record(self,**extra):
        record={'role':'desktop-serve','pid':os.getpid(),'host':'127.0.0.1','port':self.port,'protocolVersion':1,
                'tokenFingerprint':hashlib.sha256(self.token.encode()).hexdigest()[:16],**extra}
        (self.dir/'host-desktop-serve.json').write_text(json.dumps(record))
        (self.dir/'host-desktop-serve.token').write_text(self.token)
        for path in [self.dir,self.dir/'host-desktop-serve.json',self.dir/'host-desktop-serve.token']:path.chmod(0o700 if path.is_dir() else 0o600)
    async def handler(self,reader,writer):
        self.active+=1;self.peak=max(self.peak,self.active)
        try:
            request=await reader.readuntil(b'\r\n\r\n')
            line=request.decode().splitlines()[0];path=line.split()[1]
            self.received.append(path)
            await asyncio.sleep(self.delay)
            code=200
            if path=='/api/host/identity':
                if self.reject or ('X-Hermes-Session-Token: '+self.token).lower() not in request.decode().lower():code=401
                body={'ok':True,'pid':os.getpid()+int(self.wrong),'role':'desktop-serve','protocolVersion':1}
            elif path=='/api/status':body={'hermes_home':str(self.dir/'desktop-home')}
            else:body={'ok':True,'version':'fixture','commit':'fixture'}
            payload=json.dumps(body).encode()
            writer.write(f'HTTP/1.1 {code} OK\r\nContent-Length: {len(payload)}\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n'.encode()+payload)
            await writer.drain()
        except (ConnectionError,asyncio.IncompleteReadError):pass
        finally:
            self.active-=1;writer.close()
    async def test_success_never_returns_ephemeral_token(self):
        result=await desktop.handshake_desktop()
        self.assertTrue(result['connected']);self.assertEqual(result['desktop']['pid'],os.getpid())
        self.assertFalse(result['shared_runtime']);self.assertNotIn(self.token,json.dumps(result))
        self.assertEqual(set(self.received),{'/api/host/identity','/api/health','/api/status'})
    async def test_identity_mismatch_isolated(self):
        self.wrong=True;result=await desktop.handshake_desktop()
        self.assertFalse(result['connected']);self.assertEqual(result['reason'],'desktop_identity_mismatch')
    async def test_auth_failure_does_not_fallback_to_shared_home(self):
        self.reject=True;result=await desktop.handshake_desktop()
        self.assertFalse(result['connected']);self.assertEqual(result['reason'],'desktop_auth_or_health_rejected')
    async def test_missing_desktop_is_optional(self):
        (self.dir/'host-desktop-serve.json').unlink();result=await desktop.handshake_desktop()
        self.assertFalse(result['connected']);self.assertEqual(result['reason'],'desktop_not_running')
    async def test_timeout_does_not_block_other_async_work(self):
        self.delay=.3;tick=[]
        async def ticker():
            for n in range(10):await asyncio.sleep(.01);tick.append(n)
        result,_=await asyncio.gather(desktop.handshake_desktop(.1),ticker())
        self.assertEqual(result['reason'],'desktop_timeout');self.assertEqual(len(tick),10)
    async def test_cancellation_propagates(self):
        self.delay=.3;task=asyncio.create_task(desktop.handshake_desktop())
        await asyncio.sleep(.02);task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
    async def test_untrusted_redirect_does_not_forward_token(self):
        self.write_record(host='example.test')
        result=await desktop.handshake_desktop();self.assertFalse(result['connected']);self.assertFalse(self.received)
    async def test_no_shared_gateway_namespace(self):
        with patch.object(desktop,'get_hermes_gateway_lock_path',return_value=self.dir):
            result=await desktop.handshake_desktop()
        self.assertFalse(result['connected']);self.assertFalse(self.received)
    async def test_100_concurrent_handshakes_preserve_event_loop_progress(self):
        # Hold responses long enough to measure overlap rather than local
        # descriptor I/O timing; no production capacities are changed.
        self.delay=.15
        ticks=0;done=False
        async def ticker():
            nonlocal ticks
            while not done:await asyncio.sleep(.005);ticks+=1
        tick=asyncio.create_task(ticker());start=time.monotonic()
        results=await asyncio.gather(*(desktop.handshake_desktop(5) for _ in range(100)))
        done=True;await tick
        elapsed=time.monotonic()-start
        self.assertTrue(all(r['connected'] for r in results),[r.get('reason') for r in results if not r['connected']])
        self.assertGreaterEqual(self.peak,32);self.assertGreater(ticks,2)
        print(f'CONCURRENT_HANDSHAKE count=100 requests={len(self.received)} peak_http={self.peak} event_loop_ticks={ticks} elapsed={elapsed:.3f}s')

if __name__=='__main__':unittest.main(verbosity=2)
