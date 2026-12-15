import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_new.platforms.tencent_selection import account_choices, select_account
from app_new.platforms.tencent import TencentAdapter
from app_new.platforms.base import LoginStatus


class SelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_choices_use_stable_opaque_tokens_and_revalidate_before_click(self):
        page = AsyncMock()
        page.evaluate.return_value = [{'name': 'Channel A', 'avatar': '', 'index': 0}]
        choices = await account_choices(page)
        token = choices[0]['account_id']
        self.assertTrue(token.isdigit())
        page.locator = lambda selector: click_target
        click_target = AsyncMock()
        await select_account(page, token)
        click_target.click.assert_awaited_once()
        page.evaluate.return_value = [{'name': 'Channel B', 'avatar': '', 'index': 0}]
        with self.assertRaises(ValueError):
            await select_account(page, token)
        self.assertEqual(click_target.click.await_count, 1)

    async def test_picker_returns_structured_verification_before_cookie_confirmation(self):
        page, context = AsyncMock(), AsyncMock()
        page.evaluate.return_value = [{'name': 'Channel A', 'avatar': '', 'index': 0}]
        with patch('app_new.platforms.tencent.tencent_session_manager.get_session', return_value={'page': page, 'context': context}):
            result = await TencentAdapter().poll_status('fixture')
        self.assertEqual(result.status, LoginStatus.RISK_CONTROL)
        self.assertEqual(result.verification['stage'], 'account_selection')
        self.assertEqual(result.verification['accounts'][0]['name'], 'Channel A')
        context.storage_state.assert_not_awaited()

    async def test_real_dom_extracts_rows_and_selects_the_requested_account(self):
        from utils.automation_provider import async_playwright
        executable = os.environ.get("PRISM_TEST_CHROMIUM_EXECUTABLE")
        async with async_playwright() as pw:
            launch_options = {"executable_path": executable} if executable else {}
            browser = await pw.chromium.launch(headless=True, **launch_options)
            try:
                page = await browser.new_page()
                await page.set_content('''<div style="width:240px"><h3>选择视频号登录</h3>
                  <div style="height:55px" onclick="document.body.dataset.selected='A'"><img width="30" height="30" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg'/%3E"><span>Channel A</span><div>管理员</div></div>
                  <div style="height:55px" onclick="document.body.dataset.selected='B'"><img width="30" height="30" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg'/%3E"><span>Channel B</span><div>运营者</div></div></div>''')
                choices = await account_choices(page)
                self.assertEqual([row['name'] for row in choices], ['Channel A', 'Channel B'])
                await select_account(page, choices[1]['account_id'])
                self.assertEqual(await page.evaluate('document.body.dataset.selected'), 'B')
            finally:
                await browser.close()


if __name__ == '__main__':
    unittest.main()
