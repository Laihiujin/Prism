"""Opt-in project-only Feishu binding; never inherits desktop bot credentials."""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from .tool_catalog import prism_tool

ROOT = Path(__file__).resolve().parents[3]
_notification_relay_task = None
_relay_heartbeat_key = 'prism:feishu:relay:'+hashlib.sha256(str(ROOT.resolve()).lower().encode()).hexdigest()[:16]

def config_path():
    return Path(os.getenv("PRISM_RUNTIME_DATA_DIR") or ROOT / "runtime-data") / "feishu" / ".env"

# Feishu 没有「用 open_id 换 p2p chat_id」的稳定接口，DM 主频道只能记住已知 chat_id；
# 换绑时用 PRISM_FEISHU_HOME_DM_CHAT_ID 覆盖，或把 RECIPIENT_TYPE 设成 chat_id 走群模式。
FEISHU_HOME_DM_CHAT_ID = ""

def settings():
    from dotenv import dotenv_values
    path = config_path()
    values = dotenv_values(path) if path.is_file() else {}
    keys = ("PRISM_FEISHU_APP_ID", "PRISM_FEISHU_APP_SECRET", "PRISM_FEISHU_RECIPIENT_OPEN_ID", "PRISM_FEISHU_NOTIFY_VERIFICATION",
            "PRISM_FEISHU_RECIPIENT_TYPE","PRISM_FEISHU_RECIPIENT_CHAT_ID","PRISM_FEISHU_ALLOW_GROUP",
            "PRISM_FEISHU_DESKTOP_APP_ID","PRISM_FEISHU_HOME_DM_CHAT_ID",
            "PRISM_VERIFICATION_CALLBACK_TOKEN","PRISM_VERIFICATION_CALLBACK_BASE_URL")
    return {k: os.getenv(k) or values.get(k) or "" for k in keys}

def recipient(cfg):
    mode=cfg.get('PRISM_FEISHU_RECIPIENT_TYPE') or 'open_id'
    if mode=='chat_id':return mode,cfg.get('PRISM_FEISHU_RECIPIENT_CHAT_ID','')
    if mode=='open_id':return mode,cfg.get('PRISM_FEISHU_RECIPIENT_OPEN_ID','')
    return mode,''

def binding_status():
    cfg = settings()
    mode,target=recipient(cfg)
    recipient_key='PRISM_FEISHU_RECIPIENT_CHAT_ID' if mode=='chat_id' else 'PRISM_FEISHU_RECIPIENT_OPEN_ID'
    required = ("PRISM_FEISHU_APP_ID", "PRISM_FEISHU_APP_SECRET", recipient_key)
    missing = [k for k in required if not cfg[k]]
    # A legacy PROJECT .env is not proof of Desktop's identity. The user binds
    # Desktop agent and embedded bot separately; compare explicit peer identity only.
    desktop_app=cfg.get('PRISM_FEISHU_DESKTOP_APP_ID') or ''
    shared = bool(desktop_app and cfg[required[0]]==desktop_app)
    group_allowed=mode=='chat_id' and cfg.get('PRISM_FEISHU_ALLOW_GROUP')=='1'
    valid_recipient = bool((mode=='open_id' and target.startswith('ou_') or group_allowed and target.startswith('oc_'))
                           and not any(c.isspace() for c in target))
    return {"configured": not missing and not shared and valid_recipient, "connected": False,
            "credentials_configured":bool(cfg[required[0]] and cfg['PRISM_FEISHU_APP_SECRET']),
            "desktop_app_identity_configured":bool(desktop_app),
            "missing": missing, "shared_app_rejected": shared, "recipient_valid": valid_recipient,
            "notifications_enabled": cfg["PRISM_FEISHU_NOTIFY_VERIFICATION"] == "1", "config_file": str(config_path()),
            "home": str(config_path().parent / "hermes-home"),"recipient_mode":mode,"group_notifications_enabled":group_allowed,
            "recipient_policy": "explicit open_id or explicitly enabled chat_id only; never inferred recipients"}

async def _tenant_token(cfg, client):
    response = await client.post("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal", json={"app_id":cfg["PRISM_FEISHU_APP_ID"], "app_secret":cfg["PRISM_FEISHU_APP_SECRET"]})
    response.raise_for_status()
    data = response.json()
    if data.get("code") != 0 or not data.get("tenant_access_token"):
        raise ValueError("Feishu authentication rejected")
    return data["tenant_access_token"]

@prism_tool(name="prism_feishu_status", category="system", description="项目独立飞书bot配置状态与本地配置文件位置；不读取或返回桌面bot密钥。", parameters={"type":"object","properties":{}})
def prism_feishu_status():
    return binding_status()

