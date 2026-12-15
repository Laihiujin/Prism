import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.douyin_login_identity import capture_douyin_web_identity, poll_douyin_web_identity_sync, has_douyin_web_identity


class Context:
    def __init__(self, ready=False, mint=True):
        self.jar=[{'name':'sessionid','value':'own-login','domain':'.douyin.com'}]
        if ready:self.jar.append({'name':'UIFID_TEMP','value':'own-identity','domain':'.douyin.com'})
        async def goto(*args,**kwargs):
            if mint:self.jar.append({'name':'UIFID_TEMP','value':'own-identity','domain':'.douyin.com'})
        self.page=type('Page',(),{})()
        self.page.goto=AsyncMock(side_effect=goto);self.page.close=AsyncMock()
        self.new_page=AsyncMock(return_value=self.page)
    async def cookies(self):return list(self.jar)


class LoginIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_jar_does_not_open_any_page(self):
        context=Context(ready=True)
        self.assertTrue(await capture_douyin_web_identity(context));context.new_page.assert_not_awaited()

    async def test_same_login_context_is_exportable_and_original_session_untouched(self):
        context=Context()
        self.assertTrue(await capture_douyin_web_identity(context))
        self.assertTrue(has_douyin_web_identity(await context.cookies()))
        self.assertEqual(context.jar[0]['value'],'own-login')
        context.page.goto.assert_awaited_once_with('https://www.douyin.com/',wait_until='domcontentloaded',timeout=4000)
        context.page.close.assert_awaited_once()

    async def test_failed_identity_does_not_retry_every_poll(self):
        context=Context(mint=False);session={'context':context}
        with patch('utils.douyin_login_identity.asyncio.sleep',new=AsyncMock()):
            self.assertFalse(await poll_douyin_web_identity_sync(session))
            await session['_http_identity_sync_task']
            self.assertTrue(await poll_douyin_web_identity_sync(session))
            self.assertTrue(await poll_douyin_web_identity_sync(session))
        context.new_page.assert_awaited_once();self.assertFalse(has_douyin_web_identity(context.jar))

    async def test_cancellation_closes_only_created_tab(self):
        context=Context();context.page.goto.side_effect=asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):await capture_douyin_web_identity(context)
        context.page.close.assert_awaited_once()

    async def test_foreign_domain_cannot_supply_identity(self):
        self.assertFalse(has_douyin_web_identity([{'name':'UIFID_TEMP','value':'foreign','domain':'not-douyin.com'}]))

    async def test_64_login_contexts_do_not_share_a_global_lock(self):
        state={'active':0,'peak':0}
        contexts=[Context() for _ in range(64)]
        for context in contexts:
            async def goto(*args, ctx=context, **kwargs):
                state['active']+=1;state['peak']=max(state['peak'],state['active'])
                await asyncio.sleep(.01)
                ctx.jar.append({'name':'UIFID_TEMP','value':'own-identity','domain':'.douyin.com'})
                state['active']-=1
            context.page.goto.side_effect=goto
        self.assertTrue(all(await asyncio.gather(*(capture_douyin_web_identity(c) for c in contexts))))
        self.assertEqual(state['peak'],64)
        print('LOGIN identity fixture: contexts=64 peak_inflight=64 no_global_lock=true')


if __name__=='__main__':unittest.main(verbosity=2)
