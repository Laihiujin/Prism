"""Resolve credentials only from the selected Douyin account; never shared YAML."""
from pathlib import Path
from urllib.parse import urlsplit
import time

_SESSION_NAMES = {"sessionid", "sessionid_ss", "sid_tt", "sid_guard"}
_COOKIE_FIELDS = {"name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite"}


def _douyin_domain(domain):
    domain = str(domain or "").lower().lstrip(".")
    return domain == "douyin.com" or domain.endswith(".douyin.com")


def normalize_douyin_storage_state(payload):
    """Strip account metadata and expired/unrelated cookies before browser loading."""
    if isinstance(payload, list):
        source, origins = payload, []
    elif isinstance(payload, dict):
        nested = payload.get("cookie_info") or {}
        source = payload.get("cookies") or nested.get("cookies") or []
        origins = payload.get("origins") or []
    else:
        source, origins = [], []
    cookies = []
    for raw in source:
        if not isinstance(raw, dict) or not _douyin_domain(raw.get("domain")):
            continue
        if not raw.get("name") or raw.get("value") is None:
            continue
        expires = raw.get("expires", -1)
        try:
            expires = float(expires)
        except (TypeError, ValueError):
            continue
        if expires != -1 and expires <= time.time():
            continue
        cookie = {key: value for key, value in raw.items() if key in _COOKIE_FIELDS}
        cookie.update(name=str(raw["name"]), value=str(raw["value"]),
                      path=raw.get("path") or "/", expires=expires,
                      httpOnly=bool(raw.get("httpOnly", False)), secure=bool(raw.get("secure", True)),
                      sameSite=raw.get("sameSite") or "Lax")
        if cookie.get("sameSite") not in ("Strict", "Lax", "None"):
            cookie["sameSite"] = "Lax"
        cookies.append(cookie)
    safe_origins = [origin for origin in origins if isinstance(origin, dict)
                    and _douyin_domain(urlsplit(str(origin.get("origin") or "")).hostname)]
    return {"cookies": cookies, "origins": safe_origins}


def load_douyin_account_session(manager, account):
    """Deterministic own-account references only; no directory scans or global cookie."""
    if account.get("platform") != "douyin" or not account.get("account_id"):
        raise ValueError("请选择要采集的抖音账号")
    references = [account.get("cookie_file") or account.get("cookieFile")]
    user_id, account_id = account.get("user_id"), account["account_id"]
    if user_id:
        references.append(manager._build_cookie_filename("douyin", str(user_id)))
    references.extend([f"douyin_{account_id}.json", f"{account_id}.json"])
    payload = None
    for reference in dict.fromkeys(ref for ref in references if ref):
        path = Path(manager._resolve_cookie_path(str(reference)))
        if path.is_file():
            payload = manager._read_cookie_file(str(path))
            if payload:
                break
    state = normalize_douyin_storage_state(payload)
    if not any(cookie["name"] in _SESSION_NAMES and cookie["value"] for cookie in state["cookies"]):
        raise ValueError("该抖音账号未保存有效登录 Cookie，请在账号管理中重新登录；不会使用其他账号 Cookie")
    info = (payload.get("user_info") or {}) if isinstance(payload, dict) else {}
    saved_user_id = info.get("user_id")
    if saved_user_id and user_id and str(saved_user_id) != str(user_id):
        raise ValueError("该账号的 Cookie 身份不匹配，请重新登录该账号；不会使用其他账号 Cookie")
    header = "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in state["cookies"])
    data = dict(payload) if isinstance(payload, dict) else {}
    data.update(state)
    return data, header, state
