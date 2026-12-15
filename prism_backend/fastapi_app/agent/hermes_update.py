"""Hermes Agent upstream update management.

Update preferences and state live under HERMES_HOME.  That directory is deliberately
outside ``tools/hermes-agent`` and is never passed to git, so model, gateway, MCP and
WebUI state survive source refreshes.
"""

from __future__ import annotations

from utils.subprocesses import hidden_process_kwargs

import asyncio
import json
import shutil
import subprocess
import sys
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .hermes_config import (
    get_hermes_home_path,
    get_hermes_python_path,
    get_hermes_runtime_stamp_path,
    get_hermes_source_path,
    get_repo_root,
)


logger = logging.getLogger(__name__)


DEFAULT_SETTINGS: Dict[str, Any] = {
    "enabled": True,
    "interval_hours": 24,
    "branch": "main",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _settings_path() -> Path:
    return get_hermes_home_path() / "update-settings.json"


def _state_path() -> Path:
    return get_hermes_home_path() / "update-state.json"


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, value: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def get_update_settings() -> Dict[str, Any]:
    stored = _read_json(_settings_path())
    settings = {**DEFAULT_SETTINGS, **stored}
    settings["enabled"] = bool(settings["enabled"])
    settings["interval_hours"] = max(1, min(168, int(settings["interval_hours"])))
    settings["branch"] = str(settings["branch"] or "main").strip() or "main"
    return settings


def save_update_settings(*, enabled: bool, interval_hours: int, branch: str) -> Dict[str, Any]:
    normalized_branch = str(branch or "main").strip() or "main"
    if normalized_branch.startswith("-") or ".." in normalized_branch:
        raise ValueError("Invalid Hermes upstream branch")
    settings = {
        "enabled": bool(enabled),
        "interval_hours": max(1, min(168, int(interval_hours))),
        "branch": normalized_branch,
    }
    _write_json(_settings_path(), settings)
    return settings


def _git(*args: str, check: bool = True) -> str:
    source = get_hermes_source_path()
    result = subprocess.run(
        ["git", "-C", str(source), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
        **hidden_process_kwargs(),
    )
    if check and result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "git failed").strip())
    return (result.stdout or "").strip()


def _revision(ref: str) -> Optional[str]:
    value = _git("rev-parse", ref, check=False).strip()
    return value if len(value) == 40 else None


def check_for_updates() -> Dict[str, Any]:
    settings = get_update_settings()
    state = _read_json(_state_path())
    source = get_hermes_source_path()
    if not (source / ".git").exists():
        result = {"installed": False, "update_available": False, "error": "Hermes Agent 尚未安装。"}
    else:
        try:
            branch = settings["branch"]
            _git("fetch", "--depth", "1", "origin", branch)
            local_revision = _revision("HEAD")
            remote_revision = _revision("FETCH_HEAD")
            result = {
                "installed": True,
                "update_available": bool(local_revision and remote_revision and local_revision != remote_revision),
                "local_revision": local_revision,
                "remote_revision": remote_revision,
                "error": None,
            }
        except Exception as exc:
            result = {"installed": True, "update_available": False, "error": str(exc)}
    state.update(result)
    state["last_checked_at"] = _now()
    _write_json(_state_path(), state)
    return get_update_status()


def _powershell() -> Optional[str]:
    return shutil.which("pwsh") or shutil.which("powershell") or shutil.which("powershell.exe")


def _resolve_deps_with(python_exe: Path) -> list[str]:
    """Resolve Hermes deps (base + web) using a Python >=3.11 interpreter."""
    code = (
        "import json, pathlib, tomllib; "
        "d = tomllib.loads(pathlib.Path('pyproject.toml').read_text()); "
        "p = d.get('project', {}); "
        "deps = list(p.get('dependencies', [])); "
        "deps.extend((p.get('optional-dependencies') or {}).get('web', [])); "
        "print(json.dumps(deps))"
    )
    result = subprocess.run(
        [str(python_exe), "-c", code],
        cwd=str(get_hermes_source_path()),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        **hidden_process_kwargs(),
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError("Failed to resolve Hermes dependencies from pyproject.toml")
    return [d for d in json.loads(result.stdout) if isinstance(d, str)]


def _run_update_command(args: list[str], *, cwd: Path, env: dict, timeout: int = 1800) -> str:
    result = subprocess.run(args, cwd=str(cwd), env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
        check=False, **hidden_process_kwargs())
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "Hermes update failed")[-4000:])
    return result.stdout


def _build_dashboard(source: Path, env: dict) -> None:
    """Build the matching web assets with project-private PM tools, never Desktop's Node."""
    if not (source / "web" / "package.json").is_file():
        return
    from .hermes_config import get_hermes_dependency_store_path
    store = get_hermes_dependency_store_path()
    node_pattern = "node-*/node.exe" if sys.platform == "win32" else "node-*/bin/node"
    nodes = sorted(store.glob(node_pattern))
    npms = sorted(store.glob("npm-*/node_modules/npm/bin/npm-cli.js"))
    if not nodes or not npms:
        raise RuntimeError("Project-private Node/npm missing; run Prism Hermes pm repair before updating")
    import os
    build_env = {**env, "PATH": str(nodes[-1].parent) + os.pathsep + env.get("PATH", "")}
    prefix = [str(nodes[-1]), str(npms[-1])]
    _run_update_command(prefix + ["install", "--workspace", "web", "--no-audit", "--no-fund"],
                        cwd=source, env=build_env)
    _run_update_command(prefix + ["run", "build", "-w", "web"], cwd=source, env=build_env)
    if not (source / "hermes_cli" / "web_dist" / "index.html").is_file():
        raise RuntimeError("Hermes dashboard build did not produce index.html; live runtime unchanged")