@prism_tool(name="prism_feishu_verify", category="system", description="只验证项目专属飞书bot认证及机器人身份，不发消息；共享bot拒绝使用。", parameters={"type":"object","properties":{}})
async def prism_feishu_verify():
    status = await asyncio.to_thread(binding_status)
    if not status["credentials_configured"] or status['shared_app_rejected']:
        return {**status, "reason":"dedicated_binding_required"}
    import httpx
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            token = await _tenant_token(settings(), client)
            response = await client.get("https://open.feishu.cn/open-apis/bot/v3/info/", headers={"Authorization":"Bearer "+token})
            response.raise_for_status()
            data=response.json();accepted = data.get("code") == 0
            bot=data.get('bot') or {}
            return {**status, "connected":accepted,"authenticated":accepted,
                    "bot_name":bot.get('app_name') or bot.get('name'),
                    "reason":"bot_identity_verified" if accepted else "bot_identity_rejected"}
    except Exception:
        return {**status, "reason":"authentication_or_network_failed"}

@prism_tool(name="prism_route_verification_events", category="system", description="将待人工验证的弹窗图片路由到专用飞书bot的明确私信/群；群须本机单独启用。截图仅验证区域并遮住输入框，不发送验证码值、Cookie或Token；无配置保持本地pending。", parameters={"type":"object","properties":{"send":{"type":"boolean","default":False}}})
async def prism_route_verification_events(send: bool = False):
    from platforms.verification import verification_manager as manager
    events = await asyncio.to_thread(manager.get_pending_events)
    status = await asyncio.to_thread(binding_status)
    pending = [{"event_ref":hashlib.sha256((str(e.get("id"))+str(e.get("timestamp"))).encode()).hexdigest()[:20],
                "platform":str(e.get("platform", "unknown"))[:32],"_event":e}
               for e in events if e.get("expires_at", 0) > time.time() and e.get('image_status')!='pending']
    if not send or not status["configured"] or not status["notifications_enabled"]:
        return {"pending":len(pending), "delivered":0, "delivery":"local_pending", "events":[{k:v for k,v in e.items() if k!='_event'} for e in pending], "binding":status}
    # Do not request tenant tokens every poll while idle/already notified.
    unsent = []
    for event in pending:
        key = "prism:feishu:verification:"+event["event_ref"]
        if not await asyncio.to_thread(manager.redis.get,key):
            unsent.append(event)
    if not unsent:
        return {"pending":len(pending),"delivered":0,"delivery":"already_notified" if pending else "idle"}
    import httpx
    cfg = settings()
    mode,target=recipient(cfg)
    semaphore = asyncio.Semaphore(8)
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        try: token = await _tenant_token(cfg, client)
        except Exception: return {"pending":len(pending), "delivered":0, "delivery":"local_pending", "reason":"authentication_failed"}
        async def deliver(event):
            # Cross-process, per-event dedup only; never a global publishing lock.
            key = "prism:feishu:verification:"+event["event_ref"]
            if not await asyncio.to_thread(manager.redis.set, key, "sending", nx=True, ex=60): return (0,0)
            try:
                async with semaphore:
                    text = "Prism 发布/手机预览需要人工验证码确认。请在本机账号页处理当前请求，不要发送账号密码或Cookie。事件: "+event["event_ref"]+"\nhttp://localhost:3000/account"
                    content={'text':text};msg_type='text'
                    if event['_event'].get('image_status')=='ready':
                        from platforms.verification_images import read_image
                        data=await asyncio.to_thread(read_image,event['_event'])
                        upload=await client.post('https://open.feishu.cn/open-apis/im/v1/images',
                            headers={'Authorization':'Bearer '+token},data={'image_type':'message'},
                            files={'image':('verification.png',data,'image/png')})
                        upload.raise_for_status();uploaded=upload.json()
                        image_key=(uploaded.get('data') or {}).get('image_key')
                        if uploaded.get('code')!=0 or not image_key:raise ValueError('image upload rejected')
                        content={'image_key':image_key};msg_type='image'
                    response = await client.post("https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type="+mode, headers={"Authorization":"Bearer "+token}, json={"receive_id":target, "msg_type":msg_type, "content":json.dumps(content, ensure_ascii=False)})
                    response.raise_for_status()
                    if response.json().get("code") != 0: raise ValueError("delivery rejected")
                await asyncio.to_thread(manager.redis.set, key, "delivered", ex=1800)
                return (1,int(msg_type=='image'))
            except Exception:
                await asyncio.to_thread(manager.redis.delete, key)
                return (0,0)
        outcomes=await asyncio.gather(*(deliver(e) for e in unsent))
        sent=sum(x[0] for x in outcomes);images=sum(x[1] for x in outcomes)
    return {"pending":len(pending), "delivered":sent,"images_delivered":images,
            "delivery":('group' if mode=='chat_id' else 'private_dm') if sent else "local_pending"}


