"""
开发者工具注册表（插件/MCP 工具一键安装）。

管理按需安装的开发工具：deepseek-harness、ccswitch、computer-use-linux 等。
每个工具描述：名称、类型（MCP/CLI/agent）、仓库、安装方式、安装路径。

- list：工具目录
- install：克隆/安装到 tools/ 下（按需一键安装）
- uninstall：移除
- status：检测已安装与否

安装遵循各工具官方方式；克隆目标统一放 tools/ 便于管理。
"""
from __future__ import annotations

from utils.subprocesses import hidden_process_kwargs

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from loguru import logger

# 项目根目录（tools/ 所在）
BACKEND_ROOT = Path(__file__).resolve().parents[2]  # fastapi_app/../.. = prism_backend
REPO_ROOT = BACKEND_ROOT.parent  # Prism 根
TOOLS_DIR = REPO_ROOT / "tools"


def devtools_root() -> Path:
    """跨容器共享的持久化开发者工具目录（默认 runtime-data/components/devtools）。"""
    runtime_dir = os.getenv("PRISM_RUNTIME_DATA_DIR")
    base = Path(runtime_dir) if runtime_dir else (REPO_ROOT / "runtime-data")
    return base / "components" / "devtools"


# Hermes 技能（md 文件）根目录
SKILLS_ROOT = REPO_ROOT / "runtime-data" / "app" / "hermes-home" / "skills"


def _iter_skill_dicts() -> Iterable[Dict[str, Any]]:
    """动态枚举 Hermes 技能（md 文件）：skills/<分类>/<技能名>/SKILL.md。

    停用的技能会移到 skills/_disabled/<分类>/<技能名>/ 下（软停用，不物理删除）。

    打包版中 runtime-data 可能位于用户数据目录而非 bundle/Resources，
    skills 根目录可能不存在；此时优雅地返回空列表，避免整个 /tools 列表因
    单一路径缺失而崩溃（配置的 DevTools/组件仍会正常展示）。
    """
    roots: List[Tuple[Path, bool]] = []
    if SKILLS_ROOT.is_dir():
        roots.append((SKILLS_ROOT, True))
    disabled_root = SKILLS_ROOT / "_disabled"
    if disabled_root.is_dir():
        roots.append((disabled_root, False))
    for root, enabled in roots:
        for cat_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            for skill_dir in sorted(p for p in cat_dir.iterdir() if p.is_dir()):
                skill_md = skill_dir / "SKILL.md"
                if not skill_md.is_file():
                    continue
                desc = ""
                try:
                    for ln in skill_md.read_text(errors="ignore").splitlines()[:12]:
                        s = ln.strip()
                        if s and not s.startswith("#"):
                            desc = s[:140]
                            break
                except Exception:
                    pass
                yield {
                    "id": f"skill-{cat_dir.name}-{skill_dir.name}",
                    "name": skill_dir.name,
                    "category": cat_dir.name,
                    "type": "skill",
                    "repo": "",
                    "description": desc or f"Hermes skill (md): {cat_dir.name}/{skill_dir.name}",
                    "install_path": f"{cat_dir.name}/{skill_dir.name}",
                    "installed": True,
                    "enabled": enabled,
                    "launchable": False,
                    "buildable": False,
                    "_skill_path": str(skill_dir),
                    "_is_skill": True,
                }


