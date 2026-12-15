"""沙箱开关：args 里不留 --no-sandbox，避免和驱动自动追加的那一份重复。

Windows 与没有 user namespace 的 Linux 关闭沙箱（chromium_sandbox=False，
由驱动追加恰好一份 --no-sandbox）。macOS 与可用的 Linux 打开沙箱。

Firefox 在沙箱不可用时另设 MOZ_DISABLE_*_SANDBOX，且必须包住 driver 的
start()。macOS 不设这些变量，args 里也不回写 --no-sandbox。
"""
import asyncio
import importlib
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

from myUtils import launch_sandbox


@pytest.fixture(autouse=True)
def _clear_override(monkeypatch):
    monkeypatch.delenv("PRISM_CHROMIUM_SANDBOX", raising=False)


def test_windows_disables_sandbox_without_putting_the_flag_in_args(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    opts = launch_sandbox.with_chromium_sandbox(
        {"args": ["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-setuid-sandbox"]}
    )
    assert opts["args"] == ["--disable-blink-features=AutomationControlled"]
    assert opts["chromium_sandbox"] is False


def test_macos_keeps_the_sandbox(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    opts = launch_sandbox.with_chromium_sandbox({"args": ["--no-sandbox", "--disable-setuid-sandbox", "--x"]})
    assert opts["args"] == ["--x"]
    assert opts["chromium_sandbox"] is True


def test_empty_args_are_removed_and_windows_still_disables_sandbox(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    opts = launch_sandbox.with_chromium_sandbox({"headless": True, "args": ["--no-sandbox"]})
    assert opts == {"headless": True, "chromium_sandbox": False}


def test_linux_with_user_namespaces_keeps_the_sandbox(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launch_sandbox, "_linux_userns_available", lambda: True)
    opts = launch_sandbox.with_chromium_sandbox({"args": ["--no-sandbox", "--x"]})
    assert opts["args"] == ["--x"]
    assert opts["chromium_sandbox"] is True


def test_linux_without_user_namespaces_lets_the_driver_add_one_flag(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launch_sandbox, "_linux_userns_available", lambda: False)
    opts = launch_sandbox.with_chromium_sandbox({"args": ["--no-sandbox", "--disable-setuid-sandbox", "--x"]})
    assert opts["args"] == ["--x"]
    assert opts["chromium_sandbox"] is False


def test_env_override_off_disables_sandbox_on_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "off")
    opts = launch_sandbox.with_chromium_sandbox({"args": ["--no-sandbox", "--x"]})
    assert opts["args"] == ["--x"]
    assert opts["chromium_sandbox"] is False


def test_env_override_on_restores_sandbox_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    opts = launch_sandbox.with_chromium_sandbox({"args": ["--no-sandbox"]})
    assert "args" not in opts
    assert opts["chromium_sandbox"] is True


def test_firefox_sandbox_is_disabled_only_when_unsupported(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    opts = launch_sandbox.with_firefox_sandbox({"firefox_user_prefs": {"network.proxy.type": 0}})
    assert opts["firefox_user_prefs"]["security.sandbox.content.level"] == 0
    assert opts["firefox_user_prefs"]["network.proxy.type"] == 0
    monkeypatch.setattr(sys, "platform", "darwin")
    kept = launch_sandbox.with_firefox_sandbox({"firefox_user_prefs": {"network.proxy.type": 0}})
    assert "security.sandbox.content.level" not in kept["firefox_user_prefs"]


def test_input_is_not_mutated(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    kwargs = {"args": ["--no-sandbox"], "firefox_user_prefs": {"network.proxy.type": 0}}
    launch_sandbox.with_chromium_sandbox(kwargs)
    launch_sandbox.with_firefox_sandbox(kwargs)
    assert kwargs["args"] == ["--no-sandbox"]
    assert kwargs["firefox_user_prefs"] == {"network.proxy.type": 0}


def test_build_browser_args_has_no_sandbox_flag_on_windows(monkeypatch):
    from myUtils import browser_context

    monkeypatch.setattr(sys, "platform", "win32")
    opts = browser_context.build_browser_args()
    assert "--no-sandbox" not in (opts.get("args") or [])
    assert "--disable-setuid-sandbox" not in (opts.get("args") or [])
    assert opts["chromium_sandbox"] is False


def test_login_manager_requires_a_project_component_and_does_not_duplicate_sandbox_flags(monkeypatch):
    services = importlib.import_module("fastapi_app.api.v1.auth.services")
    captured = {}

    class FakeBrowser:
        async def new_context(self, **kwargs):
            class Ctx:
                async def new_page(self):
                    return object()
            return Ctx()

    class FakeChromium:
        async def launch(self, **kwargs):
            captured.update(kwargs)
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

        async def stop(self):
            captured["stopped"] = True

    async def fake_start():
        return FakePlaywright()

    with mock.patch.object(services, "async_playwright", lambda: mock.Mock(start=fake_start)), \
         mock.patch.object(services, "_resolve_browser_executable", lambda: None):
        with pytest.raises(RuntimeError, match="项目内 Chromium"):
            asyncio.run(services.PlaywrightLoginManager.create_browser("test-session"))
    assert captured.get("stopped") is True
    assert "executable_path" not in captured

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("PRISM_CHROMIUM_SANDBOX", raising=False)
    captured.clear()
    with mock.patch.object(services, "async_playwright", lambda: mock.Mock(start=fake_start)), \
         mock.patch.object(services, "_resolve_browser_executable", lambda: "/project/chrome"):
        asyncio.run(services.PlaywrightLoginManager.create_browser("test-session"))
        asyncio.run(services.PlaywrightLoginManager.cleanup_session("test-session"))
    assert captured["executable_path"] == "/project/chrome"
    assert "--no-sandbox" not in (captured.get("args") or [])
    assert captured["chromium_sandbox"] is False


def test_firefox_env_is_set_only_when_sandbox_is_unsupported(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    env = launch_sandbox.firefox_sandbox_env()
    assert env == dict(launch_sandbox.FF_SANDBOX_ENV)
    assert all(value == "1" for value in env.values())

    monkeypatch.setattr(sys, "platform", "darwin")
    assert launch_sandbox.firefox_sandbox_env() == {}
    opts = launch_sandbox.with_chromium_sandbox({"args": ["--no-sandbox", "--disable-setuid-sandbox"]})
    assert "args" not in opts
    assert opts["chromium_sandbox"] is True


def test_firefox_sandbox_environment_restores_process_env(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    for key in launch_sandbox.FF_SANDBOX_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MOZ_DISABLE_GPU_SANDBOX", "original")

    with launch_sandbox.firefox_sandbox_environment():
        for key, value in launch_sandbox.FF_SANDBOX_ENV.items():
            assert os.environ[key] == value
        opts = launch_sandbox.with_chromium_sandbox(
            {"args": ["--no-sandbox", "--disable-setuid-sandbox", "--x"]}
        )
        assert opts["args"] == ["--x"]
        assert opts["chromium_sandbox"] is False

    assert os.environ["MOZ_DISABLE_GPU_SANDBOX"] == "original"
    assert "MOZ_DISABLE_CONTENT_SANDBOX" not in os.environ


def test_firefox_sandbox_environment_restores_after_driver_start_failure(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    for key in launch_sandbox.FF_SANDBOX_ENV:
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(RuntimeError, match="driver failed"):
        with launch_sandbox.firefox_sandbox_environment():
            raise RuntimeError("driver failed")

    for key in launch_sandbox.FF_SANDBOX_ENV:
        assert key not in os.environ


def test_firefox_sandbox_environment_is_a_noop_on_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    for key in launch_sandbox.FF_SANDBOX_ENV:
        monkeypatch.delenv(key, raising=False)

    with launch_sandbox.firefox_sandbox_environment():
        for key in launch_sandbox.FF_SANDBOX_ENV:
            assert key not in os.environ

    kept = launch_sandbox.with_firefox_sandbox({})
    assert "firefox_user_prefs" not in kept


def test_firefox_driver_starts_inside_sandbox_environment():
    """Playwright driver 在 start() 时快照环境，变量必须包住 firefox driver，而不是 launch()。"""
    source = (
        Path(__file__).resolve().parents[1] / "utils" / "automation_provider.py"
    ).read_text(encoding="utf-8")
    start_body = source.split("async def start(self):", 1)[1].split("async def stop", 1)[0]
    wrap_at = start_body.index("with firefox_sandbox_environment()")
    firefox_start_at = start_body.index("firefox_driver().start()")
    patchright_start_at = start_body.index("_patchright_async().start()")
    assert patchright_start_at < wrap_at < firefox_start_at
    assert "firefox.launch" not in start_body


def test_automation_provider_routes_firefox_to_playwright_and_chromium_to_patchright(monkeypatch):
    """Patchright 明确不支持 Firefox；路由错了会出现浏览器启动但 DOM/JS 全失效。"""
    import asyncio
    import playwright.async_api
    from utils import automation_provider

    patchright_chromium = object()
    patchright_firefox_must_not_escape = object()
    playwright_firefox = object()
    playwright_webkit = object()
    stopped = []

    class Runtime:
        async def stop(self):
            stopped.append(self)

    patchright_runtime = Runtime()
    patchright_runtime.chromium = patchright_chromium
    patchright_runtime.firefox = patchright_firefox_must_not_escape
    playwright_runtime = Runtime()
    playwright_runtime.firefox = playwright_firefox
    playwright_runtime.webkit = playwright_webkit

    class Starter:
        def __init__(self, runtime):
            self.runtime = runtime

        async def start(self):
            return self.runtime

    monkeypatch.setattr(automation_provider, "_patchright_async", lambda: Starter(patchright_runtime))
    monkeypatch.setattr(
        playwright.async_api,
        "async_playwright",
        lambda: Starter(playwright_runtime),
    )

    async def verify():
        drivers = automation_provider._AsyncDrivers()
        routed = await drivers.start()
        assert routed.chromium is patchright_chromium
        assert routed.firefox is playwright_firefox
        assert routed.firefox is not patchright_firefox_must_not_escape
        assert routed.webkit is playwright_webkit
        await routed.stop()

    asyncio.run(verify())
    assert stopped == [playwright_runtime, patchright_runtime]


def test_browser_context_does_not_fall_back_to_channel_or_system_browser():
    source = (
        Path(__file__).resolve().parents[1] / "myUtils" / "browser_context.py"
    ).read_text(encoding="utf-8")
    assert "def _chromium_fallback_opts" not in source
    assert '["channel"] = "chromium"' not in source
    assert "不回退到系统浏览器" in source


# ── root 下的降权启动 ──────────────────────────────────────────────
# 容器以 root 跑时 Chromium 检测到 uid 0 且没带 --no-sandbox 会直接拒绝启动
# （"Running as root without --no-sandbox is not supported"）。此时 chromium_sandbox=True
# 只会让它起不来，必须先用 setpriv 降到普通用户。创作者中心的持久化档案就踩过这个坑：
# 旧的降权逻辑只覆盖 force_ephemeral 的临时浏览器。

def test_sandbox_run_uid_is_none_outside_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    assert launch_sandbox.sandbox_run_uid() is None


def test_sandbox_run_uid_is_none_when_not_root(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    assert launch_sandbox.sandbox_run_uid() is None


def test_sandbox_run_uid_is_none_when_sandbox_disabled(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "off")
    assert launch_sandbox.sandbox_run_uid() is None


def test_sandbox_run_uid_defaults_when_root_and_sandbox_enabled(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.delenv("PRISM_CHROMIUM_RUN_UID", raising=False)
    assert launch_sandbox.sandbox_run_uid() == launch_sandbox.DEFAULT_RUN_UID


def test_sandbox_run_uid_can_be_disabled(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.setenv("PRISM_CHROMIUM_AS_USER", "0")
    assert launch_sandbox.sandbox_run_uid() is None


def test_prepare_chromium_launch_keeps_path_when_not_root(monkeypatch):
    """非 root 不需要降权：原路径 + chromium_sandbox=True。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    opts, exe = launch_sandbox.prepare_chromium_launch(
        {"args": ["--no-sandbox"], "executable_path": "/project/chrome"},
        executable_path="/project/chrome",
    )
    assert exe == "/project/chrome"
    assert opts["chromium_sandbox"] is True
    # 清理到空就不再留 args 键（驱动自己决定参数），关键是里面没有沙箱关闭标记。
    assert "--no-sandbox" not in (opts.get("args") or [])


def test_prepare_chromium_launch_switches_to_wrapper_when_root(monkeypatch):
    """root + 沙箱可用：必须换成降权包装脚本，否则 Chromium 直接拒绝启动。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.delenv("PRISM_CHROMIUM_RUN_UID", raising=False)
    monkeypatch.setattr(launch_sandbox, "chromium_wrapper", lambda exe, uid=None: "/tmp/wrapper.sh")
    chowned = []
    monkeypatch.setattr(launch_sandbox, "_chown_tree", lambda path, uid: chowned.append((path, uid)))

    opts, exe = launch_sandbox.prepare_chromium_launch(
        {"args": [], "executable_path": "/project/chrome"},
        executable_path="/project/chrome",
        profile_dir="/profiles/acc",
    )
    assert exe == "/tmp/wrapper.sh"
    assert opts["chromium_sandbox"] is True
    assert chowned == [("/profiles/acc", launch_sandbox.DEFAULT_RUN_UID)]


def test_prepare_chromium_launch_disables_sandbox_when_wrapper_unavailable(monkeypatch):
    """降权脚本建不出来时不能假装沙箱可用——那是必然起不来的组合。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.setattr(launch_sandbox, "chromium_wrapper", lambda exe, uid=None: None)

    opts, exe = launch_sandbox.prepare_chromium_launch(
        {"args": [], "executable_path": "/project/chrome"},
        executable_path="/project/chrome",
    )
    assert exe == "/project/chrome"
    assert opts["chromium_sandbox"] is False


def test_prepare_chromium_launch_respects_disabled_sandbox(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "off")
    opts, exe = launch_sandbox.prepare_chromium_launch(
        {"args": ["--no-sandbox"], "executable_path": "/project/chrome"},
        executable_path="/project/chrome",
        profile_dir="/profiles/acc",
    )
    assert exe == "/project/chrome"
    assert opts["chromium_sandbox"] is False


def test_wrapper_script_does_not_inject_no_sandbox(monkeypatch, tmp_path):
    """包装脚本只负责降权，不许自己往 args 里塞 --no-sandbox。"""
    monkeypatch.setattr(launch_sandbox, "_ensure_run_user", lambda uid: "prism")
    monkeypatch.setattr(launch_sandbox, "Path", lambda p: tmp_path / Path(p).name)
    script_path = launch_sandbox.chromium_wrapper("/project/chrome", uid=1500)
    assert script_path
    body = (tmp_path / Path(script_path).name).read_text()
    assert "setpriv" in body
    assert "--reuid=1500" in body
    # 只允许在「属主不对」时改 profile 属主，不能无条件 chown -R
    assert 'stat -c %u' in body
    assert (
        # 除了这个条件分支之外，脚本正文不得出现 --no-sandbox
        "--no-sandbox" not in body
    )
    assert "export HOME=/home/prism" in body


def test_wrapper_gives_the_run_user_a_writable_tmpdir(monkeypatch, tmp_path):
    """worker 的 TMPDIR 归 root；降权后 Chrome 在 $TMPDIR 建 socket 目录失败 →
    "Failed to create socket directory" → ProcessSingleton 失败 → 前端谎报
    「配置目录仍被占用」。包装脚本必须把 TMPDIR 换成目标 uid 的私有子目录。"""
    monkeypatch.setattr(launch_sandbox, "_ensure_run_user", lambda uid: "prism")
    monkeypatch.setattr(launch_sandbox, "Path", lambda p: tmp_path / Path(p).name)
    body = (tmp_path / Path(launch_sandbox.chromium_wrapper("/project/chrome", uid=1500)).name).read_text()
    assert 'export TMPDIR="$_pt"' in body
    # 子目录在目标 uid 名下创建，且建完要改属主 + 收紧权限
    assert 'chown 1500:1500 "$_pt"' in body
    assert 'chmod 700 "$_pt"' in body
    # TMPDIR 换了，但换之前仍是继承来的值（同盘优先，不硬编码 /tmp）
    assert '_pt="${TMPDIR:-/tmp}/.prism-browser-1500"' in body


def test_wrapper_creates_a_missing_profile_dir_before_dropping_privileges(monkeypatch, tmp_path):
    """新账号第一次打开时 profile 目录还不存在；root 0755 的父目录下
    普通用户自己建不出来，必须由包装脚本（以 root）先建好再降权。"""
    monkeypatch.setattr(launch_sandbox, "_ensure_run_user", lambda uid: "prism")
    monkeypatch.setattr(launch_sandbox, "Path", lambda p: tmp_path / Path(p).name)
    body = (tmp_path / Path(launch_sandbox.chromium_wrapper("/project/chrome", uid=1500)).name).read_text()
    assert '[ -d "$d" ] || mkdir -p "$d"' in body
    # 建目录仍然在 setpriv 之前，否则 root 建不出来这件事会原样复现
    assert body.index('mkdir -p "$d"') < body.index("exec setpriv")


def test_every_chromium_launch_path_goes_through_prepare(monkeypatch):
    """所有生产入口都必须走统一收口；遗留的裸 with_chromium_sandbox 会在 root 下起不来。"""
    root = Path(__file__).resolve().parents[1]
    for rel in (
        "fastapi_app/services/browser_backend.py",
        "myUtils/automation_context_factory.py",
        "myUtils/browser_context.py",
        "fastapi_app/api/v1/auth/services.py",
        "fastapi_app/api/v1/auth/browser_login.py",
        "tools/google_chrome_linux.py",
        "fastapi_app/api/v1/analytics/douyin_sec_uid_resolver.py",
    ):
        source = (root / rel).read_text(encoding="utf-8")
        assert "prepare_chromium_launch" in source, rel


# ── 真实 userns 探测（不能只看 sysctl）──────────────────────────────
# 容器里 /proc/sys/user/max_user_namespaces 恒为 127950（宿主机内核上限），
# 不反映本容器是否被 seccomp 挡住。实测同一台机器：worker/desktop 能 unshare，
# celery/backend 直接 EPERM。只看 sysctl 会误判成可用，随后带沙箱启动必失败。

def test_userns_probe_is_used_not_just_sysctl(monkeypatch):
    """sysctl 说可用，但真 unshare 失败时必须判为不可用。"""
    monkeypatch.setattr(launch_sandbox, "_userns_probe_ok", lambda: False)
    assert launch_sandbox._linux_userns_available() is False

    monkeypatch.setattr(launch_sandbox, "_userns_probe_ok", lambda: True)
    assert launch_sandbox._linux_userns_available() is True


def test_userns_respects_disabling_sysctl(monkeypatch):
    """sysctl 明确禁止时直接判不可用，不必再 fork。"""
    called = []
    monkeypatch.setattr(launch_sandbox, "_userns_probe_ok", lambda: called.append(1) or True)
    monkeypatch.setattr(
        launch_sandbox.Path, "read_text",
        lambda self, *a, **k: "0", raising=False,
    )
    # Path.exists 仍要走真实实现时也给 False，避免依赖测试机环境
    monkeypatch.setattr(launch_sandbox.Path, "exists", lambda self: True, raising=False)
    assert launch_sandbox._linux_userns_available() is False
    assert called == []


def test_auto_value_means_detect(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "auto")
    monkeypatch.setattr(launch_sandbox, "_linux_userns_available", lambda: True)
    assert launch_sandbox.sandbox_supported() is True

    monkeypatch.setattr(launch_sandbox, "_linux_userns_available", lambda: False)
    assert launch_sandbox.sandbox_supported() is False


def test_unset_value_means_detect(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("PRISM_CHROMIUM_SANDBOX", raising=False)
    monkeypatch.setattr(launch_sandbox, "_linux_userns_available", lambda: False)
    assert launch_sandbox.sandbox_supported() is False


def test_prepare_never_wraps_an_empty_executable(monkeypatch):
    """没有可执行文件可包装时不能生成空路径 wrapper：退回 --no-sandbox。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.setattr(launch_sandbox, "chromium_wrapper", lambda exe, uid=None: "/tmp/should-not-exist")
    opts, exe = launch_sandbox.prepare_chromium_launch({}, executable_path="")
    assert exe == ""
    assert opts["chromium_sandbox"] is False


def test_prepare_injects_swiftshader_for_headed_linux_without_gpu(monkeypatch):
    """无 GPU 的 Linux X11 容器里，有头 Chromium 必须注入 ANGLE SwiftShader 避开 X11 SHM PutImage 失败。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("LIBGL_ALWAYS_SOFTWARE", "1")
    monkeypatch.delenv("PRISM_CHROMIUM_SWIFTSHADER", raising=False)
    opts, _ = launch_sandbox.prepare_chromium_launch(
        {"headless": False, "args": ["--no-proxy-server"]},
        executable_path="/project/chrome",
    )
    for flag in launch_sandbox.SWIFTSHADER_GL_FLAGS:
        assert flag in opts["args"]
    assert "--no-proxy-server" in opts["args"]


def test_prepare_skips_swiftshader_when_headless_or_disabled(monkeypatch):
    """无头模式、显式关闭环境变量或调用方已指定 GPU 参数时不注入 SwiftShader。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setenv("PRISM_CHROMIUM_SANDBOX", "on")
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("LIBGL_ALWAYS_SOFTWARE", "1")

    headless_opts, _ = launch_sandbox.prepare_chromium_launch(
        {"headless": True}, executable_path="/project/chrome"
    )
    assert not any(f in (headless_opts.get("args") or []) for f in launch_sandbox.SWIFTSHADER_GL_FLAGS)

    explicit_gpu_opts, _ = launch_sandbox.prepare_chromium_launch(
        {"headless": False, "args": ["--use-gl=egl"]}, executable_path="/project/chrome"
    )
    assert "--use-angle=swiftshader" not in explicit_gpu_opts["args"]

    monkeypatch.setenv("PRISM_CHROMIUM_SWIFTSHADER", "0")
    disabled_opts, _ = launch_sandbox.prepare_chromium_launch(
        {"headless": False}, executable_path="/project/chrome"
    )
    assert not any(f in (disabled_opts.get("args") or []) for f in launch_sandbox.SWIFTSHADER_GL_FLAGS)
