# Prism 外侧 Agent 接入

## 单一发现入口

在项目根用本项目的Python运行：

```text
<PYTHON> <PRISM_ROOT>/prism_cli.py capabilities
<PYTHON> <PRISM_ROOT>/prism_cli.py tool list
<PYTHON> <PRISM_ROOT>/prism_cli.py tool invoke echo --json-file <PARAMS.json>
<PYTHON> <PRISM_ROOT>/prism_cli.py skill list
<PYTHON> <PRISM_ROOT>/prism_cli.py skill show prism-project-layout
<PYTHON> <PRISM_ROOT>/prism_cli.py mcp
<PYTHON> <PRISM_ROOT>/prism_cli.py integrations export --output <LOCAL_OUTPUT>
```

`mcp` 是完整工具服务器；不要拿只有两个委托工具的 `agent-mcp` 代替。
Codex、Claude、Hermes、Cursor等只要支持标准本机stdio MCP即可使用完整能力。
连接初始化后 `tools/list` 返回所有已注册业务工具和兼容legacy工具，
`resources/list/read` 与 `prompts/list/get` 发现项目技能。
`prism_capabilities`、`prism_skill_read`也让仅支持tools的客户端获取同样资料。

## 客户端配置

导出只生成文件，绝不覆盖用户全局配置。路径、Python来自当前项目，而不是桌面Hermes安装。

- Codex：`codex.config.toml`内容可合并进项目作用域 `.codex/config.toml`；
  原生CLI还支持 `codex mcp add prism -- <PYTHON> <PRISM_ROOT>/prism_cli.py mcp`，
  此命令可能写用户级配置，因此必须由用户明确选择，导出器不会自动执行。
- Claude Code：`claude.mcp.json`采用 `mcpServers.prism.command/args/env`；
  合并进项目 `.mcp.json`，保留任何现有服务器。启动后按客户端要求信任/批准该项目服务器。
- 官方Hermes Desktop：将 `hermes.config.yaml`中的 `mcp_servers.prism` 合并到其独立配置；
  只连接本项目MCP子进程，不改其source、Python、home、profile、会话或网关锁目录。
  也不要把外部桌面的配置复制回内嵌Hermes。
- 其他MCP客户端：使用 `generic.mcp.json` 中的stdio命令和参数。

所有片段均不含账号token/cookie/API密钥；配置文件中的本机绝对路径是本地运行数据，不要提交到Git。
本机没有Claude CLI时只能验证JSON与通用协议，不能把该结果说成Claude客户端已连接。

## 自动纳新与并发

新增功能使用共用 `ToolSpec` 或 `@prism_tool`（扫描指定业务目录），参数schema同步进入
MCP/CLI/API。长连接MCP再次tools/list发现新注册函数；修改已有Python handler/schema后
按普通代码发布规则重启相应进程，不尝试危险的热重载业务模块。
新增项目自有技能仅需加入 `docs/hermes-skills/<name>/SKILL.md`，资源/提示/CLI实时发现。
既有静态布局表仅是速查，完整清单始终由capabilities动态生成，不把测试绑定到固定工具数。

每条完整MCP会话使用一个持久asyncio循环，默认64在途请求，上限可配置1..512；
请求可乱序完成，JSON-RPC id负责配对，notifications/cancelled可取消对应请求。
同步handler转工作线程，输出锁仅保护单行协议完整性，不覆盖工具执行。
没有改变Celery、PlatformTaskManager、AsyncTaskPool或数据库池容量。

安全边界：仅本机stdio，无新建无鉴权公网服务。技能读取只接受库存中的精确名称，
不得读取任意文件。操作工具仍需调用方授权，发布类工具会真实执行，不因可发现而自动发布。
`agent-mcp`的整Agent委托保持原隔离/超时及单目标语义，不能把其单目标包装误当完整工具服务器。


## 项目专属飞书与人机验证码

`prism tool invoke prism_feishu_status --json '{}'` 返回本地配置路径和缺失字段。
把 `runtime-data/feishu/.env.example` 复制成同目录 `.env` 后在本机填写专属机器人App ID、App Secret。私信配置个人 `PRISM_FEISHU_RECIPIENT_OPEN_ID`；群通知需同时设置 `PRISM_FEISHU_RECIPIENT_TYPE=chat_id`、指定 `PRISM_FEISHU_RECIPIENT_CHAT_ID` 和 `PRISM_FEISHU_ALLOW_GROUP=1`。不猜收件人，不自动选群，不复用官方Hermes Desktop的Bot，Secret不要贴到聊天。
认证检查为 `prism_feishu_verify`，不发送消息。用户明确开启 `PRISM_FEISHU_NOTIFY_VERIFICATION=1` 后，后端常驻通知任务（不依赖前端页面）会后台路由验证弹窗图片，或agent调用 `prism_route_verification_events` (`send=true`)。
未配置、认证失败或发送失败时保持本地pending；每个事件使用Redis去重/短租约，不串行化其他账号发布或占用全局异步池。
截图只取验证弹窗/表单，遮住输入框；不整页截取账号信息。图片绑定请求且过期清理；只有图片准备好才发，缺图时明确保留本机处理。图片先上传再用同一明确接收目标发送，私信/群策略分开。通知不等于自动解验证码或自动聊天网关；实际验证码值、Cookie、Token不出现在消息文本或日志中。后台运行可由 `prism_verification_delivery_status` 的Redis心跳核验，心跳不代表飞书已认证。
后端固定7000，Worker7001；使用capabilities动态发现，不把旧的端口或工具计数写死到外部提示词。


独立聊天网关：配置完成后执行 `prism tool invoke prism_feishu_gateway_plan --json '{}'`，
再由本机监督器运行 `<PYTHON> <PRISM_ROOT>/scripts/hermes/project_feishu.py --run`。
缺少专属凭证时退出2，不创建第二个共享bot连接。
聊天使用 `runtime-data/feishu/hermes-home` 独立会话、SOUL、技能和gateway锁，仅使用本项目内嵌Hermes依赖库，不使用官方Desktop的数据。
专属收件人同时作为飞书允许私信用户，其他平台显式禁用，清除继承的共享FEISHU/其他平台凭证。
当前验证码链路是“指定私信/群接收验证区域图片 → 用户在本机验证码入口提交”；尚未实现“飞书回复验证码自动回填”，不能把提醒等同完整自动验证闭环。


长连接MCP现在声明 `tools.listChanged=true`，每两秒后台扫描能力变化并发送 `notifications/tools/list_changed`。宿主应刷新tools/list；若宿主运行时工具封装仍缓存旧schema，可用已知 `prism_capabilities` 发现后通过 `prism_invoke_tool(name, arguments)`调用新工具，避免每新增功能都重新配置客户端。未知工具直呼也会先刷新一次目录。
