from typing import Dict, Any, Optional, List
import os
from pathlib import Path

DEFAULT_CONTEXT_OPTS: Dict[str, Any] = {
    # 禁用位置权限（不在 permissions 列表中 = 拒绝）
    # 移除 geolocation 以禁止浏览器请求位置信息
    # "permissions": ["geolocation"],  # 已禁用
    # "geolocation": {"longitude": 0, "latitude": 0},  # 已禁用
    "locale": "zh-CN",
    "timezone_id": "Asia/Shanghai",
    # 忽略HTTPS错误（某些平台可能需要）
    "ignore_https_errors": True,
}


def build_context_options(**overrides: Any) -> Dict[str, Any]:
    """返回带默认权限/时区的 context 配置，可用 storage_state 等覆盖。"""
    opts = DEFAULT_CONTEXT_OPTS.copy()
    opts.update(overrides)
    return opts



def build_browser_args() -> Dict[str, Any]:
    """
    返回 Playwright browser.launch() 的参数配置
    包括代理绕过设置以解决 ERR_PROXY_CONNECTION_FAILED

    注意：不要添加 --disable-extensions，这会导致浏览器崩溃或扩展无法加载
    """
    args = {
        "headless": False,
        "args": [
            "--disable-blink-features=AutomationControlled",
            # 沙箱不再在这里写死：由 with_chromium_sandbox 决定。
            # Windows 关闭沙箱（驱动追加恰好一份 --no-sandbox）；macOS 与
            # 具备 user namespace 的 Linux 开启沙箱，args 里不放关闭标记。
            "--disable-features=Geolocation",
            "--disable-geolocation",
        ],
    }

    # 如果环境变量中没有明确设置代理，则禁用代理
    # 这样可以避免 ERR_PROXY_CONNECTION_FAILED 错误
    if not os.getenv("HTTP_PROXY") and not os.getenv("HTTPS_PROXY"):
        args["args"].extend([
            "--no-proxy-server",
            "--proxy-bypass-list=*",
        ])

    # 只允许项目内浏览器组件（禁止系统 Chrome/Edge；Chrome for Testing 已禁用）
    from tools import project_browsers

    entry = project_browsers.default_executable("chromium")
    executable = entry["executablePath"] if entry else None
    if executable:
        args["executable_path"] = executable
    # 沙箱开关统一收口：可用时 chromium_sandbox=True 并去掉关闭标记；
    # 不可用时 chromium_sandbox=False，由驱动追加恰好一份 --no-sandbox。
    # 以 root 运行且沙箱可用时还要降权，否则 Chromium 直接拒绝启动。
    from myUtils.launch_sandbox import prepare_chromium_launch

    args, effective_exe = prepare_chromium_launch(
        args, executable_path=executable or "", profile_dir=args.get("user_data_dir")
    )
    args["executable_path"] = effective_exe or executable
    if not executable:
        args.pop("executable_path", None)
    return args


def build_firefox_args() -> Dict[str, Any]:
    """
    返回 Firefox browser.launch() 的参数配置（视频号专用）。

    路径探测走 `_firefox_executable_path()`（静默），找不到也不打印"路径无效"类警告，
    避免在浏览器自适应解析时制造噪音（Firefox 未安装/已卸载在 patchright 下是常态）。
    """
    args: Dict[str, Any] = {
        "headless": False,
        "args": [],
        "firefox_user_prefs": {"permissions.default.geo": 2},
    }
    ep = _firefox_executable_path()
    if ep:
        args["executable_path"] = ep
        print(f"✅ 使用 Firefox 浏览器: {ep}")
    from myUtils.launch_sandbox import with_firefox_sandbox
    return with_firefox_sandbox(args)


