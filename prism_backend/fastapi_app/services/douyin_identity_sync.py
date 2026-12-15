"""Maintain own-account credentials; analytics payloads remain native HTTP only."""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

from utils.douyin_login_identity import UIFID_NAMES, has_douyin_web_identity, capture_douyin_web_identity


async def _capture_identity_with_project_browser(manager, account: dict) -> dict:
    """无 Persona 档案时的兜底：用账号绑定的项目浏览器 profile 访问抖音首页。

    仅做登录态维护（抓取 uifid/msToken 并写回 cookie 文件），不做数据采集。
    profile 缺失或访问失败时 fail-closed，绝不创建新身份。
    """
    import shutil as _shutil
    account_id = str(account.get('account_id') or '')
    profile_root = os.environ.get('PRISM_RUNTIME_DATA_DIR')
    if not profile_root:
        try:
            from fastapi_app.core.config import settings
            profile_root = settings.RUNTIME_DATA_DIR
        except Exception:
            return {'ready': False, 'changed': False, 'reason': 'project_profile_unavailable'}
    profile = Path(profile_root) / 'workspaces' / 'ws-02' / 'browser_profiles' / 'douyin' / account_id
    if not profile.exists():
        return {'ready': False, 'changed': False, 'reason': 'project_profile_unavailable'}
    pw = None
    browser = None
    context = None
    try:
        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import create_context_with_policy
        from fastapi_app.api.v1.analytics.douyin_account_session import (
            load_douyin_account_session,
            normalize_douyin_storage_state,
        )
        pw = await async_playwright()
        payload, _, state = await asyncio.to_thread(load_douyin_account_session, manager, account)
        storage = normalize_douyin_storage_state(state)
        browser, context, _, _ = await create_context_with_policy(
            pw, platform='douyin', account_id=account_id,
            storage_state=storage, headless=True)
        page = context.pages[0] if context.pages else await context.new_page()
        try:
            await page.goto('https://www.douyin.com/', wait_until='domcontentloaded', timeout=30000)
            await page.wait_for_timeout(6000)
        except Exception:
            pass  # 导航失败不阻断；继续读现有 cookie
        cookies = await context.cookies()
        if not has_douyin_web_identity(cookies):
            await capture_douyin_web_identity(context)
            cookies = await context.cookies()
        if not has_douyin_web_identity(cookies):
            return {'ready': False, 'changed': False, 'reason': 'manual_login_or_verification_required'}
        payload.setdefault('douyin_http_identity', {})['ready'] = True
        existing = payload.get('cookies') or []
        for c in cookies:
            dom = str(c.get('domain', '')).lstrip('.').lower()
            if c.get('name', '').lower() in UIFID_NAMES and 'douyin.com' in dom:
                match = [e for e in existing if e.get('name') == c['name']]
                if match:
                    match[0]['value'] = c['value']
                else:
                    existing.append({
                        'name': c['name'], 'value': c['value'], 'domain': c.get('domain'),
                        'path': c.get('path', '/'), 'expires': c.get('expires'),
                        'httpOnly': c.get('httpOnly', False), 'secure': c.get('secure', True),
                        'sameSite': c.get('sameSite', 'Lax'),
                    })
        payload['cookies'] = existing
        path = Path(manager._resolve_cookie_path(account.get('cookie_file') or ''))
        previous = await asyncio.to_thread(path.read_bytes)

        def _write():
            tmp = str(path) + '.tmp_uifid'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)

        await asyncio.to_thread(_write)
        return {'ready': True, 'changed': True, 'reason': 'project_browser_synced', 'profile_reused': True}
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return {'ready': False, 'changed': False, 'reason': 'project_browser_sync_failed', 'error_type': type(exc).__name__}
    finally:
        try:
            if context:
                await context.close()
        except Exception:
            pass
        try:
            if browser:
                await browser.close()
        except Exception:
            pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:
                pass

_locks: dict[str, asyncio.Lock] = {}
_attempts: dict[str, tuple[float, dict]] = {}
_IDENTITY_NAMES = UIFID_NAMES | {'s_v_web_id', 'msToken'}
_BACKUP_ROOT = Path(__file__).resolve().parents[3] / 'runtime-data/private-backups/douyin-http-identity'


def _own_cookies(cookies):
    return [c for c in cookies if str(c.get('domain', '')).lstrip('.').lower() == 'douyin.com'
            or str(c.get('domain', '')).lstrip('.').lower().endswith('.douyin.com')]


def _merge_identity(payload, cookies):
    """Never replace authentication cookies or origin/localStorage metadata."""
    incoming = [c for c in _own_cookies(cookies) if c.get('name') in _IDENTITY_NAMES]
    names = {c['name'] for c in incoming}
    if names & UIFID_NAMES:
        names |= UIFID_NAMES  # Remove stale aliases before copying current ones.
    current = list(payload.get('cookies') or [])
    merged = [c for c in current if c.get('name') not in names] + incoming
    key = lambda c: (str(c.get('name')), str(c.get('domain')), str(c.get('path', '/')), str(c.get('value')))
    changed = sorted(map(key, current)) != sorted(map(key, merged))
    return {**payload, 'cookies': merged, 'douyin_http_identity': {'ready': has_douyin_web_identity(merged)}}, changed


