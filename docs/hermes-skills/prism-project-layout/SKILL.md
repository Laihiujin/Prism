---
name: prism-project-layout
description: "Prism 项目布局与调用指南：目录结构、全部后端 API 路由、prism CLI 用法、Hermes MCP 工具清单，以及各服务端口。"
version: 1.1.0
author: Prism
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Prism, project-layout, api, cli, mcp, publishing]
    related_skills: []
prerequisites:
  commands: [prism]
---

# Prism 项目布局与调用指南

创作者中心远程画面：`POST /api/v1/accounts/{account_id}/creator-center/open`
返回 `data.session_id`。前端自动展开浏览器面板，并复用
`GET /api/v1/auth/qrcode/view/{session_id}` 与
`POST /api/v1/auth/qrcode/pointer/{session_id}` 的实时截图和人工点击、拖动接口。
Agent 可用现有 `get_login_browser_frame` / `login_browser_pointer` 工具操作同一会话。
实时画面返回可选 `focus` 矩形（x/y/width/height，视口像素），并将聚焦输入框滚动到可见位置。
创作者中心会话默认保留一小时；过期或页面已关闭时须重新打开，关闭面板不关闭浏览器。
远程画面放大后默认进入平移模式，触屏拖动只移动本地画面；切换“操作网页”后才发送远程手势。
扫码刷新：`POST /api/v1/auth/qrcode/generate` 传原 `session_id`、相同 `platform/account_id`，
在原浏览器页面重载并返回新二维码，保持原会话标识和浏览器进程。
`start_login_qrcode` 工具的可选 `session_id` 参数使用同一路径；扫码有效期与浏览器一小时保留期分开。

扫码分发一级页：`/qr-distribution`（`/tasks/distribution` 兼容）。
后端 `GET/POST /api/v1/tasks/distribution`、`GET /{task_id}`、`POST /{task_id}/action`。
共用 Agent 工具：`list_qr_distributions` / `create_qr_distribution` /
`get_qr_distribution` / `qr_distribution_action`。创建参数放在 `configuration` 中，
固定每条素材对应的平台预设，后台独立登录后生成账号任务包。
默认跳过自动执行；派发后可以 `configure` 保存或 `publish` 执行，
`schedule` 可设置 `schedule_type`、`scheduled_time`（北京时间）、`interval_seconds`、`item_count`。
剩余素材保留待执行，已提交素材不重复执行。完整参数及恢复语义见 `docs/qr-distribution.md`。
远程浏览器 `login_browser_pointer` 另支持 `wheel`（delta_x/delta_y）、
`text`（text）、`key`（key，如 Enter/Tab/Control+A）。仅操作网页，不覆盖系统弹窗。
二维码每30秒从原页面读取，不重载；需要重载时遵守10分钟起的退避与每个独立登录会话滚动24小时12次预算。
已扫码和人工验证时不自动重载。

Prism 是一个多平台内容编排与发布项目（矩阵调度 + AI 服务 + 账号/代理/运行时管理），
技术栈为 FastAPI（后端）、Next.js（前端）、Celery/Redis（任务队列）、Patchright（浏览器自动化）、
Electron（桌面端）、Hermes Agent（内置 AI 助手）。本技能描述项目布局，以及 Hermes 可用的
**全部 API、CLI、MCP 工具**及其调用方式。

## 1. 项目目录布局

```text
Prism/
├── prism_backend/          # FastAPI 后端
│   ├── fastapi_app/
│   │   ├── main.py         # 应用入口（docs_url=/api/docs, openapi_url=/api/openapi.json）
│   │   ├── api/v1/         # v1 路由（见 §2 全部前缀）
│   │   │   └── agent/      # Hermes/OpenClaw Agent API + config 路由
│   │   ├── agent/          # Hermes 集成层
│   │   │   ├── hermes_agent.py        # CLI 桥接 + Dashboard/WebUI 进程托管
│   │   │   ├── hermes_config.py       # llm_config.toml ↔ hermes-home/config.yaml 同步
│   │   │   ├── hermes_update.py       # 更新调度器
│   │   │   ├── mcp_server.py          # stdio MCP server（暴露实时合并工具目录）
│   │   │   ├── agent_mcp_server.py    # agent MCP server（暴露 Hermes agent 本身，Prism-only sandbox）
│   │   │   ├── hermes_tools*.py       # BaseTool 工具实现
│   │   │   ├── tikhub_tools.py        # TikHub 工具
│   │   │   └── tool_runtime.py        # BaseTool/ToolResult 基类
│   │   ├── core/config.py   # 端口/前缀等配置（API_V1_PREFIX=/api/v1, PORT=7000）
│   │   └── services/        # 业务服务（含 tool_registry.py：/tools 技能管理）
│   ├── config/              # 配置目录
│   │   ├── conf.py
│   │   └── llm_config.toml          # Hermes 模型/provider/api_key 配置（用户编辑）
│   ├── db/                  # 数据库（本地数据，不提交）
│   └── uploader/            # 各平台上传统一封装（douyin/ks/xiaohongshu/tencent/bilibili/baijiahao/tk/youtube）
├── prism_frontend/          # Next.js 控制台（端口 3000）
├── prism_cli.py             # prism CLI 入口（pyproject 注册为 `prism` 命令）
├── scripts/                 # 启动/运维脚本（deploy/dev/fixes/hermes/ip_pool/launchers/maintenance/packaging/release/tests/utilities）
├── tools/                   # 自托管组件
│   ├── hermes-agent/        # Hermes Agent 运行时（git 子模块，不提交）
│   ├── hermes-home/         # Hermes 运行时数据（config.yaml、skills/、sessions/…，不提交）
│   ├── hermes-webui/        # Hermes WebUI（端口 9131）
│   └── persona-studio/      # Persona 指纹/浏览器身份
├── desktop-electron/        # Electron 客户端与打包
├── docs/                    # 文档（agent-bootstrap.md、architecture/…）
├── runtime-data/            # 运行时数据（app/hermes-home/skills 为 /tools 技能管理根，不提交）
├── .env                     # 本地环境配置（端口、Redis、浏览器路径、Playwright 等）
└── AGENT.md                 # 仓库规范（敏感数据不入库、border token 规则等）
```

