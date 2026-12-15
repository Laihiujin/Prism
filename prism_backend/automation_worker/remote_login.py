"""Human-operated browser viewport for an active login session."""
import asyncio
import base64
from typing import Literal
from pydantic import BaseModel, Field, model_validator
from fastapi import HTTPException

class PointerInput(BaseModel):
    action: Literal['down', 'move', 'up', 'cancel', 'wheel', 'text', 'key']
    x: float = Field(default=0.5, ge=0, le=1, allow_inf_nan=False)
    y: float = Field(default=0.5, ge=0, le=1, allow_inf_nan=False)
    delta_x: float = Field(default=0, ge=-2000, le=2000, allow_inf_nan=False)
    delta_y: float = Field(default=0, ge=-2000, le=2000, allow_inf_nan=False)
    text: str = Field(default='', max_length=4000, repr=False)
    key: str = Field(default='', max_length=60)

    @model_validator(mode='after')
    def validate_keyboard(self):
        if self.action == 'key':
            import re
            if not re.fullmatch(r'(?:(?:Control|Meta|Alt|Shift)\+)*(?:[a-zA-Z0-9]|Enter|Tab|Backspace|Delete|Escape|ArrowUp|ArrowDown|ArrowLeft|ArrowRight|Home|End|PageUp|PageDown|Space)', self.key):
                raise ValueError('不支持的按键')
        if self.action == 'text' and not self.text:
            raise ValueError('请输入文字')
        return self

async def focused_input(page):
    """Scroll the focused editable into view; return geometry only, never values."""
    for frame in page.frames:
        box = await frame.evaluate('''() => {
            let e = document.activeElement;
            while (e?.shadowRoot?.activeElement) e = e.shadowRoot.activeElement;
            if (!e || !(e.matches('input,textarea') || e.isContentEditable)) return null;
            const r=e.getBoundingClientRect();
            return {x:r.x,y:r.y,width:r.width,height:r.height};
        }''')
        if box:
            if frame != page.main_frame:
                element = await frame.frame_element()
                outer = await element.bounding_box()
                if not outer:
                    continue
                box['x'] += outer['x']
                box['y'] += outer['y']
            return box
    return None

def login_page(session, sid):
    terminal = session.get('terminal_result')
    if terminal and getattr(terminal.status, 'value', terminal.status) != 'expired':
        raise HTTPException(410, '登录会话已结束')
    if asyncio.get_running_loop().time() - session.get('created_at', 0) > session.get('expires_in', 600):
        raise HTTPException(410, '登录会话已过期')
    adapter = session.get('adapter')
    page = session.get('page') if session.get('type') == 'creator_center' else getattr(adapter, 'page', None)
    if page is None and session.get('platform') in ('douyin', 'kuaishou', 'xiaohongshu', 'tencent'):
        from app_new import session_manager
        manager = getattr(session_manager, session['platform'] + '_session_manager')
        page = (manager.get_session(sid) or {}).get('page')
    if page is None or page.is_closed():
        raise HTTPException(409, '当前登录会话没有可操作的浏览器')
    return page