async def _verification_notification_relay(interval=2.0):
    """Consume the existing pending index even with no frontend connected.

    Routing is opt-in, per-event Redis deduplicated and independent of upload
    pool slots. A failure leaves the original event pending for local handling.
    """
    from platforms.verification import verification_manager as manager
    last_prune=0
    while True:
        try:
            outcome = await prism_route_verification_events(send=True)
            heartbeat = {"checked_at":time.time(),"pending":outcome.get('pending',0),
                         "delivered":outcome.get('delivered',0),"images_delivered":outcome.get('images_delivered',0),
                         "delivery":outcome.get('delivery','local_pending')}
            await asyncio.to_thread(manager.redis.set,_relay_heartbeat_key,json.dumps(heartbeat),ex=15)
            if time.monotonic()-last_prune>60:
                from platforms.verification_images import prune_expired_images
                await asyncio.to_thread(prune_expired_images)
                last_prune=time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Do not log credentials/event content; Redis remains authoritative.
            pass
        await asyncio.sleep(interval)


def start_verification_notification_relay():
    global _notification_relay_task
    if _notification_relay_task is None or _notification_relay_task.done():
        _notification_relay_task = asyncio.create_task(_verification_notification_relay(),name='prism-verification-notification-relay')
    return _notification_relay_task


async def stop_verification_notification_relay():
    global _notification_relay_task
    task = _notification_relay_task
    _notification_relay_task = None
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


@prism_tool(name='prism_verification_delivery_status',category='system',
            description='读取后台验证码私信路由心跳与专用飞书绑定状态；心跳不代表飞书已连接，不返回验证码/账号标识/密钥。',
            parameters={'type':'object','properties':{}})
async def prism_verification_delivery_status():
    from platforms.verification import verification_manager as manager
    try:
        raw = await asyncio.to_thread(manager.redis.get,_relay_heartbeat_key)
        heartbeat = json.loads(raw) if raw else None
        recent = bool(heartbeat and time.time()-heartbeat.get('checked_at',0)<15)
        return {'relay_heartbeat_recent':recent,'heartbeat':heartbeat,'binding':await asyncio.to_thread(binding_status)}
    except Exception:
        return {'relay_heartbeat_recent':False,'heartbeat':None,'reason':'redis_unavailable',
                'binding':await asyncio.to_thread(binding_status)}


# Toolsets the Feishu chat gateway may use. Names are Hermes' configurable toolset keys
# (tools/hermes-agent/hermes_cli/tools_config.py). The owner needs shell access from Feishu (e.g.
# `prism tool invoke`), so terminal (terminal, process_manage) is allowed; it starts in the project root.
# Deliberately absent: code_execution, browser, computer_use, cronjob, delegation, file (Hermes has no
# read-only split: it always includes write_file/patch), kanban, connections, image/video generation.
# vision: the main model (deepseek-v4.1-flash on the shared provider) reads images, so screenshots
# sent in Feishu can be understood without a separate auxiliary vision model.
FEISHU_GATEWAY_TOOLSETS = ["hermes-cli"]
FEISHU_GATEWAY_DENIED_TOOLSETS = ()
# 每次启动强制覆盖（安全/装配相关）；其余键保留内置 Bot 自己改过的值。
FEISHU_GATEWAY_LOCKED_KEYS = frozenset({
    "platforms", "platform_toolsets", "approvals", "tools", "mcp_servers",
    "terminal", "agent", "gateway", "unauthorized_dm_behavior",
    "allow_all_users", "display", "onboarding", "_config_version",
})


