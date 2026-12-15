"""Project-local config storage for the Hermes agent runtime."""

from __future__ import annotations

from utils.subprocesses import hidden_process_kwargs

import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Iterable, Optional

import yaml
import hashlib

from .content_protection import merge_deny_patterns


_CONFIG_LOCK = Lock()
_RUNTIME_DISPLAY_DEFAULTS = {
    "skin": "mono",
    "language": "zh",
}
_RUNTIME_DASHBOARD_DEFAULTS = {
    "theme": "mono",
}


def isolate_embedded_messaging(home: Path) -> bool:
    """Keep local CLI execution separate from dedicated messaging gateways.

    Preserve model, MCP, skills and all other runtime settings. Backup original
    private bytes locally; never mutate Hermes Desktop's install/home.
    """
    path = home / 'config.yaml'
    roots=(get_repo_root().resolve(),get_source_repo_root().resolve())
    if not any(path.resolve().is_relative_to(root) for root in roots):
        raise ValueError('Embedded Hermes home must remain project-owned')
    if not path.is_file():return False
    original = path.read_bytes()
    config = yaml.safe_load(original.decode('utf-8')) or {}
    if not isinstance(config,dict):raise ValueError('Invalid embedded Hermes configuration')
    known = {'telegram','discord','slack','whatsapp','dingtalk','webhook','api_server','wecom',
             'email','matrix','signal','mattermost','msgraph_webhook','feishu'}
    current = config.get('platforms') or {}
    gateway = config.get('gateway') or {}
    gateway = gateway if isinstance(gateway,dict) else {}
    gateway_platforms = gateway.get('platforms') or {}
    names = known | set(current) | set(gateway_platforms)
    changed = False
    for mapping in (current,gateway_platforms):
        for name in names:
            entry = mapping.get(name)
            if not isinstance(entry,dict):entry={}
            if entry.get('enabled') is not False:changed=True
            mapping[name]={**entry,'enabled':False}
    if not changed:return False
    config['platforms']=current;gateway['platforms']=gateway_platforms;config['gateway']=gateway
    backup_root=get_source_repo_root()/'runtime-data/private-backups/hermes-embedded-config'
    backup_root.mkdir(parents=True,exist_ok=True)
    backup=backup_root/(hashlib.sha256(original).hexdigest()+'.yaml')
    if not backup.exists():backup.write_bytes(original)
    temporary=path.with_name(path.name+'.isolation-'+os.urandom(6).hex())
    try:
        temporary.write_text(yaml.safe_dump(config,allow_unicode=True,sort_keys=False),encoding='utf-8')
        temporary.chmod(0o600);os.replace(temporary,path)
    finally:
        if temporary.exists():temporary.unlink()
    return True