@dataclass
class DevTool:
    """一个可一键安装的开发工具。"""

    id: str
    name: str
    type: str            # 分类：skill / mcp / plugin / component
    repo: str            # GitHub 仓库 URL（克隆用）
    description: str
    install_path: str    # tools/ 下的子目录名
    install_cmd: str = ""  # 安装后执行的构建/安装命令（可选；外部应用时为"打开下载页"命令）
    check: str = ""      # 检测已安装的命令（可选）
    launch_cmd: str = ""  # 从 Prism 打开/调用的命令（可选，如 macOS 应用）
    build_cmd: str = ""  # 构建命令（可选，如 persona dashboard 构建）
    install_url: str = ""  # 外部应用时的官方下载/安装链接（如 GitHub Releases）
    note: str = ""      # 备注（如"模型管理外置"）
    github_repo: str = ""  # GitHub repo（owner/repo）：外部应用按平台动态解析最新版下载链接
    asset_patterns: Dict[str, str] = field(default_factory=dict)  # 平台 -> 资产名 fnmatch 模式
    builtin: bool = False  # 内置组件（随 Prism 提供，始终视为已安装，装/不装都显示占位符）
    storage_root: str = "tools"  # tools（仓库 tools/）或 devtools（runtime-data/components/devtools/）

    def target_path(self) -> Path:
        root = devtools_root() if self.storage_root == "devtools" else TOOLS_DIR
        return root / self.install_path

    def _render_cmd(self, raw: Any) -> Optional[str]:
        cmd = _platform_cmd(raw)
        if not cmd:
            return None
        target = str(self.target_path())
        return cmd.replace("{target}", target).replace("{python}", sys.executable)

    def is_installed(self) -> bool:
        # 内置组件：随 Prism 本体提供，无需用户安装，始终显示为已安装。
        if self.builtin:
            return True
        # 独立持久化目录（devtools）必须以 check 实测可执行文件为准，
        # 避免建了空目录或中途安装失败却因目录存在误报已安装。
        if self.storage_root == "devtools":
            return self._check_installed()
        # install_path 为空（全局安装工具，如 computer-use-linux / ccswitch）时，
        # target_path() 会退化到 TOOLS_DIR（恒存在），导致误报已安装。
        # 此时应直接走 check 检测，而不是用目录是否存在判定。
        if self.install_path:
            return self.target_path().exists() or self._check_installed()
        return self._check_installed()

    def _check_installed(self) -> bool:
        cmd = self._render_cmd(self.check)
        if not cmd:
            return False
        try:
            r = subprocess.run(
                cmd, shell=True, capture_output=True, timeout=10,
                **hidden_process_kwargs(),
            )
            return r.returncode == 0
        except Exception:
            return False

    def to_dict(self) -> Dict[str, Any]:
        install_display = (
            str(self.target_path()) if self.storage_root == "devtools" and self.install_path
            else self.install_path
        )
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "repo": self.repo,
            "description": self.description,
            "install_path": install_display,
            "installed": self.is_installed(),
            "launchable": bool(self.launch_cmd),
            "buildable": bool(self.build_cmd),
            "install_url": self.install_url,
            "note": self.note,
        }


def _platform_cmd(raw: Any) -> Optional[str]:
    """按当前平台解析命令：支持 str 或 {darwin|win32|linux|default: cmd}。

    外部桌面应用（如 CC Switch）的检测/打开命令因平台而异；
    传入 dict 时按 sys.platform 取对应平台的命令，未知平台回退到 default。
    """
    if isinstance(raw, dict):
        key = {"darwin": "darwin", "win32": "win32", "linux": "linux"}.get(sys.platform)
        if key and raw.get(key):
            return str(raw[key])
        return str(raw["default"]) if raw.get("default") else None
    return str(raw) if raw else None


def _current_platform_key() -> str:
    """返回当前平台键：darwin / win32 / linux（未知回退 darwin）。"""
    return {"darwin": "darwin", "win32": "win32", "linux": "linux"}.get(sys.platform, "darwin")


def resolve_github_latest_asset(repo: str, pattern: str) -> Optional[str]:
    """解析 GitHub repo 最新 release 中匹配 fnmatch pattern 的资产直链。

    返回 browser_download_url；请求失败或没有匹配资产时返回 None。
    （未认证匿名请求受 GitHub API 速率限制，够日常使用。）
    """
    import fnmatch
    import json
    import urllib.request

    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "Prism-tool-registry",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        logger.warning(f"[Tools] 解析 GitHub 最新 release 失败 {repo}: {exc}")
        return None
    for asset in data.get("assets") or []:
        name = asset.get("name") or ""
        if fnmatch.fnmatch(name, pattern):
            return asset.get("browser_download_url")
    return None