async def viewport_frame(session, sid):
    page = login_page(session, sid)
    encoded = None
    ctx = getattr(page, 'context', None)
    browser = getattr(ctx, 'browser', None)
    engine = getattr(getattr(browser, 'browser_type', None), 'name', None)
    if ctx is not None and engine in (None, 'chromium') and callable(getattr(ctx, 'new_cdp_session', None)):
        cdp = None
        try:
            async with asyncio.timeout(2.4):
                cdp = await ctx.new_cdp_session(page)
                captured = await cdp.send('Page.captureScreenshot', {
                    'format': 'jpeg', 'quality': 65, 'captureBeyondViewport': False,
                })
                encoded = captured.get('data')
        except Exception:
            pass  # Firefox or a closing Chromium target can fall back to the native screenshot.
        finally:
            if cdp is not None:
                try:
                    await asyncio.wait_for(cdp.detach(), 0.3)
                except Exception:
                    pass
    if not encoded:
        try:
            image = await page.screenshot(type='jpeg', quality=65, full_page=False, scale='css', timeout=2400)
        except Exception:
            if page.is_closed():
                raise HTTPException(410, '浏览器窗口已关闭，请重新打开会话') from None
            raise HTTPException(503, '浏览器未能生成画面（页面截图超时或失败），请稍候或重新打开会话') from None
        encoded = base64.b64encode(image).decode()
    try:
        size = await asyncio.wait_for(page.evaluate('({width:innerWidth,height:innerHeight})'), .35)
    except Exception:
        # Navigation can hang evaluation while the browser can still paint a frame.
        size = getattr(page, 'viewport_size', None)
        if not size:
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(base64.b64decode(encoded))) as image:
                size = {'width': image.width, 'height': image.height}
        return {**size, 'focus': None, 'image': 'data:image/jpeg;base64,' + encoded}
    try:
        if session.get('pointer_down') and asyncio.get_running_loop().time() - session.get('pointer_at', 0) > 5:
            await asyncio.wait_for(page.mouse.up(), .15)
            session['pointer_down'] = False
        focus = await asyncio.wait_for(focused_input(page), .35)
    except Exception:
        focus = None
    return {**size, 'focus': focus, 'image': 'data:image/jpeg;base64,' + encoded}

async def pointer_input(session, sid, event):
    page = login_page(session, sid)
    if event.action in ('text', 'key') and session.get('pointer_down'):
        await page.mouse.up()
        session['pointer_down'] = False
    if event.action == 'text':
        await page.keyboard.insert_text(event.text)
        return {'success': True}
    if event.action == 'key':
        await page.keyboard.press(event.key)
        return {'success': True}
    size = await page.evaluate('({width:innerWidth,height:innerHeight})')
    # Release a stale drag when the client disappears, even without a cancel.
    now = asyncio.get_running_loop().time()
    if session.get('pointer_down') and now - session.get('pointer_at', now) > 5:
        await page.mouse.up()
        session['pointer_down'] = False
    if event.action == 'down' and session.get('pointer_down'):
        raise HTTPException(409, '已有拖动操作进行中')
    await page.mouse.move(event.x * (size['width'] - 1), event.y * (size['height'] - 1))
    if event.action == 'wheel':
        await page.mouse.wheel(event.delta_x, event.delta_y)
    elif event.action == 'down':
        await page.mouse.down()
        session['pointer_down'] = True
    elif event.action in ('up', 'cancel'):
        await page.mouse.up()
        session['pointer_down'] = False
    session['pointer_at'] = now
    return {'success': True}


# 抖音 2026-11 现行页面：真码是 img[alt="二维码"]（512x512 data:image/png），
# #animate_qrcode_container 里只有「扫一扫」示意图，旧选择器在该容器上等不到码。
DOUYIN_QR_JS = """() => {
  const ok = (src) => src && (src.startsWith('data:image') || src.startsWith('http'));
  for (const img of document.querySelectorAll('img')) {
    const alt = img.getAttribute('aria-label') || img.getAttribute('alt') || '';
    const src = img.getAttribute('src') || '';
    if (/二维码|qrcode|qr\\s*code/i.test(alt) && ok(src)) return src;
  }
  const scope = document.querySelector(
    '#douyin_login_comp_scan_code, #douyin_login_comp_scan_code_container, ' +
    '#animate_qrcode_container, #douyin-login-new-id') || document.body;
  const cands = [];
  for (const img of scope.querySelectorAll('img')) {
    const src = img.getAttribute('src') || '';
    if (!ok(src)) continue;
    const w = img.naturalWidth || img.width || 0;
    const h = img.naturalHeight || img.height || 0;
    if (w >= 150 && h >= 150 && Math.abs(w - h) <= w * 0.25) cands.push({src, area: w * h});
  }
  if (cands.length) { cands.sort((a, b) => b.area - a.area); return cands[0].src; }
  return '';
}"""


def _browser_closed(exc):
    """浏览器/上下文已被关闭：不是选择器问题，重试同会话没有意义。"""
    msg = str(exc).lower()
    return ('has been closed' in msg or 'target closed' in msg
            or 'browser has been closed' in msg or 'context or browser' in msg)


