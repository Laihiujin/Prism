#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重启后验收：Prism 内置 Firefox 能否被 Playwright 正常拉起。

背景（2026-11-12 实测）
------------------------
本机 Playwright Firefox 每次启动都以 ``exitCode=3221225477`` 立刻退出，WER 记录为
``EventType=BEX64``、故障模块 ``ucrtbase.dll``、异常码 ``0xC0000409``
（``__fastfail(FAST_FAIL_INVALID_ARG)``）。已排除的原因包括：组件损坏（官方重下比对
完全一致）、Firefox 版本（1509/1555 都崩）、安装/运行驱动错配、进程提权（构造
Medium IL 仍崩）、受限令牌、环境变量、MOTW / Smart App Control / ASR / WDAC /
AppLocker、gflags/pageheap，以及 fd 3/4 管道传递（实测有效）。

当时 ``sfc /verifyonly`` 报「有一个系统修复处于挂起状态，需要重新启动才能完成」，
同时存在 ``CBS\\RebootPending``、``WindowsUpdate\\Auto Update\\RebootRequired`` 与
待处理的文件改名操作——即系统 DLL（含 UCRT）处于「已暂存、未生效」的半完成状态。
因此本脚本的用途是：**先报告这些挂起状态，再实测一次 Firefox 启动**，作为重启后的验收。

用法
----
    .\\prismenv\\python.exe scripts\\maintenance\\verify_firefox_browser.py
    .\\prismenv\\python.exe scripts\\maintenance\\verify_firefox_browser.py --headful

退出码
------
    0 = Firefox 启动正常
    1 = Firefox 启动失败
    2 = 环境未就绪（缺浏览器组件 / 缺 playwright）
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "prism_backend"

# Windows 控制台常是 GBK：遇到无法编码的字符时降级为替代符，而不是抛
# UnicodeEncodeError 把验收脚本自己搞崩。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

FIREFOX_HINT = (
    "请在 设置 → 浏览器管理 中下载 Firefox 组件，或运行：\n"
    "    .\\prismenv\\python.exe -m playwright install firefox"
)


# ---------------------------------------------------------------------------
# 宿主机状态
# ---------------------------------------------------------------------------
def _host_state() -> dict:
    """读取与「系统修复/更新挂起」相关的宿主机状态（Windows 专用）。"""
    state: dict = {"platform": sys.platform}
    try:
        import winreg
    except ImportError:  # 非 Windows
        state["platform"] = sys.platform
        return state

    def key_exists(root, path: str) -> bool:
        try:
            with winreg.OpenKey(root, path):
                return True
        except OSError:
            return False

    def value(root, path: str, name: str):
        try:
            with winreg.OpenKey(root, path) as handle:
                return winreg.QueryValueEx(handle, name)[0]
        except OSError:
            return None

    cv = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    state["product"] = value(winreg.HKEY_LOCAL_MACHINE, cv, "ProductName")
    state["build"] = value(winreg.HKEY_LOCAL_MACHINE, cv, "CurrentBuild")
    state["ubr"] = value(winreg.HKEY_LOCAL_MACHINE, cv, "UBR")
    state["cbs_reboot_pending"] = key_exists(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
    )
    state["wu_reboot_required"] = key_exists(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
    )
    renames = value(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\Session Manager",
        "PendingFileRenameOperations",
    )
    state["pending_file_renames"] = len(renames or [])
    pending_xml = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "WinSxS" / "pending.xml"
    state["pending_xml"] = (
        f"{pending_xml.stat().st_size / 1024 / 1024:.1f} MB"
        if pending_xml.is_file()
        else None
    )
    return state


# ---------------------------------------------------------------------------
# 浏览器组件
# ---------------------------------------------------------------------------
def _firefox_executable() -> Path | None:
    sys.path.insert(0, str(BACKEND_DIR))
    try:
        from tools import project_browsers
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 无法导入 prism_backend.tools.project_browsers: {exc}")
        return None
    try:
        entry = project_browsers.default_executable("firefox")
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 解析 Firefox 组件失败: {exc}")
        return None
    return Path(entry["executablePath"]) if entry else None