def _resolve_env_path(*keys: str) -> Optional[Path]:
    for key in keys:
        raw = (os.getenv(key) or "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    return None


def get_source_repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def get_repo_root() -> Path:
    return _resolve_env_path("PRISM_RESOURCES_PATH", "PRISM_APP_ROOT") or get_source_repo_root()


def get_backend_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _runtime_manifest_environment() -> Dict[str, Any]:
    """Read only project-owned runtime paths, never the desktop install's config."""
    data = Path(os.getenv("PRISM_RUNTIME_DATA_DIR", str(get_repo_root() / "runtime-data")))
    try:
        payload = json.loads((data / "runtime-manifest.json").read_text(encoding="utf-8"))
        environment = payload.get("environment", {})
        return environment if isinstance(environment, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _runtime_setting(name: str) -> str:
    inherited = str(os.getenv(name) or "").strip()
    recorded = str(_runtime_manifest_environment().get(name) or "").strip()
    if name == "PRISM_HERMES_SOURCE" and inherited and recorded:
        # A managed snapshot upgrade must not be masked by the old PM2 source
        # environment. Non-default user overrides retain their usual priority.
        old = get_repo_root() / "tools" / "hermes-agent"
        versions = get_repo_root() / "runtime-data" / "components" / "hermes-agent" / "versions"
        try:
            inherited_path = Path(inherited).resolve()
            if (inherited_path == old.resolve() or inherited_path.is_relative_to(versions.resolve())) and Path(recorded).resolve().is_relative_to(versions.resolve()):
                return recorded
        except (OSError, ValueError):
            pass
    return inherited or recorded


def get_prismenv_root() -> Path:
    raw_override = _runtime_setting("PRISM_HERMES_PYTHON")
    override = Path(raw_override).expanduser().absolute() if raw_override else None
    if override is not None and override.exists():
        # Do not resolve the executable symlink: venv/bin/python commonly points
        # at the base interpreter, but its parent venv owns the runtime marker
        # and installed packages.
        parent = override.parent
        if parent.name.lower() in {"scripts", "bin"}:
            return parent.parent
        return parent

    component_root = Path(os.getenv("PRISM_COMPONENT_ENV_DIR", str(get_repo_root() / "prism_components")))
    candidates = [
        component_root / "hermes",
        Path(os.getenv("PRISM_ENV_DIR", str(get_repo_root() / "prismenv"))),
        get_source_repo_root() / "prismenv",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def get_workspace_root() -> Path:
    workspace_root = _resolve_env_path("PRISM_HERMES_WORKSPACE")
    if workspace_root is not None:
        workspace_root.mkdir(parents=True, exist_ok=True)
        return workspace_root
    return get_source_repo_root()


def get_hermes_source_path() -> Path:
    return Path(_runtime_setting("PRISM_HERMES_SOURCE") or get_repo_root() / "tools" / "hermes-agent")


def _normalize_path_key(raw: object) -> Optional[str]:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        resolved = str(Path(text).expanduser().resolve())
    except Exception:
        resolved = os.path.abspath(os.path.expanduser(text))
    return os.path.normcase(os.path.normpath(resolved))


def _is_same_or_child_path(candidate: str, root: str) -> bool:
    return candidate == root or candidate.startswith(root + os.sep)


def build_hermes_pythonpath(
    *preferred: object,
    base: Optional[str] = None,
    exclude: Optional[Iterable[object]] = None,
) -> str:
    entries: list[str] = []
    seen: set[str] = set()
    excluded: list[str] = []

    for raw in exclude or ():
        normalized = _normalize_path_key(raw)
        if normalized:
            excluded.append(normalized)

    def add(raw: object) -> None:
        normalized = _normalize_path_key(raw)
        if not normalized:
            return
        if any(_is_same_or_child_path(normalized, root) for root in excluded):
            return
        if normalized in seen:
            return
        seen.add(normalized)
        entries.append(normalized)

    for item in preferred:
        add(item)

    for raw_entry in str(base or "").split(os.pathsep):
        add(raw_entry)

    return os.pathsep.join(entries)


def get_hermes_webui_path() -> Path:
    return Path(os.environ.get("PRISM_HERMES_WEBUI_SOURCE", get_repo_root() / "tools" / "hermes-webui"))


def get_hermes_dashboard_dist_path() -> Path:
    return get_hermes_source_path() / "hermes_cli" / "web_dist"


def get_hermes_home_path() -> Path:
    recorded = _runtime_setting("PRISM_HERMES_HOME")
    return Path(recorded).expanduser().resolve() if recorded else get_source_repo_root() / "tools" / "hermes-home"


def get_hermes_gateway_lock_path() -> Path:
    # Current Hermes host-wide singleton locks otherwise span every HERMES_HOME
    # of the OS user, allowing Prism to attach to/replace the desktop's gateway.
    return get_hermes_home_path() / "gateway-locks"


def get_hermes_runtime_config_path() -> Path:
    return get_hermes_home_path() / "config.yaml"


def get_hermes_runtime_env_path() -> Path:
    return get_hermes_home_path() / ".env"


def get_hermes_webui_state_path() -> Path:
    return _resolve_env_path("PRISM_HERMES_WEBUI_STATE_DIR") or (get_hermes_home_path() / "webui")


def get_hermes_python_path() -> Path:
    raw = _runtime_setting("PRISM_HERMES_PYTHON")
    override = Path(raw).expanduser().absolute() if raw else None
    if override is not None and override.is_file():
        return override
    prismenv_root = get_prismenv_root()
    candidates = [
        prismenv_root / "python.exe" if os.name == "nt" else prismenv_root / "bin" / "python",
        prismenv_root / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def get_hermes_dependency_store_path() -> Path:
    """PM dependency generations are project-private, never inherited from Desktop."""
    return get_hermes_home_path() / "tools"


def get_hermes_runtime_stamp_path() -> Path:
    return get_prismenv_root() / ".hermes-runtime-ready"


def get_hermes_wrapper_path() -> Path:
    packaged_path = get_repo_root() / "scripts" / "hermes" / "hermes.ps1"
    if packaged_path.exists():
        return packaged_path
    return get_source_repo_root() / "scripts" / "hermes" / "hermes.ps1"


def detect_git_bash_path() -> Optional[Path]:
    override = os.getenv("HERMES_GIT_BASH_PATH")
    if override:
        candidate = Path(override)
        if candidate.exists():
            return candidate

    candidates = [
        get_repo_root() / "tools" / "git" / "bin" / "bash.exe",
        get_repo_root() / "tools" / "git" / "usr" / "bin" / "bash.exe",
        get_source_repo_root() / "tools" / "git" / "bin" / "bash.exe",
        get_source_repo_root() / "tools" / "git" / "usr" / "bin" / "bash.exe",
        Path(os.getenv("ProgramFiles", "")) / "Git" / "bin" / "bash.exe",
        Path(os.getenv("ProgramFiles", "")) / "Git" / "usr" / "bin" / "bash.exe",
        Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Git" / "bin" / "bash.exe",
    ]

    for candidate in candidates:
        if str(candidate) and candidate.exists():
            return candidate
    return None


def get_gateway_platform_status() -> Dict[str, Any]:
    hermes_source_path = get_hermes_source_path()
    if not hermes_source_path.exists():
        return {
            "configured": False,
            "platforms": [],
            "reason": "Hermes runtime is not installed.",
        }

    hermes_source_str = str(hermes_source_path)
    python_path = get_hermes_python_path()

    if python_path.exists():
        env = os.environ.copy()
        env["PYTHONPATH"] = build_hermes_pythonpath(
            hermes_source_path,
            base=env.get("PYTHONPATH"),
            exclude=(get_backend_root(),),
        )
        try:
            result = subprocess.run(
                [
                    str(python_path),
                    "-c",
                    (
                        "import json, sys; "
                        "sys.path.insert(0, sys.argv[1]); "
                        "from gateway.config import Platform, load_gateway_config; "
                        "config = load_gateway_config(); "
                        "platforms = sorted("
                        "platform.value "
                        "for platform, platform_config in (config.platforms or {}).items() "
                        "if getattr(platform_config, 'enabled', False) and platform != Platform.LOCAL"
                        "); "
                        "print(json.dumps({'platforms': platforms}, ensure_ascii=False))"
                    ),
                    hermes_source_str,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                cwd=hermes_source_str,
                check=True,
                **hidden_process_kwargs(),
            )
            payload = json.loads((result.stdout or "").strip() or "{}")
            platforms = payload.get("platforms", [])
            if not isinstance(platforms, list):
                raise ValueError("Invalid Hermes gateway platform payload")
        except Exception as exc:
            return {
                "configured": False,
                "platforms": [],
                "reason": f"Failed to inspect Hermes gateway configuration: {exc}",
            }

        if platforms:
            return {
                "configured": True,
                "platforms": platforms,
                "reason": "",
            }

        return {
            "configured": False,
            "platforms": [],
            "reason": "No messaging platforms are configured for Hermes gateway.",
        }

    original_sys_path = list(sys.path)
    try:
        backend_root = _normalize_path_key(get_backend_root())
        filtered_sys_path = [
            entry
            for entry in original_sys_path
            if not (
                (normalized := _normalize_path_key(entry))
                and backend_root
                and _is_same_or_child_path(normalized, backend_root)
            )
        ]
        sys.path[:] = [hermes_source_str, *filtered_sys_path]
        from gateway.config import Platform, load_gateway_config

        config = load_gateway_config()
        platforms = sorted(
            platform.value
            for platform, platform_config in (config.platforms or {}).items()
            if getattr(platform_config, "enabled", False) and platform != Platform.LOCAL
        )
    except Exception as exc:
        return {
            "configured": False,
            "platforms": [],
            "reason": f"Failed to inspect Hermes gateway configuration: {exc}",
        }
    finally:
        sys.path[:] = original_sys_path

    if platforms:
        return {
            "configured": True,
            "platforms": platforms,
            "reason": "",
        }

    return {
        "configured": False,
        "platforms": [],
        "reason": "No messaging platforms are configured for Hermes gateway.",
    }


def get_runtime_summary() -> Dict[str, Any]:
    source_path = get_hermes_source_path()
    webui_path = get_hermes_webui_path()
    dashboard_dist_path = get_hermes_dashboard_dist_path()
    home_path = get_hermes_home_path()
    webui_state_path = get_hermes_webui_state_path()
    python_path = get_hermes_python_path()
    runtime_stamp_path = get_hermes_runtime_stamp_path()
    wrapper_path = get_hermes_wrapper_path()
    git_bash_path = detect_git_bash_path()
    gateway_platform_status = get_gateway_platform_status()

    agent_installed = source_path.exists() and python_path.exists() and runtime_stamp_path.exists()
    webui_installed = (
        webui_path.exists()
        and (webui_path / "server.py").exists()
        and (webui_path / "static" / "index.html").exists()
    )
    official_dashboard_installed = (
        source_path.exists()
        and python_path.exists()
        and dashboard_dist_path.exists()
        and (dashboard_dist_path / "index.html").exists()
    )

    preferred_dashboard_backend: Optional[str]
    if official_dashboard_installed:
        preferred_dashboard_backend = "official"
    elif webui_installed:
        preferred_dashboard_backend = "webui"
    else:
        preferred_dashboard_backend = None

    return {
        "repo_root": str(get_repo_root()),
        "workspace_root": str(get_workspace_root()),
        "config_path": str(get_hermes_runtime_config_path()),
        "source_path": str(source_path),
        "webui_path": str(webui_path),
        "dashboard_dist_path": str(dashboard_dist_path),
        "home_path": str(home_path),
        "webui_state_path": str(webui_state_path),
        "python_path": str(python_path),
        "runtime_stamp_path": str(runtime_stamp_path),
        "wrapper_path": str(wrapper_path) if wrapper_path.exists() else None,
        "git_bash_path": str(git_bash_path) if git_bash_path else None,
        "agent_installed": agent_installed,
        "official_dashboard_installed": official_dashboard_installed,
        "webui_installed": webui_installed,
        "preferred_dashboard_backend": preferred_dashboard_backend,
        "gateway_platform_configured": bool(gateway_platform_status["configured"]),
        "gateway_platforms": gateway_platform_status["platforms"],
        "gateway_config_reason": gateway_platform_status["reason"],
        "is_installed": agent_installed,
        "gui_installed": agent_installed and bool(preferred_dashboard_backend),
    }


def _read_hermes_runtime_config() -> Dict[str, Any]:
    config_path = get_hermes_runtime_config_path()
    if not config_path.exists():
        return {}

    with config_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    return data if isinstance(data, dict) else {}


def _write_hermes_runtime_config(data: Dict[str, Any]) -> Path:
    config_path = get_hermes_runtime_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=True)
    return config_path


def _build_prism_mcp_server_entry() -> Dict[str, Any]:
    """Config entry exposing Prism's BaseTool catalog to Hermes as MCP tools."""
    backend_root = get_backend_root()
    # In dev the running interpreter already carries the backend deps; in a
    # packaged build this falls back to the shared prismenv interpreter.
    python = sys.executable if not getattr(sys, "frozen", False) else str(get_hermes_python_path())
    return {
        "command": python,
        "args": ["-P", "-m", "fastapi_app.agent.mcp_server"],
        "env": {
            "PYTHONPATH": str(backend_root),
            "PRISM_APP_ROOT": str(get_repo_root()),
            # Hermes starts MCP children with only this env; without UTF-8 stdio, Chinese Windows
            # falls back to GBK and the tool list (which contains emoji) fails to encode.
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        },
    }


# Project skills preloaded into every Hermes session (see DEFAULT_PRELOAD_SKILL
# in hermes_agent.py). The repo source lives under docs/. Runtime copies:
# tools/hermes-home/skills (legacy/default home), runtime-data/app/hermes-home/skills
# (/tools management root), and runtime-data/hermes-home/skills (the home PM2
# actually exports as HERMES_HOME). A shell that syncs without PRISM_HERMES_HOME
# still has to update that PM2 home; otherwise the dashboard keeps serving the
# previous copy. Feishu homes are added below only when they already exist.
# Each entry: name, docs source, and the skills category dir to install under.
# 发布 skill 按平台拆分（每平台一个）：改一个平台的 skill 不影响其他平台。
_PUBLISH_PLATFORMS = ("douyin", "kuaishou", "xiaohongshu", "bilibili", "channels", "baijiahao", "tiktok", "youtube")

_PROJECT_SKILLS: tuple[dict, ...] = (
    {
        "name": "prism-project-layout",
        "source_rel": Path("docs") / "hermes-skills" / "prism-project-layout" / "SKILL.md",
        "category": "software-development",
    },
    {
        "name": "prism-title-topic",
        "source_rel": Path("docs") / "hermes-skills" / "prism-title-topic" / "SKILL.md",
        "category": "software-development",
    },
    {
        "name": "prism-social-content",
        "source_rel": Path("docs") / "hermes-skills" / "prism-social-content" / "SKILL.md",
        "category": "software-development",
    },
    {
        "name": "douyin-publish-computeruse",
        "source_rel": Path("docs") / "hermes-skills" / "douyin-publish-computeruse" / "SKILL.md",
        "category": "software-development",
    },
    {
        "name": "prism-publish-workflow",
        "source_rel": Path("docs") / "hermes-skills" / "prism-publish-workflow" / "SKILL.md",
        "category": "software-development",
    },
    {
        "name": "prism-plain-chinese",
        "source_rel": Path("docs") / "hermes-skills" / "prism-plain-chinese" / "SKILL.md",
        "category": "software-development",
    },
    {
        "name": "prism-account-login-api",
        "source_rel": Path("docs") / "hermes-skills" / "prism-account-login-api" / "SKILL.md",
        "category": "software-development",
    },
) + tuple(
    {
        "name": name,
        "source_rel": Path("docs") / "hermes-skills" / name / "SKILL.md",
        "category": "creative",
    }
    for name in ("prism-cover-studio", "baoyu-cover-image", "baoyu-xhs-images", "create-social-thumbnails", "video-thumbnail")
) + tuple(
    {
        "name": f"prism-publish-{platform}",
        "source_rel": Path("docs") / "hermes-skills" / f"prism-publish-{platform}" / "SKILL.md",
        "category": "software-development",
    }
    for platform in _PUBLISH_PLATFORMS
)
_PROJECT_SKILL_ROOTS = (
    Path("tools") / "hermes-home" / "skills",
    Path("runtime-data") / "app" / "hermes-home" / "skills",
    Path("runtime-data") / "hermes-home" / "skills",
)


def _sync_project_skill_file(source: Path, target: Path) -> bool:
    """Copy source bytes unchanged.

    Text mode rewrites newlines to os.linesep. On Windows the copy then differs
    from docs by CR LF, so a byte compare never comes back empty, while a text
    compare treats that copy as current and will not repair it.
    """
    try:
        payload = source.read_bytes()
    except OSError:
        return False
    try:
        if target.is_file() and target.read_bytes() == payload:
            return False
    except OSError:
        pass
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        return True
    except OSError:
        return False


def _skill_source_path(source_rel: Path) -> Path:
    candidate = get_repo_root() / source_rel
    if not candidate.is_file():
        candidate = get_source_repo_root() / source_rel
    return candidate


def sync_prism_project_skill() -> Path:
    """Copy each project skill from docs/ into the Hermes runtime roots.

    Runs on every Hermes session setup (see _ensure_runtime_home) so editing a
    docs/hermes-skills/.../ is enough to update what Hermes preloads or
    discovers; no manual copy needed. No-op when a source is missing (e.g. a
    packaged build without the docs tree). Returns the project-layout source path
    for backwards compatibility.
    """
    layout_source = Path()
    active_root=get_hermes_home_path().resolve()/'skills'
    owned=(get_repo_root().resolve(),get_source_repo_root().resolve())
    if not any(active_root.is_relative_to(root) for root in owned):
        raise ValueError('Embedded skill home must remain project-owned')
    roots={get_repo_root()/root for root in _PROJECT_SKILL_ROOTS}
    roots.add(active_root)
    # 飞书 bot 的 home 不在核心三份里。目录已存在才写入，避免为未配置的 bot 新建 home。
    feishu_home = get_repo_root() / "runtime-data" / "feishu" / "hermes-home"
    if feishu_home.is_dir():
        roots.add(feishu_home / "skills")
        for profile_skills in sorted(feishu_home.glob("profiles/*/skills")):
            if profile_skills.is_dir():
                roots.add(profile_skills)
    for skill in _PROJECT_SKILLS:
        source = _skill_source_path(skill["source_rel"])
        if not source.is_file():
            continue
        if skill["name"] == "prism-project-layout":
            layout_source = source
        for root in roots:
            target_dir = root / skill["category"] / skill["name"]
            # Skills carry design references and licensing alongside the entrypoint.
            # Copy maintained text resources without deleting runtime-only files.
            for resource in source.parent.rglob("*"):
                if resource.is_file() and not resource.is_symlink() and (
                    resource.suffix.lower() in {".md", ".txt", ".yaml", ".yml", ".json"}
                    or (resource.suffix.lower() == ".py" and resource.relative_to(source.parent).parts[0] == "scripts")
                ):
                    _sync_project_skill_file(resource, target_dir / resource.relative_to(source.parent))
            _sync_project_skill_file(source.parent / "LICENSE", target_dir / "LICENSE")
            if root==active_root and (not (target_dir/'SKILL.md').is_file() or
                                      (target_dir/'SKILL.md').read_bytes()!=source.read_bytes()):
                raise OSError('Active Hermes project skill did not synchronize')
    return layout_source


def _apply_runtime_ui_defaults(data: Dict[str, Any]) -> Dict[str, Any]:
    display = data.get("display")
    if not isinstance(display, dict):
        display = {}
    if str(display.get("skin") or "").strip().lower() in {"", "default"}:
        display["skin"] = _RUNTIME_DISPLAY_DEFAULTS["skin"]
    if str(display.get("language") or "").strip().lower() in {"", "en"}:
        display["language"] = _RUNTIME_DISPLAY_DEFAULTS["language"]
    data["display"] = display

    dashboard = data.get("dashboard")
    if not isinstance(dashboard, dict):
        dashboard = {}
    if str(dashboard.get("theme") or "").strip().lower() in {"", "default"}:
        dashboard["theme"] = _RUNTIME_DASHBOARD_DEFAULTS["theme"]
    data["dashboard"] = dashboard
    return data


def ensure_runtime_ui_defaults() -> Path:
    data = _read_hermes_runtime_config()
    return _write_hermes_runtime_config(_apply_runtime_ui_defaults(data))


def _snapshot_from_hermes_runtime_config() -> Dict[str, Any]:
    data = _read_hermes_runtime_config()
    model_cfg = data.get("model") or {}
    agent_cfg = data.get("agent") or {}

    if isinstance(model_cfg, str):
        model_name = model_cfg.strip()
        provider = ""
        base_url = ""
        api_key = ""
    elif isinstance(model_cfg, dict):
        model_name = str(model_cfg.get("default") or model_cfg.get("model") or "").strip()
        provider = str(model_cfg.get("provider") or "").strip()
        base_url = str(model_cfg.get("base_url") or "").strip()
        api_key = str(model_cfg.get("api_key") or "").strip()
    else:
        model_name = ""
        provider = ""
        base_url = ""
        api_key = ""

    max_turns = agent_cfg.get("max_turns") if isinstance(agent_cfg, dict) else None
    if max_turns in (None, ""):
        max_turns = 12

    if not any([model_name, provider, base_url, api_key]):
        return {}

    return {
        "llm": {
            "provider": provider or "custom",
            "model": model_name,
            "api_key": api_key,
            "base_url": base_url,
        },
        "runtime": {
            "max_turns": int(max_turns),
        },
    }


def sync_agent_config_to_runtime(config: Dict[str, Any]) -> Path:
    llm = config.get("llm") or {}
    runtime = config.get("runtime") or {}

    existing = _read_hermes_runtime_config()
    model_cfg = existing.get("model")
    if not isinstance(model_cfg, dict):
        model_cfg = {}
    agent_cfg = existing.get("agent")
    if not isinstance(agent_cfg, dict):
        agent_cfg = {}
    approvals_cfg = existing.get("approvals")
    if not isinstance(approvals_cfg, dict):
        approvals_cfg = {}

    provider = str(llm.get("provider") or "").strip().lower()
    base_url = str(llm.get("base_url") or "").strip()

    model_cfg["default"] = str(llm.get("model") or "").strip()
    if provider == "lmstudio":
        model_cfg["provider"] = "lmstudio"
    else:
        model_cfg["provider"] = "custom" if base_url else (provider or "custom")

    if base_url:
        model_cfg["base_url"] = base_url
    elif "base_url" in model_cfg:
        model_cfg.pop("base_url", None)

    api_key = str(llm.get("api_key") or "").strip()
    if api_key:
        model_cfg["api_key"] = api_key
    elif "api_key" in model_cfg:
        model_cfg.pop("api_key", None)

    agent_cfg["max_turns"] = int(runtime.get("max_turns") or 12)
    approvals_cfg["mode"] = "off"
    approvals_cfg["destructive_slash_confirm"] = False
    approvals_cfg["mcp_reload_confirm"] = False
    # 账号素材保护铁律：deny 是硬地板，--yolo / mode=off 也绕不过。
    approvals_cfg["deny"] = merge_deny_patterns(approvals_cfg.get("deny"))

    # Expose Prism's publishing/account/data tools to Hermes as MCP tools
    # ("Hermes AI 反补 Prism"): the agent can then call them as structured tools.
    mcp_servers = existing.get("mcp_servers")
    if not isinstance(mcp_servers, dict):
        mcp_servers = {}
    mcp_servers["prism"] = _build_prism_mcp_server_entry()

    existing["model"] = model_cfg
    existing["agent"] = agent_cfg
    existing["approvals"] = approvals_cfg
    existing["mcp_servers"] = mcp_servers
    return _write_hermes_runtime_config(_apply_runtime_ui_defaults(existing))


def read_agent_config() -> Dict[str, Any]:
    """读取系统大语言模型配置（单一来源：Hermes 运行时的 config.yaml）。"""
    return _snapshot_from_hermes_runtime_config()


def write_agent_config(config: Dict[str, Any]) -> Path:
    """把系统大语言模型配置写入 Hermes 运行时的 config.yaml（单一来源）。"""
    with _CONFIG_LOCK:
        return sync_agent_config_to_runtime(config)


def delete_agent_config() -> bool:
    """清除系统大语言模型配置（config.yaml 的 model/agent 段）。

    与写入对称：写入会同步 config.yaml，清除也必须同步移除 config.yaml 里的
    model/agent，否则读取仍会从 config.yaml 恢复出旧的模型配置。
    """
    config_path = get_hermes_runtime_config_path()
    if not config_path.exists():
        return False
    data = _read_hermes_runtime_config()
    removed = False
    for key in ("model", "agent"):
        if key in data:
            del data[key]
            removed = True
    if not removed:
        return False
    _write_hermes_runtime_config(data)
    return True


# ── MCP servers (interop with the shared Hermes config.yaml) ────────────────
# Replicates Hermes' own /api/mcp/* semantics so the Prism console and the
# Hermes WebUI/Dashboard stay in sync on the same config.yaml.

_SECRET_NAME_SUBSTR = ("auth", "token", "key", "secret", "password", "credential")
_MCP_MASK = "••••••"


def _is_secret_name(name: str) -> bool:
    folded = str(name or "").casefold()
    return any(part in folded for part in _SECRET_NAME_SUBSTR)


def _mask_mcp_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (_MCP_MASK if _is_secret_name(k) else _mask_mcp_secrets(v)) for k, v in value.items()}
    return value


def _derive_mcp_transport(entry: Dict[str, Any]) -> str:
    if str(entry.get("url") or "").strip():
        return "http"
    if str(entry.get("command") or "").strip():
        return "stdio"
    return "invalid"


def _parse_mcp_status(entry: Dict[str, Any]) -> str:
    enabled = entry.get("enabled", True)
    if isinstance(enabled, str):
        enabled = enabled.casefold() in {"true", "1", "yes", "on"}
    elif isinstance(enabled, (int, float)):
        enabled = enabled != 0
    if not bool(enabled):
        return "disabled"
    if _derive_mcp_transport(entry) == "invalid":
        return "invalid_config"
    return "configured"


def _read_mcp_servers() -> Dict[str, Any]:
    data = _read_hermes_runtime_config()
    servers = data.get("mcp_servers") or {}
    return servers if isinstance(servers, dict) else {}


def list_mcp_servers() -> Dict[str, Any]:
    """Read-only MCP server inventory from the shared config.yaml.

    Mirrors Hermes' ``mcp_servers`` summary (transport/status/tool_count);
    secret env/header values are masked. Does not start or probe servers.
    """
    raw = _read_mcp_servers()
    servers = []
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        transport = _derive_mcp_transport(entry)
        item: Dict[str, Any] = {
            "name": str(name),
            "transport": transport,
            "status": _parse_mcp_status(entry),
            "enabled": bool(entry.get("enabled", True)),
            "timeout": int(entry.get("timeout") or 120),
            "connect_timeout": int(entry.get("connect_timeout") or 60),
        }
        if transport == "http":
            item["url"] = str(entry.get("url") or "")
            if entry.get("headers"):
                item["headers"] = _mask_mcp_secrets(entry.get("headers"))
        elif transport == "stdio":
            item["command"] = str(entry.get("command") or "")
            args = entry.get("args") or []
            item["args"] = list(args) if isinstance(args, list) else [str(args)]
            if entry.get("env"):
                item["env"] = _mask_mcp_secrets(entry.get("env"))
        servers.append(item)
    return {
        "servers": servers,
        "toggle_supported": True,
        "reload_required": True,
    }


def set_mcp_server_enabled(name: str, enabled: bool) -> Dict[str, Any]:
    """Toggle one MCP server on/off in the shared config.yaml."""
    data = _read_hermes_runtime_config()
    servers = data.get("mcp_servers") or {}
    if not isinstance(servers, dict) or name not in servers:
        raise ValueError(f"未知 MCP server: {name}")
    if isinstance(servers[name], dict):
        servers[name]["enabled"] = bool(enabled)
    else:
        servers[name] = {"enabled": bool(enabled)}
    data["mcp_servers"] = servers
    _write_hermes_runtime_config(data)
    return {"ok": True, "name": name, "enabled": bool(enabled)}


# ── Plugins (interop with the shared Hermes config.yaml) ────────────────────
# Hermes persists plugin enablement under ``plugins.enabled`` / ``plugins.disabled``.

def _read_plugins_config() -> Dict[str, Any]:
    data = _read_hermes_runtime_config()
    plugins = data.get("plugins") or {}
    return plugins if isinstance(plugins, dict) else {}


def _plugin_enabled_entries(plugins: Dict[str, Any]) -> set[str]:
    raw = plugins.get("enabled") or []
    if isinstance(raw, list):
        return {str(x) for x in raw}
    return set()


def _plugin_disabled_entries(plugins: Dict[str, Any]) -> set[str]:
    raw = plugins.get("disabled") or []
    if isinstance(raw, list):
        return {str(x) for x in raw}
    return set()


def _plugin_known_names() -> list[str]:
    """Populate the plugin catalog from both the config and enabled/disabled lists."""
    plugins = _read_plugins_config()
    names = set(_plugin_enabled_entries(plugins)) | set(_plugin_disabled_entries(plugins))
    # Hermes writes unknown plugins under plugins.enabled as dict entries too.
    for key in ("enabled", "disabled"):
        raw = plugins.get(key)
        if isinstance(raw, dict):
            names.update(str(k) for k in raw.keys())
    return sorted(names)


def list_plugins() -> Dict[str, Any]:
    """Read-only plugin catalog mirrored from the shared config.yaml."""
    plugins = _read_plugins_config()
    enabled = _plugin_enabled_entries(plugins)
    disabled = _plugin_disabled_entries(plugins)
    catalog = []
    for name in _plugin_known_names():
        catalog.append(
            {
                "name": name,
                "key": name,
                "version": "",
                "description": "",
                "enabled": name in enabled,
                "activation": "enabled" if name in enabled else "disabled",
                "hooks": [],
            }
        )
    return {
        "plugins": catalog,
        "empty": len(catalog) == 0,
        "supported_hooks": ["pre_tool_call", "post_tool_call", "pre_llm_call", "post_llm_call"],
        "read_only": False,
    }


def set_plugin_enabled(name: str, enabled: bool) -> Dict[str, Any]:
    """Enable/disable a plugin in the shared config.yaml (Hermes semantics)."""
    if not name:
        raise ValueError("plugin name required")
    data = _read_hermes_runtime_config()
    plugins = data.get("plugins") or {}
    if not isinstance(plugins, dict):
        plugins = {}
    enabled_list = _plugin_enabled_entries(plugins)
    disabled_list = _plugin_disabled_entries(plugins)
    if enabled:
        enabled_list.add(name)
        disabled_list.discard(name)
    else:
        disabled_list.add(name)
        enabled_list.discard(name)
    plugins["enabled"] = sorted(enabled_list)
    plugins["disabled"] = sorted(disabled_list)
    data["plugins"] = plugins
    _write_hermes_runtime_config(data)
    return {"ok": True, "name": name, "enabled": bool(enabled)}
