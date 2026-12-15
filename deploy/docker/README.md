# 使用 Docker Compose 运行 Prism

本套 Compose 编排提供开箱即用的 Prism 纯净版全栈服务，不包含外部插件或私有运维脚本。

## 服务清单

| Compose 服务 | 作用 | 默认端口 |
|---|---|---|
| `redis` | Celery Broker 与任务状态存储 | 内部网络 |
| `backend` | FastAPI 核心 API 服务（`/health`） | `7000` |
| `worker` | 浏览器自动化执行 Worker（`/health`） | `7001`（内部） |
| `celery` | 异步多账号并发发布任务队列 | 内部网络 |
| `frontend` | Next.js Web 控制台 | `3000` |
| `hermes-dashboard` | 内置 HermesAgent 控制台 | `9129` |
| `hermes-webui` | 内置 HermesAgent WebUI | `9131` |

## 快速启动

```bash
cp deploy/docker/.env.example .env
docker compose up -d --build
```

启动后访问 `http://localhost:3000`。

## 浏览器与沙箱说明

- 容器内会自动准备项目内置的 Playwright / Patchright 浏览器运行时。
- `PRISM_CHROMIUM_SANDBOX` 支持 `auto`（默认，自动探测 user namespace）/ `on` / `off`。
- 需要开浏览器的服务（`worker`、`celery`、`backend`）默认配置了 `security_opt: seccomp=unconfined` 以保证沙箱正常降权运行。