### 素材、封面、账号凭据落盘位置

被问「素材/封面存在哪个文件夹」直接给绝对路径，不要只答 `videoFile`：

- 视频与图片素材：`prism_backend/videoFile/<uuid>.<ext>`（用户手工放进去的 mp4/封面图也在这一层，与 uuid 命名的文件混在一起）
- 封面库：`prism_backend/videoFile/covers/`，含 `ai_cover_<file_id>_<平台>_<时间戳>_<hash>.png`、`first_frame_<file_id>.png`、库数据 `library_<file_id>.json`
- 账号 cookie：`prism_backend/cookiesFile/`；B站那份是 biliup 格式（`cookie_info.cookies`），不是 Playwright `storage_state`
- 浏览器账号 profile：按账号隔离的持久目录（见 §运行环境），不要拿 `runtime-data/tmp` 当身份目录

## 2. 后端 API（全部前缀）

后端基础地址：`http://127.0.0.1:7000`（固定为 7000；端口冲突必须报告归属，不自动漂移）。API v1 前缀：`/api/v1`。
在线文档：`http://127.0.0.1:7000/api/docs`；OpenAPI JSON：`http://127.0.0.1:7000/api/openapi.json`。
调用任何 API 前，可先 GET `/api/openapi.json` 获取全部路径、方法、参数与响应结构。

| 前缀 | 说明 |
|---|---|
| `/api/v1/ping` | 连通性测试 |
| `/api/v1/accounts` | 账号管理（列表/增删改/状态） |
| `/api/v1/accounts/tools` | 账号工具 |
| `/api/v1/campaigns` `/plans` `/task-packages` | 投放计划 / 计划别名 / 任务包 |
| `/api/v1/auth` `/auth/login/browser` | 登录认证 / 浏览器登录 |
| `/api/v1/files` `/materials` | 文件管理 / 素材管理 |
| `/api/v1/analytics` | 数据分析（发布统计/互动/增长/趋势） |
| `/api/v1/scripts` | 后端脚本（GET /list 列出白名单脚本，POST /run 执行） |
| `/api/v1/publish` | 发布管理（矩阵/批量发布） |
| `/api/v1/tasks` `/tasks/distribution` | 任务队列 / 分发别名 |
| `/api/v1/recovery` | 恢复/补偿 |
| `/api/v1/data` | 数据 |
| `/api/v1/ai` `/ai/threads` `/ai-prompts` | AI 服务 / 线程 / AI 配置 |
| `/api/v1/dashboard` | 仪表盘 |
| `/api/v1/system` `/browser-profiles` | 系统维护 / 浏览器档案 |
| `/api/v1/verification` | 验证码 |
| `/api/v1/agent` `/agent/config` | Hermes Agent API（run/stream/stop/confirm、config/hermes、runtime、update、dashboard） |
| `/api/v1/matrix` | 矩阵发布调度 |
| `/api/v1/manual-tasks` | 人工任务管理 |
| `/api/v1/ip-pool` | IP 池管理（list/add/remove/test） |
| `/api/v1/concurrency` | 并发控制 |
| `/api/v1/cookies` | Cookie 验证/导入导出/刷新 |
| `/api/v1/creator` | 创作者中心 |
| `/api/v1/mediacrawler` | MediaCrawler |
| `/api/v1/crawler` | 混合爬虫（fetch_video / fetch_account_videos） |
| `/api/v1/tikhub` | TikHub 桥接 |
| `/api/v1/persona-proxy` | 代理网关（per-country 7771-7776） |
| `/api/v1/persona` | Persona Dashboard 托管 |
| `/api/v1/platforms` | 平台总入口 |
| `/api/v1/platforms/douyin` `/kuaishou` `/xiaohongshu` `/tencent` `/bilibili` `/tasks` | 各平台接口与平台任务 |
| `/api/v1/tools` | 开发者工具（/tools 页面，一键安装/启停 Hermes 技能） |
| `/api/v1/ccswitch` | CC Switch 桥接 |

