"""Persist web identity during browser LOGIN, never during HTTP collection.

The creator subdomain's successful login does not imply the main site's UIFID
has been saved. Visit the ordinary main page once in the SAME logged-in context
before exporting its state. No browser is launched, no data API is called, no
cookie is fabricated, and no verification challenge is solved here.
"""
import asyncio
from loguru import logger

UIFID_NAMES = frozenset(('uifid', 'uifid_temp', 'uifidtemp', 'UIFID', 'UIFID_TEMP', 'UIFIDTEMP'))


def has_douyin_web_identity(cookies):
    return any(c.get('name') in UIFID_NAMES and c.get('value')
               and str(c.get('domain', '')).lstrip('.').lower() in ('douyin.com', 'www.douyin.com')
               for c in cookies)


async def _capture(context):
    if has_douyin_web_identity(await context.cookies()):
        return True
    page = await context.new_page()
    try:
        await page.goto('https://www.douyin.com/', wait_until='domcontentloaded', timeout=4000)
        for _ in range(8):
            if has_douyin_web_identity(await context.cookies()):
                return True
            await asyncio.sleep(.25)
        return False
    finally:
        try:
            await page.close()
        except Exception:
            pass


async def capture_douyin_web_identity(context):
    try:
        return await asyncio.wait_for(_capture(context), timeout=8)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # No URLs, credentials, or response bodies in logs.
        logger.warning('[Douyin login] HTTP identity sync unavailable ({})', type(exc).__name__)
        return False


async def poll_douyin_web_identity_sync(session):
    """Cheap per-session polls; no global pool lock or repeated page visits."""
    if session.get('_http_identity_sync_finished'):
        return True
    if has_douyin_web_identity(await session['context'].cookies()):
        session['_http_identity_sync_finished'] = True
        return True
    task = session.get('_http_identity_sync_task')
    if task is None:
        session['_http_identity_sync_task'] = asyncio.create_task(capture_douyin_web_identity(session['context']))
        return False
    if not task.done():
        return False
    if task.cancelled():
        ready = False
    else:
        ready = task.result()
    session['_http_identity_sync_finished'] = True
    if not ready:
        logger.warning('[Douyin login] Creator login retained; HTTP collection identity is incomplete. Manual main-site login may be required.')
    return True