# ---------------------------------------------------------------------------
# 实测启动
# ---------------------------------------------------------------------------
async def _launch_firefox(executable: Path, headless: bool) -> tuple[bool, str]:
    """Use Prism's per-launch Firefox options without mutating the environment."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return False, "MISSING_PLAYWRIGHT"

    sys.path.insert(0, str(BACKEND_DIR))
    from myUtils.launch_sandbox import with_firefox_sandbox

    try:
        async with async_playwright() as pw:
            options = with_firefox_sandbox({
                "executable_path": str(executable), "headless": headless, "timeout": 60000
            })
            browser = await pw.firefox.launch(**options)
            try:
                page = await browser.new_page()
                await page.goto("about:blank")
                return True, f"title={await page.title()!r}"
            finally:
                await browser.close()
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        low = text.lower()
        if "eperm" in low and "mkdtemp" in low:
            return False, "EPERM_MKDTEMP"
        for line in text.splitlines():
            if "exitcode" in line.lower():
                return False, line.strip()[:200]
        first = text.splitlines()[0] if text else "unknown error"
        return False, first[:200]


async def _launch_via_prism_path(headless: bool) -> tuple[bool, str]:
    """Test Prism's Firefox component independently of the platform preferences."""
    sys.path.insert(0, str(BACKEND_DIR))
    try:
        from myUtils.browser_context import launch_optional_browser
        from utils.automation_provider import async_playwright
    except Exception as exc:  # noqa: BLE001
        return False, f"import failed: {exc}"

    try:
        async with async_playwright() as pw:
            browser = await launch_optional_browser(pw, browser="firefox", headless=headless)
            page = await browser.new_page()
            await page.goto("about:blank")
            title = await page.title()
            await browser.close()
            return True, f"title={title!r}"
    except Exception as exc:  # noqa: BLE001
        for line in str(exc).splitlines():
            if "exitCode" in line or "诊断" in line:
                return False, line.strip()[:200]
        first = str(exc).splitlines()[0] if str(exc) else "unknown"
        return False, first[:200]


def _diagnose_failure(message: str) -> str:
    """打印失败原因，返回类别：missing / tmpdir / crash / other。"""
    if message == "MISSING_PLAYWRIGHT":
        print("  原因：当前解释器没有 playwright。请用 prismenv 运行本脚本。")
        return "missing"
    if message == "EPERM_MKDTEMP":
        print("  原因：无法在 %TEMP% 下创建临时目录（受限令牌/权限问题）。")
        print("  处理：用普通用户会话运行，或把 TEMP 指向可写目录后重试。")
        return "tmpdir"
    if "3221225477" in message or "3221226505" in message or "0xc0000409" in message.lower():
        print("  原因：进程启动即崩溃（0xC0000005 / 0xC0000409 FAST_FAIL_INVALID_ARG）。")
        print("  这正是「系统 DLL 处于暂存未生效状态」的典型表现。请确认：")
        print("    1) 已经重启 Windows；")
        print("    2) 重启后 CBS\\RebootPending 与 WU\\RebootRequired 都已消失；")
        print("    3) 仍失败则执行 DISM /Online /Cleanup-Image /RestoreHealth 后 SFC /scannow。")
        return "crash"
    return "other"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="重启后验收：Prism 内置 Firefox 能否被 Playwright 正常拉起"
    )
    parser.add_argument("--headful", action="store_true", help="用有界面模式启动（默认无头）")
    args = parser.parse_args()

    print("=" * 68)
    print("Prism 内置 Firefox 启动验收")
    print("=" * 68)

    state = _host_state()
    if state.get("platform", "").startswith("win"):
        build = state.get("build")
        ubr = state.get("ubr")
        print(f"系统      : {state.get('product')}  Build {build}.{ubr}")
        flags = []
        if state.get("cbs_reboot_pending"):
            flags.append("CBS\\RebootPending")
        if state.get("wu_reboot_required"):
            flags.append("WU\\RebootRequired")
        if state.get("pending_file_renames"):
            flags.append(f"PendingFileRenameOperations x{state['pending_file_renames']}")
        if state.get("pending_xml"):
            flags.append(f"WinSxS\\pending.xml {state['pending_xml']}")
        print("挂起状态  : " + ("、".join(flags) if flags else "无（干净）"))
        if flags:
            print()
            print("[!] 系统仍有待重启完成的修复/更新。Firefox 的启动崩溃与此高度相关，")
            print("    建议先重启 Windows 再复跑本脚本。")
    else:
        print(f"系统      : {state.get('platform')}")
    print()

    executable = _firefox_executable()
    if executable is None or not executable.is_file():
        print("[FAIL] 未找到项目内 Firefox 组件")
        print("       " + FIREFOX_HINT.replace("\n", "\n       "))
        return 2
    print(f"组件      : {executable}")

    ok, detail = asyncio.run(_launch_firefox(executable, headless=not args.headful))
    if ok:
        print(f"[PASS] Firefox 直连 Playwright 启动成功（{detail}）")
    else:
        print("[FAIL] Firefox 直连 Playwright 启动失败")
        print(f"       {detail}")
        category = _diagnose_failure(detail)
        if category == "missing":
            return 2
        if category == "crash":
            print()
            print("如果重启 + DISM/SFC 之后仍然失败，说明本机与 Playwright 的 Juggler 模式")
            print("存在更深层不兼容，届时把平台浏览器偏好切到 chromium 更稳妥。")
        return 1

    # 再走一遍 Prism 真实启动路径，不改变平台浏览器偏好。
    print()
    prism_ok, prism_detail = asyncio.run(_launch_via_prism_path(headless=not args.headful))
    if prism_ok:
        print(f"[PASS] Prism 启动路径（launch_optional_browser）成功（{prism_detail}）")
    else:
        print("[FAIL] Prism 启动路径失败")
        print(f"       {prism_detail}")

    print()
    if ok and prism_ok:
        print("结论：Playwright Firefox 已可用，平台偏好可以保持 firefox。")
        return 0
    print("结论：直连可用但 Prism 路径失败，请检查实际组件和启动参数。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())