## 3. CLI（prism）

入口：`prism_cli.py`，pyproject 注册为 `prism` 命令。用法：
`prism <platform> <action> [flags]`，平台与动作：

| 平台 | 动作 |
|---|---|
| `douyin` `kuaishou` `xiaohongshu` | `login` `check` `upload-video` `upload-note` |
| `bilibili` | `login` `check` `upload-video`（login 需交互终端，用 biliup） |
| `channels`（别名 `tencent`） | `login` `check` `upload-video` |
| `baijiahao`（别名 `baijia`） | `login` `check` `upload-video` |
| `tiktok`（别名 `tk`） | `login` `check` `upload-video` |
| `youtube`（别名 `yt`） | `login` `check` `upload-video` |
| `service` | 进程管理（start/stop/restart/status/logs/list，转发给 process_manager） |

常用 flag：`--account <名称>`（必填）、`--file`、`--title`、`--desc/--description`、`--tags`、
`--schedule "YYYY-MM-DD HH:MM"`、`--thumbnail`、`--headless/--headed`、`--debug`。
B 站 `--tid` 必填；抖音支持 `--thumbnail-landscape/--thumbnail-portrait/--product-link/--product-title/--declaration`。

其他脚本目录：`scripts/` 与 `prism_backend/scripts/`（启动、维护、部署、测试等）。

## 4. Hermes MCP 工具（常用，完整名单见“工具总表”）

`sentiment_collect`：按关键词执行一轮舆情直采（不走付费接口、不删除数据）。参数示例：
`{"keyword":"智能门锁","platforms":["douyin","xiaohongshu"],"max_items_per_pair":100}`。
条数按每个关键词和平台的组合分别计算，同一组合只计去重帖子，省略条数表示不限。
网页「立即抓取」使用分批后台任务；平台提前结束时，实际结果可以低于目标数。

Hermes 通过 `tools/hermes-home/config.yaml` 的 `mcp_servers.prism` 注册了一个 stdio MCP server
（`python -m fastapi_app.agent.mcp_server`），把 `prism_backend/fastapi_app/agent/` 下所有
`BaseTool` 子类暴露为可调用工具（`tools/list` + `tools/call`）。

另有 `prism agent-mcp`（`python -m fastapi_app.agent.agent_mcp_server`）：把 Hermes agent 本身暴露给
**外部** MCP 客户端，只有 `prism_agent_run` / `prism_agent_status` 两个工具，工作目录锁定 Prism 仓库根，
非 Prism checkout 拒绝启动。**不要**把它注册进 Hermes 自己的 `mcp_servers`（会递归调用自身）。

完整清单：

**账号/素材/发布（hermes_tools.py）**
- `list_accounts` — 列出可用账号（platform/status 筛选）
- `list_files` / `get_file_detail` — 素材视频列表 / 详情
- `generate_ai_metadata` — AI 生成标题/标签（可传 `platform` 启用平台网感文案规则 + 字数/话题红线，见 `prism-title-topic`）
- `POST /api/v1/ai/chat`（设置页"标题生成 / 对话模型"）— 请求体可带 `platform`（`douyin`/`xiaohongshu`/`kuaishou`/`bilibili`/`video_account`/`tiktok`）与 `language`（`zh`/`en`/`bilingual`，TikTok 默认双语），生成结果按平台红线截断。
- `publish_batch_videos` — 批量发布视频
- `create_publish_preset` / `list_publish_presets` / `use_preset_to_publish` — 发布预设
- `get_task_status` / `list_tasks_status` — 任务状态查询
- `data_analytics` — 数据分析报告
- `external_video_crawler` / `account_video_crawler` — 外部链接抓取 / 项目账号视频抓取

**扩展（hermes_tools_extended.py，与上表重名者以 hermes_tools 为准）**
- `ip_pool_manager` — IP 池 list/add/remove/test
- `run_backend_script` — 执行后端白名单脚本（POST /api/v1/scripts/run）
- `cookie_manager` — Cookie list/export/import/refresh

**社媒 API（hermes_tools_social_api.py，走 /api/v1/douyin-tiktok/api/...）**
- `douyin_fetch_user_info` / `douyin_fetch_user_videos` / `douyin_fetch_video_detail`
- `tiktok_fetch_user_info` / `tiktok_fetch_user_videos` / `tiktok_fetch_video_detail`
- `bilibili_fetch_user_info` / `bilibili_fetch_user_videos` / `bilibili_fetch_video_detail`

