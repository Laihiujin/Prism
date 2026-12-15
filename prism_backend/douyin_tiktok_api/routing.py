"""Endpoint-scoped V5 canary with contract-preserving, read-only V4 fallback."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse

# Phase one only. Login, publishing, cookies, pagination and downloads stay V4.
APIS = {
    "douyin.video_detail": ("/api/douyin/web/fetch_one_video", "aweme_id", "douyin"),
    "tiktok.video_detail": ("/api/tiktok/web/fetch_one_video", "itemId", "tiktok"),
    "bilibili.video_detail": ("/api/bilibili/web/fetch_one_video", "bv_id", "bilibili"),
}
DEFAULT_MODES = {name: "auto" if name == "douyin.video_detail" else "v4" for name in APIS}
MODES = {"auto", "v4", "v5"}
_LOCK = threading.RLock()


def policy_path() -> Path:
    return Path(os.environ.get("PRISM_DTK_ROUTING_FILE", Path(__file__).resolve().parents[2] / "config/douyin_tiktok_routing.json"))


def read_modes() -> dict[str, str]:
    path = policy_path()
    if not path.exists():
        return dict(DEFAULT_MODES)
    try:
        body = json.loads(path.read_text(encoding="utf8"))
        modes = body["apis"]
        if body.get("schema_version") != 1 or not isinstance(modes, dict):
            raise ValueError("Invalid routing policy")
        if set(modes) != set(APIS) or any(mode not in MODES for mode in modes.values()):
            raise ValueError("Invalid API or mode")
        return dict(modes)
    except (OSError, ValueError, TypeError, KeyError):
        # A malformed rollout file must not accidentally enable V5 everywhere.
        return dict.fromkeys(APIS, "v4")


def routing_status() -> dict:
    configured = bool(os.environ.get("PRISM_DTK_V5_API_KEY", "").strip())
    return {"success": True, "data": {
        "v5_configured": configured,
        "apis": {name: {"mode": mode, "preferred": "v5" if configured and mode != "v4" else "v4"} for name, mode in read_modes().items()},
        "phase": "video-detail-only",
        "fallback": "auto: transient/read-contract failures only; auth and input errors are surfaced",
        "runtime": "V5 must be deployed separately; configuration does not prove readiness",
    }}


def set_api_mode(api: str, mode: str) -> dict:
    if api not in APIS or mode not in MODES:
        raise ValueError("Unknown API or mode; expected a supported API and auto/v4/v5")
    path = policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Portable cross-process writer lock; readers see one complete atomic file.
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + 3
    with _LOCK:
        while True:
            try:
                lock.mkdir()
                break
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise ValueError("Routing policy is busy; retry") from None
                time.sleep(0.02)
        temporary = None
        try:
            modes = read_modes()
            modes[api] = mode
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"schema_version": 1, "apis": modes}, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            lock.rmdir()
    return routing_status()


class V5Failure(Exception):
    def __init__(self, reason: str, status: int = 503, transient: bool = True):
        self.reason, self.status, self.transient = reason, status, transient
        super().__init__(reason)


def legacy_payload(platform: str, body: dict, content_id: str) -> dict:
    """V5 include_raw is the platform object, not its V4 response envelope."""
    if not isinstance(body, dict) or body.get("success") is not True or body.get("error") is not None:
        raise V5Failure("invalid_envelope")
    data = body.get("data")
    raw = data.get("raw") if isinstance(data, dict) else None
    if not isinstance(raw, dict) or str(data.get("content_id")) != content_id or data.get("platform") != platform:
        raise V5Failure("invalid_contract")
    key = {"douyin": "aweme_id", "tiktok": "id", "bilibili": "bvid"}[platform]
    if str(raw.get(key)) != content_id:
        raise V5Failure("content_mismatch")
    if platform == "douyin":
        return {"status_code": 0, "aweme_detail": raw}
    if platform == "tiktok":
        return {"statusCode": 0, "itemInfo": {"itemStruct": raw}}
    return {"code": 0, "message": "0", "ttl": 1, "data": raw}


class VersionGateway:
    """ASGI wrapper: mapped GET reads may try V5; everything else stays V4.

    V4 is called at most once, with the original scope/body/query. Transient
    failures cool down only this API for 30 seconds in this worker process.
    No mutation, identity-bound request or authentication failure is retried.
    """
    def __init__(self, v4, *, transport=None, clock=time.monotonic):
        self.v4, self.transport, self.clock = v4, transport, clock
        self.cooldowns = {}

    async def fetch_v5(self, platform: str, content_id: str) -> dict:
        key = os.environ.get("PRISM_DTK_V5_API_KEY", "").strip()
        if not key:
            raise V5Failure("not_configured")
        base = os.environ.get("PRISM_DTK_V5_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
        parsed = urlsplit(base)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
            raise V5Failure("invalid_configuration", transient=False)
        try:
            async with httpx.AsyncClient(base_url=base, headers={"X-API-Key": key}, timeout=4.0, follow_redirects=False, trust_env=False, transport=self.transport) as client:
                response = await client.get(f"/api/v1/{platform}/video", params={"aweme_id": content_id, "include_raw": "true", "wait": 3})
            if response.status_code == 202:
                # The queued read may complete later; never replay a mutation.
                raise V5Failure("pending")
            if response.status_code == 429 or response.status_code >= 500:
                raise V5Failure("upstream_unavailable")
            if response.status_code != 200:
                raise V5Failure("v5_request_rejected", status=response.status_code if 400 <= response.status_code < 500 else 502, transient=False)
            return legacy_payload(platform, response.json(), content_id)
        except httpx.RequestError:
            raise V5Failure("transport_failure") from None
        except ValueError:
            raise V5Failure("invalid_json") from None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.v4(scope, receive, send)
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root):]
        selected = next(((name, query, platform) for name, (route, query, platform) in APIS.items() if route == path), None)
        reason = None
        if selected and scope.get("method") == "GET":
            name, parameter, platform = selected
            query = parse_qs(scope.get("query_string", b"").decode("latin1"), keep_blank_values=True)
            # Do not drop identity, account, pagination, duplicates or unknown options.
            eligible = set(query) == {parameter} and len(query[parameter]) == 1
            content_id = query[parameter][0] if eligible else ""
            eligible = eligible and (content_id.isascii() and content_id.isdigit() if platform != "bilibili" else content_id.startswith("BV") and content_id.isalnum())
            mode = read_modes()[name]
            if eligible and mode != "v4":
                if mode == "auto" and self.cooldowns.get(name, 0) > self.clock():
                    reason = "cooldown"
                else:
                    try:
                        data = await self.fetch_v5(platform, content_id)
                    except V5Failure as failure:
                        if mode == "auto" and failure.transient:
                            reason = failure.reason
                            if reason != "not_configured":
                                self.cooldowns[name] = self.clock() + 30
                        else:
                            response = JSONResponse({"code": failure.status, "message": failure.reason, "router": Request(scope).url.path}, status_code=failure.status, headers={"X-Prism-DTK-Version": "v5"})
                            return await response(scope, receive, send)
                    else:
                        self.cooldowns.pop(name, None)
                        response = JSONResponse({"code": 200, "router": Request(scope).url.path, "data": data}, headers={"X-Prism-DTK-Version": "v5"})
                        return await response(scope, receive, send)
        async def send_v4(message):
            if message["type"] == "http.response.start":
                message = dict(message)
                message["headers"] = [(k, v) for k, v in message.get("headers", []) if k.lower() not in (b"x-prism-dtk-version", b"x-prism-dtk-fallback")]
                message["headers"].append((b"x-prism-dtk-version", b"v4"))
                if reason:
                    message["headers"].append((b"x-prism-dtk-fallback", reason.encode("ascii")))
            await send(message)
        return await self.v4(scope, receive, send_v4)
