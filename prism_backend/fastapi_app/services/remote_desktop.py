"""Remote desktop (VNC) settings for the Docker stack.

The password lives only in the private runtime mount shared with the desktop
container; the desktop supervisor watches that file and restarts only the VNC
transport when it changes.
"""
import ipaddress
import json
import os
import threading
from pathlib import Path
from urllib.parse import urlparse

_LOCK = threading.Lock()

DEFAULT_URL = "http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale"
PRIVATE_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_lan_host(hostname: str) -> bool:
    """本机回环或局域网私有地址：桌面只在这些地址上提供访问。"""
    if not hostname:
        return False
    if hostname in PRIVATE_HOSTS or hostname == "[::1]":
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return address.is_private


def settings_path() -> Path:
    return Path(os.getenv("PRISM_DESKTOP_SETTINGS_DIR", "/desktop-secrets")) / "settings.json"


def desktop_status() -> dict:
    enabled = os.getenv("PRISM_REMOTE_DESKTOP_ENABLED") == "1"
    config = {}
    if enabled:
        try:
            config = json.loads(settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {
        "enabled": enabled,
        "local_only": os.getenv("PRISM_REMOTE_DESKTOP_LOCAL_ONLY") == "1",
        "auth_enabled": bool(config.get("password")),
        # 内置电脑（Hermes bot 1-4）是否开放到局域网。端口绑定在容器创建时固定，
        # 这里只记录意愿与提示；真正的绑定来自 compose 的 PRISM_BOT_DESKTOP_BIND。
        "bot_lan_enabled": bool(config.get("bot_lan_enabled")),
        "url": os.getenv("PRISM_REMOTE_DESKTOP_PUBLIC_URL", DEFAULT_URL),
        "shared_desktop": True,
    }


def _write_settings(mutate) -> dict:
    """settings.json 的互斥读改写；桌面 supervisor 只看 password 字段，多出的键无害。"""
    if os.getenv("PRISM_REMOTE_DESKTOP_ENABLED") != "1":
        raise ValueError("当前环境未启用 Docker 远程桌面")
    path = settings_path()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                config = {}
        except (OSError, ValueError):
            config = {}
        mutate(config)
        staged = path.with_suffix(".new")
        staged.write_text(json.dumps(config), encoding="utf-8")
        staged.chmod(0o600)
        os.replace(staged, path)
    return desktop_status()


def set_bot_lan(enabled) -> dict:
    if os.getenv("PRISM_REMOTE_DESKTOP_ENABLED") != "1":
        raise ValueError("当前环境未启用 Docker 远程桌面")
    return _write_settings(lambda cfg: cfg.__setitem__("bot_lan_enabled", bool(enabled)))


def save_desktop_password(password) -> dict:
    if os.getenv("PRISM_REMOTE_DESKTOP_ENABLED") != "1":
        raise ValueError("当前环境未启用 Docker 远程桌面")
    url = urlparse(desktop_status()["url"])
    if not is_lan_host(url.hostname or ""):
        raise ValueError("桌面入口只允许绑定本机或局域网地址")
    if not isinstance(password, str) or (password and not 6 <= len(password) <= 8):
        raise ValueError("密码须为 6–8 位；留空则仅本机免密码")
    if any(ord(c) < 32 or ord(c) > 126 for c in password):
        raise ValueError("VNC 密码仅支持英文、数字和英文符号")
    settings_path().parent.mkdir(parents=True, exist_ok=True)
    # 读改写而不是整文件覆盖：这个文件还存 bot_lan_enabled，覆盖会把它抹掉。
    return _write_settings(lambda cfg: cfg.__setitem__("password", password))