"""Persona capabilities shared by HTTP, MCP, CLI and automatic skill discovery."""
from __future__ import annotations
from typing import Any
import httpx
from fastapi_app.services.tool_catalog import prism_tool
from fastapi_app.services.persona_client import PersonaClient
from fastapi_app.core.config import settings


def _summary(profile: dict[str, Any]) -> dict[str, Any]:
    return {key:profile.get(key) for key in ('id','name','engine','status','folder','locale','timezone')}


@prism_tool(name='persona_runtime_status', description='查询Persona服务、已安装引擎及项目浏览器后端配置，不返回代理凭据。', category='persona', parameters={'type':'object','properties':{},'additionalProperties':False})
async def persona_runtime_status() -> dict[str, Any]:
    from fastapi_app.services.browser_runtime import get_default_browser_backend
    client=PersonaClient()
    online=await client.health()
    data={'enabled':client.enabled,'online':online,'api_url':client.base_url,
          'browser_backend_default':get_default_browser_backend(),'network_mode':'account_proxy_or_direct'}
    if online:
        async with httpx.AsyncClient(timeout=3,trust_env=False) as http:
            engines=await http.get(client.base_url+'/api/engines')
            data['engines']=engines.json() if engines.status_code==200 else {}
        data['profile_count']=len(await client.list_profiles())
    return {'success':True,'data':data}


@prism_tool(name='persona_profiles_list', description='列出Persona独立浏览器Profile（不返回Cookie或代理密码）。', category='persona', parameters={'type':'object','properties':{},'additionalProperties':False})
async def persona_profiles_list() -> dict[str, Any]:
    client=PersonaClient();await client.require_online()
    return {'success':True,'data':[_summary(p) for p in await client.list_profiles()]}


@prism_tool(name='persona_profile_create', description='由Persona官方生成器幂等创建相干指纹Profile，默认Playwright CDP、直连，不迁移真实账号。', category='persona', parameters={'type':'object','properties':{'name':{'type':'string','minLength':1,'maxLength':120},'engine':{'type':'string','enum':['patchright','playwright','cloak','camoufox'],'default':'playwright'}},'required':['name'],'additionalProperties':False})
async def persona_profile_create(name: str, engine: str='playwright') -> dict[str, Any]:
    if not name.strip() or len(name)>120:raise ValueError('Profile名称需1–120字符')
    if engine not in {'patchright','playwright','cloak','camoufox'}:raise ValueError('未知Persona引擎')
    client=PersonaClient();await client.require_online()
    async with httpx.AsyncClient(timeout=3,trust_env=False) as http:
        available=(await http.get(client.base_url+'/api/engines')).json()
        if not available.get(engine):raise ValueError('Persona引擎尚未安装：'+engine)
    profile=await client.ensure_profile(name.strip(),engine=engine)
    return {'success':True,'data':_summary(profile)}


@prism_tool(name='persona_profile_start', description='异步启动/Attach已存在的Persona Profile，返回真实CDP端点供Prism平台执行器使用。', category='persona', parameters={'type':'object','properties':{'profile_id':{'type':'string','minLength':1},'headless':{'type':'boolean','default':True}},'required':['profile_id'],'additionalProperties':False})
async def persona_profile_start(profile_id: str, headless: bool=True) -> dict[str, Any]:
    client=PersonaClient(timeout=settings.PERSONA_LAUNCH_TIMEOUT);await client.require_online()
    attached=await client.attach(profile_id,headless=headless)
    return {'success':True,'data':{key:attached.get(key) for key in ('pid','port','wsUrl','headless','browser')}}


@prism_tool(name='persona_profile_stop', description='关闭指定Persona浏览器进程，永久保留Profile和会话数据，不影响其他Profile。', category='persona', parameters={'type':'object','properties':{'profile_id':{'type':'string','minLength':1}},'required':['profile_id'],'additionalProperties':False})
async def persona_profile_stop(profile_id: str) -> dict[str, Any]:
    client=PersonaClient();await client.require_online()
    return {'success':await client.stop(profile_id),'data':{'profile_id':profile_id,'profile_preserved':True}}
