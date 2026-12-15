"""Chromium / Firefox 沙箱开关 + 容器内降权启动。

驱动行为（patchright，以及 chromiumSandbox 默认不为 true 的 Playwright）：
``chromium_sandbox`` 不是 True 时，驱动自己追加一份 ``--no-sandbox``。
args 里再写一份就会变成重复的「不受支持的命令行标记」，TikTok / YouTube
会据此拦浏览器。所以本模块始终把 ``--no-sandbox`` 从 args 里清掉，只通过
``chromium_sandbox`` 这一个开关表达意图。

沙箱是否可用：
- Linux：看能否创建 user namespace；不能则关闭；
- Windows：本机带沙箱启动时 Chromium / Firefox 以 0x80000003
  （STATUS_BREAKPOINT）退出（2026-11-11 实测）。默认关闭沙箱；
- macOS：沙箱可用，保持开启。
覆盖：PRISM_CHROMIUM_SANDBOX=on 强制开启，=off 强制关闭。

容器里以 **root** 运行时有个绕不开的前提：Chromium 检测到 uid 0 且没带
``--no-sandbox`` 会直接拒绝启动（zygote_host_impl_linux.cc:117
“Running as root without --no-sandbox is not supported”）。此时单纯把
``chromium_sandbox`` 设成 True 只会让浏览器起不来（错误里还会说
“Chromium sandboxing failed”），看起来像沙箱坏了其实是没有降权。
因此 root 下必须用 setpriv 把浏览器降到普通用户再启动：见
``prepare_chromium_launch``。容器还需要 ``security_opt: seccomp=unconfined``，
否则降权后同样拿不到 user namespace。

Firefox 不读 chromium_sandbox。沙箱不可用时：
- 设置 firefox_user_prefs 的内容/GPU 沙箱级别为 0；
- **并且**必须在启动 playwright driver 之前设置 MOZ_DISABLE_*_SANDBOX
  环境变量。只设 prefs 关不掉 SB::LA::SpawnTarget（启动器层沙箱），仍会
  0xC0000005；driver 启动时会快照进程环境，事后再设或包住 launch() 都无效。
  用 firefox_sandbox_environment() 上下文管理器套住 driver 启动即可。
"""
from __future__ import annotations

import ast
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

SANDBOX_FLAGS = frozenset({"--no-sandbox", "--disable-setuid-sandbox"})

# 无硬件 GPU 的 Linux 容器（Xvfb + 跨容器 /tmp/.X11-unix）下，Chrome 158 有头模式会退回
# 软件合成并走 X11 MIT-SHM PutImage；跨 IPC 命名空间时 Shm::PutImageRequest 报 ValueError，
# 导致窗口全透明/不绘帧、CDP Page.captureScreenshot 超时、mouse.click 无法送达、抖音二维码
# 永远不渲染。强制 ANGLE + SwiftShader 走软件 GPU 合成可彻底避开该 X11 SHM 路径。
SWIFTSHADER_GL_FLAGS = (
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
)
_GPU_OVERRIDE_PREFIXES = ("--use-gl=", "--use-angle=", "--disable-gpu")

# Firefox 没有 argparse 级沙箱开关，只能靠环境变量。
# SB::LA::SpawnTarget 属于启动器层，firefox_user_prefs 的 security.sandbox.* 关不掉。
FF_SANDBOX_ENV = {
    "MOZ_DISABLE_CONTENT_SANDBOX": "1",
    "MOZ_DISABLE_GPU_SANDBOX": "1",
    "MOZ_DISABLE_SOCKET_PROCESS_SANDBOX": "1",
    "MOZ_DISABLE_RDD_SANDBOX": "1",
    "MOZ_DISABLE_UTILITY_SANDBOX": "1",
}

# 降权用的普通用户。容器里 uid 0 起不来带沙箱的 Chromium。
DEFAULT_RUN_UID = 1500
DEFAULT_RUN_USER = "prism"