# ============================================
# 浏览器自适应「各自匹配兼容」公共入口
# ============================================
# 背景：历史遗留 uploader 里出现了「这个平台用 Firefox、那个用 Chromium」的
# 硬编码选择。patchright 只维护 Chromium（自身 Firefox build 本机常未安装，
# 且 patchright 无法驱动系统 Firefox），因此硬编码 `playwright.firefox` 的平台
# 一旦系统 Firefox 卸载/缺失就会直接失败。
#
# 这里提供统一启动器：引擎和可执行文件只来自 project_browsers
# （平台偏好 / active 组件）。缺组件就报错，不回退到系统浏览器、
# channel=chromium 或 Playwright 自带的 Chrome for Testing。
#
# 注意：本函数不注入任何 init script（patchright + 本机 Chrome 152 下，任何
# context.add_init_script(...) 都会导致后续 page.goto 报 net::ERR_CONNECTION_REFUSED）。

def _firefox_executable_path() -> Optional[str]:
    """项目内 patchright Firefox 组件（禁止系统 Firefox）。"""
    from tools import project_browsers

    entry = project_browsers.default_executable("firefox")
    return entry["executablePath"] if entry else None


def _apply_headless(opts: Dict[str, Any], headless: bool) -> Dict[str, Any]:
    merged = dict(opts)
    merged["headless"] = headless
    return merged


_NO_PROXY_ARG_FLAGS = ("--no-proxy-server", "--proxy-bypass-list=*")
_FIREFOX_BINARY_NAMES = ("firefox", "camoufox")


def _is_firefox_binary(path: Any) -> bool:
    return any(name in Path(str(path)).name.lower() for name in _FIREFOX_BINARY_NAMES)


def _launch_for_engine(engine: str, extra_launch: Dict[str, Any]) -> Dict[str, Any]:
    """Drop caller options built for the other engine.

    Callers pass build_browser_args() (a Chromium binary and -- flags) even when the
    platform resolves to Firefox; Firefox then launches Chrome with Juggler args.
    """
    launch = dict(extra_launch)
    path = launch.get("executable_path")
    if path and _is_firefox_binary(path) != (engine == "firefox"):
        launch.pop("executable_path")
    if engine == "firefox":
        launch.pop("channel", None)
        if "args" in launch:
            launch["args"] = [a for a in launch["args"] or [] if not str(a).startswith("--")]
    return launch


def _executable_engine(path: Any) -> Optional[str]:
    """Engine a browser binary belongs to, or None when its name doesn't say."""
    name = Path(str(path)).name.lower()
    if "firefox" in name:
        return "firefox"
    if any(token in name for token in ("chrome", "chromium", "edge", "brave", "vivaldi", "opera", "arc")):
        return "chromium"
    return None


def _build_launch_opts(
    engine: str,
    headless: bool,
    extra_args: Optional[List[str]],
    proxy: Optional[Dict[str, Any]],
    extra_launch: Dict[str, Any],
) -> Dict[str, Any]:
    """
    组装 launch() 参数：
    - 以 build_browser_args()/build_firefox_args() 为基座（自动带本机可用的可执行文件、
      常用安全参数、默认直连/no-proxy），保持「现状优先（chromium 可用）」。
    - 显式 proxy 时去掉 no-proxy 参数并透传 proxy（避免代理被绕过）。
    - extra_args 追加到 args。
    - extra_launch（平台自定义 launch 参数：channel/executable_path/args/ignore_default_args/...）最后透传，
      优先于基座；若平台 pin 了 channel/executable_path，则去掉基座里的 executable_path 避免冲突。
      与目标引擎不符的可执行文件和 Chromium 参数会被丢弃。
    """
    opts = build_browser_args() if engine == "chromium" else build_firefox_args()

    if proxy:
        opts["args"] = [
            a for a in (opts.get("args") or []) if a not in _NO_PROXY_ARG_FLAGS
        ]
        opts["proxy"] = proxy

    if extra_args:
        if engine == "firefox":
            extra_args = [a for a in extra_args if not str(a).startswith("--")]
        opts["args"] = list(opts.get("args") or []) + list(extra_args)

    extra_launch = _launch_for_engine(engine, extra_launch or {})
    if extra_launch:
        # Uploaders pass LOCAL_CHROME_PATH without knowing the engine. A binary of
        # the other engine exits at once, so it must not override the resolved one.
        pinned = extra_launch.get("executable_path")
        if pinned and _executable_engine(pinned) not in (None, engine):
            extra_launch = {k: v for k, v in extra_launch.items() if k != "executable_path"}
        if ("channel" in extra_launch) or ("executable_path" in extra_launch):
            opts.pop("executable_path", None)
        opts.update(extra_launch)

    opts["headless"] = headless
    return opts


