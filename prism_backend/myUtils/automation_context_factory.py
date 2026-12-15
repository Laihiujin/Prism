from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from loguru import logger

from myUtils.browser_context import build_context_options, persistent_browser_manager
from myUtils.fingerprint_policy import get_fingerprint_policy, resolve_proxy
from utils.base_social_media import set_init_script


class BrowserReadinessError(RuntimeError):
    code = "BROWSER_ENGINE_NOT_READY"

    def __init__(self, browser: str, platform: str, executable: str):
        self.details = {"browser": browser, "platform": platform, "executable": executable,
                        "repair": "Run prism doctor --deep; install/repair the selected engine, never silently substitute Firefox"}
        super().__init__(self.code + ": " + json.dumps(self.details, ensure_ascii=False))


def _clear_proxy_env() -> None:
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "http_proxy",
        "https_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        os.environ.pop(name, None)


# 大陆直连平台：浏览器默认不走本机 VPN/全局代理（自动清 HTTP_PROXY/HTTPS_PROXY 环境变量
# 并加 --no-proxy-server --proxy-bypass-list=*），避免抖音/小红书等访问走境外节点导致卡顿。
# 仅当该平台/账号显式配置了代理（fingerprint_policy 的 proxy 或 PLAYWRIGHT_PROXY_*）时才走代理。
# 可通过 PRISM_DIRECT_PLATFORMS（逗号分隔）覆盖/追加。
DIRECT_CONNECT_PLATFORMS: set[str] = {
    "douyin", "xiaohongshu", "kuaishou", "tencent", "channels",
    "bilibili", "xigua", "baijiahao", "weibo",
}


def _load_direct_connect_platforms() -> set[str]:
    override = os.getenv("PRISM_DIRECT_PLATFORMS")
    if override is not None and override.strip():
        # 运行时设置（前端/调度器）显式给出直连平台列表时，以它为准，避免“inherit”
        # 的平台仍被默认清单强制直连。默认清单仅在未配置时兜底。
        return {
            _normalize_platform_key(p)
            for p in override.split(",")
            if p.strip()
        }
    return set(DIRECT_CONNECT_PLATFORMS)


def _platform_prefers_direct(platform: str | None) -> bool:
    normalized = _normalize_platform_key(platform)
    return normalized in _load_direct_connect_platforms()


def _normalize_platform_key(platform: str | None) -> str:
    normalized = str(platform or "").strip().lower()
    if normalized == "tencent":
        return "channels"
    return normalized


def _resolve_local_firefox_path() -> str | None:
    """项目内 Firefox 组件（禁止系统 Firefox）。"""
    from tools import project_browsers

    entry = project_browsers.default_executable("firefox")
    return entry["executablePath"] if entry else None


def _resolve_local_chrome_path(headless: bool) -> str | None:
    """项目内 Chromium 组件（禁止系统 Chrome/Edge；Chrome for Testing 已禁用）。"""
    from tools import project_browsers

    entry = project_browsers.default_executable("chromium")
    return entry["executablePath"] if entry else None


def _sanitize_launch_options(engine: str, opts: Dict[str, Any]) -> Dict[str, Any]:
    """按选定引擎清理 launch 参数，避免把另一个引擎的可执行文件/参数传进去。

    uploader 常常不看引擎就传 LOCAL_CHROME_PATH；Firefox 带上 chromium 的
    executable_path 会直接启动失败。
    """
    out = dict(opts or {})
    exe = out.get("executable_path")
    if exe:
        low = str(exe).lower()
        is_firefox_exe = "firefox" in low or Path(low).name.startswith("firefox")
        if (engine == "firefox") != is_firefox_exe:
            out.pop("executable_path", None)
    if engine == "firefox":
        args = out.get("args")
        if isinstance(args, list):
            out["args"] = [a for a in args if not str(a).startswith("--")]
        for key in ("chromium_sandbox", "chromiumSandbox", "channel"):
            out.pop(key, None)
    return out


