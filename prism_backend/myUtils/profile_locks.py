"""清理浏览器持久化 profile 里「可证明已失效」的单例锁。

背景（2026-11 实测）：Chrome 的 ``SingletonLock`` 是指向 ``<hostname>-<pid>`` 的
符号链接。启动时它会比对锁里的 hostname：

- hostname 相同、pid 存活 → 确实有别的实例在用，**必须**拒绝启动；
- hostname 相同、pid 已消失 → 上次异常退出的残留，Chrome 自己会回收并继续；
- hostname 不同 → Chrome 认定「另一台电脑上的进程占用」，直接拒绝启动。

Docker Compose 每重建一次容器就换一个 hostname（``b1aa261d7bb6`` →
``d1d1c124d9cb``），持久卷上的 profile 锁因此永远被当成「另一台电脑」，
容器里再也打不开该账号的创作者中心；容器内又没有 zenity/kdialog/xmessage，
连 Chrome 的提示对话框都弹不出来，前端只拿到
``launch_persistent_context: Target page, context or browser has been closed``。

所以启动持久化上下文之前先清掉这类死锁。判断只依据 ``SingletonLock``：
``SingletonCookie`` / ``SingletonSocket`` 是它的伴生文件，本身不带 hostname，
只有在锁被判定失效时才跟着一起删。

hostname 是本机、pid 也还活着时一律不动，把「真的开着」留给调用方报错，
这样不会出现两个进程同时写同一份 cookie。
"""
from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Optional

from loguru import logger

_SINGLETON_LOCK = "SingletonLock"
_SINGLETON_COMPANIONS = ("SingletonCookie", "SingletonSocket")
# Firefox 在 Linux 用 ``lock`` 符号链接（``<ip>:+<pid>``）；``.parentlock`` 是空文件，
# Firefox 自己能回收，不在这里处理。
_FIREFOX_LOCK = "lock"


def _local_hostname() -> str:
    try:
        return socket.gethostname().strip()
    except OSError:  # pragma: no cover - 极端环境
        return ""


def _pid_alive(pid: int) -> bool:
    """本机 pid 是否还在。只看 /proc/{pid}，不调用 kill(0)，避免误伤别的用户进程。"""
    if pid <= 0:
        return False
    return Path(f"/proc/{pid}").exists()


def _profile_in_use_by_local_process(directory: Path) -> Optional[int]:
    """本容器里是否有活进程正用这个 profile 目录（cmdline 里带该路径）。"""
    needle = str(directory).encode()
    try:
        entries = os.listdir("/proc")
    except OSError:  # pragma: no cover
        return None
    own = os.getpid()
    for entry in entries:
        if not entry.isdigit() or int(entry) == own:
            continue
        try:
            raw = Path("/proc", entry, "cmdline").read_bytes()
        except OSError:
            continue
        if needle in raw:
            return int(entry)
    return None


def _chromium_lock_stale_reason(target: str, local_host: str,
                                directory: Path) -> Optional[str]:
    """``<hostname>-<pid>`` 形式的锁是否已失效；仍在用返回 None。"""
    raw = (target or "").strip()
    if not raw:
        return "empty"
    # hostname 自身可能含 "-"，所以从右侧切出 pid。
    host, _, pid_text = raw.rpartition("-")
    if not host:
        return "malformed"
    try:
        pid = int(pid_text)
    except ValueError:
        return "malformed"

    if host == local_host:
        return None if _pid_alive(pid) else f"dead-pid:{pid}"
    # hostname 不是本机：可能是重建前那代容器。先确认本容器里没人真在用。
    if _profile_in_use_by_local_process(directory) is not None:
        return None
    return f"other-host:{host}"


def _firefox_lock_stale(target: str) -> bool:
    """Firefox ``lock`` 目标形如 ``<ip>:+<pid>`` 或 ``<ip>:<pid>``。"""
    pid_text = (target or "").strip().rsplit("+", 1)[-1].rsplit(":", 1)[-1]
    try:
        return not _pid_alive(int(pid_text))
    except ValueError:
        return True


def _remove(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning(f"[ProfileLock] 无法删除陈旧锁 {path}: {exc}")
        return False


def clear_stale_singleton_locks(
    user_data_dir: str | os.PathLike[str] | None,
) -> list[str]:
    """删除该 profile 目录里可证明失效的 Chromium / Firefox 单例锁。

    返回 ``["SingletonLock:other-host:b1aa261d7bb6", ...]`` 形式的清理记录；
    空列表表示没有可清理的锁，或锁仍有活主人（此时调用方应继续报「窗口已打开」）。

    仅 POSIX 生效：Windows 上 Chrome 不使用这套符号链接锁，函数直接返回空列表。
    """
    if os.name != "posix" or not user_data_dir:
        return []
    directory = Path(str(user_data_dir))
    if not directory.is_dir():
        return []

    local = _local_hostname()
    removed: list[str] = []

    lock = directory / _SINGLETON_LOCK
    if lock.is_symlink():
        try:
            target = os.readlink(lock)
        except OSError:
            target = ""
        reason = _chromium_lock_stale_reason(target, local, directory)
        if reason is not None and _remove(lock):
            removed.append(f"{_SINGLETON_LOCK}:{reason}")
            # 伴生文件只有在锁失效时才没有意义。
            for name in _SINGLETON_COMPANIONS:
                if _remove(directory / name):
                    removed.append(name)

    firefox_lock = directory / _FIREFOX_LOCK
    if firefox_lock.is_symlink():
        try:
            target = os.readlink(firefox_lock)
        except OSError:
            target = ""
        if _firefox_lock_stale(target) and _remove(firefox_lock):
            removed.append(f"{_FIREFOX_LOCK}:dead-pid")

    if removed:
        logger.warning(
            f"[ProfileLock] 清理陈旧浏览器锁 {directory} -> {', '.join(removed)}"
            "（容器重建后 hostname 变了，Chrome 会误判为另一台电脑占用）"
        )
    return removed


__all__ = ["clear_stale_singleton_locks"]