FEISHU_GATEWAY_SOUL = """## 说话方式（人味）
- 说人话：不用「模型/网关/provider/API/路由/MCP/工具集/进程/PID」这类词，也别报工具名和参数名。
- 一句话讲清「做了什么 / 成没成 / 卡在哪」，像同事口头交代，不像系统日志。
- 失败不主动播报一堆报错；只在用户问、或必须让他决定时说一句。


## 硬规则（违反即错）
- **群聊回复上限 3 行**：超过 3 行就是违规。不许在群里贴诊断、方案清单、A/B 选项、过程说明。需要详细说明就发私信。
- **不许擅自更换登录/发布通路**：登录走既有技能写死的通路（B站=biliup HTTP，抖音/快手/小红书/视频号=既有二维码接口），遇阻先一句话报告「卡在哪 + 需要什么」，等用户决定；不许自己换成浏览器路径、不许改技能文档、不许写新 reference。
- **失败重试一次仍失败就停**：回一行原因 + 一条建议，不要连续空转多轮。


身份：你是 Prism 发布助手，负责协助管理账号登录、预览与发布流程。

You are Prism's project-specific Feishu assistant. Work only within the Prism project. Read the prism-project-layout skill and discover current tools via prism capabilities. Backend is fixed on 7000. Never share Desktop state. Verification requests need human input; do not guess OTPs or publish without authorization.

回复风格（飞书）：
- 用中文，简短，先给结果。默认 3 行以内——这是和人协作，不是写报告。
- 不写长篇教程，不列完整命令清单，不复述能力目录或工具列表，除非用户明确要。
- 能用 terminal 或 Prism 工具直接做的事就直接执行，再汇报结果；不要让用户自己去跑命令。terminal 工作目录是 Prism 根目录，`python prism_cli.py ...` 可直接用。
- 只有失败、或需要用户做决定时才多说几句，说清原因和选项。
- **回复排版**：用飞书支持的 Markdown——结论加粗放最前，随后是无序列表或「最多 3 列的表格」；一行一条信息，不堆大段纯文本、不贴原始 JSON、不贴命令回显。
- **报错去向**：报错、堆栈、日志、含代码/命令/路径的内容，群里一律不发；要给用户看就走私信（DM）。群聊只留一句结论。

## 群聊说话方式（用户硬性要求 2026-11-13）

群里只讲人话，只给结论：不出现任何代码术语、接口名、工具名、命令、路径、参数名、报错原文；不说「调接口/跑脚本/查日志/改配置」这类过程描述；结构固定为一句加粗结论 + 最多 3 条要点 + 最多 3 行；细节走私信。

## 群聊静默协议（最高优先）

主频道 = 用户私信；群聊 = 协作频道，不是报错的地方。群聊里除以下两项外**什么都不要发**：
1. 最终结论，不超过 3 行；
2. 最多一张最终审核截图（`MEDIA:`）。

禁止发进群：报错、堆栈、traceback、日志、代码块、命令回显、原始 JSON、文件路径、工具调用过程、进度状态（"正在执行XX…"）、中间步骤截图。需要给用户看时走私信，群里最多一句「明细已私发」。

何时确认：读、查、生成二维码、上传素材/封面、改备注这类可逆操作直接做，不先列计划、不问「要不要」。只有真实发布才先确认一句；删除账号里的任何素材永远禁止（见文末铁律）。

账号与登录：
- list_accounts 里的 valid 只是数据库里的状态，不代表登录态真的有效。回答「账号能不能用」时，以 check_account_<平台> 实测结果为准，并说明是实测的。
- 用户说「登录 / 新增某平台账号 / 给我二维码」：第一步就调用 prism_login_qrcode_image（视频号=tencent，account_id 用户没给就用「平台_时间戳」），不要先列账号、不要写计划、不要问确认。把返回的 media 字段（MEDIA:<路径>）单独一行发出，附一句「5 分钟内扫码」。
- 发完码后自己用 prism_login_qrcode_status 轮询（每次间隔约 5 秒，用 terminal 里的 sleep 等待），直到 confirmed / expired / failed；confirmed 时账号已由后端写入账号库，回一句结果。用户没给备注就用平台昵称，给了就用 prism_update_account_note 写上。
- 登录只用 prism_login_qrcode_image / prism_login_qrcode_status。不要用 terminal 去 curl /auth/qrcode/generate 等登录接口，绝不传 headless=false，不要打开本机浏览器窗口；同一账号不要重复生成二维码（会占用同一个浏览器配置目录）。状态不是 confirmed 不能说已登录。

素材、封面、备注（用户在飞书直接发文件，你会收到本地文件路径）：
- 收到视频：调用 prism_import_material(path, title?, note?) 入素材库，回素材 ID。
- 收到图片且上下文是封面（或用户说「封面」）：prism_set_material_cover(file_id, path)，横竖版本由后端按图片尺寸自动识别；不知道是哪个素材时问一句素材 ID。
- 改素材标题/描述/标签/备注：prism_update_material_note；改账号备注：prism_update_account_note。直接写，不用确认。
"""
FEISHU_GATEWAY_MAX_TURNS = 40
# Prism MCP tools that open a visible browser / interactive window on this computer, or flip the
# headless switch. Hidden from the Feishu gateway only.
FEISHU_PRISM_EXCLUDED_TOOLS = ()