async def _douyin_qr_image(page):
    """抖音：直接在页面里取二维码 img 的 src（data URL），拿不到返回空串。"""
    for frame in page.frames:
        try:
            src = await frame.evaluate(DOUYIN_QR_JS)
        except Exception:
            continue
        if src:
            return src
    return ""


async def qrcode_image(session, sid):
    """Read the current QR without reloading or navigating the login page."""
    page = login_page(session, sid)
    if session.get('platform') == 'douyin':
        src = await _douyin_qr_image(page)
        if src:
            return {'qr_image': src}
    selector = 'img[alt="Scan me!"], img[aria-label="二维码"], img[alt*="二维码"], img[alt="qrcode"], img[src*="qrcode"], .qrcode img, #animate_qrcode_container img, .login-scan-box img, .login-scan-box canvas, .qrcode canvas, canvas[id*="qrcode"], canvas[class*="qrcode"], img.js_qrcode_img.web_qrcode_img'
    for frame in page.frames:
        candidates = frame.locator(selector)
        for index in range(min(await candidates.count(), 12)):
            element = candidates.nth(index)
            if await element.is_visible():
                image = base64.b64encode(await element.screenshot(type='png')).decode()
                return {'qr_image': 'data:image/png;base64,' + image}
    raise HTTPException(409, '当前页面未显示二维码')


async def refresh_qrcode(session, sid):
    """Reload the existing login page, preserving browser/context/session identity."""
    from app_new.platforms.base import QRCodeData, LoginStatus
    if session.get('type') == 'creator_center':
        raise HTTPException(400, '创作者中心不是扫码登录会话')
    terminal = session.get('terminal_result')
    if terminal is not None and terminal.status != LoginStatus.EXPIRED:
        raise HTTPException(409, '登录已完成或失败，请重新开始登录')
    # An expired QR can be refreshed while its browser is still alive.
    previous = session.pop('terminal_result', None)
    session['created_at'] = asyncio.get_running_loop().time()
    try:
        page = login_page(session, sid)
        await page.reload(wait_until='domcontentloaded', timeout=20000)
        # 抖音先走宽匹配（旧选择器在该平台等不到码）；命中就不必截图元素。
        if session.get('platform') == 'douyin':
            for _ in range(20):
                src = await _douyin_qr_image(page)
                if src:
                    qr = QRCodeData(session_id=sid, qr_url=page.url, qr_image=src, expires_in=300)
                    session['qr_data'] = qr
                    session['expires_in'] = 3600
                    return {'session_id': sid, 'qr_url': qr.qr_url, 'qr_image': src, 'expires_in': 300}
                await asyncio.sleep(0.5)
        selector = 'img[alt="Scan me!"], img[aria-label="二维码"], img[alt*="二维码"], img[src*="qrcode"], .qrcode img, .login-scan-box img, .login-scan-box canvas, #animate_qrcode_container img, .qrcode canvas, canvas[id*="qrcode"], canvas[class*="qrcode"]'
        if session.get('platform') in ('tiktok', 'youtube'):
            image = 'data:image/png;base64,' + base64.b64encode(await page.screenshot(type='png')).decode()
            return {'session_id': sid, 'qr_url': page.url, 'qr_image': image, 'expires_in': 3600}
        element = None
        for frame in page.frames:
            candidate = frame.locator(selector + ', img.js_qrcode_img.web_qrcode_img').first
            if await candidate.count() and await candidate.is_visible():
                element = candidate
                break
        if element is None:
            element = page.locator(selector).first
        await element.wait_for(state='visible', timeout=15000)
        image = 'data:image/png;base64,' + base64.b64encode(await element.screenshot(type='png')).decode()
        qr = QRCodeData(session_id=sid, qr_url=page.url, qr_image=image, expires_in=300)
        session['qr_data'] = qr
        session['expires_in'] = 3600
        return {'session_id': sid, 'qr_url': qr.qr_url, 'qr_image': image, 'expires_in': 300}
    except Exception:
        if previous is not None:
            session['terminal_result'] = previous
        raise
