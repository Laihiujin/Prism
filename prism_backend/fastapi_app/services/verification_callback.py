"""Authenticated gateway-to-Prism OTP callback; no codes enter agent prompts/logs.

This is a forwarding interface, not a claim of a public Feishu event subscription.
The Feishu transport must authenticate its own sender before forwarding here.
"""
import asyncio
import hashlib
import hmac
import re
import time
from fastapi import HTTPException
from .feishu_project import settings,config_path
from .tool_catalog import prism_tool

def authorize(header):
    token=settings().get('PRISM_VERIFICATION_CALLBACK_TOKEN') or ''
    if len(token)<32:raise HTTPException(503,'验证码回调尚未配置')
    prefix='Bearer '
    supplied=header[len(prefix):] if isinstance(header,str) and header.startswith(prefix) else ''
    if not hmac.compare_digest(token,supplied):raise HTTPException(401,'验证码回调认证失败')

async def submit_callback(payload,manager):
    if not isinstance(payload,dict):raise HTTPException(400,'无效的验证码回调')
    ref=payload.get('event_ref');code=payload.get('code')
    if not isinstance(ref,str) or not re.fullmatch('[a-f0-9]{20}',ref):raise HTTPException(400,'无效的验证请求引用')
    if not isinstance(code,str) or not re.fullmatch('[0-9]{4,8}',code):raise HTTPException(400,'验证码格式无效')
    events=await asyncio.to_thread(manager.get_pending_events)
    event=next((e for e in events if hmac.compare_digest(hashlib.sha256((str(e.get('id'))+str(e.get('timestamp'))).encode()).hexdigest()[:20],ref)),None)
    if not event or event.get('expires_at',0)<=time.time():raise HTTPException(410,'验证请求已结束或过期')
    if not await asyncio.to_thread(manager.submit_code,event['id'],code):raise HTTPException(409,'验证码未接受：格式不匹配或请求已处理')
    return {'success':True,'event_ref':ref,'message':'已转交原验证任务；不代表平台已验证通过'}

@prism_tool(name='prism_verification_callback_status',category='system',
            description='验证码回调接口状态与本地凭证配置位置；不返回回调Token或验证码，接口就绪不等于飞书事件订阅已连通。',parameters={'type':'object','properties':{}})
def prism_verification_callback_status():
    cfg=settings();base=(cfg.get('PRISM_VERIFICATION_CALLBACK_BASE_URL') or 'http://127.0.0.1:7000').rstrip('/')
    return {'forwarding_interface_ready':len(cfg.get('PRISM_VERIFICATION_CALLBACK_TOKEN') or '')>=32,
            'callback_url':base+'/api/v1/verification/callback','authentication':'Bearer token from local configuration',
            'config_file':str(config_path()),'feishu_event_subscription_verified':False,
            'requires':{'event_ref':'opaque reference from active verification request','code':'human-provided 4..8 ASCII digits'},
            'platform_completion':'must still be confirmed by original browser task'}
