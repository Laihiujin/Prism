"""CMS 里改「有头/无头」后，下一次登录就按新值走，不需要重启 worker。

两件事要分开测，它们本来就是两层：

1. 设置 → worker：``set_browser_headless`` 写 .env，下一次 ``generate_qrcode``
   读到新值并作为 ``env_headless`` 传进 ``resolve_login_headless``。
2. 最终用不用有头：由 ``resolve_login_headless`` 决定。Linux（Docker 版）下
   它不看 ``PLAYWRIGHT_HEADLESS``，只看共享 X 屏是否活着——登录窗口必须能出现
   在 VNC 里，见 ``16e9a17`` 与 ``fastapi_app/services/login_headed.py`` 的说明。
   所以在容器里断言 ``modes == [False, True, False]`` 是错的，那条只在
   macOS / Windows 桌面版成立。
"""
import asyncio
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import conf
from automation_worker import worker
from fastapi_app.api.v1.system import router as system
from fastapi_app.services import login_headed
from app_new.platforms.base import QRCodeData


class DynamicBrowserTests(unittest.TestCase):
    def test_cms_change_controls_next_login_without_restart(self):
        """第 1 层：CMS 的改动立刻传给下一次登录，不要求重启 worker。"""
        async def scenario(root):
            modes = []
            env_headless_seen = []
            ids = []

            class Adapter:
                def __init__(self, config):
                    modes.append(config['headless'])

                async def get_qrcode(self):
                    sid = f'dynamic-mode-{len(modes)}'
                    ids.append(sid)
                    return QRCodeData(sid, 'fixture', 'fixture')

                async def cleanup_session(self, sid):
                    pass

            def record_resolve(platform, env_headless):
                # 只记录 worker 传进来的值，把「最终有头无头」交给下一条测试。
                env_headless_seen.append(env_headless)
                return env_headless

            try:
                with patch.object(conf, '_root_env', root / '.env'), \
                        patch.object(system, '_repo_root', return_value=root), \
                        patch.object(worker, 'DouyinAdapter', Adapter), \
                        patch.object(login_headed, 'resolve_login_headless', record_resolve):
                    os.environ.pop("PRISM_LOGIN_HEADLESS", None)
                    for mode in (False, True, False):
                        response = await system.set_browser_headless(mode)
                        self.assertFalse(response['restart_required'])
                        self.assertEqual(conf.get_playwright_headless(), mode)
                        self.assertEqual(worker._env_bool('PLAYWRIGHT_HEADLESS', True), mode)
                        await worker.generate_qrcode('douyin', f'fixture-{len(modes)}')
                    self.assertEqual(env_headless_seen, [False, True, False])
                    self.assertEqual(modes, [False, True, False])
            finally:
                for sid in ids:
                    worker.sessions.pop(sid, None)
        with tempfile.TemporaryDirectory() as temporary:
            asyncio.run(scenario(Path(temporary)))

    def test_linux_login_follows_shared_display_not_env_headless(self):
        """第 2 层：Docker/Linux 下登录有头由共享 X 屏决定，env 值不参与。"""
        with patch.object(login_headed, 'sys', types.SimpleNamespace(platform='linux')), \
                patch.object(login_headed, 'shared_display_available', lambda *a, **k: True):
            os.environ.pop("PRISM_LOGIN_HEADLESS", None)
            os.environ.pop("PRISM_SHARED_DISPLAY", None)
            # 共享屏活着 → 有头（False），即便 env 要求无头
            self.assertFalse(login_headed.resolve_login_headless('douyin', env_headless=True))
            # 显式运维覆盖仍然压过共享屏判断
            with patch.dict(os.environ, {"PRISM_LOGIN_HEADLESS": "1"}):
                self.assertTrue(login_headed.resolve_login_headless('douyin', env_headless=False))

    def test_login_falls_back_to_headless_without_a_display(self):
        with patch.object(login_headed, 'sys', types.SimpleNamespace(platform='linux')), \
                patch.object(login_headed, 'shared_display_available', lambda *a, **k: False):
            os.environ.pop("PRISM_LOGIN_HEADLESS", None)
            os.environ.pop("PRISM_SHARED_DISPLAY", None)
            # 没有共享屏还强制有头会让浏览器直接起不来，所以退回无头
            self.assertTrue(login_headed.resolve_login_headless('douyin', env_headless=False))


if __name__ == '__main__':
    unittest.main()