def _save_if_unchanged(path, previous, payload):
    if path.read_bytes() != previous:
        raise RuntimeError('account_state_changed')
    # Runtime backup only; never place credentials in source/diff/test artifacts.
    backup = _BACKUP_ROOT / (hashlib.sha256(previous).hexdigest()+'.json')
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        backup.write_bytes(previous)
    tmp = path.with_name(path.name+'.identity-'+os.urandom(6).hex())
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.chmod(0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


async def sync_account_http_identity(account_id: str, *, automatic=False, force=False,
                                     visit_main_site=True, manager=None):
    """Reuse ONLY the selected account's existing Persona profile, once per retry.

    No new profiles, alternate identities, browser metrics, CAPTCHA solving or
    global browser lock. Missing/invalid authentication still requires the user.
    """
    if manager is None:
        from myUtils.cookie_manager import cookie_manager
        manager = cookie_manager
    from fastapi_app.api.v1.analytics.douyin_account_session import load_douyin_account_session
    lock = _locks.setdefault(str(account_id), asyncio.Lock())
    async with lock:
        pw = None
        try:
            account = await asyncio.to_thread(manager.get_account_by_id, account_id)
            if not account or account.get('platform') != 'douyin':
                return {'ready': False, 'changed': False, 'reason': 'account_not_found'}
            payload, _, state = await asyncio.to_thread(load_douyin_account_session, manager, account)
            if not force and has_douyin_web_identity(state['cookies']):
                return {'ready': True, 'changed': False, 'reason': 'already_saved'}
            prior = _attempts.get(str(account_id))
            if automatic and prior and time.monotonic()-prior[0] < 60:
                return {**prior[1], 'changed': False, 'cooldown': True}
            binding = await asyncio.to_thread(manager.get_account_binding, account_id) or {}
            pid = binding.get('persona_profile_id')
            if not pid:
                # Persona 档案不存在时，退回项目浏览器策略：用该账号绑定的
                # patchright profile 直接访问抖音首页抓取 uifid（与登录时同一
                # 指纹上下文，不会引入新身份），成功即写回 cookie 文件。
                fallback = await _capture_identity_with_project_browser(manager, account)
                if fallback.get('ready'):
                    _attempts[str(account_id)] = (time.monotonic(), fallback)
                    return fallback
                return {'ready': False, 'changed': False, 'reason': 'existing_profile_required'}
            path = Path(manager._resolve_cookie_path(account['cookie_file']))
            previous = await asyncio.to_thread(path.read_bytes)
            from fastapi_app.services.persona_client import PersonaClient
            from fastapi_app.services.creator_runtime import seed_empty_profile
            from playwright.async_api import async_playwright
            client = PersonaClient()
            await client.get_profile_required(pid)  # Fail closed, never create an identity.
            attached = await client.attach(pid, headless=True)
            pw = await async_playwright().start()
            browser = await pw.chromium.connect_over_cdp(attached.get('wsUrl') or attached.get('ws_url'))
            if not browser.contexts:
                raise RuntimeError('existing_context_required')
            context = browser.contexts[0]
            own = {c['name']: c['value'] for c in state['cookies']}
            live = {c['name']: c['value'] for c in _own_cookies(await context.cookies())}
            if live.get('uid_tt') and own.get('uid_tt') and live['uid_tt'] != own['uid_tt']:
                result = {'ready': False, 'changed': False, 'reason': 'profile_identity_mismatch'}
                _attempts[str(account_id)] = (time.monotonic(), result)
                return result
            if not (live.get('uid_tt') and live.get('uid_tt') == own.get('uid_tt')):
                for name in ('sessionid', 'sessionid_ss', 'sid_tt'):
                    if live.get(name) and own.get(name) and live[name] != own[name]:
                        result = {'ready': False, 'changed': False, 'reason': 'profile_identity_mismatch'}
                        _attempts[str(account_id)] = (time.monotonic(), result)
                        return result
            await seed_empty_profile(context, state)
            if not has_douyin_web_identity(await context.cookies()) and visit_main_site:
                await capture_douyin_web_identity(context)  # Normal login-state maintenance, not data collection.
            cookies = await context.cookies()
            if not has_douyin_web_identity(cookies):
                result = {'ready': False, 'changed': False, 'reason': 'manual_login_or_verification_required'}
            else:
                updated, changed = _merge_identity(payload, cookies)
                if changed:
                    await asyncio.to_thread(_save_if_unchanged, path, previous, updated)
                result = {'ready': True, 'changed': changed, 'reason': 'existing_profile_synced', 'profile_reused': True}
            _attempts[str(account_id)] = (time.monotonic(), result)
            return result
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result = {'ready': False, 'changed': False, 'reason': 'identity_sync_unavailable', 'error_type': type(exc).__name__}
            _attempts[str(account_id)] = (time.monotonic(), result)
            return result
        finally:
            if pw is not None:
                # Disconnect our driver; never close the user's browser/profile.
                try:
                    await pw.stop()
                except Exception:
                    pass
