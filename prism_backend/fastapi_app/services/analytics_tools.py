"""Expose the same account analytics refresh to MCP, CLI and tool-catalog API."""
from .tool_catalog import prism_tool


@prism_tool(name='collect_platform_analytics', category='analytics',
            description='视频数据仅HTTP采集（抖音、B站使用douyin_tiktok_api）。抖音登录态缺失时仅复用本账号既有Profile同步凭据，不用浏览器抓视频、不创建新身份。失败保留缓存并返回真实错误，不发布内容。',
            parameters={'type':'object','properties':{
                'platform':{'type':'string','enum':['douyin','bilibili','xiaohongshu','kuaishou','channels','tiktok','youtube'],'default':'douyin'},
                'account_ids':{'type':'array','items':{'type':'string'}},
                'max_pages':{'type':'integer','minimum':1,'maximum':50,'description':'不传即全量抓取'},
                'page_size':{'type':'integer','minimum':1,'maximum':50,'default':50}},'required':[]})
async def collect_platform_analytics(platform='douyin', account_ids=None, max_pages=None, page_size=50):
    from fastapi_app.api.v1.analytics.router import (
        _collect_douyin_tiktok_accounts, _douyin_collection_response, collect_platform, CollectPayload)
    if platform == 'douyin':
        return _douyin_collection_response(await _collect_douyin_tiktok_accounts(
            account_ids, max_pages=max_pages, page_size=page_size))
    return await collect_platform(platform, CollectPayload(account_ids=account_ids))


@prism_tool(name='sync_douyin_http_login_state', category='analytics',
            description='从所选抖音账号已绑定的Persona Profile同步HTTP所需UIFID/msToken/verifyFp；不新建Profile，不改认证Cookie，不采集视频，不发布。必要时正常访问主站维护登录态；验证码必须人工处理。凭据仅保存本机，不返回Cookie。',
            parameters={'type':'object','properties':{
                'account_ids':{'type':'array','items':{'type':'string'}},
                'visit_main_site':{'type':'boolean','default':True}},'required':[]})
async def sync_douyin_http_login_state(account_ids=None, visit_main_site=True):
    import asyncio
    from myUtils.cookie_manager import cookie_manager
    from .douyin_identity_sync import sync_account_http_identity
    accounts = [a for a in cookie_manager.list_flat_accounts() if a.get('platform')=='douyin'
                and (not account_ids or a.get('account_id') in account_ids)]
    slots = asyncio.Semaphore(8)  # This operation only, not a global project lock.
    async def one(account):
        async with slots:
            return await sync_account_http_identity(account['account_id'], force=True,
                                                    visit_main_site=visit_main_site, manager=cookie_manager)
    results = await asyncio.gather(*(one(a) for a in accounts))
    return {'success':bool(results) and all(r.get('ready') for r in results),
            'total':len(results),'ready':sum(bool(r.get('ready')) for r in results),
            'changed':sum(bool(r.get('changed')) for r in results),'results':results}