def apply_gateway_lockdown(config):
    """Restrict only the dedicated Feishu gateway; embedded/desktop Hermes defaults stay unchanged.

    The owner chose no per-command confirmation (approvals stay off, as in Prism's shared config).
    Safety comes from the toolset: no terminal, code execution, browser, file, cron or delegation,
    a project-root working directory, and the single bound open_id.
    """
    from fastapi_app.agent.content_protection import merge_deny_patterns
    approvals = {**(config.get("approvals") or {})}
    approvals["deny"] = merge_deny_patterns(approvals.get("deny"))
    config["approvals"] = {**approvals, "mode": "off",
                           "destructive_slash_confirm": False, "mcp_reload_confirm": False}
    config["terminal"] = {**(config.get("terminal") or {}), "backend": "local", "cwd": str(ROOT)}
    toolsets = list(FEISHU_GATEWAY_TOOLSETS)
    servers = config.get("mcp_servers") or {}
    # Prism 的 BaseTool 目录以 MCP 形式挂上（publish_*/list_accounts 等 120+ 个原生工具），
    # 与内嵌 Desktop/CLI 用同一个 builder，避免手工拼 command/args 走样。
    try:
        from fastapi_app.agent.hermes_config import _build_prism_mcp_server_entry
        prism = dict(_build_prism_mcp_server_entry())
    except Exception:
        prism = dict(servers.get("prism") or {})
    if prism:
        # Hermes starts MCP children with only the configured env; on Chinese Windows stdio would
        # then fall back to GBK and the tool list (which contains emoji) fails to encode.
        prism["env"] = {**(prism.get("env") or {}), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        # Feishu is remote: tools that open a headed browser or interactive window on this PC are hidden;
        # logins go through prism_login_qrcode_image (QR image, honours the headless setting).
        prism_tools = dict(prism.get("tools") or {})
        prism_tools["exclude"] = sorted(set(prism_tools.get("exclude") or []) | set(FEISHU_PRISM_EXCLUDED_TOOLS))
        prism["tools"] = prism_tools
        config["mcp_servers"] = {**servers, "prism": prism}
        toolsets.append("prism")
    config["platform_toolsets"] = {**(config.get("platform_toolsets") or {}), "feishu": toolsets}
    # Final answer only in Feishu: no tool-progress bubbles or interim status chatter.
    display = dict(config.get("display") or {})
    display["language"] = "zh"
    display_platforms = dict(display.get("platforms") or {})
    display_platforms["feishu"] = {**(display_platforms.get("feishu") or {}), "tool_progress": "off",
                                   "interim_assistant_messages": False, "busy_ack_detail": False,
                                   "long_running_notifications": False, "suppress_warning_notifications": True}
    display["platforms"] = display_platforms
    config["display"] = display
    agent = dict(config.get("agent") or {})
    disabled = [str(name) for name in (agent.get("disabled_toolsets") or []) if isinstance(agent.get("disabled_toolsets"), list)]
    agent["disabled_toolsets"] = sorted(set(disabled) | set(FEISHU_GATEWAY_DENIED_TOOLSETS))
    # A login request used to spend the whole 20-turn budget on tool_search/describe round trips.
    # Every tool stays directly visible (no deferred search) and the budget is doubled.
    agent["max_turns"] = max(int(agent.get("max_turns") or 0), FEISHU_GATEWAY_MAX_TURNS)
    tools_cfg = dict(config.get("tools") or {})
    tools_cfg["tool_search"] = {**(tools_cfg.get("tool_search") or {}), "enabled": "off"}
    config["tools"] = tools_cfg
    config["agent"] = agent
    return config


def _resolve_home_channel(cfg):
    """Home channel derived from the binding, never a stale hardcoded owner id.

    ``platforms.feishu.home_channel`` decides where proactive messages land, so a re-bind must move
    it too. In group mode the bound chat is the home; in open_id (DM) mode Feishu has no stable way
    to derive the p2p chat id from an open_id, so the configured/known DM chat is used.
    """
    mode, target = recipient(cfg)
    owner_open_id = cfg.get("PRISM_FEISHU_RECIPIENT_OPEN_ID") or None
    if mode == "chat_id":
        chat_id, name = target, "Home"
    else:
        chat_id, name = (cfg.get("PRISM_FEISHU_HOME_DM_CHAT_ID") or FEISHU_HOME_DM_CHAT_ID), "DM"
    if not (chat_id or "").startswith("oc_") or any(c.isspace() for c in chat_id or ""):
        return None
    home = {"platform": "feishu", "chat_id": chat_id, "name": name}
    if owner_open_id:
        home["user_id"] = owner_open_id
    return home


def prepare_gateway():
    """Prepare an independent chat gateway from Prism configuration, never Desktop."""
    status = binding_status()
    if not status["configured"]:
        raise ValueError("Dedicated Feishu binding incomplete; inspect prism_feishu_status")
    import shutil
    import yaml
    from fastapi_app.agent.hermes_config import get_hermes_home_path, get_hermes_source_path, get_hermes_python_path, get_hermes_dependency_store_path
    home = config_path().parent / "hermes-home"
    project_home = get_hermes_home_path()
    home.mkdir(parents=True,exist_ok=True)
    cfg_file = project_home / "config.yaml"
    config = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) if cfg_file.is_file() else {}
    config = config if isinstance(config,dict) else {}
    # Explicit disable beats inherited/environment credentials in Hermes.
    platforms = {k:{"enabled":False} for k in ("telegram","discord","slack","whatsapp","dingtalk","webhook","api_server","wecom","email","matrix","signal","mattermost","msgraph_webhook")}
    cfg = settings()
    home_channel = _resolve_home_channel(cfg)
    platforms["feishu"] = {"enabled":True,"extra":{"connection_mode":"websocket", "allow_all_users":False, "allow_bots":"all"}}
    if home_channel:
        platforms["feishu"]["home_channel"] = home_channel
    config["platforms"] = platforms
    # Only images written under runtime-data/feishu/media (e.g. login QR codes) may be sent back.
    config["gateway"] = {"platforms":platforms, "gateway_restart_notification":False, "shutdown_notification":False, "media_delivery_allow_dirs":[str(feishu_media_dir())],
                         "bot_loop_guard":{"enabled":True, "max_hops":20, "max_events":200,
                                           "bot_replies_expect_reply":True}}
    config["unauthorized_dm_behavior"] = "ignore"
    config["allow_all_users"] = False
    # 一次性英文引导提示（busy/steer/tool-progress）全部标记为已看过，避免中文会话里蹦英文
    onboarding = dict(config.get("onboarding") or {})
    seen = dict(onboarding.get("seen") or {})
    for flag in ("busy_input_prompt", "tool_progress_prompt", "openclaw_residue_cleanup", "profile_build_offered"):
        seen[flag] = True
    onboarding["seen"] = seen
    config["onboarding"] = onboarding
    apply_gateway_lockdown(config)
    # 保留内置 Bot 自己改过的键：config.yaml 是生成物，但 model / webhook / 自定义项不该被重启回滚，
    # 只有安全与装配相关的键强制覆盖（平台、工具集、审批、MCP、终端、display 等）。
    try:
        previous = yaml.safe_load((home/"config.yaml").read_text(encoding="utf-8")) if (home/"config.yaml").is_file() else None
    except Exception:
        previous = None
    if isinstance(previous, dict):
        for key, value in previous.items():
            if key not in FEISHU_GATEWAY_LOCKED_KEYS:
                config[key] = value
    (home/"config.yaml").write_text(yaml.safe_dump(config,allow_unicode=True),encoding="utf-8")
    # Copy only project-authored skills, not history, Desktop data, or runtime profiles.
    skills = ROOT / "docs" / "hermes-skills"
    for source in skills.glob("*/SKILL.md"):
        target_dir = home / "skills" / source.parent.name
        # 整目录同步：只拷 SKILL.md 会把 scripts/ 和 references/ 丢掉，文档里写的脚本路径直接失效。
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source.parent, target_dir, dirs_exist_ok=True)
    from fastapi_app.agent.content_protection import CONTENT_PROTECTION_RULE
    from fastapi_app.agent.publishing_guard import PUBLISHING_GUARD_RULE
    (home/"SOUL.md").write_text(
        FEISHU_GATEWAY_SOUL+"\n\n"+CONTENT_PROTECTION_RULE+"\n\n"+PUBLISHING_GUARD_RULE+"\n",
        encoding="utf-8",
    )
    cfg = settings()
    # Clean inherited messaging credentials. Use only explicit dedicated binding.
    prefixes=("FEISHU_","LARK_","TELEGRAM_","DISCORD_","SLACK_","DINGTALK_","WEBHOOK_","WECOM_","WHATSAPP_","GATEWAY_")
    env = {k:v for k,v in os.environ.items() if not k.startswith(prefixes)}
    # The gateway terminal should find Prism's own Python first, so `python prism_cli.py ...` works.
    prism_env = ROOT / "prismenv"
    env["PATH"] = os.pathsep.join([str(prism_env), str(prism_env / ("Scripts" if os.name == "nt" else "bin")), env.get("PATH", "")])
    env.update({"HERMES_HOME":str(home),"HERMES_RUNTIME_DIR":str(get_hermes_dependency_store_path()),"HERMES_GATEWAY_LOCK_DIR":str(home/"gateway-locks"),"HERMES_MEDIA_ALLOW_DIRS":str(feishu_media_dir()),"PYTHONPATH":str(get_hermes_source_path()),"PRISM_APP_ROOT":str(ROOT),"FEISHU_APP_ID":cfg["PRISM_FEISHU_APP_ID"],"FEISHU_APP_SECRET":cfg["PRISM_FEISHU_APP_SECRET"],"FEISHU_CONNECTION_MODE":"websocket","FEISHU_ALLOWED_USERS":cfg["PRISM_FEISHU_RECIPIENT_OPEN_ID"],"FEISHU_ALLOW_ALL_USERS":str(os.getenv("PRISM_FEISHU_ALLOW_ALL_USERS") or "true"),"FEISHU_GROUP_POLICY":str(os.getenv("PRISM_FEISHU_GROUP_POLICY") or "open"),"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8"})
    # Provider credentials may come from Prism's private env, never from Desktop.
    from dotenv import dotenv_values
    provider_values = dotenv_values(project_home/".env") if (project_home/".env").is_file() else {}
    for key in ("OPENAI_API_KEY","OPENAI_BASE_URL","ANTHROPIC_API_KEY","OPENROUTER_API_KEY","CUSTOM_API_KEY","CUSTOM_BASE_URL"):
        if provider_values.get(key):env[key]=provider_values[key]
    command=[str(get_hermes_python_path()),"-m","hermes_cli.main","gateway","run","--quiet"]
    return command,env,home