def resolve_ccswitch_latest_url() -> Optional[str]:
    """按当前平台解析 CC Switch 最新版直接下载链接。

    - darwin: 优先通用 macOS.dmg（universal），回退 macOS.tar.gz/zip
    - win32:  按架构选 Windows-arm64.msi 或 Windows.msi，回退 Portable.zip
    - linux:  x86_64.AppImage / arm64.AppImage
    """
    import platform

    repo = "farion1231/cc-switch"
    arch = (platform.machine() or "").lower()
    key = _current_platform_key()

    if key == "darwin":
        for pat in ("CC-Switch-*-macOS.dmg", "CC-Switch-*-macOS.tar.gz", "CC-Switch-*-macOS.zip"):
            url = resolve_github_latest_asset(repo, pat)
            if url:
                return url
    elif key == "win32":
        is_arm = "arm" in arch or "aarch" in arch
        for pat in (
            "CC-Switch-*-Windows-arm64.msi" if is_arm else "CC-Switch-*-Windows.msi",
            "CC-Switch-*-Windows-Portable.zip",
            "CC-Switch-*-Windows-arm64-Portable.zip",
        ):
            url = resolve_github_latest_asset(repo, pat)
            if url:
                return url
    else:  # linux
        is_arm = "arm" in arch or "aarch" in arch
        for pat in (
            "CC-Switch-*-Linux-x86_64.AppImage" if not is_arm else "CC-Switch-*-Linux-arm64.AppImage",
            "CC-Switch-*-Linux-x86_64.deb",
            "CC-Switch-*-Linux-arm64.deb",
        ):
            url = resolve_github_latest_asset(repo, pat)
            if url:
                return url
    return None


def open_url(url: str) -> None:
    """按平台打开 URL（macOS open / Windows start / Linux xdg-open）。"""
    key = _current_platform_key()
    if key == "darwin":
        cmd = f'open "{url}"'
    elif key == "win32":
        cmd = f'start "" "{url}"'
    else:
        cmd = f'xdg-open "{url}"'
    try:
        subprocess.Popen(cmd, shell=True, **hidden_process_kwargs())
    except Exception as exc:
        logger.error(f"[Tools] 打开 URL 失败: {exc}")