def apply_update() -> Dict[str, Any]:
    """Stage an independent source/dependency generation; publish only after CLI validation.

    Never reset/clean the live checkout or touch official Desktop's runtime. The
    only lock is for concurrent updaters, never the async agent/business pool.
    """
    import os
    import uuid
    from .hermes_config import get_hermes_dependency_store_path
    settings = get_update_settings()
    branch = settings["branch"]
    if branch.startswith("-") or ".." in branch:
        raise ValueError("Invalid Hermes upstream branch")
    home = get_hermes_home_path()
    home.mkdir(parents=True, exist_ok=True)
    lock = home / ".prism-update.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError("A Prism Hermes update is already active; live runtime unchanged")
    state = _read_json(_state_path())
    previous_source = get_hermes_source_path()
    try:
        os.write(fd, str(os.getpid()).encode())
        state.update({"updating": True, "last_error": None})
        _write_json(_state_path(), state)
        versions = get_repo_root() / "runtime-data" / "components" / "hermes-agent" / "versions"
        versions.mkdir(parents=True, exist_ok=True)
        stage = versions / ("staging-" + uuid.uuid4().hex)
        env = dict(os.environ)
        env.update({"HERMES_HOME": str(home), "HERMES_RUNTIME_DIR": str(get_hermes_dependency_store_path()),
            "HERMES_GATEWAY_LOCK_DIR": str(home / "gateway-locks"),
            "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        env.pop("HERMES_INSTALL_ROOT", None)
        _run_update_command(["git", "-c", "core.longpaths=true", "clone", "--depth", "1", "--branch", branch,
            "https://github.com/NousResearch/hermes-agent.git", str(stage)], cwd=versions, env=env)
        revision = _run_update_command(["git", "rev-parse", "HEAD"], cwd=stage, env=env).strip()
        candidate = versions / revision
        if candidate.exists():
            # Keep previously validated source immutable and discard only our fresh staging tree.
            if not stage.resolve().is_relative_to(versions.resolve()):
                raise RuntimeError("Update staging path escaped managed versions")
            shutil.rmtree(stage)
        else:
            stage.rename(candidate)
        _run_update_command(["git", "config", "core.longpaths", "true"], cwd=candidate, env=env)
        env["PYTHONPATH"] = str(candidate)
        python = get_hermes_python_path()
        _run_update_command([str(python), "-m", "hermes_cli.main", "pm", "repair"], cwd=candidate, env=env)
        _run_update_command([str(python), "-m", "hermes_cli.main", "--help"], cwd=candidate, env=env, timeout=120)
        _build_dashboard(candidate, env)
        # This record is published last: a failed dependency install cannot select half-updated code.
        data = Path(os.getenv("PRISM_RUNTIME_DATA_DIR") or get_repo_root() / "runtime-data")
        manifest_path = data / "runtime-manifest.json"
        manifest = _read_json(manifest_path)
        environment = manifest.setdefault("environment", {})
        environment.update({"PRISM_HERMES_SOURCE": str(candidate), "PRISM_HERMES_PYTHON": str(python),
            "HERMES_RUNTIME_DIR": str(get_hermes_dependency_store_path()),
            "HERMES_GATEWAY_LOCK_DIR": str(home / "gateway-locks")})
        _write_json(manifest_path, manifest)
        state.update({"updating": False, "update_available": False, "local_revision": revision,
            "remote_revision": revision, "previous_source": str(previous_source),
            "source_path": str(candidate), "last_updated_at": _now(), "last_error": None, "error": None,
            "restart_required": True})
    except Exception as exc:
        state.update({"updating": False, "last_error": str(exc)})
        _write_json(_state_path(), state)
        raise
    finally:
        os.close(fd)
        lock.unlink(missing_ok=True)
    _write_json(_state_path(), state)
    return get_update_status()


def get_update_status() -> Dict[str, Any]:
    settings = get_update_settings()
    state = _read_json(_state_path())
    source = get_hermes_source_path()
    return {
        "settings": settings,
        "installed": (source / ".git").exists(),
        "local_revision": state.get("local_revision") or (_revision("HEAD") if (source / ".git").exists() else None),
        "remote_revision": state.get("remote_revision"),
        "update_available": bool(state.get("update_available")),
        "updating": bool(state.get("updating")),
        "restart_required": bool(state.get("restart_required")),
        "last_checked_at": state.get("last_checked_at"),
        "last_updated_at": state.get("last_updated_at"),
        "last_error": state.get("last_error") or state.get("error"),
        "preserved_home_path": str(get_hermes_home_path()),
    }


class HermesUpdateScheduler:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if not self._task:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run(self) -> None:
        while True:
            settings = get_update_settings()
            if settings["enabled"]:
                status = get_update_status()
                last = status.get("last_checked_at")
                due = True
                if last:
                    try:
                        due = datetime.now(timezone.utc) >= datetime.fromisoformat(last) + timedelta(hours=settings["interval_hours"])
                    except ValueError:
                        pass
                if due:
                    try:
                        checked = await asyncio.to_thread(check_for_updates)
                        if checked["update_available"]:
                            # Stage immutable files off-loop; existing sessions keep their generation.
                            await asyncio.to_thread(apply_update)
                            from .hermes_agent import reset_hermes_agent
                            await reset_hermes_agent()
                    except Exception as exc:
                        logger.warning("Scheduled Hermes update failed: %s", exc)
            await asyncio.sleep(900)


_scheduler = HermesUpdateScheduler()


async def start_hermes_update_scheduler() -> None:
    await _scheduler.start()


async def stop_hermes_update_scheduler() -> None:
    await _scheduler.stop()