def _userns_probe_ok() -> bool:
    """真的 fork 一次 user namespace 看能不能成。

    sysctl（/proc/sys/user/max_user_namespaces）在容器里恒为 127950，
    只是宿主机内核的全局上限，**不反映本容器是否被 seccomp/AppArmor 挡住**。
    实测同一台机器上：worker/desktop 容器 unshare -U 成功，celery/backend 容器
    直接 `Operation not permitted`。只看 sysctl 会把它误判成「可用」，随后
    Chromium 带沙箱启动必然失败（甚至退回 --no-sandbox 掩盖问题）。
    """
    import subprocess

    if not hasattr(os, "unshare"):
        # Python 3.12+ 才有；退回命令行探测。
        unshare = "/usr/bin/unshare"
        if not Path(unshare).exists():
            return False
        try:
            proc = subprocess.run(
                [unshare, "--user", "--map-root-user", "true"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        pid = os.fork()
    except OSError:
        return False
    if pid == 0:  # 子进程：成功建出 namespace 就以 0 退出
        try:
            os.unshare(os.CLONE_NEWUSER)
            os._exit(0)
        except BaseException:
            os._exit(1)
    try:
        _, status = os.waitpid(pid, 0)
    except OSError:
        return False
    return os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


def _linux_userns_available() -> bool:
    """Linux 是否能真的创建 user namespace（sysctl 只是必要条件，不是充分条件）。"""
    sysctl = Path("/proc/sys/kernel/unprivileged_userns_clone")
    try:
        if sysctl.exists() and sysctl.read_text().strip() != "1":
            return False
    except OSError:
        pass
    try:
        if Path("/proc/sys/user/max_user_namespaces").read_text().strip() in ("", "0"):
            return False
    except OSError:
        pass
    return _userns_probe_ok()


def sandbox_supported() -> bool:
    """当前环境下浏览器沙箱是否可用（只看环境，不看是否 root）。

    取值：``on`` 强制开启 / ``off`` 强制关闭 / ``auto`` 或未设置 = 自动判定。
    ``on`` 只跳过判定本身，不保证真能启动——容器仍需要 seccomp=unconfined。
    """
    override = os.getenv("PRISM_CHROMIUM_SANDBOX", "").strip().lower()
    if override in {"on", "yes", "1", "true"}:
        return True
    if override in {"off", "no", "0", "false"}:
        return False
    # auto / 未设置 / 其他值：按本机真实能力判定
    if sys.platform.startswith("linux"):
        return _linux_userns_available()
    # 仅 Windows 实测会在沙箱开启时以 0x80000003 退出。macOS 保持沙箱。
    return sys.platform != "win32"


def sandbox_run_uid() -> Optional[int]:
    """需要降权启动 Chromium 时返回目标 uid，否则 None。

    只有「以 root 运行 + 沙箱要用」才需要降权：root 下的 Chromium 无论
    沙箱是否可用都只能带 ``--no-sandbox``，而我们要的是不带。
    """
    if not sys.platform.startswith("linux"):
        return None
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return None
    if not sandbox_supported():
        return None
    if str(os.getenv("PRISM_CHROMIUM_AS_USER", "1")).strip().lower() in {"0", "off", "false", "no"}:
        return None
    try:
        return int(os.getenv("PRISM_CHROMIUM_RUN_UID", str(DEFAULT_RUN_UID)))
    except ValueError:
        return DEFAULT_RUN_UID


def _ensure_run_user(uid: int) -> Optional[str]:
    """确保 uid 对应的普通用户存在；返回用户名，失败返回 None。"""
    import pwd

    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        pass
    import subprocess

    subprocess.run(
        ["useradd", "-m", "-u", str(uid), DEFAULT_RUN_USER],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return None


def _chown_tree(path: str, uid: int) -> None:
    """把浏览器 profile 交给目标 uid（只改 owner 不对的项，避免全树重写），并确保父目录可穿越。"""
    root = Path(path)
    if not root.exists():
        return
    # 若父目录（例如 browser_profiles/douyin）是 root 0700，降权后的普通用户无法穿越进入 profile 目录
    for parent in root.parents:
        if parent == parent.parent:
            break
        try:
            st = parent.stat()
            if st.st_uid != uid and (st.st_mode & 0o005) != 0o005:
                os.chmod(parent, st.st_mode | 0o055)
        except OSError:
            break
    targets = [root, *root.rglob("*")]
    for item in targets:
        try:
            if item.lstat().st_uid != uid:
                os.chown(item, uid, uid, follow_symlinks=False)
        except OSError:
            continue


def chromium_wrapper(executable_path: str, uid: Optional[int] = None) -> Optional[str]:
    """生成（或复用）把 Chromium 降到普通用户启动的包装脚本。

    包装做四件事：可写的 HOME（crashpad 没有会直接 SIGTRAP）、可读的
    Xauthority（桌面容器里是 root 0600，普通用户读不到）、可写的 TMPDIR
    （见下），以及 setpriv 降权。
    profile 的属主由 ``_chown_tree`` 在 Python 侧处理，脚本里不再 -R chown
    （大 profile 每次启动遍历一遍太慢）。

    TMPDIR 为什么必须换（2026-12-13 实测）：Chrome 把 ProcessSingleton 的
    socket 目录建在 ``$TMPDIR/.org.chromium.Chromium.XXXXXX``。worker 启动时
    ``ensure_project_temp`` 把 TMPDIR 指到 ``runtime-data/tmp``（root 0755），
    降权到 uid 1500 后普通用户在那里建不了目录，Chrome 只报
    ``Failed to create socket directory`` → ``Failed to create a ProcessSingleton
    for your profile directory`` → 前端显示「配置目录仍被占用」，而 profile 其实
    完全干净。所以在继承的 TMPDIR 下建一个属于目标 uid 的私有子目录并用它启动。
    """
    uid = sandbox_run_uid() if uid is None else uid
    if uid is None:
        return None
    name = _ensure_run_user(uid)
    if not name:
        return None

    path = f"/tmp/.prism-nonroot-browser-{uid}-{abs(hash(executable_path)) % 10**8}.sh"
    script = (
        "#!/bin/sh\n"
        "# 由 Prism 生成：把 Chromium 降到普通用户启动，让沙箱可用。\n"
        f"export HOME=/home/{name}\n"
        # 这两步是本脚本以 root 执行的，mkdir 建出来的目录归 root，
        # 普通用户随后写不进去 —— crashpad 会因为 HOME/.config 不可写而报
        # “chrome_crashpad_handler: --database is required” 直接卡死。
        # 所以建完必须 chown。
        'mkdir -p "$HOME/.config" 2>/dev/null\n'
        f'chown -R {uid}:{uid} "$HOME" 2>/dev/null || true\n'
        'if [ -n "${XAUTHORITY:-}" ] && [ -f "$XAUTHORITY" ] && [ ! -r "$XAUTHORITY" ]; then\n'
        f'  cp -f "$XAUTHORITY" "$HOME/.Xauthority" 2>/dev/null && chown {uid}:{uid} "$HOME/.Xauthority" 2>/dev/null\n'
        '  [ -r "$HOME/.Xauthority" ] && export XAUTHORITY="$HOME/.Xauthority"\n'
        "fi\n"
        # Chrome 在 $TMPDIR 下建 ProcessSingleton 的 socket 目录；worker 的 TMPDIR
        # （runtime-data/tmp）归 root，降权后建不出来就报 ProcessSingleton 失败。
        # 在同一个 TMPDIR 里给目标 uid 一个私有子目录再用它启动。
        f'_pt="${{TMPDIR:-/tmp}}/.prism-browser-{uid}"\n'
        f'mkdir -p "$_pt" 2>/dev/null || _pt="/tmp/.prism-browser-{uid}"\n'
        f'mkdir -p "$_pt" 2>/dev/null || true\n'
        f'chown {uid}:{uid} "$_pt" 2>/dev/null || true\n'
        f'chmod 700 "$_pt" 2>/dev/null || true\n'
        'if [ -d "$_pt" ]; then\n'
        '  export TMPDIR="$_pt" TMP="$_pt" TEMP="$_pt"\n'
        "fi\n"
        # Playwright 自己创建的临时 profile 是 root 属主，降权后普通用户写不进去
        # （ProcessSingleton 直接失败）。属主不对才改，持久化大档案由 Python 侧
        # 预先 chown 好，这里会跳过，不会每次启动都遍历一遍整棵树。
        # 目录还不存在（新账号第一次打开）时以 root 建好再交给目标 uid，
        # 否则目标 uid 在 root 0755 的父目录下自己建不出来。
        "for a in \"$@\"; do\n"
        "  case \"$a\" in\n"
        f"    --user-data-dir=*)\n"
        f"      d=\"${{a#--user-data-dir=}}\"\n"
        f'      [ -d "$d" ] || mkdir -p "$d" 2>/dev/null || true\n'
        # 父目录（如 workspaces/ws-02/browser_profiles/<platform>）若由 root 以 0700 创建，
        # 降权后的 uid 无法穿越父目录到达 $d，Chrome 会静默回退到 $HOME/.config/google-chrome
        # 导致并发校验撞锁报 "Opening in existing browser session."。逐级补齐 a+rx 穿越权限。
        f'      _p="$d"\n'
        f'      while [ "$_p" != "/" ] && [ "$_p" != "." ] && [ "$_p" != "/app" ]; do\n'
        f'        _p="$(dirname "$_p")"\n'
        f'        [ -d "$_p" ] && chmod a+rx "$_p" 2>/dev/null || true\n'
        f'        [ "$_p" = "/app/runtime-data" ] && break\n'
        f'      done\n'
        f'      if [ -d "$d" ] && [ "$(stat -c %u "$d" 2>/dev/null)" != "{uid}" ]; then\n'
        f'        chown -R {uid}:{uid} "$d" 2>/dev/null || true\n'
        f"      fi\n"
        "      ;;\n"
        "  esac\n"
        "done\n"
        f'exec setpriv --reuid={uid} --regid={uid} --init-groups -- {executable_path!r} "$@"\n'
    )
    try:
        current = Path(path).read_text() if Path(path).exists() else ""
        if current != script:
            Path(path).write_text(script)
            Path(path).chmod(0o755)
    except OSError:
        return None
    return path


def launched_component(executable_path: Optional[str]) -> Optional[str]:
    """把 ``chromium_wrapper`` 生成的包装路径还原成它真正启动的组件路径。

    以 root 运行时 ``prepare_chromium_launch`` 返回的是 setpriv 包装脚本，不是
    组件本身。这个函数只做一件事：如果是本模块生成的包装，读回里面 ``exec
    setpriv … -- <组件>`` 的那一段；其它情况原样返回。

    用途有两个：诊断时看清「到底起了哪个组件」，以及让断言启动组件的测试
    不必关心当前是不是 root（容器里是 root，开发机不是）。
    """
    if not executable_path:
        return executable_path
    name = Path(executable_path).name
    if not (name.startswith(".prism-nonroot-browser-") and name.endswith(".sh")):
        return executable_path
    try:
        text = Path(executable_path).read_text()
    except OSError:
        return executable_path
    marker = " -- "
    for line in text.splitlines():
        if line.startswith("exec setpriv") and marker in line:
            tail = line.split(marker, 1)[1]
            # 形如: '"/path/to/chrome" "$@"'
            candidate = tail.split(' "$@"', 1)[0].strip()
            try:
                return str(ast.literal_eval(candidate))
            except (ValueError, SyntaxError):
                return candidate.strip("'\"") or executable_path
    return executable_path


def with_chromium_sandbox(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """返回清理过沙箱标记的启动参数（不修改入参）。

    args 里始终不再出现 --no-sandbox / --disable-setuid-sandbox：
    - 沙箱可用：chromium_sandbox=True，驱动不再追加关闭标记；
      以 root 运行时还要配合 ``prepare_chromium_launch`` 降权，否则起不来；
    - 沙箱不可用：chromium_sandbox=False，驱动追加恰好一份 --no-sandbox。
    """
    args = [arg for arg in (kwargs.get("args") or []) if arg not in SANDBOX_FLAGS]
    opts = dict(kwargs)
    if args:
        opts["args"] = args
    else:
        opts.pop("args", None)
    opts["chromium_sandbox"] = bool(sandbox_supported())
    return opts


def _has_linux_gpu_device() -> bool:
    dri = Path("/dev/dri")
    try:
        if not dri.is_dir():
            return False
        return any(p.name.startswith(("renderD", "card")) for p in dri.iterdir())
    except OSError:
        return False


def _needs_software_gl_compositor(launch_opts: Dict[str, Any]) -> bool:
    """无硬件 GPU 的 Linux X11 有头 Chromium 需要 ANGLE SwiftShader 合成。"""
    if not sys.platform.startswith("linux"):
        return False
    override = os.getenv("PRISM_CHROMIUM_SWIFTSHADER", "").strip().lower()
    if override in {"0", "off", "false", "no"}:
        return False
    if launch_opts.get("headless") is not False:
        return False
    existing_args = [str(a) for a in (launch_opts.get("args") or [])]
    if any(arg == "--disable-gpu" or arg == "--disable-gpu-compositing" or arg.startswith(_GPU_OVERRIDE_PREFIXES) for arg in existing_args):
        return False
    if override in {"1", "on", "true", "yes"}:
        return True
    if not os.getenv("DISPLAY", "").strip():
        return False
    if os.getenv("LIBGL_ALWAYS_SOFTWARE", "").strip() == "1":
        return True
    if Path("/.dockerenv").exists():
        return True
    return not _has_linux_gpu_device()


def with_software_gl_if_needed(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """在无 GPU 的 Linux X11 容器里为有头 Chromium 补齐 ANGLE SwiftShader 参数。"""
    if not _needs_software_gl_compositor(kwargs):
        return kwargs
    opts = dict(kwargs)
    args = list(opts.get("args") or [])
    for flag in SWIFTSHADER_GL_FLAGS:
        if flag not in args:
            args.append(flag)
    opts["args"] = args
    return opts


def prepare_chromium_launch(
    launch_opts: Dict[str, Any],
    *,
    executable_path: str,
    profile_dir: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Chromium 启动前的统一收口：沙箱开关 + 软件 GL 合成兜底 + （root 时）降权。

    返回 ``(新的 launch_opts, 实际使用的可执行路径)``。调用方必须用返回的
    可执行路径，不能用自己手里那个原始组件路径，否则 root 下依然起不来。

    三类情况：
    1. 沙箱不可用（Windows / 无 userns / PRISM_CHROMIUM_SANDBOX=off）：
       保持原路径，``chromium_sandbox=False``，由驱动追加恰好一份 --no-sandbox。
    2. 沙箱可用且当前不是 root：保持原路径，``chromium_sandbox=True``。
    3. 沙箱可用但在 root 下：换成 setpriv 包装脚本，``chromium_sandbox=True``。
       profile 目录先交给目标 uid。
    """
    opts = with_software_gl_if_needed(with_chromium_sandbox(launch_opts))
    uid = sandbox_run_uid()
    if uid is None:
        return opts, executable_path

    # 没有可包装的可执行文件（例如调用方走 Playwright 自带浏览器）时无法降权：
    # root 下带沙箱必然起不来，只能退回 --no-sandbox，并让调用方知道改用组件。
    if not executable_path:
        opts["chromium_sandbox"] = False
        return opts, executable_path

    if profile_dir:
        _chown_tree(profile_dir, uid)
    wrapper = chromium_wrapper(executable_path, uid)
    if not wrapper:
        # 降权脚本建不出来时不能假装沙箱可用：那是必然起不来的组合。
        opts["chromium_sandbox"] = False
        return opts, executable_path
    return opts, wrapper


def with_firefox_sandbox(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Firefox 没有 chromium_sandbox。沙箱不可用时关掉内容沙箱和 GPU 沙箱。"""
    opts = dict(kwargs)
    if sandbox_supported():
        return opts
    prefs = dict(opts.get("firefox_user_prefs") or {})
    prefs["security.sandbox.content.level"] = 0
    prefs["security.sandbox.gpu.level"] = 0
    opts["firefox_user_prefs"] = prefs
    return opts


def firefox_sandbox_env() -> Dict[str, str]:
    """沙箱不可用时返回需要设置的 Mozilla 环境变量；可用时返回空 dict。"""
    return {} if sandbox_supported() else dict(FF_SANDBOX_ENV)


@contextmanager
def firefox_sandbox_environment():
    """套在 async_playwright().start() 外面，让 driver 子进程继承沙箱开关。

    driver 启动时快照进程环境，事后再设无效；prefs 也关不掉启动器层沙箱。
    """
    env = firefox_sandbox_env()
    if not env:
        yield
        return
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


__all__ = [
    "SANDBOX_FLAGS",
    "FF_SANDBOX_ENV",
    "DEFAULT_RUN_UID",
    "sandbox_supported",
    "sandbox_run_uid",
    "chromium_wrapper",
    "prepare_chromium_launch",
    "with_chromium_sandbox",
    "with_firefox_sandbox",
    "firefox_sandbox_env",
    "firefox_sandbox_environment",
]