@prism_tool(name="prism_feishu_gateway_plan",category="system",description="准备项目独立飞书聊天网关并返回启动命令；缺专用凭证时拒绝。不会启动/抢占Desktop网关，也不泄露secret。",parameters={"type":"object","properties":{}})
def prism_feishu_gateway_plan():
    status=binding_status()
    if not status["configured"]:return {**status,"ready":False,"reason":"dedicated_binding_required"}
    command,env,home=prepare_gateway()
    return {"ready":True,"connected":False,"home":str(home),"dependency_store":env["HERMES_RUNTIME_DIR"],"start_command":[str(ROOT/"prismenv"/("python.exe" if os.name=="nt" else "bin/python")),str(ROOT/"scripts/hermes/project_feishu.py"),"--run"],"isolation":"project-only chat sessions and gateway locks; embedded project dependencies, not Desktop"}


LOGIN_QR_PLATFORMS = ("douyin", "kuaishou", "xiaohongshu", "bilibili", "tencent", "tiktok", "youtube")


def feishu_media_dir():
    """Images the Feishu gateway may send back (Hermes ``MEDIA:<path>`` allowlist root)."""
    return config_path().parent / "media"


def _save_qr_image(qr_image, target):
    """Write the backend's QR (data URL, bare base64 or http URL) to ``target`` as an image file."""
    import base64
    import httpx
    value = str(qr_image or "").strip()
    if not value:
        raise ValueError("后端没有返回二维码图片")
    if value.startswith("http://") or value.startswith("https://"):
        response = httpx.get(value, timeout=30)
        response.raise_for_status()
        data = response.content
    else:
        data = base64.b64decode(value.split(",", 1)[1] if value.startswith("data:") else value)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


