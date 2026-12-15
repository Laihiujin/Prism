"""Read-only, authenticated identity handshake with an independent Hermes Desktop.

Uses the official host-rendezvous v1 desktop-serve record and
/api/host/identity + /api/health. It never starts, attaches to, or retires a
Hermes runtime, and never reads/copies model credentials or session databases.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from .hermes_config import (get_hermes_gateway_lock_path, get_hermes_home_path,
                            get_hermes_python_path, get_hermes_source_path)

_clients: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_descriptor_io = ThreadPoolExecutor(max_workers=16, thread_name_prefix="hermes-peer-descriptor")


def _client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        # A dedicated handshake-only pool; publishing/agent task capacities are
        # unaffected. One lazy client per event loop avoids CA/transport setup
        # for every burst request, without a serial lock around network I/O.
        client = httpx.AsyncClient(timeout=1.5, trust_env=False, verify=False,
            follow_redirects=False, limits=httpx.Limits(max_connections=128,
                                                       max_keepalive_connections=64))
        _clients[loop] = client
    return client


async def close_desktop_handshake_client() -> None:
    client = _clients.pop(asyncio.get_running_loop(), None)
    if client is not None:
        await client.aclose()


def desktop_state_dir() -> Path:
    override = os.getenv("PRISM_HERMES_DESKTOP_LOCK_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    # Deliberately do NOT inherit HERMES_GATEWAY_LOCK_DIR: that belongs to
    # Prism's private singleton namespace, not the desktop peer's namespace.
    state = os.getenv("XDG_STATE_HOME", "")
    base = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local" / "state"
    return base / "hermes" / "gateway-locks"


def _read_peer() -> tuple[dict[str, Any], str]:
    directory = desktop_state_dir()
    if directory.resolve() == get_hermes_gateway_lock_path().resolve():
        raise ValueError("shared_runtime_namespace")
    record_path = directory / "host-desktop-serve.json"
    token_path = directory / "host-desktop-serve.token"
    if os.name != "nt":
        uid = os.getuid()
        for item in (directory, record_path, token_path):
            stat = item.stat()
            if stat.st_uid != uid or stat.st_mode & 0o022:
                raise ValueError("untrusted_desktop_descriptor")
    record = json.loads(record_path.read_text(encoding="utf-8-sig"))
    if (not isinstance(record, dict) or record.get("role") != "desktop-serve" or
            record.get("protocolVersion") != 1 or record.get("host") not in {"127.0.0.1", "::1"} or
            type(record.get("port")) is not int or not 1 <= record["port"] <= 65535 or
            type(record.get("pid")) is not int or record["pid"] <= 0):
        raise ValueError("invalid_desktop_descriptor")
    # This per-process rendezvous token is only used in memory, never persisted,
    # returned, logged, or merged with Prism's HERMES_HOME/config/model accounts.
    token = token_path.read_text(encoding="utf-8-sig").strip()
    if not token or hashlib.sha256(token.encode()).hexdigest()[:16] != record.get("tokenFingerprint"):
        raise ValueError("desktop_token_mismatch")
    return record, token


def _probe_parameters():
    record, token = _read_peer()
    # Resolving paths/reading the managed manifest may hit network storage on
    # Windows; none of that belongs on asyncio's event loop or business pool.
    embedded = {"source_path": str(get_hermes_source_path()),
        "python_path": str(get_hermes_python_path()), "home_path": str(get_hermes_home_path()),
        "gateway_lock_dir": str(get_hermes_gateway_lock_path())}
    return record, token, embedded


def _independent_home(peer_home: str, embedded: dict[str, Any]) -> bool:
    if not peer_home:
        return False
    peer = Path(peer_home).expanduser().resolve()
    for key in ("home_path", "source_path", "python_path"):
        candidate = Path(embedded[key]).expanduser().resolve()
        if candidate == peer or candidate.is_relative_to(peer):
            return False
    return True


async def handshake_desktop(timeout_seconds: float = 1.5) -> dict[str, Any]:
    """Cancellable, bounded and fully async on the network; never gates startup."""
    timeout_seconds = float(timeout_seconds)
    if not 0.1 <= timeout_seconds <= 5:
        raise ValueError("timeout_seconds must be between 0.1 and 5")
    result: dict[str, Any] = {"connected": False, "mode": "independent",
                              "protocol": "hermes-host-rendezvous-v1", "shared_runtime": False}
    try:
        async with asyncio.timeout(timeout_seconds):
            record, token, embedded = await asyncio.get_running_loop().run_in_executor(_descriptor_io, _probe_parameters)
            host = "[::1]" if record["host"] == "::1" else record["host"]
            origin = f"http://{host}:{record['port']}"
            # No redirects (token cannot leave loopback), proxies, retries,
            # global lock, or business task-pool slot. Only validated literal
            # loopback HTTP is dialed; TLS is not part of this local protocol.
            client = _client()
            probes = [asyncio.create_task(client.get(origin + "/api/host/identity",
                        headers={"X-Hermes-Session-Token": token}, timeout=timeout_seconds)),
                      asyncio.create_task(client.get(origin + "/api/health", timeout=timeout_seconds)),
                      asyncio.create_task(client.get(origin + "/api/status", timeout=timeout_seconds))]
            try:
                identity, health, peer_status = await asyncio.gather(
                    *probes,
                )
            except BaseException:
                for probe in probes:
                    probe.cancel()
                await asyncio.gather(*probes, return_exceptions=True)
                raise
            if identity.status_code != 200 or health.status_code != 200 or peer_status.status_code != 200:
                result["reason"] = "desktop_auth_or_health_rejected"
                return result
            who, status = identity.json(), health.json()
            if (not isinstance(who, dict) or not isinstance(status, dict) or
                    who.get("ok") is not True or who.get("protocolVersion") != 1 or
                    who.get("pid") != record["pid"] or who.get("role") != "desktop-serve" or
                    status.get("ok") is not True):
                result["reason"] = "desktop_identity_mismatch"
                return result
            peer = peer_status.json()
            peer_home = str(peer.get("hermes_home") or "") if isinstance(peer, dict) else ""
            independent = await asyncio.get_running_loop().run_in_executor(_descriptor_io, _independent_home, peer_home, embedded)
            if not independent:
                result["shared_runtime"] = True if peer_home else None
                result["reason"] = "desktop_runtime_shared_or_unverified"
                return result
            result.update({"connected": True, "desktop": {"endpoint": origin,
                "pid": record["pid"], "role": "desktop-serve", "version": status.get("version"),
                "commit": status.get("commit"), "home_path": peer_home}, "embedded": embedded})
    except FileNotFoundError:
        result["reason"] = "desktop_not_running"
    except (TimeoutError, httpx.TimeoutException):
        result["reason"] = "desktop_timeout"
    except ValueError:
        result["reason"] = "desktop_descriptor_or_identity_invalid"
    except (OSError, httpx.HTTPError):
        result["reason"] = "desktop_unavailable"
    return result
