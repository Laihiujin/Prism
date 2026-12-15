# Prism MCP / CLI 契约 / 平台注册表

本页记录与「AI 工具 / 智能体接入」相关的能力：

1. **工具目录 MCP**（`prism mcp`）：暴露 Prism 业务工具。
2. **Agent MCP**（`prism agent-mcp`）：暴露 Prism 内置 Hermes agent 本身，沙箱限定 Prism 项目。
3. **CLI 契约**：统一入口 + 语义化退出码 + JSON 输出。
4. **平台注册表**：平台代码→名称→别名→URL→上传器的统一映射。

设计参考 MatrixMedia（`hanliang97/MatrixMedia`）的「外部命令 + argv + 退出码 +
JSON stdout」约定，目标：任何支持 shell 的 AI 编排工具（OpenClaw / Claude Code /
Codex / Dify / n8n / WorkBuddy 等）都能直接接入 Prism，无需业务方耦合。

---

## 1. 工具目录 MCP

`python prism_cli.py mcp` 与 `python -m fastapi_app.agent.mcp_server` 是同一个服务：
stdio JSON-RPC，暴露 `hermes_tools*.py` / `tikhub_tools.py` 中的 `BaseTool` 子类，
以及**声明式工具注册中心**（`fastapi_app/services/tool_catalog.py`）里的全部工具
（当前约 97 个）。同一批工具也可通过 `prism tool list` / `prism tool invoke` 调用。

Prism 内置 Hermes 已在 `runtime-data/hermes-home/config.yaml` 的 `mcp_servers.prism`
注册此服务（由 `hermes_config.sync_agent_config_to_runtime` 写入）。

后端默认地址 `PRISM_BACKEND_URL`（默认 `http://127.0.0.1:7000`），发布走
`/api/v1/publish/batch`（Celery + 浏览器模式，不涉及 HTTP 逆向登录）。

常用工具：`list_accounts`、`list_history`、`publish_video`、`publish_article`
（返回 `{"ok": bool, "message": str, "data": ...}` 信封；历史记录的 `error_message`
默认截断到 500 字符）。

实现：`prism_backend/fastapi_app/agent/mcp_server.py`。

---

## 2. Agent MCP（Prism 专用沙箱）

```bash
# 项目根目录
python prism_cli.py agent-mcp
# 或：PYTHONPATH=prism_backend PRISM_APP_ROOT=<Prism 根> python -m fastapi_app.agent.agent_mcp_server
```

给**外部** MCP 客户端（DSH / Claude Code / Codex / Cursor）用：客户端交一个自然语言目标，
Prism 内置 Hermes（`runtime-data/hermes-home` + `runtime-data/envs/components/hermes`）
带着 Prism 的 skills 和 `prism` 工具目录去执行。

| 工具 | 说明 |
| --- | --- |
| `prism_agent_run` | `goal`（必填）、`context`（可选对象）、`timeout_s`（默认 600，上限 1800）。返回 agent 最终输出；会真实执行操作，是否允许发布要写进 goal。 |
| `prism_agent_status` | 只读：沙箱根目录、Hermes home、Hermes python、是否安装、模型是否配置。 |

沙箱约束：

- `PRISM_APP_ROOT`（缺省为源码所在仓库）下必须有 `prism_backend/fastapi_app`，否则退出码 2 拒绝启动。
- 启动时加载 `runtime-data/runtime-manifest.json` 的 `environment`，固定使用 Prism 专用
  `HERMES_HOME`，不会用到用户全局 Hermes（`%LOCALAPPDATA%\hermes`、`~/.hermes`）。
- 强制 `PRISM_HERMES_WORKSPACE` = Prism 根目录；`context` 里出现 `cwd` / `workspace` /
  `workspace_root` / `hermes_home` / `home` / `env` 会被拒绝。
- 一次调用一个目标，超时后杀掉 Hermes 进程。
- 协议 stdout 独占，其余输出全部走 stderr。

**不要**把它注册进 Prism Hermes 自己的 `mcp_servers`，否则 Hermes 会递归调用自身。

客户端配置示例（stdio）：

```yaml
command: /path/to/prism\prismenv\python.exe
args: [prism_cli.py, agent-mcp]
cwd: /path/to/prism
env:
  PRISM_APP_ROOT: /path/to/prism
```

实现：`prism_backend/fastapi_app/agent/agent_mcp_server.py`；
测试：`prism_backend/fastapi_app/tests/test_agent_mcp_server.py`。

---

## 3. CLI 契约

`prism_cli.py` 是统一入口，子命令：

```bash
prism service start|stop|restart|status|logs|list   # 进程管理
prism tool list                                      # 声明式工具注册中心
prism tool invoke <name> --json '<params>'           # 调用某个已声明工具
prism accounts [--count N]                           # 账号列表（JSON）
prism history [--platform N] [--status S] [--limit N] # 发布历史（JSON）
prism mcp                                            # 启动工具目录 MCP stdio 服务
prism agent-mcp                                      # 启动 Agent MCP stdio 服务（Prism 沙箱）
prism <platform> login|check|upload-video|upload-note # 平台级操作
```

### 退出码契约

| 码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 一般异常 |
| `2` | 参数 / 用法错误（argparse、取值校验）；`agent-mcp` 不在 Prism checkout 内 |
| `3` | 业务失败（登录失败、上传失败、后端不可达、账号未登录）|

`accounts` / `history` 与 `tool invoke` 均输出 JSON 信封
`{"ok": bool, "message": str, "data": ...}`；平台级操作沿用
`{"success": bool, ...}` 信封。

> `accounts` / `history` 与 MCP 服务、tool 目录都复用 `fastapi_app/services/platform_api.py`
> 这一份 HTTP 客户端，保证三处结果完全一致。

---

## 4. 平台注册表（单一事实来源）

`prism_backend/platforms/registry.py` 是「平台」所有映射的权威来源：

- 平台代码 → 平台名 / 别名 / 登录与发布 URL / 上传实现。
- 任何「平台别名 → 平台代码」或「平台代码 → 上传器」的调用都应从此处获取，
  避免各处散落硬编码（此前 login / uploader / 前端各维护一份编码映射，
  曾导致 6/7 平台显示成裸数字）。

常用函数：

```python
from platforms.registry import (
    normalize_platform_code,  # 别名/代码 -> int（如 normalize_platform_code("tiktok") -> 6）
    get_platform_meta,        # 代码或别名 -> {name, aliases, login_url, publish_url, code}
    list_platforms,           # -> [{code, name, aliases, login_url, publish_url}, ...]
    get_uploader_by_platform_code,  # -> PlatformUploader
)
```

> 生产登录必须走浏览器模式（`platforms/*` + fastapi 登录服务），注册表只负责
> 映射，不负责登录。详见 `prism_backend/AGENTS.md`。