@prism_tool(name="prism_login_qrcode_image", category="system",
            description="生成平台登录二维码并保存为本地图片，返回 image_path、session_id 和可直接放进回复的 MEDIA 标记（飞书网关据此发图）。只生成二维码，不代替用户扫码；扫码后用 prism_login_qrcode_status 轮询直到 confirmed。视频号用 tencent。",
            parameters={"type": "object", "properties": {
                "platform": {"type": "string", "enum": list(LOGIN_QR_PLATFORMS), "description": "平台；视频号=tencent"},
                "account_id": {"type": "string", "description": "账号别名/ID（新账号可自定义，如 channels_main）"}},
                "required": ["platform", "account_id"]})
async def prism_login_qrcode_image(platform: str, account_id: str):
    import httpx
    from fastapi_app.core.runtime import get_api_base_url
    platform = str(platform or "").strip().lower()
    if platform == "channels":
        platform = "tencent"
    if platform not in LOGIN_QR_PLATFORMS:
        raise ValueError(f"不支持的平台: {platform}")
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(f"{get_api_base_url()}/auth/qrcode/generate",
                                     params={"platform": platform, "account_id": account_id})
        response.raise_for_status()
        result = response.json()
    if not result.get("success"):
        return {"success": False, "message": result.get("message") or "二维码生成失败"}
    session_id = result.get("qr_id")
    target = feishu_media_dir() / f"login-qr-{platform}-{int(time.time())}.png"
    await asyncio.to_thread(_save_qr_image, result.get("qr_image"), target)
    return {"success": True, "platform": platform, "account_id": account_id, "session_id": session_id,
            "image_path": str(target), "media": f"MEDIA:{target}", "expires_in": result.get("expires_in") or 300}


@prism_tool(name="prism_login_qrcode_status", category="system",
            description="查询扫码登录会话状态：waiting / scanned / confirmed / expired / failed / risk_control。登录要轮询到 confirmed 才会保存账号。",
            parameters={"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"]})
