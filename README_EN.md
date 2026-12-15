<div align="center">

# Prism

**Multi-account, multi-platform short-video distribution & automation runtime**  
**Built-in Agentic Runtime (HermesAgent + Computer Use) · Async Celery Queue · Distributed Account Locks**

[简体中文](./README.md) · [English](./README_EN.md) · [Contributing](./CONTRIBUTING.md)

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

## Overview

Prism automates login, publishing, scheduling, draft verification, and analytics readback across multiple creator accounts and platforms.

Core capabilities:

| Layer | Implementation |
|---|---|
| **Accounts** | QR login for Douyin, Kuaishou, Xiaohongshu, WeChat Channels, Bilibili, Weibo; browser-session login for TikTok & YouTube; live session verification |
| **Isolation** | Coherent browser fingerprints (OS / UA / GPU / timezone / locale) + sticky proxy pool binding and health checks |
| **Scheduling** | FastAPI + Celery + Redis with per-account distributed locks (mutually exclusive per account, parallel across accounts) |
| **Publishing** | Video & image-post publishing, draft saving, scheduled publishing, post-publish status readback |
| **Agent Runtime** | Embedded HermesAgent with built-in skills, Computer Use, and declarative `@prism_tool` registry |
| **Interfaces** | Next.js Web Console, `prism` CLI, REST API (`/api/v1`), MCP Server (`stdio` and Streamable HTTP) |

---

## Quick Start

### Docker Compose

```bash
git clone https://github.com/Laihiujin/Prism.git
cd Prism
cp deploy/docker/.env.example .env
docker compose up -d --build
```

- Web Console: `http://localhost:3000`
- Swagger API Docs: `http://localhost:7000/api/docs`
- HermesAgent WebUI: `http://localhost:9131`

### Local Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp env.example .env

cd prism_frontend && npm install && npm run dev
```

Startup scripts: `./start-mac.sh` (macOS) / `start.bat` (Windows).

---

## CLI & MCP

```bash
# Login & check session
prism douyin login --account creator_01
prism douyin check --account creator_01
prism accounts

# Publish / schedule
prism douyin upload-video --account creator_01 --file ./video.mp4 --title "Title" --tags "tag1,tag2"
prism xiaohongshu upload-video --account creator_01 --file ./video.mp4 --title "Title" --schedule "2026-12-20 20:00"

# List built-in tools & publish history
prism tool list
prism history
```

Connect external agents (Claude Code, Codex, Cursor) via stdio MCP:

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

Streamable HTTP endpoint: `http://localhost:7000/api/v1/mcp`.  
Any function decorated with `@prism_tool` in `prism_backend/fastapi_app/services/tool_catalog.py` is exposed simultaneously over MCP, `/api/v1/tool-catalog`, and `prism tool`.

---

## Architecture

```mermaid
flowchart LR
    Web[Next.js Console] --> API[FastAPI /api/v1]
    CLI[prism CLI] --> API
    MCP[MCP stdio / HTTP] --> API
    Agent[HermesAgent] --> API

    API --> Queue[(Redis + Celery<br/>Distributed Account Locks)]
    Queue --> Worker[Patchright / Firefox Worker]
    Worker --> Iso[Fingerprint + Sticky Proxy]
    Iso --> Adapters[Platform Adapters<br/>Douyin · XHS · Channels · Kuaishou<br/>Bilibili · TikTok · YouTube]
```

## Project Layout

```text
prism_backend/
  fastapi_app/    API routes, services, models, Celery tasks, HermesAgent & MCP server
  platforms/      Platform adapters (login, upload, draft, readback)
prism_frontend/   Next.js App Router web console
deploy/docker/    Docker Compose runtime entrypoints
docs/             Architecture, MCP guide, tool catalog, built-in skills
prism_cli.py      CLI entry point
```

## Acknowledgements & License

Third-party upstream components keep their respective licenses (see [`NOTICE.txt`](./NOTICE.txt)): Patchright, HermesAgent (MIT), social-auto-upload (MIT), Douyin_TikTok_Download_API (Apache 2.0).

Licensed under the [Apache License 2.0](./LICENSE).
