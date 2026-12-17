<div align="center">

# Prism

**Multi-account, multi-platform content distribution & agentic automation runtime**  
**FastAPI + Celery + Redis Concurrency · Patchright Fingerprint Isolation · Built-in HermesAgent & MCP Server**

[简体中文](./README.md) · **English** · [Contributing](./CONTRIBUTING.md) · [Docker Guide](./deploy/docker/README.md)

[![License](https://img.shields.io/badge/License-Apache%202.0-2563EB?style=flat-square)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![Celery](https://img.shields.io/badge/Celery-37814A?style=flat-square&logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Patchright](https://img.shields.io/badge/Patchright-1F2937?style=flat-square)](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)

</div>

---

<div align="center">
  <img src="docs/demos/prism_demo.gif" alt="Prism Web Console and Multi-Platform Distribution Demo" width="880" />
</div>

---

## Table of Contents

- [Key Capabilities](#key-capabilities)
- [Platform Support Matrix](#platform-support-matrix)
- [Architecture](#architecture)
- [Quick Start](#quick-start)
  - [Option 1: Docker Compose (Recommended)](#option-1-docker-compose-recommended)
  - [Option 2: Local Development](#option-2-local-development)
- [CLI & MCP Integration](#cli--mcp-integration)
- [Project Layout & Documentation](#project-layout--documentation)
- [Security & Compliance](#security--compliance)
- [Acknowledgements & License](#acknowledgements--license)

---

## Key Capabilities

- **Safe Multi-Account Concurrency**: FastAPI + Celery + Redis distributed per-account locks enforce **strict mutual exclusion per account** while running **high-concurrency tasks across accounts**.
- **Coherent Browser Isolation & Sticky Proxies**: Aligned browser fingerprints (OS, UA, GPU, timezone, locale) paired with sticky proxy binding and health checks.
- **Multi-Workspace & Full Publishing Lifecycle**: Workspace isolation (`WorkspaceSwitcher`), media asset library, batch matrix publishing, scheduled publishing, draft saving, QR distribution, and post-publish verification readback.
- **Creator Data Hub & Collaboration**: Creator center analytics collection, analytics dashboards, keyword sentiment monitoring (toggleable via `NEXT_PUBLIC_SHOW_SENTIMENT`), and Feishu Bitable/Sheet sync.
- **Embedded AI Agent & Unified Tool Exposure**: Built-in HermesAgent (Dashboard + WebUI) with skills under `docs/hermes-skills/`. Functions decorated with `@prism_tool` in `tool_catalog.py` are automatically exposed over **MCP**, **REST API**, and the **`prism` CLI**.

---

## Platform Support Matrix

> Derived from `prism_backend/platforms/registry.py` and the frontend navigation routes:

| Platform | Auth Flow | Publishing | Preview / Draft / Schedule | Data & Extensions |
|---|---|---|---|---|
| **Douyin** | QR / Browser | Video & Image Notes | Preview, Draft, Schedule | Creator Hub & Sentiment |
| **Xiaohongshu** | QR / Browser | Video & Image Notes | Preview, Draft, Schedule | Creator Hub & Sentiment |
| **WeChat Channels** | QR Login | Video | Preview, Draft, Schedule | Creator Hub & Analytics |
| **Kuaishou** | QR Login | Video & Image Notes | Preview, Draft, Schedule | Video Analytics |
| **Bilibili** | QR Login | Video & Multi-Part | Preview, Schedule | Creator Hub & Analytics |
| **Baijiahao** | Browser Login | Video | Supported | — |
| **TikTok** | Browser Session | Video | Schedule | Video Analytics |
| **YouTube** | Browser Session | Video | Schedule | Video Analytics |
| **X / Twitter** | `xurl` CLI (OAuth 2.0 PKCE) | Posts / Video | — | — |
| **Weibo / WeChat MP** | QR / Browser | — | — | Creator Hub & Article Analytics |

---

## Architecture

```mermaid
flowchart LR
    Web["Next.js Web Console<br/>:3000"] --> API["FastAPI Core<br/>/api/v1 · :7000"]
    CLI["prism CLI"] --> API
    MCP["External Agents<br/>MCP stdio / HTTP"] --> API
    Hermes["Embedded HermesAgent<br/>Dashboard :9119 · WebUI :9131"] --> API

    API --> Queue[("Redis + Celery<br/>Async Queue & Account Locks")]
    Queue --> Worker["Patchright / Firefox Worker<br/>:7001"]
    Worker --> Iso["Fingerprint Isolation + Sticky Proxy Pool"]
    Iso --> Platforms["Platform Adapters<br/>Douyin · XHS · Channels · Kuaishou<br/>Bilibili · Baijiahao · TikTok · YouTube · X"]
    API --> Sync["Data Hub · Sentiment · Feishu Sync"]
```

---

## Quick Start

### Prerequisites

- **Docker (Recommended)**: Docker Engine 24+ & Docker Compose v2, 8 GB+ RAM and 20 GB+ free disk space recommended.
- **Local Development**: Python 3.11+, Node.js 18+, Redis 7+.

### Option 1: Docker Compose (Recommended)

#### Linux / macOS

```bash
git clone https://github.com/Laihiujin/Prism.git
cd Prism
cp deploy/docker/.env.example .env
docker compose up -d --build
```

#### Windows (PowerShell)

> Start Docker Desktop first and wait until the engine is running.

```powershell
git clone https://github.com/Laihiujin/Prism.git
cd Prism
Copy-Item deploy\docker\.env.example .env
docker compose up -d --build
```

#### Key Environment Variables (`.env`)

| Variable | Description | Default |
|---|---|---|
| `SECRET_KEY` | Backend session signing key (auto-generated and persisted if left blank) | Auto-generated |
| `PRISM_CELERY_CONCURRENCY` | Celery worker concurrency | `2` |
| `AI_API_KEY` / `AI_BASE_URL` / `AI_MODEL` | LLM endpoint settings for AI helpers and HermesAgent | Optional |
| `SILICONFLOW_API_KEY` | Optional image / inference API key | Optional |
| `PRISM_HERMES_DASHBOARD_PASSWORD` | Password for embedded Hermes Dashboard (change in production) | `prism` |
| `PRISM_CHROMIUM_SANDBOX` | Chromium sandbox mode (`auto` / `on` / `off`) | `auto` |

#### Exposed Services & Ports

| Service | URL | Notes |
|---|---|---|
| **Web Console** | `http://localhost:3000` | Next.js operator dashboard |
| **Swagger / OpenAPI** | `http://localhost:7000/api/docs` | Interactive REST API docs |
| **Backend Health** | `http://localhost:7000/health` | Service health check |
| **Hermes Dashboard** | `http://127.0.0.1:9119` | Embedded Agent console (loopback only) |
| **Hermes WebUI** | `http://127.0.0.1:9131` | Embedded Agent chat UI (loopback only) |

#### Common Operations

```bash
# Check container & health status
docker compose ps

# Follow backend & worker logs
docker compose logs -f backend worker celery

# Pull latest changes and rebuild
git pull && docker compose up -d --build
```

---

### Option 2: Local Development

```bash
# 1. Create virtualenv and install backend dependencies
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
cp env.example .env

# 2. Start the Next.js frontend
cd prism_frontend
npm install
npm run dev
```

Convenience scripts in the repository root: `./start-mac.sh` (macOS) and `start.bat` (Windows).

---

## CLI & MCP Integration

The `prism` CLI shares the same platform adapters, account store, and Patchright runtime as the web console:

```bash
# Login & verify session status
prism douyin login --account creator_01
prism douyin check --account creator_01
prism accounts

# Publish / schedule content
prism douyin upload-video --account creator_01 --file ./video.mp4 --title "Sample Title" --tags "Prism,Automation"
prism xiaohongshu upload-video --account creator_01 --file ./video.mp4 --title "Sample" --schedule "2026-12-20 20:00"

# Inspect registered tools & publish history
prism tool list
prism history
```

### Connecting External Agents via MCP

**1. `stdio` Transport (Claude Code / Codex / Cursor)**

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

**2. Streamable HTTP Transport**

- MCP endpoint: `http://localhost:7000/api/v1/mcp`
- REST tool catalog: `POST /api/v1/tool-catalog/<tool_name>`

Any function decorated with `@prism_tool` in `prism_backend/fastapi_app/services/tool_catalog.py` is automatically exposed across MCP, the REST catalog, and `prism tool`.

---

## Project Layout & Documentation

```text
Prism/
├── prism_backend/
│   ├── fastapi_app/         # API routers, services, models, Celery tasks & HermesAgent
│   ├── platforms/           # Platform adapters (login, upload, draft, readback)
│   └── tests/               # Backend unit and contract tests
├── prism_frontend/          # Next.js App Router web console
├── deploy/docker/           # Docker entrypoint scripts & .env template
├── docs/                    # Architecture docs, integration guides & built-in skills
├── docker-compose.yml       # Full-stack Docker Compose definition
├── Dockerfile               # Multi-service runtime image
└── prism_cli.py             # Unified CLI entrypoint
```

Further documentation:

- [Docker Compose Deployment Guide](./deploy/docker/README.md)
- [MCP Server Guide](./docs/mcp-server.md) · [External Agent Access](./docs/external-agent-access.md)
- [Tool Catalog Registration (`@prism_tool`)](./docs/tool-catalog-registration.md)
- [Official Data Hub](./docs/official-data-hub.md) · [Channel Data Sources](./docs/channels-data-sources.md)
- [Persona Studio Integration](./docs/persona-studio-integration.md) · [QR Distribution](./docs/qr-distribution.md)

---

## Security & Compliance

- **Credential & Runtime Hygiene**: Never commit `.env`, cookies, browser profiles, proxy credentials, or local SQLite databases.
- **Authorized Use Only**: Use Prism strictly with authorized accounts and in compliance with applicable laws and platform terms of service.

---

## Acknowledgements & License

Third-party upstream components retain their original licenses (see [`NOTICE.txt`](./NOTICE.txt)):

| Component | Upstream | License |
|---|---|---|
| Browser Automation | [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) | Apache-2.0 |
| Upload Adapter Base | [social-auto-upload](https://github.com/dreammis/social-auto-upload) | MIT |
| Douyin / TikTok Data API | [Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API) | Apache-2.0 |
| Embedded Agent Runtime | [HermesAgent](https://github.com/nousresearch/hermes-agent) | MIT |

Licensed under the [Apache License 2.0](./LICENSE).