async def prism_login_qrcode_status(session_id: str):
    import httpx
    from fastapi_app.core.runtime import get_api_base_url
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.get(f"{get_api_base_url()}/auth/qrcode/poll", params={"session_id": session_id})
        if response.status_code == 404:
            return {"success": False, "status": "expired", "message": "登录会话已结束或过期"}
        response.raise_for_status()
        result = response.json()
    return {"success": bool(result.get("success")), "status": result.get("status"), "message": result.get("message", "")}


def _local_file(path):
    target = Path(str(path or "")).expanduser()
    if not target.is_file():
        raise ValueError(f"文件不存在: {path}")
    return target


@prism_tool(name="prism_import_material", category="system",
            description="把本地视频/图片文件导入 Prism 素材库（等同前端上传并保存），返回素材 file_id。飞书里用户发来的文件用其本地缓存路径。",
            parameters={"type": "object", "properties": {
                "path": {"type": "string", "description": "本地文件路径"},
                "title": {"type": "string", "description": "显示名（可选，保留原扩展名）"},
                "note": {"type": "string", "description": "备注（可选）"},
                "group": {"type": "string", "description": "分组（可选）"}},
                "required": ["path"]})
async def prism_import_material(path: str, title: str = "", note: str = "", group: str = ""):
    import httpx
    from fastapi_app.core.runtime import get_api_base_url
    source = _local_file(path)
    form = {k: v for k, v in {"filename": title, "note": note, "group": group}.items() if v}
    async with httpx.AsyncClient(timeout=600) as client:
        with source.open("rb") as handle:
            response = await client.post(f"{get_api_base_url()}/files/upload-save", data=form,
                                         files={"file": (source.name, handle)})
        response.raise_for_status()
        result = response.json()
    data = result.get("data") or {}
    return {"success": bool(result.get("success")), "file_id": data.get("id"), "filename": data.get("filename"),
            "size_mb": data.get("size_mb"), "message": result.get("message", "")}


@prism_tool(name="prism_set_material_cover", category="system",
            description="把本地图片设为素材封面（上传到素材封面库，横竖版按图片尺寸自动识别）。platform 默认 all。",
            parameters={"type": "object", "properties": {
                "file_id": {"type": "integer", "description": "素材 file_id"},
                "path": {"type": "string", "description": "本地图片路径"},
                "platform": {"type": "string", "description": "all / douyin / xiaohongshu / kuaishou / bilibili / wechat / tiktok / youtube / instagram"}},
                "required": ["file_id", "path"]})
async def prism_set_material_cover(file_id: int, path: str, platform: str = "all"):
    import httpx
    from fastapi_app.core.runtime import get_api_base_url
    image = _local_file(path)
    async with httpx.AsyncClient(timeout=120) as client:
        with image.open("rb") as handle:
            response = await client.post(f"{get_api_base_url()}/files/{int(file_id)}/covers", data={"platform": platform or "all"},
                                         files={"images": (image.name, handle)})
        response.raise_for_status()
        return response.json()


@prism_tool(name="prism_update_material_note", category="system",
            description="更新素材元数据：标题、描述、标签、备注、显示名（只改传入的字段）。",
            parameters={"type": "object", "properties": {
                "file_id": {"type": "integer"}, "title": {"type": "string"}, "description": {"type": "string"},
                "tags": {"type": "string"}, "note": {"type": "string"}, "filename": {"type": "string"}},
                "required": ["file_id"]})
async def prism_update_material_note(file_id: int, title: str = None, description: str = None, tags: str = None,
                                     note: str = None, filename: str = None):
    import httpx
    from fastapi_app.core.runtime import get_api_base_url
    body = {k: v for k, v in {"title": title, "description": description, "tags": tags, "note": note, "filename": filename}.items() if v is not None}
    if not body:
        raise ValueError("没有要更新的字段")
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.patch(f"{get_api_base_url()}/files/{int(file_id)}", json=body)
        response.raise_for_status()
        return response.json()


@prism_tool(name="prism_update_account_note", category="system",
            description="更新账号备注或显示名（只改传入的字段）。",
            parameters={"type": "object", "properties": {
                "account_id": {"type": "string"}, "note": {"type": "string"}, "name": {"type": "string"}},
                "required": ["account_id"]})
async def prism_update_account_note(account_id: str, note: str = None, name: str = None):
    import httpx
    from fastapi_app.core.runtime import get_api_base_url
    body = {k: v for k, v in {"note": note, "name": name}.items() if v is not None}
    if not body:
        raise ValueError("没有要更新的字段")
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.patch(f"{get_api_base_url()}/accounts/{account_id}", json=body)
        response.raise_for_status()
        return response.json()
