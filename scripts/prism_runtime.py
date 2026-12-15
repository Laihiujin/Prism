#!/usr/bin/env python3
"""Select and publish the endpoint shared by every Prism process."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_FILE = ROOT / "runtime-data" / "runtime.json"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_BACKEND_PORT = 7000


def port_available(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        # SO_REUSEADDR on Windows can report an already-listening port as free.
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def read_state() -> dict:
    try:
        state = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def publish_state(state: dict) -> dict:
    RUNTIME_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Distinct temporary files prevent concurrent prepare calls corrupting state.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=RUNTIME_FILE.parent,
                            prefix="runtime-", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(state, stream, indent=2)
        stream.write("\n")
    try:
        # Windows may briefly deny replacing a destination another writer is
        # renaming/reading. Retry only that sharing/access error, boundedly.
        for attempt in range(20):
            try:
                temporary.replace(RUNTIME_FILE)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.025)
    finally:
        temporary.unlink(missing_ok=True)
    return state


def is_prism_backend(url: str) -> bool:
    """A generic /health (e.g. the worker) is NOT a Prism API identity."""
    try:
        # Probe localhost directly, never through HTTP_PROXY/system proxy settings.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def read_json(path: str):
            with opener.open(url.rstrip("/") + path, timeout=2) as response:
                if response.status != 200:
                    return {}
                return json.loads(response.read(4 * 1024 * 1024))
        health = read_json("/health")
        if not isinstance(health, dict) or health.get("status") != "healthy":
            return False
        schema = read_json("/api/openapi.json")
        return (isinstance(schema, dict) and schema.get("info", {}).get("title") == "Prism"
                and all(path in schema.get("paths", {})
                        for path in ("/health", "/api/v1/ping")))
    except (OSError, HTTPException, ValueError, TypeError, AttributeError):
        return False


def discover_backend(host: str, extra_urls=()) -> dict | None:
    """Reuse exactly one healthy Prism; fail closed if multiple instances exist."""
    if host not in LOCAL_HOSTS:
        return None
    host = "127.0.0.1" if host == "localhost" else host
    authority = f"[{host}]" if ":" in host else host
    ports = set(range(7000, 7100)) | {9200}
    for url in extra_urls:
        try:
            parsed = urlsplit(url)
            if parsed.hostname in LOCAL_HOSTS and parsed.port:
                ports.add(parsed.port)
        except (ValueError, TypeError):
            pass
    def probe(port: int):
        try:
            with socket.create_connection((host, port), timeout=0.15):
                pass
        except OSError:
            return None
        url = f"http://{authority}:{port}"
        return url if is_prism_backend(url) else None
    with ThreadPoolExecutor(max_workers=16) as pool:
        found = [url for url in pool.map(probe, sorted(ports)) if url]
    if len(found) > 1:
        raise RuntimeError("Multiple healthy Prism backends; refusing to choose: " + ", ".join(found))
    if not found:
        return None
    return {"backend_host": host, "backend_port": urlsplit(found[0]).port,
            "backend_url": found[0], "source": "discovered"}


def configured_endpoint() -> dict:
    """Configuration, never a free-port scan, defines the public API address."""
    host = os.getenv("PRISM_BACKEND_HOST", "127.0.0.1").strip() or "127.0.0.1"
    explicit_url = os.getenv("PRISM_BACKEND_URL", "").strip().rstrip("/")
    explicit_port = (os.getenv("PRISM_BACKEND_PORT") or os.getenv("BACKEND_PORT") or "").strip()
    if explicit_url:
        parsed = urlsplit(explicit_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("PRISM_BACKEND_URL must be an absolute http(s) URL")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        host = parsed.hostname or host
        url = explicit_url
        source = "PRISM_BACKEND_URL"
    elif explicit_port:
        port = int(explicit_port)
        if not 1 <= port <= 65535:
            raise ValueError("PRISM_BACKEND_PORT must be between 1 and 65535")
        authority = f"[{host}]" if ":" in host else host
        url = f"http://{authority}:{port}"
        source = "PRISM_BACKEND_PORT"
    else:
        port = DEFAULT_BACKEND_PORT
        authority = f"[{host}]" if ":" in host else host
        url = f"http://{authority}:{port}"
        source = "configured"
    return {"backend_host": host, "backend_port": port, "backend_url": url, "source": source}


def select_endpoint(require_running: bool = False) -> dict:
    state = configured_endpoint()
    host, port, url = state["backend_host"], state["backend_port"], state["backend_url"]

    # Discovery verifies uniqueness/identity; it must NEVER silently move the API.
    running = discover_backend(host, [url, read_state().get("backend_url", "")])
    if running:
        if running["backend_port"] != port:
            raise RuntimeError(
                f"Prism backend is running at {running['backend_url']}, but the configured endpoint is {url}. "
                "Migrate/restart the owned backend on the configured port; automatic port drift is disabled."
            )
        return publish_state(running)
    if require_running:
        raise RuntimeError("No healthy Prism backend found; runtime state left unchanged")
    if host in LOCAL_HOSTS and not port_available(host, port):
        raise RuntimeError(f"Configured backend port is occupied by a non-healthy/non-Prism service: {url}; refusing to select another port")
    return publish_state(state)


def wait_for_health(url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if is_prism_backend(url):
                return
        except Exception as exc:
            last_error = exc
        time.sleep(0.5)
    raise RuntimeError(f"Backend health check timed out: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "discover", "health", "env"))
    parser.add_argument("--timeout", type=float, default=45)
    args = parser.parse_args()
    if args.command in {"prepare", "discover"}:
        state = select_endpoint(require_running=args.command == "discover")
    elif args.command == "env":
        state = select_endpoint()
    else:
        # During cold startup /health may not be ready yet. Wait on the fixed
        # endpoint, rather than immediately failing discovery or changing ports.
        state = configured_endpoint()
    if args.command == "health":
        wait_for_health(state["backend_url"], args.timeout)
    elif args.command == "env":
        print(f"PRISM_BACKEND_HOST={state['backend_host']}")
        print(f"PRISM_BACKEND_PORT={state['backend_port']}")
        print(f"PRISM_BACKEND_URL={state['backend_url']}")
        print(f"NEXT_PUBLIC_BACKEND_URL={state['backend_url']}")
    else:
        print(json.dumps(state))
    return 0


if __name__ == "__main__":
    sys.exit(main())