**TikHub（tikhub_tools.py，需配置 TikHub API key）**
- `tikhub_kuaishou_user_info` / `tikhub_kuaishou_user_posts`
- `tikhub_xiaohongshu_user_info` / `tikhub_xiaohongshu_user_notes` / `tikhub_xiaohongshu_note_id`
- `tikhub_wechat_channels_home` / `tikhub_wechat_channels_video_detail`

## 5. 服务端口速查

| 服务 | 端口 |
|---|---|
| FastAPI 后端 | 7000（`.env` BACKEND_PORT） |
| Next.js 前端 | 3000 |
| Hermes Dashboard | 9119 |
| Hermes WebUI | 9131 |
| Persona API | 8787 |
| Persona per-country 代理网关 | 7771–7776 |
| Redis | 6379 |

## 6. Hermes 集成点

- 模型配置：`prism_backend/config/llm_config.toml`（`[llm]` provider/model/api_key/base_url，`[runtime]` max_turns）。
  保存时由 `hermes_config.py::sync_agent_config_to_runtime` 同步到 `tools/hermes-home/config.yaml`，
  并写入 `mcp_servers.prism`（指向 `python -m fastapi_app.agent.mcp_server`）。
- Agent 执行：`POST /api/v1/agent/hermes-run`（一次性）、`/agent/hermes-stream`（SSE 流式）、
  `/agent/hermes-stop`、`/agent/hermes-confirm`；配置见 `/agent/config/hermes*`。
- Dashboard/WebUI 启动：`POST /agent/config/hermes/dashboard/start`（backend: official|webui）、
  `/dashboard/stop`；状态 `GET /agent/config/hermes/runtime`。
- 更新：`GET /agent/config/hermes/update`、`PUT .../update/settings`、`POST .../update/check`、`POST .../update/apply`。

## 7. 工作流建议

1. **先看文档**：`docs/agent-bootstrap.md`（CLI 契约）、`README.md`、`AGENT.md`（仓库规范）。
2. **矩阵/批量操作**优先走后端 API（/matrix、/publish、/tasks），**单平台明确操作**走 `prism` CLI。
3. **数据采集**优先用 MCP 工具（social API / crawler / tikhub），不要滥用浏览器自动化。
   **抖音、B站视频数据采集固定走 HTTP（`douyin_tiktok_api` 对应爬虫），不得因403擅自改成浏览器采集或空白profile。** 浏览器仅用于登录、发布、创作者中心等原有交互流程；采集遇403应核查账号Cookie、请求头、参数和签名，并准确报告失败，不把旧缓存或未取得指标当新数据。
   抖音原生 HTTP 请求须携带当前账号自身的 UIFID、时间戳及 `x-secsdk-web-signature`；不得生成假 UIFID、借用其他账号或共享 YAML Cookie。新登录保存时同步主站登录态；旧导出文件缺字段时，采集前自动从本账号既有 Persona Profile 同步一次身份凭据并保存。该步骤只维护登录态，视频数据仍全部由 HTTP 库获取，不新建身份、不清空 Profile。HTTP403 仅在自身凭据确实更新后重试一次；失败有60秒冷却、同账号去重、不同账号并发。实际掉线或验证码须人工处理，返回真实失败并保留缓存。外侧 Agent 可通过共用工具 `sync_douyin_http_login_state(account_ids?, visit_main_site?)` 主动同步，工具不返回 Cookie 值。
4. **账号操作前**先 `list_accounts` 或 `prism <platform> check --account <name>` 验证。
5. **登录产生二维码**时展示图片给用户；B 站登录必须在用户本地交互终端执行。
6. 不提交任何本地数据（cookies、浏览器档案、指纹、代理、数据库、日志）到 Git。

## 运行环境与进程

Windows `start.bat` → 隐藏启动器 → `scripts/runtime/ensure-runtime.cjs`；
macOS `start-mac.sh` 走相同供给器。安装包不携带 Python 虚拟环境。
首次启动通过 micromamba 创建共享 Python 和独立的 Hermes、Persona 环境。
组件优先采用 `.python-version`，并校验 `requires-python`，不改变后端解释器。
实际路径由 `PRISM_ENV_DIR`、`PRISM_COMPONENT_ENV_DIR`、`PRISM_HERMES_PYTHON`
及运行数据目录中的 `runtime-manifest.json` 指引。
所有已启用服务由 PM2 托管，`prism-recovery` 检查反复重启，
执行有限次数重启/依赖修复后熔断，主动停止的进程不自动拉起。
详情见 `scripts/packaging/provision/README.md`。

### Skill 只有一个源：docs/hermes-skills

- 唯一权威来源：`docs/hermes-skills/<skill>/`（SKILL.md + references/ + scripts/）。
- 其它位置的同名 skill（`tools/hermes-home/skills`、`runtime-data/app/hermes-home/skills`、
  `runtime-data/hermes-home/skills`、`runtime-data/feishu/hermes-home[/profiles/*]/skills`）
  都是自动副本，**不要直接改副本**——下次同步会被覆盖。
