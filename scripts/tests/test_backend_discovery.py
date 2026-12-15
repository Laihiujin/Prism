"""Unique Prism backend discovery and non-destructive startup regression tests."""
import importlib.util
import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
runtime = load('backend_runtime', os.getenv('PRISM_TEST_RUNTIME_SOURCE', ROOT / 'scripts/prism_runtime.py'))
bootstrap = load('backend_bootstrap', os.getenv('PRISM_TEST_BOOTSTRAP_SOURCE', ROOT / 'bootstrap.py'))
LIVE = {'backend_host': '127.0.0.1', 'backend_port': 7000, 'backend_url': 'http://127.0.0.1:7000', 'source': 'discovered'}

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / 'runtime.json'
        for manager in [patch.dict(os.environ, {}, clear=True), patch.object(runtime, 'RUNTIME_FILE', self.file)]:
            manager.start(); self.addCleanup(manager.stop)

    def test_reuses_live_backend_before_any_free_port(self):
        with patch.object(runtime, 'discover_backend', return_value=LIVE), patch.object(runtime, 'port_available') as available:
            self.assertEqual(runtime.select_endpoint(), LIVE)
            self.assertEqual(runtime.select_endpoint(), LIVE)
            available.assert_not_called()
        self.assertEqual(json.loads(self.file.read_text()), LIVE)

    def test_stale_runtime_file_does_not_move_configured_endpoint(self):
        self.file.write_text('{"backend_port":7002,"backend_url":"http://127.0.0.1:7002"}')
        for settings in [{'PRISM_BACKEND_PORT':'7000'}, {'PRISM_BACKEND_URL':'http://127.0.0.1:7000'}]:
            with self.subTest(settings=settings), patch.dict(os.environ, settings, clear=True), patch.object(runtime, 'discover_backend', return_value=LIVE):
                self.assertEqual(runtime.select_endpoint()['backend_port'], 7000)

    def test_no_live_backend_uses_fixed_7000_only(self):
        with patch.object(runtime, 'discover_backend', return_value=None), patch.object(runtime, 'port_available', return_value=True) as available:
            self.assertEqual(runtime.select_endpoint()['backend_port'], 7000)
            available.assert_called_once_with('127.0.0.1', 7000)

    def test_occupied_7000_does_not_fall_through_to_free_7002(self):
        with patch.object(runtime, 'discover_backend', return_value=None), patch.object(runtime, 'port_available', side_effect=lambda h,p: p != 7000), self.assertRaisesRegex(RuntimeError, 'refusing to select another port'):
            runtime.select_endpoint()
        self.assertFalse(self.file.exists())

    def test_displaced_live_backend_requires_explicit_migration(self):
        self.file.write_text('{"backend_url":"old"}')
        displaced = {**LIVE, 'backend_port':7002, 'backend_url':'http://127.0.0.1:7002'}
        with patch.object(runtime, 'discover_backend', return_value=displaced), self.assertRaisesRegex(RuntimeError,'automatic port drift is disabled'):
            runtime.select_endpoint()
        self.assertEqual(self.file.read_text(), '{"backend_url":"old"}')

    def test_discover_without_server_does_not_overwrite_state(self):
        self.file.write_text('{"backend_url":"old"}')
        before = self.file.read_bytes()
        with patch.object(runtime, 'discover_backend', return_value=None), self.assertRaisesRegex(RuntimeError, 'No healthy Prism'):
            runtime.select_endpoint(require_running=True)
        self.assertEqual(self.file.read_bytes(), before)

    def test_multiple_live_backends_refuse_to_choose_and_preserve_state(self):
        self.file.write_text('{"backend_url":"old"}')
        before = self.file.read_bytes()
        def connect(address, **kwargs):
            if address[1] in {7002,7003}: return socket.socket()
            raise OSError('refused')
        with patch.object(runtime.socket, 'create_connection', side_effect=connect), patch.object(runtime, 'is_prism_backend', return_value=True):
            with self.assertRaisesRegex(RuntimeError, 'Multiple healthy Prism backends'):
                runtime.select_endpoint()
        self.assertEqual(self.file.read_bytes(), before)

    def test_recorded_custom_port_is_probed(self):
        def connect(address, **kwargs):
            if address[1] == 18345: return socket.socket()
            raise OSError('refused')
        with patch.object(runtime.socket, 'create_connection', side_effect=connect), patch.object(runtime, 'is_prism_backend', return_value=True):
            found = runtime.discover_backend('localhost', ['http://127.0.0.1:18345', 'http://broken:bad'])
        self.assertEqual(found['backend_port'], 18345)

    def test_remote_explicit_url_is_preserved(self):
        with patch.dict(os.environ, {'PRISM_BACKEND_URL':'https://api.example.test:8443'}, clear=True):
            self.assertEqual(runtime.select_endpoint()['backend_url'], 'https://api.example.test:8443')

    def test_explicit_non_prism_occupied_port_fails(self):
        with patch.dict(os.environ, {'PRISM_BACKEND_PORT':'7001'}, clear=True), patch.object(runtime, 'discover_backend', return_value=None), patch.object(runtime, 'port_available', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'occupied'):
                runtime.select_endpoint()
        self.assertFalse(self.file.exists())

    def test_malformed_runtime_state_can_be_repaired(self):
        self.file.write_text('{')
        with patch.object(runtime, 'discover_backend', return_value=LIVE):
            self.assertEqual(runtime.select_endpoint(), LIVE)

    def test_invalid_explicit_port_fails_without_writing(self):
        with patch.dict(os.environ, {'PRISM_BACKEND_PORT':'65536'}, clear=True), self.assertRaises(ValueError):
            runtime.select_endpoint()
        self.assertFalse(self.file.exists())

    def test_atomic_concurrent_publication(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(runtime.publish_state, [LIVE] * 16))
        self.assertEqual(json.loads(self.file.read_text()), LIVE)
        self.assertFalse(list(self.file.parent.glob('runtime-*.tmp')))

    def test_listening_port_is_not_available(self):
        with socket.socket() as server:
            server.bind(('127.0.0.1',0)); server.listen()
            self.assertFalse(runtime.port_available('127.0.0.1',server.getsockname()[1]))

    def fixture(self, title='Prism', healthy=True, include_paths=True):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = {'status':'healthy' if healthy else 'starting'} if self.path == '/health' else {
                    'info': {'title':title}, 'paths': {'/health':{}, '/api/v1/ping':{}} if include_paths else {}}
                self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(body).encode())
            def log_message(self, *args): pass
        server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def test_real_http_prism_identity(self):
        self.assertTrue(runtime.is_prism_backend(self.fixture()))

    def test_real_http_worker_rejected(self):
        self.assertFalse(runtime.is_prism_backend(self.fixture(title='Worker')))

    def test_real_http_missing_api_paths_rejected(self):
        self.assertFalse(runtime.is_prism_backend(self.fixture(include_paths=False)))

    def test_real_http_starting_server_rejected(self):
        self.assertFalse(runtime.is_prism_backend(self.fixture(healthy=False)))

    def test_health_check_rejects_worker(self):
        with patch.object(runtime, 'is_prism_backend', return_value=False), self.assertRaisesRegex(RuntimeError,'timed out'):
            runtime.wait_for_health('http://127.0.0.1:7001', .01)

