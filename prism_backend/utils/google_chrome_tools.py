from fastapi_app.services.tool_catalog import prism_tool

@prism_tool(category="browser",description="从 Google 官方下载并安装项目内 Linux Chrome，不更改平台浏览器偏好。",parameters={"type":"object","properties":{},"additionalProperties":False})
async def install_google_chrome_linux():
    import asyncio
    from tools.browser_components import install_component
    return await asyncio.to_thread(install_component,"google-chrome-linux")

@prism_tool(category="browser",description="在现有 Linux VNC 桌面打开项目内 Chrome；独立开发者配置，不导入账号，不切换 Firefox。",parameters={"type":"object","properties":{},"additionalProperties":False})
async def open_google_chrome_linux():
    import os,httpx
    from urllib.parse import urlsplit
    async with httpx.AsyncClient(timeout=15,trust_env=False) as client:
        response=await client.post(os.getenv("AUTOMATION_WORKER_URL","http://127.0.0.1:7001").rstrip('/')+"/components/google-chrome/open")
        response.raise_for_status();result=response.json()
    if result.get('success'):
        url=os.getenv('PRISM_REMOTE_DESKTOP_PUBLIC_URL','http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale')
        parsed=urlsplit(url)
        if parsed.scheme in {'http','https'} and parsed.hostname in {'localhost','127.0.0.1','::1'} and not parsed.username and not parsed.password:
            result['desktop_url']=url
    return result