def _resolved_component(platform: Optional[str], browser: str) -> Dict[str, Any]:
    """唯一解析：project_browsers。显式引擎也必须落到项目内组件，解析不到就报错。"""
    from tools import project_browsers

    normalized = str(browser or "auto").strip().lower()
    if normalized not in {"auto", "chromium", "firefox"}:
        normalized = "auto"
    if normalized == "auto":
        return project_browsers.resolve_for_platform(platform)
    if platform and project_browsers.is_strict_platform_preference(platform):
        # 显式引擎与平台固定组件不一致时，resolve 抛错，不悄悄换引擎。
        return project_browsers.resolve_for_platform(platform, normalized)
    entry = project_browsers.default_executable(normalized)
    if entry is None:
        raise project_browsers.PlatformBrowserUnavailable(
            f"已指定用 {normalized}，但没有已安装的项目内 {normalized} 组件；"
            "请先在 设置 → 浏览器管理 下载该组件（不会改用系统浏览器或其他引擎）。"
        )
    return entry


def _launch_opts_for_component(
    entry: Dict[str, Any],
    *,
    platform: Optional[str],
    headless: bool,
    extra_args: Optional[List[str]],
    proxy: Optional[Dict[str, Any]],
    extra_launch: Dict[str, Any],
) -> tuple[str, Dict[str, Any]]:
    """用解析到的项目组件覆盖调用方的 executable_path / channel。"""
    from myUtils.launch_sandbox import prepare_chromium_launch, with_firefox_sandbox

    engine = str(entry.get("kind") or "chromium")
    if engine not in {"chromium", "firefox"}:
        engine = "chromium"
    exe = str(entry["executablePath"])
    caller = dict(extra_launch or {})
    caller_exe = caller.get("executable_path")
    caller_channel = caller.get("channel")
    if (caller_exe and str(caller_exe) != exe) or caller_channel:
        label = platform or "browser"
        print(
            f"ℹ️ [browser] {label} 使用项目组件 {entry.get('id')}，"
            "忽略调用方传入的 executable_path/channel"
        )
    opts = _build_launch_opts(engine, headless, extra_args, proxy, caller)
    opts.pop("channel", None)
    opts["executable_path"] = exe
    if engine == "firefox":
        opts = with_firefox_sandbox(opts)
    else:
        # 沙箱开关 +（root 下的）降权启动统一收口，持久化档案同样要降权。
        opts, effective_exe = prepare_chromium_launch(
            opts,
            executable_path=exe,
            profile_dir=opts.get("user_data_dir"),
        )
        opts["executable_path"] = effective_exe
    return engine, opts


def is_platform_browser_pinned(platform: Optional[str], browser: str = "auto") -> bool:
    """该次启动是否受平台显式选择约束（约束时不允许回退到其他组件 / 引擎）。"""
    if not platform or str(browser or "auto").strip().lower() != "auto":
        return False
    from tools import project_browsers

    return project_browsers.is_strict_platform_preference(platform)