class StartupTests(unittest.TestCase):
    def run_start(self, source='discovered', prepare_code=0, health_code=0):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'runtime-data').mkdir()
            (root/'runtime-data/runtime.json').write_text(json.dumps({**LIVE,'source':source}))
            commands=[]
            def run(cmd, **kwargs):
                commands.append(cmd)
                code=prepare_code if 'prepare' in cmd else health_code if 'health' in cmd else 0
                return subprocess.CompletedProcess(cmd,code)
            with patch.object(bootstrap,'REPO_ROOT',root), patch.object(bootstrap,'_pm2_bin',return_value=Path('pm2')), patch.object(bootstrap,'_runtime_python',return_value=Path('python')), patch.object(bootstrap,'_redis_status',return_value=(True,'')), patch.object(bootstrap,'_verify_started_services',return_value=True), patch.object(bootstrap,'_run',side_effect=run):
                result=bootstrap._pm2_start()
            return result,commands

    def test_start_reuses_backend_without_delete_all_or_duplicate_start(self):
        result,commands=self.run_start()
        self.assertEqual(result,0)
        self.assertFalse(any('delete' in cmd for cmd in commands))
        self.assertFalse(any('--only' in cmd and 'prism-backend' in cmd[cmd.index('--only')+1].split(',') for cmd in commands))

    def test_discovery_conflict_stops_before_pm2_mutation(self):
        result,commands=self.run_start(prepare_code=1)
        self.assertEqual(result,1); self.assertEqual(len(commands),1)

    def test_cold_start_starts_backend_exactly_once(self):
        result,commands=self.run_start(source='auto')
        self.assertEqual(result,0)
        self.assertEqual(sum('--only' in cmd and cmd[cmd.index('--only')+1]=='prism-backend' for cmd in commands),1)

    def test_failed_health_does_not_reselect_port_or_delete_backend(self):
        result,commands=self.run_start(source='auto',health_code=1)
        self.assertEqual(result,1)
        self.assertEqual(sum('prepare' in cmd for cmd in commands),1)
        self.assertFalse(any('delete' in cmd for cmd in commands))

if __name__ == '__main__': unittest.main(verbosity=2)
