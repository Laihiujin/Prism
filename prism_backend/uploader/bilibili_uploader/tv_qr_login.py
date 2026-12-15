"""Non-interactive Bilibili QR login via the TV passport API (the flow biliup-rs uses for `login`).

`biliup login` is an interactive terminal menu and cannot run from the backend. This module calls the
same passport-tv-login endpoints directly: request an auth_code + QR URL, then poll until the user
confirms on the phone. The confirmed payload already has biliup's cookie-file shape
(cookie_info / token_info / sso / platform), so `biliup -u <file> upload` and token renewal keep working.
"""
from __future__ import annotations

import base64
import hashlib
import io
import time
import urllib.parse
from typing import Any, Dict, Tuple

# Public TV-client credentials shipped in biliup-rs (crates/biliup/src/client.rs).
# 2026-11-11 实测：4409e2ce8ffd12b8 可用；旧值 4409e2ce8ffefe0e 被 passport 以 -404 拒绝。
APPKEY = "4409e2ce8ffd12b8"
APPSEC = "59b43e04ad6965f34319062b478f83dd"
AUTH_CODE_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code"
POLL_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll"

# passport-tv-login poll codes
_STATUS_BY_CODE = {0: "confirmed", 86039: "waiting", 86090: "scanned", 86038: "expired"}


def sign(params: Dict[str, Any]) -> Dict[str, str]:
    """Return params plus appkey/ts and the md5 `sign` the TV API requires."""
    signed = {k: str(v) for k, v in params.items()}
    signed.setdefault("appkey", APPKEY)
    signed.setdefault("ts", str(int(time.time())))
    query = urllib.parse.urlencode(sorted(signed.items()))
    signed["sign"] = hashlib.md5((query + APPSEC).encode()).hexdigest()
    return signed


def qr_data_url(url: str) -> str:
    import qrcode

    image = qrcode.make(url)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


async def request_auth_code(client) -> Tuple[str, str]:
    """POST auth_code → (qr_url, auth_code)."""
    # passport 风控对无 UA 的 httpx 请求直接 412（2026-11-11 实测），必须带浏览器 UA。
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 PrismLogin/1.0"}
    response = await client.post(AUTH_CODE_URL, data=sign({"local_id": 0}), headers=headers)
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"B站二维码申请失败: {payload.get('code')} {payload.get('message')}")
    data = payload.get("data") or {}
    return data["url"], data["auth_code"]


async def poll(client, auth_code: str) -> Tuple[str, Dict[str, Any], str]:
    """POST poll → (status, biliup-shaped login data when confirmed, message)."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 PrismLogin/1.0"}
    response = await client.post(POLL_URL, data=sign({"auth_code": auth_code, "local_id": 0}), headers=headers)
    response.raise_for_status()
    payload = response.json()
    code = payload.get("code")
    status = _STATUS_BY_CODE.get(code, "failed")
    data = payload.get("data") or {} if status == "confirmed" else {}
    return status, data, str(payload.get("message") or "")


def to_biliup_cookie_file(data: Dict[str, Any]) -> Dict[str, Any]:
    """Keep exactly the keys biliup writes for `login` (LoginInfo), dropping nothing it needs."""
    token_info = dict(data.get("token_info") or {})
    for key in ("mid", "access_token", "refresh_token", "expires_in"):
        if key not in token_info and data.get(key) is not None:
            token_info[key] = data[key]
    result = {"cookie_info": data.get("cookie_info") or {"cookies": []}, "token_info": token_info}
    for key in ("sso", "platform"):
        if key in data:
            result[key] = data[key]
    return result