- 改完 docs 后同步磁盘副本：MCP/CLI/API 共用工具 `sync_project_skills`
  （`prism tool invoke sync_project_skills --json '{}'`，或 `POST /api/v1/tool-catalog/sync_project_skills`）。
  `success` 为真且 `mismatched` 为空，才说明仓库内副本与源的字节一致。
  这只更新磁盘。已经打开的 Hermes 会话仍用启动时读入的技能正文，要新开会话才读到新副本；
  MCP / 后端 / Worker / Celery 进程里的 Python 代码也不会因此重载（见 `docs/agent/runtime-reload.md`）。

### 在本机用 terminal 改源码

- 单条 heredoc 写长文件会被截断（表现为 `unexpected EOF` 且文件根本没生成）：改用 `cat >> f <<'EOF'`
  分块追加，每块 ≤60 行，每块写完 `wc -l` 核对行数再继续。
- 原生程序不认 MSYS 路径：`python /tmp/x.py` 会去找 `E:\tmp\x.py`；补丁脚本先 `cp` 进仓库目录
  或 `$TMPDIR` 再运行，跑完删除，避免留在仓库里。
- 批量改源码用带断言的补丁脚本（`assert s.count(old) == 1` 再 `replace`）；遇到转义层数不确定
  （源码里的 `\n` 与 heredoc 写入的 `\n` 层数不同）就改用 `s.index(start)`/`s.index(end)` 按区间替换，
  否则断言 0 命中，容易误判成“改过了”。

## CMS 访问安全

`/cms` 跳转到独立 CMS 密码入口（源码默认 `http://127.0.0.1:8441/cms`，安装包默认 8442，冲突时自动选择空闲端口）。
`prism-cms` 和 `prism-cms-tunnel` 均由 PM2 管理，公网连接统一密码网关；登录后根路径 `/` 进入完整工作台，`/cms` 为访问安全配置页。
应用页面、静态资源、业务 API、上传与 WebSocket 均在会话验证后转发到本机前端，
未登录时页面跳转登录页、API 返回 401。业务写请求校验同源，CMS 安全设置另校验 CSRF。
运行数据目录的 `cms/` 保存加盐密码哈希、访问设置、临时公网链接与安全审计，
这些均为本机私有数据，不提交 Git。新安装需先在本机初始化 CMS 密码，再开启公网。
安装包通过 `PRISM_RUNTIME_MODE=production` 标记生产模式；源码启动为 development。
生产 CMS 禁止切换到实验性的 HTTP 抖音登录。
Agent/CLI 可调用 `cms_access_status` 查询访问状态和链接；不会返回密码与会话。
外部托管的前端可通过 `PRISM_CMS_URL` 指定对应 CMS 地址。
默认 Quick Tunnel 链接在连接器重建后改变；固定域名需配置自己的 Cloudflare Tunnel。

## 只存草稿（抖音、B站、视频号）

三个入口能力相同，都不会发布：

- MCP / 工具：`save_draft_to_douyin`、`save_draft_to_bilibili`、`save_draft_to_channels`
- API：`POST /api/v1/tool-catalog/<工具名>`；矩阵发布 `POST /api/v1/publish/batch` 的 `platform_settings.<平台>.save_as_draft=true`
- CLI：`prism douyin|bilibili|channels save-draft --account <账号> --file <视频> --title <标题> ...`
- 前端：矩阵发布页这三个平台默认只存草稿，关闭开关才真实发布。图文发布和 B站分P 不支持草稿，仍是真实发布。

## 工具总表

以下是历史速查，不是固定总数；实时完整清单由 `prism capabilities` 生成，MCP 和 `prism tool list` 相同，调用：`prism tool invoke <name> --json '{...}'`。参数看 `prism tool list` 的 `inputSchema`。`category` 为 `mcp` 的工具不走 `/api/v1/tool-catalog`，其余都可用 `POST /api/v1/tool-catalog/<name>` 调用。

**注意：** `publish_*` 和 `use_preset_to_publish` 会真实发布，优先用 `save_draft_to_*`。

**暂停，不要用来发定稿：** `use_preset_to_publish`、`publish_batch_videos`、`create_publish_preset`、通用 `publish_video`。预设仍不保存封面、分区、声明和平台专属配置；批量入口的空标题仍会换成素材 `ai_title`，空话题列表仍会换成素材话题。专用工具 `publish_video_to_<平台>` / `save_draft_to_<平台>` / `douyin_preview` / `preview_video_channels` / `preview_xiaohongshu` 才是预览和草稿的入口。不认识的参数名会报错，不会静默丢掉。

### 发布与草稿（25）

`save_material_preset` `list_material_presets` `create_publish_preset` `douyin_preview` `list_publish_presets` `publish_article` `publish_batch_videos` `publish_multipart_to_bilibili` `publish_note_to_douyin` `publish_note_to_kuaishou` `publish_note_to_xiaohongshu` `publish_to_twitter` `publish_video` `publish_video_to_baijiahao` `publish_video_to_bilibili` `publish_video_to_channels` `publish_video_to_douyin` `publish_video_to_kuaishou` `publish_video_to_tiktok` `publish_video_to_xiaohongshu` `publish_video_to_youtube` `save_draft_to_bilibili` `save_draft_to_channels` `save_draft_to_douyin` `use_preset_to_publish`