async def create_context_with_policy(
    playwright,
    *,
    platform: str,
    account_id: Optional[str],
    headless: bool,
    storage_state: Any = None,
    force_ephemeral: bool = False,
    disable_proxy: bool = False,
    base_context_opts: Optional[Dict[str, Any]] = None,
    launch_kwargs: Optional[Dict[str, Any]] = None,
    engine_override: Optional[str] = None,
    creator_center: bool = False,
    sandbox: Optional[bool] = None,
) -> Tuple[Optional[Any], Any, Optional[Dict[str, Any]], Dict[str, Any]]:
    """
    Build a Playwright context with fingerprint policy, proxy, and persistence.
    Returns (browser, context, fingerprint, policy).
    """
    policy = get_fingerprint_policy(account_id, platform)
    apply_fingerprint = bool(policy.get("apply_fingerprint", True)) and bool(account_id)
    apply_stealth = bool(policy.get("apply_stealth", True))
    use_persistent_profile = bool(policy.get("use_persistent_profile", True)) and bool(account_id)
    user_id = None
    if account_id:
        try:
            from myUtils.cookie_manager import cookie_manager

            acc = cookie_manager.get_account_by_id(account_id)
            user_id = acc.get("user_id") if acc else None
        except Exception as e:
            logger.warning(f"[playwright] Failed to load user_id: {e}")
    if use_persistent_profile and not user_id:
        logger.warning("[playwright] Missing user_id; disabling persistent profile")
        use_persistent_profile = False
    if apply_fingerprint and not user_id:
        logger.warning("[playwright] Missing user_id; disabling fingerprint injection")
        apply_fingerprint = False
    if apply_stealth and not user_id:
        logger.warning("[playwright] Missing user_id; disabling stealth init")
        apply_stealth = False
    if force_ephemeral:
        use_persistent_profile = False
    if storage_state is not None and use_persistent_profile:
        use_persistent_profile = False

    from tools import project_browsers

    override = engine_override if engine_override in ("chromium", "firefox") else None
    if creator_center:
        # 匿名创作者中心也走独立偏好（可以是 browser:<id>），不退回平台发布偏好。
        entry = project_browsers.resolve_for_creator_center()
    elif override:
        # 登录二维码 / 短信登录固定引擎：只用该引擎的项目内组件。
        # 缺组件就报错，不用平台偏好，也不用 Playwright 自带浏览器顶上。
        entry = project_browsers.default_executable(override)
        if not entry:
            raise BrowserReadinessError(override, platform, "")
    else:
        entry = project_browsers.resolve_for_platform(platform)
    browser_choice = str(entry.get("kind") or "chromium")
    if browser_choice not in {"chromium", "firefox"}:
        browser_choice = "chromium"
    browser_launcher = getattr(playwright, browser_choice, playwright.chromium)
    local_executable = str(entry["executablePath"])
    launch_opts = {"headless": headless}
    if launch_kwargs:
        launch_opts.update(launch_kwargs)
    launch_opts = _sanitize_launch_options(browser_choice, launch_opts)
    if launch_opts.get("executable_path") not in (None, local_executable) or launch_opts.get("channel"):
        logger.info(
            f"[playwright] {platform} uses project component {entry.get('id')}; "
            "ignoring caller executable_path/channel"
        )
    launch_opts.pop("channel", None)


    launch_opts["executable_path"] = local_executable
    logger.info(f"[playwright] Using project browser for {platform}: {local_executable}")

    # 代理策略（由显式 disable_proxy / 平台默认 / 配置代理共同决定）：
    #   1) disable_proxy=True  → 强制直连（清环境变量 + --no-proxy-server），且不注入任何代理。
    #   2) 平台/账号显式配置了代理（policy.proxy 或 PLAYWRIGHT_PROXY_*）→ 走该代理。
    #   3) 大陆平台默认直连（不走本机 VPN/全局代理），避免境外节点卡顿。
    #   4) 其余平台（tiktok/youtube 等）→ 继承本机代理/系统环境。
    explicit_proxy = resolve_proxy(policy)
    if not disable_proxy and explicit_proxy:
        launch_opts["proxy"] = explicit_proxy
    elif disable_proxy or _platform_prefers_direct(platform):
        _clear_proxy_env()
        if browser_choice == "firefox":
            # Firefox reads the OS proxy independently of HTTP_PROXY env vars.
            # Explicit direct mode must also disable its native proxy selection.
            launch_opts.setdefault("firefox_user_prefs", {})["network.proxy.type"] = 0
        if browser_choice == "chromium":
            launch_opts.setdefault("args", [])
            launch_opts["args"].extend([
                "--no-proxy-server",
                "--proxy-bypass-list=*",
            ])

    # 浏览器组件的临时目录必须是本机盘：
    # 容器/开发机上 PRISM_RUNTIME_DATA_DIR 常是 Windows 9p/drvfs bind（runtime-data），
    # worker 启动时把 TEMP/TMPDIR 指到那里；Chromium 的 profile scratch 写 9p 会把一次
    # 登录页渲染拖到 60~95s（二维码/短信登录都会因此超时）。登录/一次性浏览器固定用系统 temp。
    if force_ephemeral and os.name != "nt" and "env" not in launch_opts:
        for _cand in ("/tmp", "/var/tmp"):
            _probe = os.path.join(_cand, f".prism-temp-{os.getpid()}-{int(time.time())}")
            try:
                with open(_probe, "xb") as _fh:
                    _fh.write(b"prism")
                os.unlink(_probe)
            except OSError:
                continue
            launch_opts["env"] = {**os.environ, "TMPDIR": _cand, "TMP": _cand, "TEMP": _cand}
            break

    # 代理参数追加之后再收口沙箱，避免 args 里留下重复的 --no-sandbox。
    from myUtils.launch_sandbox import prepare_chromium_launch, with_firefox_sandbox
    if browser_choice == "firefox":
        launch_opts = with_firefox_sandbox(launch_opts)
    else:
        # 沙箱开关 +（root 下的）降权启动统一收口。持久化档案也要降权：
        # 原实现只给 force_ephemeral 的临时浏览器换了 uid，持久化路径仍以 root
        # 起 Chromium，直接 "Running as root without --no-sandbox is not supported"。
        launch_opts, effective_exe = prepare_chromium_launch(
            launch_opts,
            executable_path=local_executable,
            profile_dir=None,  # profile 目录要到下面才解析，届时单独 chown
        )
        launch_opts["executable_path"] = effective_exe
    # 显式 sandbox=False：与历史行为一致（驱动追加一份 --no-sandbox）。
    if sandbox is False and browser_choice == "chromium":
        launch_opts["chromium_sandbox"] = False
        launch_opts["executable_path"] = local_executable

    context_opts = build_context_options(**(base_context_opts or {}))
    if storage_state is not None:
        context_opts["storage_state"] = storage_state

    fingerprint = None
    if apply_fingerprint:
        try:
            from myUtils.device_fingerprint import device_fingerprint_manager

            fingerprint = device_fingerprint_manager.get_or_create_fingerprint(
                account_id=account_id,
                user_id=user_id,
                platform=platform,
                policy=policy,
            )
            context_opts = device_fingerprint_manager.apply_to_context(fingerprint, context_opts)
        except Exception as e:
            logger.warning(f"[fp] apply failed: {e}")

    # Headed browsers must resize with the native window, including Firefox.
    # Apply after fingerprints, which may otherwise reinstate a fixed viewport.
    if not headless:
        context_opts.pop("viewport", None)
        context_opts.pop("screen", None)
        context_opts.pop("device_scale_factor", None)
        context_opts.pop("is_mobile", None)
        context_opts["no_viewport"] = True

    if use_persistent_profile:
        profile_root = policy.get("persistent_profile_dir") or "browser_profiles"
        try:
            from config.conf import BASE_DIR

            profile_root_path = Path(profile_root)
            if not profile_root_path.is_absolute():
                profile_root_path = Path(BASE_DIR) / profile_root_path
        except Exception:
            profile_root_path = Path(profile_root)

        custom_manager = persistent_browser_manager
        if profile_root_path:
            try:
                custom_manager = persistent_browser_manager.__class__(profile_root_path)
            except Exception:
                custom_manager = persistent_browser_manager

        user_data_dir = custom_manager.get_user_data_dir(account_id, platform, user_id=user_id)
        if browser_choice == "chromium":
            # 同 browser_backend：容器重建换了 hostname 后，陈旧 SingletonLock 会让
            # Chrome 认为 profile 被另一台电脑占用并直接退出。
            from myUtils.profile_locks import clear_stale_singleton_locks

            clear_stale_singleton_locks(user_data_dir)
        if browser_choice == "chromium" and launch_opts.get("chromium_sandbox") is True:
            # 降权启动时 profile 必须归目标 uid，否则 Chromium 写 profile 失败。
            from myUtils.launch_sandbox import sandbox_run_uid, _chown_tree

            _uid = sandbox_run_uid()
            if _uid is not None:
                _chown_tree(str(user_data_dir), _uid)
        context = await browser_launcher.launch_persistent_context(
            str(user_data_dir), **context_opts, **launch_opts
        )
        try:
            browser = context.browser()
        except Exception:
            browser = None
    else:
        browser = await browser_launcher.launch(**launch_opts)
        context = await browser.new_context(**context_opts)

    if fingerprint and browser_choice != "chromium":
        # patchright + chromium 下任何 add_init_script 都会让后续 page.goto 报
        # net::ERR_CONNECTION_CLOSED/REFUSED（browser_context.py 注释记录的坑）；
        # chromium 引擎跳过注入，Firefox 不受影响保持原行为。
        try:
            from myUtils.device_fingerprint import device_fingerprint_manager

            await context.add_init_script(device_fingerprint_manager.get_init_script(fingerprint))
        except Exception as e:
            logger.warning(f"[fp] add init failed: {e}")

    if apply_stealth and browser_choice != "chromium":
        # 同上：chromium 引擎下 stealth 注入必挂 goto。
        try:
            await set_init_script(context)
        except Exception as e:
            logger.warning(f"[fp] stealth init failed: {e}")

    if (policy.get("tls_ja3") or {}).get("enabled"):
        logger.warning("[fp] tls_ja3 enabled in policy, but Playwright does not support JA3 spoofing.")

    return browser, context, fingerprint, policy