def resolve_browser_launch_opts(
    *,
    platform: Optional[str] = None,
    browser: str = "auto",
    headless: bool = False,
    extra_args: Optional[List[str]] = None,
    proxy: Optional[Dict[str, Any]] = None,
    **extra_launch: Any,
) -> tuple[str, Dict[str, Any]]:
    """解析项目内组件并组装 launch() 参数。

    返回 (engine, launch_opts)，engine ∈ {'chromium','firefox'}。
    browser='auto' 走 project_browsers.resolve_for_platform（平台固定组件、
    active 组件、平台默认引擎，缺了就报错）。
    browser='chromium'/'firefox' 只用该引擎的项目内组件，缺失则报错。
    不回退到系统浏览器、channel 或 Playwright 自带浏览器。不注入 init script。
    """
    entry = _resolved_component(platform, browser)
    return _launch_opts_for_component(
        entry,
        platform=platform,
        headless=headless,
        extra_args=extra_args,
        proxy=proxy,
        extra_launch=extra_launch,
    )


def diagnose_launch_failure(exc: Exception) -> str:
    """用自定义算法判断浏览器启动失败的疑似原因（发布失败时优先自查，再套内置方案）。"""
    msg = str(exc)
    low = msg.lower()
    if (
        "executable doesn't exist" in low
        or "executable does not exist" in low
        or "no such file" in low
        or "filenotfounderror" in low.replace(" ", "")
    ):
        return "配置的浏览器可执行文件不存在/路径无效（executable_path）"
    if (
        "has not been installed" in low
        or "browser not found" in low
        or "install" in low
        or "missing browser" in low
    ):
        return "该浏览器组件未安装（请安装该组件；不会自动改用其他浏览器）"
    if (
        "process failed to launch" in low
        or "target closed" in low
        or "browser has been closed" in low
        or "crashed" in low
    ):
        return "浏览器进程启动失败/被关闭（版本或参数不兼容）"
    if "connection" in low and ("refused" in low or "reset" in low):
        return "网络连接被拒（可能是 init script / 代理 / DNS 问题）"
    if "vtable" in low or "renderer" in low or "segmentation" in low:
        return "浏览器渲染内核崩溃（多为版本不兼容）"
    return f"未知的启动失败：{msg[:200]}"


async def launch_optional_browser(
    playwright,
    *,
    platform: Optional[str] = None,
    browser: str = "auto",
    headless: bool = False,
    extra_args: Optional[List[str]] = None,
    proxy: Optional[Dict[str, Any]] = None,
    **extra_launch: Any,
) -> Any:
    """按 resolve_browser_launch_opts 启动浏览器。失败即报错，不换组件、不换引擎。

    发布中的账号走 persona 后端时，改用它固定的 profile，不回退到本机浏览器：
    换一个浏览器发布正是平台判定新设备的原因，宁可失败也不静默换身份。
    """
    from myUtils.persona_publish_browser import open_persona_browser, persona_account_for_publish

    persona_account = persona_account_for_publish()
    if persona_account:
        from platforms.publish_verification import attach_browser
        return attach_browser(
            await open_persona_browser(persona_account, platform=platform, headless=headless, proxy=proxy)
        )

    engine, opts = resolve_browser_launch_opts(
        platform=platform,
        browser=browser,
        headless=headless,
        extra_args=extra_args,
        proxy=proxy,
        **extra_launch,
    )
    try:
        from platforms.publish_verification import attach_browser
        return attach_browser(await getattr(playwright, engine).launch(**opts))
    except Exception as e:
        diagnose = diagnose_launch_failure(e)
        component = opts.get("executable_path") or engine
        print(f"⚠️ [browser] {engine} 启动失败: {diagnose}")
        raise RuntimeError(
            f"项目内浏览器启动失败（{component}，未改用其他浏览器或系统浏览器）：{diagnose} -> {e}"
        ) from e


async def launch_persistent_browser_context(
    playwright,
    *,
    platform: Optional[str] = None,
    browser: str = "auto",
    **launch_options: Any,
) -> Any:
    """Capability-aware persistent context launcher."""
    engine, resolved = resolve_browser_launch_opts(
        platform=platform,
        browser=browser,
        headless=bool(launch_options.pop("headless", False)),
        **launch_options,
    )
    from platforms.publish_verification import attach_context
    if not resolved.get("headless", False):
        for key in ("viewport", "screen", "device_scale_factor", "is_mobile"):
            resolved.pop(key, None)
        resolved["no_viewport"] = True
    return attach_context(await getattr(playwright, engine).launch_persistent_context(**resolved))