### 登录与账号校验（25）

`check_account_baijiahao` `check_account_bilibili` `check_account_channels` `check_account_douyin` `check_account_kuaishou` `check_account_tiktok` `check_account_twitter` `check_account_xiaohongshu` `check_account_youtube` `cookie_manager` `get_login_browser_frame` `get_login_status` `login_browser_pointer` `login_to_baijiahao` `login_to_bilibili` `login_to_channels` `login_to_douyin` `login_to_kuaishou` `login_to_tiktok` `login_to_twitter` `login_to_xiaohongshu` `login_to_youtube` `login_verification_action` `start_login_qrcode` `start_login_sms`

### 封面（5）

`adapt_material_cover` `generate_cover` `get_cover_job` `list_material_covers` `select_material_cover`

### 采集（18）

`account_video_crawler` `bilibili_fetch_user_info` `bilibili_fetch_user_videos` `bilibili_fetch_video_detail` `douyin_fetch_user_info` `douyin_fetch_user_videos` `douyin_fetch_video_detail` `external_video_crawler` `tikhub_kuaishou_user_info` `tikhub_kuaishou_user_posts` `tikhub_wechat_channels_home` `tikhub_wechat_channels_video_detail` `tikhub_xiaohongshu_note_id` `tikhub_xiaohongshu_user_info` `tikhub_xiaohongshu_user_notes` `tiktok_fetch_user_info` `tiktok_fetch_user_videos` `tiktok_fetch_video_detail`

### 代理与网络（3）

`ip_pool_manager` `mihomo_control` `proxy_gateway`

### 浏览器运行时（7）

`apply_browser_provider` `get_browser_headless` `get_browser_runtime` `get_platform_browser_preferences` `list_available_browsers` `set_browser_headless` `set_platform_browser_preferences`

### 任务、历史与验证码（6）

`get_task_status` `list_history` `list_publish_verifications` `list_tasks_status` `resend_publish_verification` `submit_publish_verification`

### 其他（15）

`add` `cms_access_status` `create_qr_distribution` `data_analytics` `echo` `generate_ai_metadata` `get_file_detail` `get_qr_distribution` `list_accounts` `list_files` `list_qr_distributions` `open_creator_publish_page` `qr_distribution_action` `reverse` `run_backend_script`


## 外侧 Agent：完整动态能力与新增功能自动纳入

完整清单以 `prism capabilities` 或 MCP resource `prism://capabilities` 为准；
上面的人工速查表仅作兼容索引，不再要求给每次新增能力手工复制清单。
`prism tool list`、MCP `tools/list`、`GET /api/v1/tool-catalog` 使用同一完整工具视图，
同名 legacy BaseTool 保留其既有参数/行为，CLI/API 不再使用另一套同名schema。
新能力登记 `ToolSpec` 或使用 `@prism_tool`；MCP 再次 `tools/list` 自动扫描新增函数，
CLI 新进程自动纳入，无需再改 MCP/CLI/前端的工具枚举。

- `prism_capabilities`：完整工具schema、CLI入口、项目技能、唯一后端地址（不含账号密钥）。
- `prism_skill_read`：按精确技能名读取项目自有技能，不允许任意路径或 `.env` 读取。
- `prism skill list` / `prism skill show prism-project-layout`：CLI技能发现/读取。
- MCP `resources/list/read`：`prism://capabilities` 及 `prism://skills/<name>`。
- MCP `prompts/list/get`：每个项目技能的可复用提示。只发现 `docs/hermes-skills/*/SKILL.md`，
  不打包本地私人技能、第三方无许可技能、用户会话或账号信息。
- `prism integrations export --output <本地目录>`：导出 Codex TOML、Claude/通用 MCP JSON、
  Hermes YAML片段及动态能力JSON；不修改全局客户端配置。
- `hermes_desktop_handshake` / `GET /api/v1/agent/config/hermes/desktop/handshake`：
  官方 host-rendezvous-v1，只读 identity/health/status 身份握手；桌面和内嵌
  source/Python/home/锁目录独立，不返回或复制 token/账号密钥；超时不阻塞发布池。

对外默认用 `prism mcp`（完整业务工具），不是只有两个工具的 `prism agent-mcp`。
后者仅供外部客户端委托整段目标；**不要注册进 Hermes 自己的 MCP 配置**以免递归。
完整 MCP stdio 使用持久异步循环，同会话默认允许64个在途请求（可用
`PRISM_MCP_MAX_IN_FLIGHT` 调整1..512），仅JSON行输出 framing 加锁，不串行化业务；
同步自动工具在工作线程执行，保持原发布/平台/数据库/任务池容量不变。
客户端的授权/确认策略仍适用；完整工具可能真实发布、改账号或管理服务，发现不等于自动执行。
完整接入说明见 `docs/external-agent-access.md`。