# ── 工具目录 ──
# 各工具安装方式参考官方 README：
# - deepseek-harness: 独立 monorepo（pnpm），克隆到 tools/deepseek-harness
# - ccswitch: Claude Code 服务商切换 CLI（brew/npm）
# - computer-use-linux: Linux 桌面控制 MCP server（npm install -g）
DEV_TOOLS: List[DevTool] = [
    DevTool(
        id="deepseek-harness",
        name="DeepSeek Harness",
        type="component",
        repo="https://github.com/deepseek-ai/deepseek-harness.git",
        description="DeepSeek 官方 agent harness（monorepo，pnpm）。",
        install_path="deepseek-harness",
        install_cmd="corepack pnpm install --frozen-lockfile && corepack pnpm run build",
        build_cmd="corepack pnpm run build",
        check="test -f tools/deepseek-harness/apps/cli/lib/bin.js && test -d tools/deepseek-harness/node_modules",
        note="CLI: tools/deepseek-harness/apps/cli/lib/bin.js；API + Web UI 默认由 dsh web 统一提供 127.0.0.1:3080。PM2 服务名 deepseek-harness。",
        launch_cmd={
            "darwin": 'open "http://127.0.0.1:3080"',
            "win32": 'start "" "http://127.0.0.1:3080"',
            "linux": 'xdg-open "http://127.0.0.1:3080"',
        },
    ),
    DevTool(
        id="ccswitch",
        name="CC Switch",
        type="plugin",
        repo="https://github.com/farion1231/cc-switch.git",
        description="模型提供方管理桌面应用：管理 agent 模型切换，Prism 只读桥接其数据库。",
        install_path="",
        install_url="https://github.com/farion1231/cc-switch/releases",
        note="模型管理外置：CC Switch 内管理 provider；Prism 支持读取ccswitch配置应用到本项目",
        install_cmd="",
        github_repo="farion1231/cc-switch",
        asset_patterns={
            "darwin": "CC-Switch-*-macOS.*",
            "win32": "CC-Switch-*-Windows*.msi",
            "linux": "CC-Switch-*-Linux-*.AppImage",
        },
        check={
            "darwin": 'test -d "/Applications/CC Switch.app"',
            "win32": 'if exist "%LOCALAPPDATA%\\Programs\\CC Switch\\CC Switch.exe" (exit /b 0) & if exist "%LOCALAPPDATA%\\Programs\\cc-switch\\CC Switch.exe" (exit /b 0) & if exist "%PROGRAMFILES%\\CC Switch\\CC Switch.exe" (exit /b 0) & exit /b 1',
            "linux": 'test -d "$HOME/.local/share/cc-switch"',
        },
        launch_cmd={
            "darwin": 'open -a "CC Switch"',
            "win32": 'if exist "%LOCALAPPDATA%\\Programs\\CC Switch\\CC Switch.exe" (start "" "%LOCALAPPDATA%\\Programs\\CC Switch\\CC Switch.exe") else (start "" "CC Switch")',
            "linux": 'cc-switch',
        },
    ),
    # computer-use-linux：Linux 专用桌面控制 MCP server。
    # 注意：仅 Linux（Wayland/X11）环境可用，macOS 主机不可用。
    # 保留此条目供需要控制 Linux 桌面/容器的用户一键安装；macOS 请用 Hermes computer-use (cua-driver)。
    DevTool(
        id="computer-use-linux",
        name="computer-use-linux",
        type="mcp",
        repo="",
        description="Linux 专用桌面控制 MCP server（Wayland/X11）；仅 Linux 环境可用，macOS 不可用。",
        install_path="",
        install_cmd="npm install -g @agent-sh/computer-use-linux",
        check="command -v computer-use-linux",
    ),
    DevTool(
        id="trycua-driver",
        name="TryCua Driver (独立 MCP)",
        type="mcp",
        repo="",
        install_url="https://github.com/trycua/cua/releases/tag/cua-driver-rs-v0.67.0",
        description="在 Linux Bot 桌面本地运行的 TryCua 驱动；新版 Hermes Computer Use 使用同一上游，独立入口供其他 Agent 接入。",
        install_path="trycua-driver",
        storage_root="devtools",
        install_cmd={"linux": '"{python}" -m tools.install_trycua_driver "{target}"'},
        check={"linux": 'test -x "{target}/cua-driver"'},
        note="核对官方归档 SHA-256，只安装二进制；不启用 Cua Spaces、远程访问或公网监听。安装不代表已经接入任何 Bot。",
    ),
    DevTool(
        id="agent-desktop",
        name="agent-desktop (Vercel Labs)",
        type="component",
        repo="",
        install_url="https://github.com/vercel-labs/agent-desktop",
        description=(
            "跨平台原生桌面无障碍树操控 CLI（Apache-2.0），按需安装到共享持久目录，"
            "供 Linux HermesAgent / ProkBot 操控桌面应用与系统弹窗；不替代 Prism 网页发布浏览器。"
        ),
        install_path="agent-desktop",
        storage_root="devtools",
        install_cmd={
            "win32": 'if not exist "{target}" mkdir "{target}" && npm install --prefix "{target}" --no-audit --no-fund agent-desktop',
            "default": 'mkdir -p "{target}" && npm install --prefix "{target}" --no-audit --no-fund agent-desktop',
        },
        check={
            "win32": 'if exist "{target}\\node_modules\\.bin\\agent-desktop.cmd" (exit /b 0) else (exit /b 1)',
            "default": 'test -x "{target}/node_modules/.bin/agent-desktop"',
        },
        note=(
            "独立隔离安装在 runtime-data/components/devtools/agent-desktop（Docker 多容器共享持久化）。"
            "Linux 桌面操控需具备 DISPLAY 与 at-spi2-core；卸载仅删该独立目录，不影响主环境。"
        ),
    ),
    DevTool(
        id="scrapling-mcp",
        name="Scrapling MCP",
        type="mcp",
        repo="",
        install_url="https://github.com/D4Vinci/Scrapling",
        description=(
            "轻量网页抓取与自适应解析 MCP Server（BSD-3-Clause，独立 venv 安装 scrapling[ai]，"
            "不下载额外浏览器），供 HermesAgent / ProkBot 共享抓取外部公开网页与竞品资料。"
        ),
        install_path="scrapling-mcp",
        storage_root="devtools",
        install_cmd={
            "win32": 'if not exist "{target}" mkdir "{target}" && "{python}" -m venv "{target}\\venv" && "{target}\\venv\\Scripts\\pip.exe" install --no-cache-dir "scrapling[ai]"',
            "default": 'mkdir -p "{target}" && "{python}" -m venv "{target}/venv" && "{target}/venv/bin/pip" install --no-cache-dir "scrapling[ai]"',
        },
        check={
            "win32": 'if exist "{target}\\venv\\Scripts\\scrapling-mcp.exe" (exit /b 0) else (exit /b 1)',
            "default": 'test -x "{target}/venv/bin/scrapling-mcp"',
        },
        note=(
            "独立 venv 安装在 runtime-data/components/devtools/scrapling-mcp/venv（不执行 scrapling install，不污染 Prism 主依赖与内嵌浏览器策略）。"
            "Docker 内 MCP 命令路径：/app/runtime-data/components/devtools/scrapling-mcp/venv/bin/scrapling-mcp，可同时配置给 Hermes 与 ProkBot。"
        ),
    ),
    DevTool(
        id="hermes-agent",
        name="Hermes Agent",
        type="component",
        repo="https://github.com/NousResearch/hermes-agent.git",
        description="Hermes Agent（CLI/WebUI/MCP，已在容器内置）。",
        install_path="hermes-agent",
        check="command -v hermes",
        builtin=True,
    ),
    DevTool(
        id="persona-studio",
        name="Persona Studio",
        type="mcp",
        repo="https://github.com/TechQaiser/persona-studio.git",
        description="Browser Identity / Fingerprint / Profile 层（persona serve API :8787，作为浏览器身份后端）。",
        install_path="persona-studio",
        check="command -v persona",
    ),
    DevTool(
        id="mihomo",
        name="mihomo (Clash Meta)",
        type="component",
        repo="https://github.com/MetaCubeX/mihomo.git",
        description=(
            "本地代理网关内核（官方 v1.19.10）：订阅节点 → 每节点独立端口（8001 起），"
            "external-controller 127.0.0.1:9093。已集成 agent 工具 proxy_gateway / mihomo_control。"
            "随 persona-studio 集成内置，无需手动下载。"
        ),
        install_path="",
        note="由 PM2 persona-proxy 托管，配置目录 tools/persona-studio/proxies/（config.yaml / gateway.json）；点「打开」进入 Prism 代理网关管理页。内置组件（二进制随 persona-studio 内置），无需手工下载集成。",
        # 内置组件：随 persona-studio 提供、由 PM2 persona-proxy 托管，始终视为已集成。
        builtin=True,
        # 二进制随 persona-studio 仓库内置；install_path 留空避免 uninstall 误删 proxies 目录。
        check=f"test -f {REPO_ROOT / 'tools/persona-studio/proxies/mihomo'}",
        launch_cmd={
            "darwin": 'open "http://127.0.0.1:3000/persona-proxy"',
            "win32": 'start "" "http://127.0.0.1:3000/persona-proxy"',
            "linux": 'xdg-open "http://127.0.0.1:3000/persona-proxy"',
        },
    ),
]