async def connect_browser_over_cdp(playwright, cdp_url: str, *, platform: Optional[str] = None) -> Any:
    """Attach through CDP with an explicit Chromium capability guard."""
    engine, _ = resolve_browser_launch_opts(platform=platform, browser="auto", headless=False)
    if engine != "chromium":
        raise RuntimeError(
            f"平台 {platform or 'unknown'} 当前选择 {engine}，但 CDP attach 仅支持 Chromium；"
            "请将该平台浏览器切换为 Chromium 后重试。"
        )
    return await playwright.chromium.connect_over_cdp(cdp_url)


# ============================================
# 单账号绑定持久化浏览器
# ============================================

class PersistentBrowserManager:
    """
    持久化浏览器管理器
    为每个账号创建独立的浏览器用户数据目录，实现持久化

    特点：
    - 每个账号有独立的 user_data_dir
    - 保留 Cookie、LocalStorage、登录状态等
    - 自动集成设备指纹
    """

    def __init__(self, base_dir: Optional[Path] = None):
        if base_dir is None:
            try:
                from fastapi_app.core.config import settings
                base_dir = Path(settings.BROWSER_PROFILES_DIR)
            except Exception:
                try:
                    from config.conf import BASE_DIR
                    base_dir = Path(BASE_DIR) / "browser_profiles"
                except Exception:
                    base_dir = Path(__file__).resolve().parents[1] / "browser_profiles"

        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def get_user_data_dir(self, account_id: str, platform: str, user_id: Optional[str] = None) -> Path:
        """
        获取账号的持久化浏览器数据目录

        Args:
            account_id: 账号 ID（兜底使用）
            platform: 平台名称
            user_id: 平台用户ID（优先使用，确保账号唯一性）

        Returns:
            Path: 用户数据目录路径

        Note:
            每个账号只有一个持久化目录，格式：{platform}_{user_id} 或 {platform}_{account_id}
        """
        if not user_id:
            raise ValueError("user_id is required for persistent profile naming")
        identifier = user_id
        user_dir = self.base_dir / f"{platform}_{identifier}"
        user_dir.mkdir(parents=True, exist_ok=True)

        return user_dir

    def build_persistent_context_options(
        self,
        account_id: str,
        platform: str,
        user_id: Optional[str] = None,
        apply_fingerprint: bool = True,
        **overrides: Any
    ) -> Dict[str, Any]:
        """
        构建持久化浏览器上下文配置

        Args:
            account_id: 账号 ID（兜底使用）
            platform: 平台名称
            user_id: 平台用户ID（优先使用）
            apply_fingerprint: 是否应用设备指纹
            **overrides: 额外的配置覆盖

        Returns:
            Dict: Playwright 上下文配置
        """
        # 基础配置
        opts = DEFAULT_CONTEXT_OPTS.copy()

        # 应用设备指纹
        if apply_fingerprint:
            try:
                from myUtils.device_fingerprint import device_fingerprint_manager

                fingerprint = device_fingerprint_manager.get_or_create_fingerprint(
                    account_id=account_id,
                    platform=platform,
                    user_id=user_id
                )

                opts = device_fingerprint_manager.apply_to_context(fingerprint, opts)
            except Exception as e:
                print(f"⚠️ 应用设备指纹失败: {e}")

        # 应用额外配置
        opts.update(overrides)

        return opts

    async def get_init_scripts(
        self,
        account_id: str,
        platform: str,
        user_id: Optional[str] = None
    ) -> list[str]:
        """
        获取需要注入的初始化脚本

        Args:
            account_id: 账号 ID（兜底使用）
            platform: 平台名称
            user_id: 平台用户ID（优先使用）

        Returns:
            List[str]: 初始化脚本列表
        """
        scripts = []

        # 添加设备指纹脚本
        try:
            from myUtils.device_fingerprint import device_fingerprint_manager

            fingerprint = device_fingerprint_manager.get_or_create_fingerprint(
                account_id=account_id,
                platform=platform,
                user_id=user_id
            )

            script = device_fingerprint_manager.get_init_script(fingerprint)
            scripts.append(script)
        except Exception as e:
            print(f"⚠️ 获取设备指纹脚本失败: {e}")

        return scripts

    def cleanup_user_data(self, account_id: str, platform: str, user_id: Optional[str] = None) -> bool:
        """
        清理账号的浏览器数据（谨慎使用）

        Args:
            account_id: 账号 ID（兜底使用）
            platform: 平台名称
            user_id: 平台用户ID（优先使用）

        Returns:
            bool: 是否成功
        """
        import shutil

        if not user_id:
            print("WARNING: missing user_id; skip persistent profile cleanup")
            return False
        identifier = user_id
        user_dir = self.base_dir / f"{platform}_{identifier}"

        try:
            if user_dir.exists():
                shutil.rmtree(user_dir)
                print(f"✅ 已删除持久化配置: {user_dir}")
                return True
            else:
                print(f"⚠️ 持久化配置不存在: {user_dir}")
                return False
        except Exception as e:
            print(f"❌ 清理失败: {e}")
            return False

    def list_all_profiles(self) -> List[Dict[str, Any]]:
        """
        列出所有持久化浏览器配置文件

        Returns:
            List[Dict]: 包含 platform, account_id, path, size_mb 的列表
        """
        import os
        profiles = []

        if not self.base_dir.exists():
            return profiles

        for item in self.base_dir.iterdir():
            if not item.is_dir():
                continue

            # 解析目录名 (格式: platform_account_id)
            parts = item.name.split('_', 1)
            if len(parts) == 2:
                platform, account_id = parts

                # 计算目录大小
                total_size = 0
                try:
                    for dirpath, dirnames, filenames in os.walk(item):
                        for filename in filenames:
                            filepath = Path(dirpath) / filename
                            if filepath.exists():
                                total_size += filepath.stat().st_size
                except Exception:
                    total_size = 0

                profiles.append({
                    "platform": platform,
                    "account_id": account_id,
                    "path": str(item),
                    "size_bytes": total_size,
                    "size_mb": round(total_size / 1024 / 1024, 2)
                })

        return profiles

    def cleanup_old_profiles(self, days: int = 30) -> int:
        """
        清理超过指定天数未使用的持久化配置

        Args:
            days: 天数阈值

        Returns:
            int: 清理的目录数量
        """
        import time
        import shutil

        if not self.base_dir.exists():
            return 0

        current_time = time.time()
        threshold = days * 24 * 3600
        cleaned = 0

        for item in self.base_dir.iterdir():
            if not item.is_dir():
                continue

            try:
                # 检查最后修改时间
                mtime = item.stat().st_mtime
                if current_time - mtime > threshold:
                    shutil.rmtree(item)
                    print(f"✅ 已清理旧配置: {item.name} (超过{days}天未使用)")
                    cleaned += 1
            except Exception as e:
                print(f"❌ 清理失败 {item.name}: {e}")

        return cleaned

    def get_total_size(self) -> Dict[str, Any]:
        """
        获取所有持久化配置的总大小

        Returns:
            Dict: 包含 total_bytes, total_mb, total_gb, profile_count
        """
        profiles = self.list_all_profiles()
        total_bytes = sum(p["size_bytes"] for p in profiles)

        return {
            "total_bytes": total_bytes,
            "total_mb": round(total_bytes / 1024 / 1024, 2),
            "total_gb": round(total_bytes / 1024 / 1024 / 1024, 2),
            "profile_count": len(profiles),
            "profiles": profiles
        }


# 全局实例
persistent_browser_manager = PersistentBrowserManager()
