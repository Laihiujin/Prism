"""登录浏览器「有头 / 无头」的决策。

登录是「人拿手机扫码、或人点按钮」的场景，窗口必须出现在用户能看见的地方。

- 本地桌面版：有物理显示器，按桌面设置选择有头或无头。
- Docker 版：容器没有物理显示器，但桌面容器把 Xvfb 跑在 ``:99`` 并用 x11vnc
  转成 noVNC；worker / backend 挂同一块 ``/tmp/.X11-unix``，DISPLAY 也是 ``:99``。
  只有真正在 ``:99`` 上开窗，用户在 VNC 里才能看到登录页并点击；无头浏览器把
  画面留在自己的离屏缓冲里，X 屏幕上没有窗口，VNC 里就是一片空白。

**实测结论（容器 / Xvfb :99, 2026-11-22）**：有头窗口确实出现在共享屏上，VNC 里
看得到「抖音创作者中心」窗口；但同一台 Xvfb 下页面渲染不出二维码（34s 后仍无
``img``），无头只要 ~2.6s。改成优先在共享屏开窗后，仍需要逐平台验证官方页面渲染；开窗成功不等于能取码。

默认策略：
- 共享 X 屏可用时，浏览器登录默认有头，登录窗口直接出现在 VNC；
- ``PRISM_LOGIN_HEADLESS`` 保留为显式运维覆盖；没有共享桌面时保留无头。
- ``PRISM_SHARED_DISPLAY=0`` 让 ``shared_display_available()`` 恒为假（排查用）。
"""
from __future__ import annotations

import os
import socket
import sys

# 这些平台的登录页在无头模式下会被风控拦（小红书 300012 直接跳 error）或用户必须
# 在画面里点（抖音短信验证、视频号扫码）。其余平台（B 站 TV 走 HTTP）不受影响。
HEADED_LOGIN_PLATFORMS = frozenset(
    {"douyin", "xiaohongshu", "channels", "tencent", "kuaishou", "weibo", "bilibili"}
)

_TRUTHY = {"1", "true", "yes", "on", "y"}
_FALSY = {"0", "false", "no", "off", "n"}


def _display_number(display: str) -> int | None:
    """``':99'`` / ``':99.0'`` / ``'unix:99'`` → 99；解析不出返回 None。"""
    raw = (display or "").strip()
    if not raw:
        return None
    if raw.startswith("unix:"):
        raw = raw[len("unix:"):]
    if not raw.startswith(":"):
        return None
    head = raw[1:].split(".", 1)[0]
    try:
        return int(head)
    except ValueError:
        return None


def shared_display_available(display: str | None = None) -> bool:
    """``DISPLAY`` 指向的 X server 是否真的活着（不能只看环境变量）。

    容器里 DISPLAY 常常是配好的但 Xvfb 没起（早期入口、崩溃重启），那种情况下
    强制有头会让浏览器直接启动失败，所以要能连上 X socket 才算可用。
    """
    if os.name == "nt":
        return False
    override = str(os.getenv("PRISM_SHARED_DISPLAY", "")).strip().lower()
    if override in _FALSY:
        return False

    target = display if display is not None else os.getenv("DISPLAY", "")
    number = _display_number(target)
    if number is None:
        return False

    sock_path = f"/tmp/.X11-unix/X{number}"
    if not os.path.exists(sock_path):
        return False
    if override in _TRUTHY:
        return True

    # 抽象套接字（Linux）与文件套接字都试一次：连得上才算活。
    for conn in (
        lambda: _connect_abstract(f"\0/tmp/.X11-unix/X{number}"),
        lambda: _connect_file(sock_path),
    ):
        try:
            if conn():
                return True
        except OSError:
            continue
    return False


def _connect_abstract(address: str) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(address)
        return True
    finally:
        s.close()


def _connect_file(path: str) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(path)
        return True
    finally:
        s.close()


def resolve_login_headless(platform: str, env_headless: bool) -> bool:
    """登录时该不该用无头浏览器。

    ``True`` = 无头；``False`` = 有头（窗口落在共享 X 屏上，VNC 里可见）。
    """
    override = str(os.getenv("PRISM_LOGIN_HEADLESS", "")).strip().lower()
    if override in _TRUTHY:
        return True
    if override in _FALSY:
        return False
    if sys.platform == "darwin" or os.name == "nt":
        # 本地桌面版由用户自己在屏幕上操作，沿用环境值即可。
        return bool(env_headless)
    return not shared_display_available()