class DevToolRegistry:
    """工具注册表服务。"""

    def __init__(self, tools: Optional[List[DevTool]] = None):
        self.tools = tools if tools is not None else DEV_TOOLS

    def list(self) -> List[Dict[str, Any]]:
        return [t.to_dict() for t in self.tools] + list(_iter_skill_dicts())

    def get(self, tool_id: str) -> Optional[Any]:
        for t in self.tools:
            if t.id == tool_id:
                return t
        for skill in _iter_skill_dicts():
            if skill["id"] == tool_id:
                return skill
        return None

    def status(self, tool_id: str) -> Optional[Dict[str, Any]]:
        tool = self.get(tool_id)
        if not tool:
            return None
        return tool if isinstance(tool, dict) else tool.to_dict()

    def install(self, tool_id: str) -> Dict[str, Any]:
        """按需一键安装工具。"""
        tool = self.get(tool_id)
        if not tool:
            raise ValueError(f"未知工具: {tool_id}")

        if tool.is_installed():
            return {"success": True, "message": f"{tool.name} 已安装", "already": True}

        if tool.storage_root == "devtools":
            devtools_root().mkdir(parents=True, exist_ok=True)
        else:
            TOOLS_DIR.mkdir(parents=True, exist_ok=True)

        # 1) 克隆到 tools/<path>（有 repo 时）
        if tool.repo and tool.install_path:
            target = tool.target_path()
            if not target.exists():
                logger.info(f"[Tools] 克隆 {tool.name} -> {target}")
                r = subprocess.run(
                    ["git", "clone", "--depth", "1", tool.repo, str(target)],
                    capture_output=True, text=True, timeout=600,
                    **hidden_process_kwargs(),
                )
                if r.returncode != 0:
                    raise RuntimeError(f"克隆失败: {r.stderr[:300]}")

        # 2) 外部应用（无 install_path **且没有安装命令**）：按平台解析最新版直链并打开下载。
        # 有 install_cmd 的工具（如 computer-use-linux 走 npm install -g）即使没有
        # install_path 也必须走第 3 步执行命令；否则会被当成「外部应用」直接返回
        # 「安装完成」——命令从未执行，界面却报成功（2026-11-22 实测 0.1s 就"装完"）。
        if not tool.install_path and not tool._render_cmd(tool.install_cmd):
            if tool.github_repo:
                patterns = tool.asset_patterns or {}
                pattern = patterns.get(_current_platform_key()) or ""
                url = resolve_github_latest_asset(tool.github_repo, pattern) if pattern else None
                if url:
                    open_url(url)
                    return {
                        "success": True,
                        "message": f"已打开 {tool.name} 最新版下载链接（{url}），请按提示完成安装",
                        "already": False,
                        "install_url": url,
                    }
                logger.warning(f"[Tools] {tool.name} 未能解析到当前平台安装包，回退到下载页")
            if tool.install_url:
                open_url(tool.install_url)
                return {
                    "success": True,
                    "message": f"已打开 {tool.name} 下载页（外部应用，请手动安装；模型管理外置）",
                    "already": False,
                    "install_url": tool.install_url,
                }
            # 到这里说明：没有 install_path、没有安装命令、既解析不到直链也没有下载页。
            # 这种情况**什么也没做**，绝不能回「安装完成」（那正是 2026-11-22 的假成功来源）。
            raise RuntimeError(
                f"{tool.name} 没有可用的安装方式：既没有安装命令，也没有下载地址；"
                "请检查工具定义或在目标环境手动安装"
            )
        install_cmd = tool._render_cmd(tool.install_cmd)
        if not install_cmd:
            raise RuntimeError(
                f"{tool.name} 没有可用的安装命令，也没有下载地址；请检查工具定义"
            )
        # install_path 为空（全局安装工具）时 target_path() 会退化成 TOOLS_DIR，
        # 不能拿它当 cwd，否则 npm 会在工具目录里跑。
        cwd = (
            str(tool.target_path())
            if tool.install_path and tool.target_path().exists()
            else str(REPO_ROOT)
        )
        logger.info(f"[Tools] 安装 {tool.name}: {install_cmd} (cwd={cwd})")
        r = subprocess.run(
            install_cmd, shell=True, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=1200, cwd=cwd,
            **hidden_process_kwargs(),
        )
        if r.returncode != 0 and not tool.is_installed():
            logger.warning(f"[Tools] {tool.name} 安装命令返回非零但可继续: {(r.stderr or '')[:200]}")
            # 不抛错，clone 本身可能已满足（源码工具）

        # 安装命令跑完不等于装上了：npm 可能装到了当前进程 PATH 之外、
        # 或干脆静默失败。这里必须复核一次，否则界面会报「安装完成」而卡片仍是
        # 未安装（2026-11-22 实测：computer-use-linux 就是这样）。
        if not tool.is_installed():
            detail = (r.stderr or r.stdout or "").strip().splitlines()
            hint = f"：{detail[-1][:200]}" if detail else ""
            raise RuntimeError(
                f"{tool.name} 安装未完成——命令已执行但检测不到可执行文件"
                f"（检测方式：{tool._render_cmd(tool.check) or '未配置'}）{hint}"
            )

        return {"success": True, "message": f"{tool.name} 安装完成", "already": False}

    def uninstall(self, tool_id: str) -> Dict[str, Any]:
        """卸载工具。"""
        tool = self.get(tool_id)
        if not tool:
            raise ValueError(f"未知工具: {tool_id}")

        # Skill（md 文件）：直接删除技能目录
        if isinstance(tool, dict) and tool.get("_is_skill"):
            path = Path(tool["_skill_path"])
            removed = False
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
                removed = True
            return {"success": True, "message": f"{tool['name']} 技能已卸载", "removed": removed}

        target = tool.target_path()
        removed = False
        if target.exists() and tool.install_path:
            shutil.rmtree(target, ignore_errors=True)
            removed = True
        # 全局安装的工具（computer-use-linux）用 npm uninstall
        raw_install_cmd = tool._render_cmd(tool.install_cmd) or ""
        if "npm install -g" in raw_install_cmd:
            pkg = raw_install_cmd.split("npm install -g")[-1].strip()
            if pkg:
                subprocess.run(["npm", "uninstall", "-g", pkg], capture_output=True, timeout=120, **hidden_process_kwargs())
                removed = True

        return {"success": True, "message": f"{tool.name} 已卸载", "removed": removed}

    def launch(self, tool_id: str) -> Dict[str, Any]:
        """从 Prism 打开/调用本地已安装的工具（如 macOS/Windows 桌面应用）。"""
        tool = self.get(tool_id)
        if not tool:
            raise ValueError(f"未知工具: {tool_id}")
        launch_cmd = _platform_cmd(tool.launch_cmd)
        if not launch_cmd:
            raise ValueError(f"{tool.name} 不支持从 Prism 打开")
        if not tool.is_installed():
            raise RuntimeError(f"{tool.name} 尚未安装，无法打开")
        try:
            subprocess.Popen(launch_cmd, shell=True, **hidden_process_kwargs())
            return {"success": True, "message": f"已打开 {tool.name}"}
        except Exception as e:
            logger.error(f"[Tools] 打开 {tool.name} 失败: {e}")
            raise RuntimeError(f"打开 {tool.name} 失败: {e}")

    def build(self, tool_id: str) -> Dict[str, Any]:
        """构建已安装的工具（如 Persona Dashboard）。"""
        tool = self.get(tool_id)
        if not tool:
            raise ValueError(f"未知工具: {tool_id}")
        if not tool.build_cmd:
            raise ValueError(f"{tool.name} 不支持构建")
        if not tool.is_installed():
            raise RuntimeError(f"{tool.name} 尚未安装，无法构建")
        cwd = str(tool.target_path()) if tool.install_path and tool.target_path().exists() else str(REPO_ROOT)
        logger.info(f"[Tools] 构建 {tool.name}: {tool.build_cmd} (cwd={cwd})")
        r = subprocess.run(
            tool.build_cmd, shell=True, capture_output=True, text=True,
            timeout=1200, cwd=cwd,
            **hidden_process_kwargs(),
        )
        if r.returncode != 0:
            logger.error(f"[Tools] 构建 {tool.name} 失败: {r.stderr[:500]}")
            raise RuntimeError(f"构建 {tool.name} 失败: {r.stderr[:300]}")
        return {"success": True, "message": f"{tool.name} 构建完成"}

    def set_skill_enabled(self, skill_id: str, enabled: bool) -> Dict[str, Any]:
        """软启用/停用技能：把技能目录在 active 与 _disabled 之间移动（不物理删除）。"""
        target = next((s for s in _iter_skill_dicts() if s["id"] == skill_id), None)
        if not target:
            raise ValueError(f"未知技能: {skill_id}")
        cat, name = target["category"], target["name"]
        active_dir = SKILLS_ROOT / cat / name
        disabled_dir = SKILLS_ROOT / "_disabled" / cat / name
        try:
            if enabled:
                if disabled_dir.exists() and not active_dir.exists():
                    active_dir.parent.mkdir(parents=True, exist_ok=True)
                    disabled_dir.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(disabled_dir), str(active_dir))
            else:
                if active_dir.exists() and not disabled_dir.exists():
                    disabled_dir.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(active_dir), str(disabled_dir))
        except Exception as e:
            logger.error(f"[Tools] 停用/启用技能失败 {skill_id}: {e}")
            raise RuntimeError(f"技能操作失败: {e}")
        return {
            "success": True,
            "enabled": enabled,
            "message": f"{name} 技能{'已启用' if enabled else '已停用'}",
        }


# 全局单例
_registry: Optional[DevToolRegistry] = None


def get_tool_registry() -> DevToolRegistry:
    global _registry
    if _registry is None:
        _registry = DevToolRegistry()
    return _registry
