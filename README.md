<div align="center">

# Prism

**面向 MCN、短视频创作者的多账号多平台自动化矩阵分发**  
**内嵌 Agentic Development Runtime —— 多 AI Agent 协同 Computer Use 自我迭代与闭环**  
**支持异步高并发任务调度、分布式账号锁，实现单账号互斥 / 多账号并行**

[简体中文](./README.md) · [English](./README_EN.md) · [参与贡献](./CONTRIBUTING.md)

[![License](https://img.shields.io/badge/License-Apache%202.0-blue?style=flat-square)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![Celery](https://img.shields.io/badge/Celery-37814A?style=flat-square&logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Patchright](https://img.shields.io/badge/Patchright-2E3440?style=flat-square)](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)

</div>

---

![Prism Demo](docs/demos/prism_demo.gif)

---

## 功能概览

| 模块 | 实现 |
|---|---|
| **账号管理** | 抖音 / 快手 / 小红书 / 视频号 / B站 / 微博扫码登录，TikTok / YouTube 浏览器会话登录，支持在线状态实测 |
| **身份与代理** | 相干浏览器指纹（OS / UA / GPU / 时区 / 语言一致）+ Sticky 代理池绑定与健康检测 |
| **调度与并发** | FastAPI + Celery + Redis 异步队列，分布式账号锁实现单账号互斥、多账号并行 |
| **矩阵分发** | 视频 / 图文发布、草稿保存、定时发布、发布后状态与作品信息回读 |
| **AI 运行时** | 内置 HermesAgent，支持 Computer Use、内置技能/工具与声明式 `@prism_tool` 注册 |
| **接入方式** | Next.js Web 控制台、`prism` CLI、REST API（`/api/v1`）、MCP Server（`stdio` 与 Streamable HTTP） |

---

## 快速开始

### Docker Compose

```bash
git clone https://github.com/Laihiujin/Prism.git
cd Prism
cp deploy/docker/.env.example .env
docker compose up -d --build
```

- Web 控制台：`http://localhost:3000`
- 接口文档（Swagger）：`http://localhost:7000/api/docs`
- HermesAgent WebUI：`http://localhost:9131`

### 本地开发

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp env.example .env

cd prism_frontend && npm install && npm run dev
```

一键启动脚本：`./start-mac.sh`（macOS） / `start.bat`（Windows）。

---

## 命令行与 MCP

```bash
# 登录与状态检测
prism douyin login --account creator_01
prism douyin check --account creator_01
prism accounts

# 发布 / 定时发布
prism douyin upload-video --account creator_01 --file ./video.mp4 --title "示例标题" --tags "Prism,自动发布"
prism xiaohongshu upload-video --account creator_01 --file ./video.mp4 --title "示例" --schedule "2026-12-20 20:00"

# 查看内置工具与发布历史
prism tool list
prism history
```

通过 stdio MCP 接入外部 Agent（Claude Code / Codex / Cursor）：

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

Streamable HTTP 端点：`http://localhost:7000/api/v1/mcp`。  
在 `prism_backend/fastapi_app/services/tool_catalog.py` 中使用 `@prism_tool` 标记的函数会自动暴露给 MCP、`/api/v1/tool-catalog` 与 `prism tool`。

---

## 系统架构

```mermaid
flowchart LR
    Web[Next.js 控制台] --> API[FastAPI /api/v1]
    CLI[prism CLI] --> API
    MCP[MCP stdio / HTTP] --> API
    Agent[HermesAgent] --> API

    API --> Queue[(Redis + Celery<br/>分布式账号锁)]
    Queue --> Worker[Patchright / Firefox Worker]
    Worker --> Iso[指纹隔离 + Sticky 代理池]
    Iso --> Adapters[平台适配器<br/>抖音 · 小红书 · 视频号 · 快手<br/>B站 · TikTok · YouTube]
```

## 目录结构

```text
prism_backend/
  fastapi_app/    业务路由、核心服务、数据模型、Celery 任务、HermesAgent 与 MCP 服务
  platforms/      各平台登录、发布、草稿与回读适配器
prism_frontend/   Next.js App Router Web 控制台
deploy/docker/    Docker Compose 运行入口
docs/             架构文档、MCP 接入说明、工具目录说明与内置技能
prism_cli.py      统一命令行入口
```

## 致谢与协议

上游开源组件均保留其原始许可（详见 [`NOTICE.txt`](./NOTICE.txt)）：Patchright、HermesAgent（MIT）、social-auto-upload（MIT）、Douyin_TikTok_Download_API（Apache 2.0）。

本项目基于 [Apache License 2.0](./LICENSE) 开源。