## 开发运行与项目专属飞书（2026-11-06）

- 对外后端固定 `http://127.0.0.1:7000`，Worker 7001；不要因端口冲突改到7002，先发现已有实例并报告冲突。
- 浏览器账号身份使用按账号隔离的持久profile，保留localStorage/IndexedDB；`runtime-data/tmp`仅是可写缓存、下载与进程通信临时区，不是账号身份目录。
- 开发热更新由启动器处理，重启会丢失内存会话；不要把代码已写入当作进程已加载，更不要仅用 `/health` 断言业务成功。
- 内嵌Hermes、官方Desktop和项目飞书bot必须独立source/home/python/锁；Desktop仅通过认证身份握手连接，不合并会话或配置。
- 项目专属飞书凭证只放 `runtime-data/feishu/.env`：`PRISM_FEISHU_APP_ID`、`PRISM_FEISHU_APP_SECRET`、明确授权的个人 `PRISM_FEISHU_RECIPIENT_OPEN_ID`；或明确群 `PRISM_FEISHU_RECIPIENT_CHAT_ID`，并同时设置 `PRISM_FEISHU_RECIPIENT_TYPE=chat_id`、`PRISM_FEISHU_ALLOW_GROUP=1`。绝不继承/抢占官方Desktop使用的同一bot。
- `prism_feishu_status` 返回缺失字段和配置路径；`prism_feishu_verify`只认证不发消息。
- 显式设置 `PRISM_FEISHU_NOTIFY_VERIFICATION=1` 后，后端常驻通知任务（无需前端页面）会把验证区域图片发到明确配置的私信或群；`prism_route_verification_events`也可供agent显式路由。未配置/失败保留原Redis pending；不自动选群、不猜收件人、不传Cookie/Token或实际验证码值。截图限验证弹窗/表单并遮住输入框，不整页截图；图像准备、到期清理、失败重试与单事件去重分开处理。用 `prism_verification_delivery_status` 查后台心跳，不能把心跳当飞书已连接。
- 飞书通知不是验证码自动代收；真正提交仍走现有 `/api/v1/verification/submit-code`，需要用户明确输入。独立飞书聊天网关缺凭证时不能声称已连通。
- 新增业务必须登记共用 `ToolSpec/@prism_tool` 并增加测试。`prism capabilities`、MCP tools/list、CLI tool list及API目录反映实时新增能力；不要手工维护固定工具数。


### 本轮已确认的固定架构

- 后端默认7000、Worker7001、前端同源代理固定7000；只有显式配置可改端口，冲突拒绝漂移，不再自动选7002。
- 源码checkout开发模式由PM2仅监听Python源文件，排除runtime/browser state；不叠加uvicorn reload。持久浏览器profile按账号分隔，重用同账号会话，跨账号仍并发。
- 内嵌Hermes使用本项目版本快照和PM依赖store；与Desktop仅认证握手，不共用home/会话/依赖store。
- 完整MCP声明tools.listChanged，并周期检查新增工具，发notifications/tools/list_changed；宿主若缓存旧schema，先用`prism_capabilities`发现，再通过`prism_invoke_tool(name,arguments)`调用新增能力，不能把宿主固定工具清单当项目能力上限。
- 本轮100个真实并发ping全部HTTP200、0.425秒；这只是连通吞吐证据，不代替浏览器/发布业务验收。

### 验证与恢复路由判断

- 正常发布/预览：沿原平台链路，禁止因为通知功能增加全局串行锁。
- 发现短信验证码输入框：保持当前浏览器与任务，生成跨进程Redis请求，捕获遮住输入框的验证区域图，按本机私信/群绑定通知；验证码只接受用户输入，不由Agent猜测。
- 无专用bot、无明确目标或未经开启群通知：保持本机pending，不使用Desktop的bot、不转发到其他群。
- UI上有独立二维码/滑块但没有短信输入框：目前不得声称通用截图路由已覆盖，需继续接平台专用检测；禁止自动解验证码或把手机预览当实际发布。
- 抖音HTTP403/缺UIFID：仅同步本账号既有Profile登录态、凭据变化后HTTP重试一次，不改为浏览器采集，不换身份。
- 后端端口冲突：核查已有7000归属并复用同项目实例，否则明确报错；不悄悄漂到7002。
- 内置Hermes每次构建项目上下文读取与MCP/CLI/API相同的实时目录，不永久缓存旧功能清单。

## Douyin/TikTok V4 + V5 gradual API rollout

Both source versions live in this project: V4 at prism_backend/douyin_tiktok_api,
V5 at tools/douyin-tiktok-api-v5. V4 is not removed. Read
docs/douyin-tiktok-local-versions.md before enabling V5 deployment.

