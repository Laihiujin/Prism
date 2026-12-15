import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_new.platforms.tencent import BrowserTimeoutError, TencentAdapter, _capture_qr_png
from app_new.platforms.base import LoginStatus, UserInfo


class ChannelsQrCaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_captures_element_without_animations(self):
        page, img = AsyncMock(), AsyncMock()
        img.screenshot.return_value = b"element"
        self.assertEqual(await _capture_qr_png(page, img), b"element")
        img.screenshot.assert_awaited_once_with(type="png", animations="disabled", timeout=5000)
        page.screenshot.assert_not_awaited()

    async def test_timeout_crops_to_the_qr_box(self):
        page, img = AsyncMock(), AsyncMock()
        img.screenshot.side_effect = BrowserTimeoutError("animation")
        box = {"x": 20, "y": 30, "width": 160, "height": 160}
        img.bounding_box.return_value = box
        page.screenshot.return_value = b"crop"
        self.assertEqual(await _capture_qr_png(page, img), b"crop")
        page.screenshot.assert_awaited_once_with(type="png", clip=box, animations="disabled", timeout=5000)

    async def test_timeout_does_not_capture_without_a_qr_box(self):
        page, img = AsyncMock(), AsyncMock()
        img.screenshot.side_effect = BrowserTimeoutError("animation")
        img.bounding_box.return_value = None
        with self.assertRaises(BrowserTimeoutError):
            await _capture_qr_png(page, img)
        page.screenshot.assert_not_awaited()


class ChannelsSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_selected_identity_can_be_read_when_dashboard_hides_finder_id(self):
        page = AsyncMock()
        page.url = 'https://channels.weixin.qq.com/platform'
        response = AsyncMock()
        response.json.return_value = {"ret": 0, "data": {"finderUser": {
            "username": "sph_selected", "nickname": "Selected channel", "headImgUrl": "https://fixture.invalid/avatar"
        }}}
        page.context.request.get.return_value = response
        result = await TencentAdapter()._extract_user_info(page, [])
        self.assertEqual(result.user_id, 'sph_selected')
        self.assertEqual(result.name, 'Selected channel')
        page.goto.assert_not_awaited()
        page.query_selector.assert_not_awaited()

    async def test_scan_cookie_waits_for_account_selection_without_navigation(self):
        adapter = TencentAdapter()
        adapter._extract_user_info = AsyncMock(return_value=UserInfo())
        page, context = AsyncMock(), AsyncMock()
        context.cookies.return_value = [{"name": "wxuin", "value": "123"}]
        session = {"page": page, "context": context, "login_scan_reported": True}
        with patch('app_new.platforms.tencent.tencent_session_manager.get_session', return_value=session):
            result = await adapter.poll_status('fixture')
        self.assertEqual(result.status, LoginStatus.SCANNED)
        self.assertIn('读取视频号', result.message)
        page.goto.assert_not_awaited()
        context.storage_state.assert_not_awaited()

    async def test_selected_account_uses_fresh_cookies_and_defers_browser_cleanup(self):
        adapter = TencentAdapter()
        adapter._extract_user_info = AsyncMock(return_value=UserInfo(user_id='sph_fixture', name='Selected'))
        adapter.cleanup_session = AsyncMock()
        page, context = AsyncMock(), AsyncMock()
        context.cookies.side_effect = [[{"name": "wxuin", "value": "123"}], [{"name": "session_key", "value": "selected-fixture"}]]
        context.storage_state.return_value = {"cookies": [{"name": "session_key", "value": "selected-fixture"}]}
        session = {"page": page, "context": context, "login_scan_reported": True}
        with patch('app_new.platforms.tencent.tencent_session_manager.get_session', return_value=session):
            result = await adapter.poll_status('fixture')
        self.assertEqual(result.status, LoginStatus.CONFIRMED)
        self.assertEqual(result.cookies, {"session_key": "selected-fixture"})
        adapter.cleanup_session.assert_not_awaited()
        page.goto.assert_not_awaited()

    async def test_extraction_does_not_wait_for_hidden_id_or_use_wechat_uin(self):
        adapter = TencentAdapter()
        page = AsyncMock()
        page.url = 'https://channels.weixin.qq.com/platform'
        page.query_selector.return_value = None
        page.evaluate.return_value = None
        with patch('app_new.platforms.tencent.asyncio.sleep', AsyncMock()):
            result = await asyncio.wait_for(adapter._extract_user_info(page, [{"name": "wxuin", "value": "123"}]), 1)
        self.assertFalse(result.user_id)
        page.wait_for_selector.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
