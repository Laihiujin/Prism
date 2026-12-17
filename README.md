<div align="center">

# Prism

**面向 MCN 与内容团队的多账号、多平台自动化矩阵分发与智能体运行时**  
**FastAPI + Celery + Redis 分布式并发 · Patchright 指纹隔离 · 内置 HermesAgent & MCP 服务**

**简体中文** · [English](./README_EN.md) · [参与贡献](./CONTRIBUTING.md) · [Docker 部署指南](./deploy/docker/README.md)

[![License](https://img.shields.io/badge/License-Apache%202.0-2563EB?style=flat-square)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![Celery](https://img.shields.io/badge/Celery-37814A?style=flat-square&logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Patchright](https://img.shields.io/badge/Patchright-1F2937?style=flat-square)](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)

</div>

---

<div align="center">
  <img src="docs/demos/prism_demo.gif" alt="Prism 控制台与多平台分发演示" width="880" />
</div>

---

## 目录

- [核心特性](#核心特性)
- [平台支持矩阵](#平台支持矩阵)
- [系统架构](#系统架构)
- [快速开始](#快速开始)
  - [方式一：Docker Compose 一键部署（推荐）](#方式一docker-compose-一键部署推荐)
  - [方式二：本地源码开发](#方式二本地源码开发)
- [命令行与 MCP 接入](#命令行与-mcp-接入)
- [目录结构与文档索引](#目录结构与文档索引)
- [安全与合规声明](#安全与合规声明)
- [致谢与开源协议](#致谢与开源协议)

---

## 核心特性

- **多账号安全并发调度**：基于 FastAPI + Celery + Redis 分布式账号锁，保证**单账号严格互斥、多账号高并发并行**，避免多任务同时操作同一登录态导致风控或冲突。
- **相干浏览器隔离与 Sticky 代理**：集成浏览器指纹隔离（OS、UA、GPU、时区、语言一致）与代理池健康检测，支持账号与代理的 Sticky 绑定和按需切换。
- **多工作区与全链路分发**：支持多工作区数据隔离（Workspace Switcher）、素材库管理、批量矩阵发布、定时发布、草稿保存、扫码分发以及发布后状态与作品回读。
- **数据中台与协同推送**：提供创作者中心数据回收、视频/图文数据看板、关键词舆情监控（可通过 `NEXT_PUBLIC_SHOW_SENTIMENT` 控制入口显隐）以及飞书多维表格同步。
- **内置 AI Agent 与三层工具暴露**：内嵌 HermesAgent（Dashboard + WebUI）及专业技能集（`docs/hermes-skills/`）；在 `tool_catalog.py` 使用 `@prism_tool` 注册的函数会自动同时暴露为 **MCP Tool**、**REST API** 与 **CLI 子命令**。

---

## 平台支持矩阵

> 以下能力映射以 `prism_backend/platforms/registry.py` 与前端路由为准：

| 平台 | 登录方式 | 内容发布 | 预览 / 草稿 / 定时 | 数据回收 / 扩展 |
|---|---|---|---|---|
| **抖音（Douyin）** | 扫码登录 / 浏览器 | 视频、图文 | 预览、草稿、定时 | 创作者数据、舆情监控 |
| **小红书（Xiaohongshu）** | 扫码登录 / 浏览器 | 视频、图文 | 预览、草稿、定时 | 创作者数据、舆情监控 |
| **视频号（WeChat Channels）** | 扫码登录 | 视频 | 预览、草稿、定时 | 创作者数据、数据看板 |
| **快手（Kuaishou）** | 扫码登录 | 视频、图文 | 预览、草稿、定时 | 视频数据回收 |
| **哔哩哔哩（Bilibili）** | 扫码登录 | 视频、分 P 投稿 | 预览、定时 | 创作者数据、数据看板 |
| **百家号（Baijiahao）** | 浏览器登录 | 视频 | 支持 | — |
| **TikTok** | 真实浏览器会话 | 视频 | 定时 | 视频数据回收 |
| **YouTube** | 真实浏览器会话 | 视频 | 定时 | 视频数据回收 |
| **X / Twitter** | `xurl` CLI（OAuth 2.0 PKCE） | 推文 / 视频 | — | — |
| **微博 / 公众号（Weibo / WeChat MP）** | 扫码 / 浏览器 | — | — | 创作者数据、图文分析 |

---

## 系统架构

```mermaid
flowchart LR
    Web["Next.js Web 控制台<br/>:3000"] --> API["FastAPI 核心服务<br/>/api/v1 · :7000"]
    CLI["prism CLI"] --> API
    MCP["外部 Agent<br/>MCP stdio / HTTP"] --> API
    Hermes["内置 HermesAgent<br/>Dashboard :9119 · WebUI :9131"] --> API

    API --> Queue[("Redis + Celery<br/>异步任务 & 分布式账号锁")]
    Queue --> Worker["Patchright / Firefox Worker<br/>:7001"]
    Worker --> Iso["相干指纹隔离 + Sticky 代理池"]
    Iso --> Platforms["平台适配器<br/>抖音 · 小红书 · 视频号 · 快手<br/>B站 · 百家号 · TikTok · YouTube · X"]
    API --> Sync["数据中台 · 舆情监控 · 飞书协同"]
```

---

## 快速开始

### 环境要求

- **Docker 部署（推荐）**：Docker Engine 24+ 与 Docker Compose v2，建议可用内存 ≥ 8 GB、磁盘 ≥ 20 GB。
- **本地开发**：Python 3.11+、Node.js 18+、Redis 7+。

### 方式一：Docker Compose 一键部署（推荐）

#### Linux / macOS

```bash
git clone https://github.com/Laihiujin/Prism.git
cd Prism
cp deploy/docker/.env.example .env
docker compose up -d --build
```

#### Windows（PowerShell）

> 启动前请先打开 Docker Desktop 并等待引擎就绪。

```powershell
git clone https://github.com/Laihiujin/Prism.git
cd Prism
Copy-Item deploy\docker\.env.example .env
docker compose up -d --build
```

#### 常用环境变量（`.env`）

| 变量名 | 说明 | 默认值 |
|---|---|---|
| `SECRET_KEY` | 后端会话签名密钥（留空则首次启动自动生成并持久化） | 自动生成 |
| `PRISM_CELERY_CONCURRENCY` | Celery 并发任务数 | `2` |
| `AI_API_KEY` / `AI_BASE_URL` / `AI_MODEL` | AI 辅助与 Agent 使用的模型接口配置 | 可选 |
| `SILICONFLOW_API_KEY` | 图像/辅助推理接口密钥 | 可选 |
| `PRISM_HERMES_DASHBOARD_PASSWORD` | 内置 Hermes Dashboard 访问密码（生产环境请修改） | `prism` |
| `PRISM_CHROMIUM_SANDBOX` | Chromium 沙箱模式（`auto` / `on` / `off`） | `auto` |

#### 服务入口与端口

| 服务 | 访问地址 | 说明 |
|---|---|---|
| **Web 控制台** | `http://localhost:3000` | Next.js 管理界面 |
| **Swagger / OpenAPI** | `http://localhost:7000/api/docs` | FastAPI 交互式接口文档 |
| **Backend 健康检查** | `http://localhost:7000/health` | 后端存活探测 |
| **Hermes Dashboard** | `http://127.0.0.1:9119` | 内置 Agent 管理台（仅本机回环暴露） |
| **Hermes WebUI** | `http://127.0.0.1:9131` | 内置 Agent 对话界面（仅本机回环暴露） |

#### 常用维护命令

```bash
# 查看各容器运行与健康状态
docker compose ps

# 跟踪后端与任务队列日志
docker compose logs -f backend worker celery

# 拉取最新代码并滚动更新
git pull && docker compose up -d --build
```

---

### 方式二：本地源码开发

```bash
# 1. 创建虚拟环境并安装后端依赖
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
cp env.example .env

# 2. 启动前端开发服务器
cd prism_frontend
npm install
npm run dev
```

仓库根目录提供一键启动脚本：`./start-mac.sh`（macOS）与 `start.bat`（Windows）。

---

## 命令行与 MCP 接入

`prism` CLI 与 Web 控制台共用同一套平台适配器、账号登录态与浏览器运行时：

```bash
# 账号登录与在线检测
prism douyin login --account creator_01
prism douyin check --account creator_01
prism accounts

# 视频 / 图文发布与定时
prism douyin upload-video --account creator_01 --file ./video.mp4 --title "示例标题" --tags "Prism,自动化"
prism xiaohongshu upload-video --account creator_01 --file ./video.mp4 --title "示例" --schedule "2026-12-20 20:00"

# 查看内置工具与发布历史
prism tool list
prism history
```

### 接入外部 AI Agent（MCP）

**1. `stdio` 模式（Claude Code / Codex / Cursor）**

```json
{
  "mcpServers": {
    "prism": {
      "command": "prism",
      "args": ["mcp"]
    }
  }
}
```

**2. Streamable HTTP 模式**

- MCP 端点：`http://localhost:7000/api/v1/mcp`
- 工具目录端点：`POST /api/v1/tool-catalog/<tool_name>`

在 `prism_backend/fastapi_app/services/tool_catalog.py` 中使用 `@prism_tool` 装饰器注册的函数，会自动同步暴露到 MCP、`tool-catalog` API 与 `prism tool` 命令行。

---

## 目录结构与文档索引

```text
Prism/
├── prism_backend/
│   ├── fastapi_app/         # FastAPI 路由、业务服务、模型、Celery 任务与 HermesAgent
│   ├── platforms/           # 各平台登录、上传、预览、草稿与回读适配器
│   └── tests/               # 后端单元测试与接口契约测试
├── prism_frontend/          # Next.js App Router Web 控制台
├── deploy/docker/           # Docker 运行入口脚本与环境变量模板
├── docs/                    # 架构设计、接入指南与内置技能源目录
├── docker-compose.yml       # 标准 Docker Compose 全栈编排
├── Dockerfile               # 一体化镜像构建定义
└── prism_cli.py             # 统一 CLI 入口
```

常用专项文档：

- [Docker Compose 部署说明](./deploy/docker/README.md)
- [MCP Server 接入指南](./docs/mcp-server.md) · [外部 Agent 接入](./docs/external-agent-access.md)
- [工具目录注册规范（`@prism_tool`）](./docs/tool-catalog-registration.md)
- [创作者数据中心说明](./docs/official-data-hub.md) · [数据来源说明](./docs/channels-data-sources.md)
- [Persona 指纹集成](./docs/persona-studio-integration.md) · [扫码分发](./docs/qr-distribution.md)

---

## 安全与合规声明

- **数据隔离与凭据安全**：请勿将 `.env`、Cookie 文件、浏览器 Profile、代理池凭据或本地 SQLite 数据库提交到版本库。
- **合规使用**：本项目仅限在**已获授权的自有账号及合法合规场景**下使用，请严格遵守各内容平台的服务条款及相关法律法规，违规使用产生的风险由使用者自行承担。

---

## 致谢与开源协议

上游开源组件各自保留其原始许可（详见 [`NOTICE.txt`](./NOTICE.txt)）：

| 组件 | 上游项目 | 许可 |
|---|---|---|
| 浏览器自动化底层 | [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) | Apache-2.0 |
| 发布适配器基础 | [social-auto-upload](https://github.com/dreammis/social-auto-upload) | MIT |
| 抖音 / TikTok 数据解析 | [Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API) | Apache-2.0 |
| 本地 Agent 运行时 | [HermesAgent](https://github.com/nousresearch/hermes-agent) | MIT |

本项目基于 [Apache License 2.0](./LICENSE) 开源。