The existing /api/v1/douyin-tiktok mount has an endpoint-scoped gateway. Phase
one adapts douyin.video_detail, tiktok.video_detail, bilibili.video_detail only.
Shared MCP / CLI / tool-catalog tools: dtk_routing_status and dtk_set_api_mode
(api, mode). Mode auto prefers V5 and falls back to V4 on transient failures;
v4 pins this one API to V4; v5 is strict and never silently falls back.
The initial canary is douyin.video_detail=auto; the other two stay v4.
V5 requires its separate service plus PRISM_DTK_V5_BASE_URL and
PRISM_DTK_V5_API_KEY. Missing V5 configuration keeps auto on V4. Never report
V5 as ready merely because its source or policy exists. Login, publish,
account-bound collection, pagination and downloads remain V4 in phase one.

## Per-account browser engine

Each account picks its engine; switching one account never changes another.
Shared MCP / CLI / tool-catalog tool: account_browser_engine (account_id, engine).
Omit engine to read. 读接口对任何非 Persona 账号都返回 `browser_backend=patchright`
+ `engine=local`，所以 **local 指「Prism 自带的 patchright 后端」，不等于「用户本机装的那个浏览器」**；
Persona 绑定存在时 `persona_profile_id` 非空，但 `engine` 仍是 local，要看 backend 而不是只看 engine。
local 账号实际启用的可执行文件按 `myUtils/browser_context.py`、`fastapi_app/services/browser_backend.py`、
`myUtils/automation_context_factory.py` 的解析链已统一委托 `tools/project_browsers.py`（唯一来源），不再保留任何系统浏览器兜底。
登录固定临时 Chromium；发布走平台偏好；创作者中心走 `creator_center`（默认 firefox）。细节见 `docs/agent/browser-policy.md`。

**项目所有者硬性要求（浏览器）：只用项目内嵌组件，禁止本机浏览器。**
- 允许的可执行文件只能来自 `runtime-data/components/browsers/`；系统 `/Program Files/Google/Chrome`、
  Edge、系统 Firefox 一律不得作为候选。缺组件就明确报错，不静默换成系统浏览器（换浏览器=平台判定新设备）。
- `chrome-for-testing`（patchright 默认下载的 Chromium build，含 `patchright/versions/current/chromium-*`）
  已禁用：不作为候选、不作为安装/应用目标，并按用户要求卸载。Chromium 用已下载的 provider 组件
  （如 `hibbiki-chromium-win64`、`winchrome`、`fingerprint-chromium`、`helium-windows`）。
- 设置页要按平台独立选择浏览器，粒度到「具体已安装组件」而不是只选 chromium/firefox 引擎。
- 设置页只有**一处**版本选择：「平台浏览器偏好」。原「选择浏览器版本」全局单选卡片已移除
  （它只读单个 active 组件，下拉永远只有一行，与平台偏好重复且不完整）。
- 设置页数据源是 `GET /api/v1/system/browser-runtime/available-browsers`（`browsers[]` 含 id/name/kind/executablePath，
  `platformEffective[平台]` 含实际生效组件与 `explicit`/`matchesPreference`）；
  平台偏好写 `browser:<provider@version>` 即可固定到具体组件，未安装的 id 会被 400 拒绝。
- Agent 入口（MCP / CLI / tool-catalog 同名同参）：
  `list_available_browsers()` 查已装组件与各平台选择；
  `set_platform_browser_preferences(preferences)` 写平台偏好（值 `auto` / `chromium` / `firefox` / `browser:<id>`）；
  `apply_browser_provider(provider_id)` 把某个组件设为全局 active。
  这三个在 MCP 里若宿主仍旧 schema，用 `prism_invoke_tool(name, arguments)` 调用。

回答「实际用的是哪个浏览器」必须实测，不要凭 `local` 字面或 `.env` 内容推断：
1. `get_browser_runtime` 看 `providerRegistry.active`（全局仅一个 active，含 kind + executablePath）。
2. `get_platform_browser_preferences` + `runtime-data/platform-browser-preferences.json` 看每平台引擎选择。
3. 确认该 executablePath 真实存在且位于 `runtime-data/components/browsers/` 下——
   `.env` 的 `LOCAL_CHROME_PATH` 可以指向已删除的目录（如本机曾配的 `chromium-1217`），
   此时 Chromium 侧会静默落到系统 Chrome，正是必须消除的情况。
组件清单、manifest 结构与禁用项细节见 `references/browser-components.md`。
patchright = the account's Persona profile on Chromium (Persona attach + CDP);
camoufox = the account's Persona profile on Firefox, launched by Prism with a
fingerprint generated once and pinned in the profile directory. New Persona
profiles use PERSONA_ENGINE_BY_PLATFORM, then PERSONA_DEFAULT_ENGINE (patchright).
Publishing through launch_optional_browser uses the account's engine and never
falls back to the local browser if it fails. There is no Persona session cap:
accounts run in parallel up to the global browser capacity. Switching engines
looks like a new device to the platform once; each engine keeps its own profile
directory. camoufox needs `python -m camoufox fetch` once per machine.
