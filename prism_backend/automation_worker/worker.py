"""
Automation Worker 独立进程
专门处理浏览器自动化任务，与 FastAPI 解耦

架构优势：
1. 独立的事件循环，不受 uvicorn reload 影响
2. 稳定的 Playwright 运行环境
3. 支持长时间运行的浏览器会话
4. 可独立重启，不影响 API 服务
"""
import sys
import asyncio
import os
import platform
import contextlib
import glob
import traceback
import json
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs
from pathlib import Path
from typing import Dict, Any, Optional
from loguru import logger
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse
import uvicorn
from dotenv import load_dotenv
import uuid


def _is_drive_root(path: Path) -> bool:
    try:
        return len(path.parts) <= 1
    except Exception:
        return False


def _looks_like_app_root(path: Path) -> bool:
    if (path / "prism_backend").exists() or (path / "backend").exists():
        return True
    if (path / "prismenv").exists() and (path / "browsers").exists():
        return True
    return False


def _search_app_root(start: Path) -> Path | None:
    for candidate in [start, *start.parents]:
        if _is_drive_root(candidate):
            continue
        name = candidate.name.lower()
        if name in {"prism_backend", "backend"}:
            return candidate.parent
        if _looks_like_app_root(candidate):
            return candidate
    return None


def _resolve_app_root() -> Path:
    env_root = os.getenv("PRISM_APP_ROOT") or os.getenv("PRISM_RESOURCES_PATH")
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        frozen_root = _search_app_root(Path(sys.executable).resolve().parent)
        if frozen_root:
            return frozen_root
    repo_root = _search_app_root(Path(__file__).resolve().parents[1].parent)
    if repo_root:
        return repo_root
    return Path(__file__).resolve().parents[1].parent


_APP_ROOT = _resolve_app_root()


def _resolve_executable_path_legacy_unused() -> str | None:
    # 1. 优先从环境变量读取（Electron 打包模式）
    env_path = os.getenv("LOCAL_CHROME_PATH")
    if env_path and Path(env_path).exists():
        return env_path

    # 2. 从 config.conf 读取（开发模式）
    try:
        from config.conf import LOCAL_CHROME_PATH, APP_ROOT # type: ignore
        if LOCAL_CHROME_PATH:
            p = Path(str(LOCAL_CHROME_PATH))
            if not p.is_absolute():
                p = Path(APP_ROOT) / p
            if p.exists():
                return str(p)
    except Exception:
        pass

    # 3. 兜底：手动检测 browsers 目录
    # 特别针对用户指定的路径模式
    try:
        common_paths = [
            str(_APP_ROOT / "browsers" / "chromium" / "chromium-1161" / "chrome-win" / "chrome.exe"),
            str(_APP_ROOT / "browsers" / "chrome-for-testing" / "chrome-143.0.7499.169" / "chrome-win64" / "chrome.exe"),
            str(_APP_ROOT / "browsers" / "firefox" / "firefox-1495" / "firefox" / "firefox.exe"),
        ]
        for cp in common_paths:
            if Path(cp).exists():
                return cp
    except Exception:
        pass
        
    return None

# 设置正确的事件循环策略（Windows）
# Playwright 需要 asyncio subprocess 支持（Windows 上由 ProactorEventLoop 提供）。
def _resolve_executable_path() -> str | None:
    try:
        from tools.browser_provider_registry import active_provider_executable
        active = active_provider_executable("chromium")
        if active:
            return str(active)
    except Exception:
        pass

    def _normalize(raw: str | Path | None) -> Path | None:
        if not raw:
            return None
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = _APP_ROOT / candidate
        return candidate.resolve()

    def _is_legacy_bundled_chrome(candidate: Path) -> bool:
        normalized = str(candidate).replace("/", "\\").lower()
        return (
            "\\browsers\\chromium\\chromium-" in normalized
            or "\\browsers\\chrome-for-testing\\" in normalized
        )

    def _find_matching(patterns: tuple[str, ...]) -> Path | None:
        browser_root = _APP_ROOT / "browsers"
        for pattern in patterns:
            matches = sorted(glob.glob(str(browser_root / pattern)))
            if matches:
                return Path(matches[-1]).resolve()
        return None

    preferred_chrome = _find_matching(("chromium/hibbiki-*/Chrome-bin/chrome.exe",))

    env_path = _normalize(os.getenv("LOCAL_CHROME_PATH"))
    if env_path and env_path.exists():
        if preferred_chrome and _is_legacy_bundled_chrome(env_path):
            return str(preferred_chrome)
        return str(env_path)

    try:
        from config.conf import LOCAL_CHROME_PATH, APP_ROOT  # type: ignore

        if LOCAL_CHROME_PATH:
            configured_path = Path(str(LOCAL_CHROME_PATH))
            if not configured_path.is_absolute():
                configured_path = Path(APP_ROOT) / configured_path
            if configured_path.exists():
                if preferred_chrome and _is_legacy_bundled_chrome(configured_path):
                    return str(preferred_chrome)
                return str(configured_path.resolve())
    except Exception:
        pass

    fallback = _find_matching(
        (
            "chromium-*/chrome-win64/chrome.exe",
            "chromium-*/chrome-win/chrome.exe",
            "chromium/hibbiki-*/Chrome-bin/chrome.exe",
            "chromium/chromium-*/chrome-win64/chrome.exe",
            "chromium/chromium-*/chrome-win/chrome.exe",
            "chrome-for-testing/chrome-*/chrome-win64/chrome.exe",
        )
    )
    return str(fallback) if fallback else None


if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    logger.info("[Worker] Set WindowsProactorEventLoopPolicy for Playwright")

# 添加项目根目录到路径
sys.path.insert(0, str(Path(__file__).parent.parent))

from utils.runtime_temp import ensure_project_temp
_RUNTIME_TEMP_DIR = ensure_project_temp(_APP_ROOT)


# 加载环境变量（根目录 `.env` 优先，`prism_backend/.env` 作为补充）
_BASE_DIR = Path(__file__).resolve().parent.parent  # prism_backend
_ROOT_ENV = _APP_ROOT / ".env"
if _ROOT_ENV.exists():
    # Keep pm2/Electron-provided env values authoritative.
    load_dotenv(_ROOT_ENV, override=False)


def _env_bool(name: str, default: bool) -> bool:
    if name == "PLAYWRIGHT_HEADLESS":
        from config.conf import get_playwright_headless
        return get_playwright_headless(default)
    raw = os.getenv(name)
    if raw is None:
        return default
    raw = raw.strip().lower()
    if raw in {"1", "true", "yes", "y", "on"}:
        return True
    if raw in {"0", "false", "no", "n", "off"}:
        return False
    return default

# 导入平台适配器
from app_new.platforms.tencent import TencentAdapter
from app_new.platforms.douyin import DouyinAdapter
from app_new.platforms.douyin_http import DouyinHttpAdapter
from app_new.platforms.kuaishou import KuaishouAdapter
from app_new.platforms.xiaohongshu import XiaohongshuAdapter
from app_new.platforms.bilibili import BilibiliAdapter
from app_new.platforms.base import LoginStatus

# 创建 FastAPI 应用
app = FastAPI(title="Automation Worker", version="1.0.0")

# Ensure bundled Playwright Chromium exists on worker host.
@app.on_event("startup")
async def _startup_bootstrap_playwright():
    # 如果已经设置了 LOCAL_CHROME_PATH（Electron 打包模式），跳过 Playwright bootstrap
    local_chrome = _resolve_executable_path()
    if local_chrome:
        logger.info(f"[Worker] Using LOCAL_CHROME_PATH: {local_chrome}")
        logger.info(f"[Worker] Skipping Playwright Chromium bootstrap")
        return

    try:
        from utils.automation_bootstrap import ensure_playwright_chromium_installed

        auto_install = os.getenv("PLAYWRIGHT_AUTO_INSTALL", "1").strip().lower() not in {"0", "false", "no", "off"}
        r = await asyncio.to_thread(ensure_playwright_chromium_installed, auto_install=auto_install)
        logger.info(f"[Worker] PLAYWRIGHT_BROWSERS_PATH={r.browsers_path}")
        if not r.installed:
            logger.warning(f"[Worker] Chromium not ready: {r.error}")
    except Exception as e:
        logger.warning(f"[Worker] Playwright bootstrap failed (ignored): {e}")

# 全局会话存储
sessions: Dict[str, Dict[str, Any]] = {}
sessions_lock = asyncio.Lock()
_cleanup_task: asyncio.Task | None = None

# 平台适配器映射
from app_new.platforms.browser_manual import TikTokBrowserAdapter, YouTubeBrowserAdapter, BilibiliBrowserAdapter

PLATFORM_ADAPTERS = {
    "tiktok": TikTokBrowserAdapter,
    "youtube": YouTubeBrowserAdapter,
    "tencent": TencentAdapter,
    "channels": TencentAdapter,  # alias for WeChat Channels
    "douyin": DouyinAdapter,
    "kuaishou": KuaishouAdapter,
    "xiaohongshu": XiaohongshuAdapter,
    "bilibili": BilibiliBrowserAdapter,
}


class EnrichAccountRequest(BaseModel):
    platform: str = Field(..., description="平台名称 (tencent/douyin/kuaishou/xiaohongshu/bilibili)")
    storage_state: Dict[str, Any] = Field(default_factory=dict, description="Playwright storage_state JSON")
    account_id: str | None = Field(default=None, description="账号ID(用于设备指纹)")
    # None => 使用环境变量 `PLAYWRIGHT_HEADLESS` 的默认值
    headless: bool | None = Field(default=None, description="是否无头模式（None 表示使用 PLAYWRIGHT_HEADLESS）")
    timeout_ms: int = Field(default=30000, description="页面加载超时(ms)")


class OpenCreatorCenterRequest(BaseModel):
    platform: str = Field(..., description="平台名称 (tencent/channels/douyin/kuaishou/xiaohongshu/bilibili)")
    storage_state: Dict[str, Any] = Field(..., description="Playwright storage_state JSON")
    account_id: str | None = Field(default=None, description="账号ID(用于设备指纹)")
    apply_fingerprint: bool = Field(default=True, description="是否应用设备指纹")
    headless: bool | None = Field(default=None, description="是否无头模式（None 表示使用 PLAYWRIGHT_HEADLESS）")
    timeout_ms: int = Field(default=60000, description="页面加载超时(ms)")
    expires_in: int = Field(default=3600, description="会话保留时间(秒)")
    url: str | None = Field(default=None, description="可选，直接打开的 URL")


class CreatorSecUidRequest(BaseModel):
    platform: str = Field(..., description="platform name (douyin only)")
    storage_state: Dict[str, Any] = Field(..., description="Playwright storage_state JSON")
    account_id: str | None = Field(default=None, description="account id (fingerprint)")
    headless: bool | None = Field(default=None, description="headless mode (None => env default)")
    timeout_ms: int = Field(default=30000, description="page load timeout (ms)")
    input_selector: str | None = Field(default=None, description="input selector to trigger sec_uid request")


_PLATFORM_PROFILE_URL = {
    "tencent": "https://channels.weixin.qq.com/platform",
    "channels": "https://channels.weixin.qq.com/platform",
    "douyin": "https://creator.douyin.com/creator-micro/home",
    "kuaishou": "https://cp.kuaishou.com/profile",
    "xiaohongshu": "https://creator.xiaohongshu.com/new/home",
    "bilibili": "https://member.bilibili.com/platform/home",
    "tiktok": "https://www.tiktok.com/tiktokstudio",
    "youtube": "https://studio.youtube.com",
    # 微博只有账号/数据能力（无发布链路）：打开个人主页判断登录态即可
    "weibo": "https://weibo.com/",
    # 微信公众号 / 服务号：用账号 Cookie 打开微信公众平台后台
    "wechat_mp": "https://mp.weixin.qq.com/",
}

# 创作者中心「打开账号」默认定位到发布视频上传页（仅影响 creator/open）
# 注：youtube 用 www.youtube.com/upload（会重定向到 studio 频道 content?d=ud 上传界面），
# 直接访问 studio.youtube.com/upload 会显示 "Oops, something went wrong."
_CREATOR_UPLOAD_URL = {
    "tiktok": "https://www.tiktok.com/tiktokstudio/upload",
    "youtube": "https://www.youtube.com/upload",
}

_CHANNELS_LOGIN_TEXT_MARKERS = (
    "扫码登录",
    "微信扫码登录",
    "请使用微信扫码",
    "登录后继续",
    "登录后可使用更多功能",
)

_CHANNELS_LOGGED_IN_TEXT_MARKERS = (
    "发表视频",
    "直播管理",
    "数据中心",
    "创作者中心",
    "视频号助手",
)

# 快手创作者中心：未登录时页面仍停在 cp.kuaishou.com/profile（URL 不含 login），
# 需靠 DOM 文本识别（"立即登录"），否则会被误判为在线。
_KUAISHOU_LOGIN_TEXT_MARKERS = (
    "立即登录",
    "扫码登录",
    "请登录",
    "登录后继续",
    "打开快手App扫码",
)

_KUAISHOU_LOGGED_IN_TEXT_MARKERS = (
    "作品管理",
    "内容管理",
    "数据中心",
    "发布作品",
    "粉丝",
    "作品数",
    "昨日播放",
    "创作者服务",
)


async def _safe_page_text(page, max_chars: int = 1200) -> str:
    try:
        text = await page.locator("body").inner_text(timeout=3000)
    except Exception:
        return ""
    text = " ".join(text.split())
    return text[:max_chars]


# ── 导航瞬断兜底 ──────────────────────────────────────────────────────────────
# Chromium 在 fake-IP TUN（Clash/mihomo）下会偶发报域名解析失败：
#   Page.goto: net::ERR_NAME_NOT_RESOLVED at https://channels.weixin.qq.com/platform
# 同一域名稍后重试即可正常解析（实测 2026-11-10）。一次瞬断不应让整个
# 「打开创作中心」直接 500，因此对这类网络类错误做有限次重试。
_TRANSIENT_NAV_MARKERS = (
    "ERR_NAME_NOT_RESOLVED",
    "ERR_NAME_RESOLUTION_FAILED",
    "ERR_CONNECTION_RESET",
    "ERR_CONNECTION_CLOSED",
    "ERR_CONNECTION_ABORTED",
    "ERR_NETWORK_CHANGED",
    "ERR_INTERNET_DISCONNECTED",
    "ERR_ADDRESS_UNREACHABLE",
    "ERR_EMPTY_RESPONSE",
)


def _is_transient_nav_error(message: str) -> bool:
    """是否为可重试的网络瞬断（DNS 失败、连接被重置等）。"""
    text = message or ""
    return any(marker in text for marker in _TRANSIENT_NAV_MARKERS)


async def _goto_with_retry(page, url: str, *, wait_until: str = "domcontentloaded",
                           timeout: int | None = None, attempts: int = 3,
                           backoff: float = 0.8):
    """page.goto + 瞬断重试。

    仅重试网络类错误；加载超时/脚本错误立即抛出，避免把慢页面等成两倍时长。
    """
    attempts = max(1, int(attempts))
    for attempt in range(1, attempts + 1):
        try:
            return await page.goto(url, wait_until=wait_until, timeout=timeout)
        except Exception as exc:
            if attempt >= attempts or not _is_transient_nav_error(str(exc)):
                raise
            logger.warning(
                f"[Worker] Transient navigation failure {attempt}/{attempts} url={url}: "
                f"{str(exc).splitlines()[0][:200]}"
            )
            await asyncio.sleep(backoff * attempt)
    raise RuntimeError(f"navigation failed: {url}")  # pragma: no cover - 循环内必然 return/raise


async def _page_has_any_selector(page, selectors: tuple[str, ...]) -> bool:
    for selector in selectors:
        try:
            if await page.locator(selector).count():
                return True
        except Exception:
            continue
    return False


async def _classify_channels_login_state(page) -> tuple[str, str]:
    final_url = page.url or ""
    parsed = urlparse(final_url)
    path = (parsed.path or "/").rstrip("/") or "/"
    page_text = await _safe_page_text(page)

    if "login" in final_url.lower() or (parsed.netloc == "channels.weixin.qq.com" and path in {"/", "/login.html"}):
        return "session_expired", f"Redirected to login entry: {final_url}"

    if any(marker in page_text for marker in _CHANNELS_LOGIN_TEXT_MARKERS):
        return "session_expired", f"Detected login prompt on page: {final_url}"

    if path.startswith("/platform"):
        return "logged_in", f"Reached creator platform page: {final_url}"

    if await _page_has_any_selector(page, ("#finder-uid-copy", ".finder-uniq-id-wrap span", "text=发表视频", "text=直播管理", "text=数据中心")):
        return "logged_in", f"Detected creator console markers on page: {final_url}"

    if any(marker in page_text for marker in _CHANNELS_LOGGED_IN_TEXT_MARKERS):
        return "logged_in", f"Detected creator console text on page: {final_url}"

    return "error", f"Unable to classify channels login state: {final_url}"


async def _classify_kuaishou_login_state(page) -> tuple[str, str]:
    """判断快手创作者中心登录态（靠 DOM 文本，而非仅 URL）。

    快手未登录时 URL 仍为 cp.kuaishou.com/profile 且不含 "login"，
    但页面含「立即登录」等标记；已登录则出现「作品管理/数据中心」等。
    """
    final_url = page.url or ""
    page_text = await _safe_page_text(page)

    if "login" in final_url.lower() or any(m in page_text for m in ("扫描登录", "扫码登录", "立即登录")):
        return "session_expired", f"Detected login prompt on kuaishou page: {final_url}"

    if any(m in page_text for m in _KUAISHOU_LOGGED_IN_TEXT_MARKERS):
        return "logged_in", f"Reached kuaishou creator console: {final_url}"

    if any(m in page_text for m in _KUAISHOU_LOGIN_TEXT_MARKERS):
        return "session_expired", f"Detected kuaishou login entry: {final_url}"

    return "error", f"Unable to classify kuaishou login state: {final_url}"


_DOUYIN_LOGIN_TEXT_MARKERS = ("扫码登录", "验证码登录", "密码登录", "我是创作者", "我是MCN机构")
_DOUYIN_LOGGED_IN_TEXT_MARKERS = ("发布视频", "作品管理", "数据中心", "内容管理", "互动管理", "粉丝数")


async def _classify_douyin_login_state(page) -> tuple[str, str]:
    """判断抖音创作者中心登录态（靠 DOM 文本，而非仅 URL）。

    抖音 cookie 失效时 URL 仍停留在 creator.douyin.com/creator-micro/home，
    页面直接渲染「我是创作者 / 扫码登录 / 验证码登录」登录框，仅看 URL 会误判为在线。
    """
    final_url = page.url or ""
    if "login" in final_url.lower() or "passport" in final_url.lower():
        return "session_expired", f"Redirected to douyin login: {final_url}"

    # 登录框/控制台都是异步渲染，最多等几秒直到出现任一标记
    page_text = ""
    for _ in range(8):
        page_text = await _safe_page_text(page, max_chars=5000)
        if any(m in page_text for m in _DOUYIN_LOGIN_TEXT_MARKERS + _DOUYIN_LOGGED_IN_TEXT_MARKERS):
            break
        await asyncio.sleep(1)

    if sum(m in page_text for m in _DOUYIN_LOGIN_TEXT_MARKERS) >= 2:
        return "session_expired", f"Detected douyin login form: {final_url}"
    if any(m in page_text for m in _DOUYIN_LOGGED_IN_TEXT_MARKERS):
        return "logged_in", f"Reached douyin creator console: {final_url}"
    return "error", f"Unable to classify douyin login state: {final_url}"


def _append_sec_uid_log(message: str) -> None:
    try:
        log_root = Path(__file__).resolve().parents[1] / "logs"
        log_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        with (log_root / "sec_uid_worker.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {message}\n")
    except Exception:
        pass


async def _apply_storage_state(context, storage_state: Dict[str, Any]) -> None:
    if not storage_state:
        return
    cookies = storage_state.get("cookies") or []
    if isinstance(cookies, list) and cookies:
        safe_cookies = [c for c in cookies if isinstance(c, dict)]
        if safe_cookies:
            await context.add_cookies(safe_cookies)

    origins = storage_state.get("origins") or []
    if not isinstance(origins, list) or not origins:
        return
    local_storage_map: Dict[str, Dict[str, str]] = {}
    for origin in origins:
        if not isinstance(origin, dict):
            continue
        origin_url = origin.get("origin")
        if not origin_url:
            continue
        items = {}
        for entry in origin.get("localStorage") or []:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            value = entry.get("value")
            if not name:
                continue
            items[str(name)] = "" if value is None else str(value)
        if items:
            local_storage_map[str(origin_url)] = items
    if not local_storage_map:
        return
    payload = json.dumps(local_storage_map, ensure_ascii=True)
    script = (
        "(() => {"
        f"const itemsByOrigin = {payload};"
        "try {"
        "  const origin = window.location.origin;"
        "  const items = itemsByOrigin[origin];"
        "  if (!items) return;"
        "  for (const [k, v] of Object.entries(items)) {"
        "    try { localStorage.setItem(k, v); } catch (e) {}"
        "  }"
        "} catch (e) {}"
        "})();"
    )
    await context.add_init_script(script)


@app.post("/admin/reload-workspace")
async def reload_workspace():
    """工作区切换后重启本进程，让它按新工作区重新解析 settings。

    不能就地 reload：进程里已 `from ...config import settings` 的模块都持有
    旧对象，reload 不会更新它们（实测 API 仍读到旧工作区）。容器内没有 PM2
    也没有 docker socket，因此用非 0 退出码主动退出：restart: unless-stopped
    只在异常退出时重启容器。
    """
    import asyncio as _asyncio
    import sys as _sys

    async def _exit_soon() -> None:
        await _asyncio.sleep(1.0)
        try:
            _sys.stdout.flush()
            _sys.stderr.flush()
        except Exception:
            pass
        os._exit(75)

    _asyncio.create_task(_exit_soon())
    return {"success": True, "message": "worker 将重启以应用新工作区", "pid": os.getpid()}


@app.get("/health")
async def health_check():
    """健康检查"""
    try:
        loop = asyncio.get_running_loop()
        loop_type = loop.__class__.__name__
    except Exception:
        loop_type = "unknown"

    return {
        "status": "ok",
        "service": "automation-worker",
        "pid": os.getpid(),
        "python": sys.version.split(" ")[0],
        "platform": platform.platform(),
        "event_loop_policy": asyncio.get_event_loop_policy().__class__.__name__,
        "event_loop": loop_type,
    }


@app.get("/debug/playwright")
async def debug_playwright(headless: bool | None = None):
    """
    调试：尝试启动并关闭一次 Chromium，用于定位 Playwright/浏览器环境问题。
    """
    try:
        if headless is None:
            headless = _env_bool("PLAYWRIGHT_HEADLESS", True)
        from utils.automation_provider import async_playwright
        from myUtils.browser_context import launch_optional_browser

        pw = await async_playwright().start()
        launch_kwargs: Dict[str, Any] = {"headless": headless}
        executable_path = _resolve_executable_path()
        if executable_path:
            launch_kwargs["executable_path"] = executable_path
        browser = await launch_optional_browser(pw, headless=headless, **{k: v for k, v in launch_kwargs.items() if k != "headless"})
        await browser.close()
        await pw.stop()
        return {"success": True}
    except Exception as e:
        err = str(e) or repr(e) or type(e).__name__
        logger.error(f"[Worker] debug_playwright failed: {err}", exc_info=True)
        return JSONResponse(status_code=500, content={"success": False, "error": err})


# Launches are serialized only for one account, never across independent accounts.
_creator_account_locks: dict[tuple[str, str], asyncio.Lock] = {}


def _current_creator_browser_id() -> str:
    """创作者中心当前会启动的组件 id。解析失败时返回空串，调用方不得复用旧会话。"""
    try:
        from tools import project_browsers
        return str(project_browsers.resolve_for_creator_center().get("id") or "")
    except Exception:
        return ""


async def _wait_for_login_state(page, platform_code: str,
                                stable_seconds: float = 4.0,
                                max_seconds: float = 12.0,
                                interval: float = 0.8) -> tuple[str, str]:
    """等待 SPA 完成跳转后再判定登录态。

    视频号 / 抖音的创作平台先返回 200，客户端脚本随后才决定是否跳登录页；
    `_classify_channels_login_state` 里「路径以 /platform 开头即已登录」只是 URL 层
    信号，跳转前必然成立，直接采信就会把「马上要被踢走」判成在线（实测：页面已经
    停在 login.html，接口却返回 success）。

    因此只把「登录失效」当终局信号，立即返回；「已登录」必须稳定持续
    `stable_seconds` 秒才采信，超时仍未翻转才认为真的在线。
    """
    classify = {
        "channels": _classify_channels_login_state,
        "tencent": _classify_channels_login_state,
        "douyin": _classify_douyin_login_state,
        "kuaishou": _classify_kuaishou_login_state,
    }[platform_code]

    loop = asyncio.get_running_loop()
    started = loop.time()
    first_logged_in: Optional[float] = None
    last: tuple[str, str] = ("error", "unclassified")

    while True:
        state, reason = await classify(page)
        last = (state, reason)
        now = loop.time()
        if state == "session_expired":
            return state, reason
        if state == "logged_in":
            if first_logged_in is None:
                first_logged_in = now
            elif now - first_logged_in >= stable_seconds:
                # 已经稳定在线足够久，不会再被踢到登录页
                return state, reason
        else:
            # 页面还没稳定（可能正在跳转），重置稳定计时
            first_logged_in = None
        if now - started >= max_seconds:
            return last
        await asyncio.sleep(interval)


def _is_weibo_visitor_sub(value: Any) -> bool:
    """Weibo guest/visitor SUB cookies start with ``_2Ak`` (authenticated ones use ``_2A25``)."""
    return str(value or "").strip().startswith("_2Ak")


def _weibo_cookies_logged_in(cookies: Any) -> bool:
    """Return True iff cookies contain a non-empty, non-visitor Weibo ``SUB`` cookie."""
    if not isinstance(cookies, (list, tuple)):
        return False
    for item in cookies:
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or "") != "SUB":
            continue
        val = str(item.get("value") or "").strip()
        if val and not _is_weibo_visitor_sub(val):
            return True
    return False


async def _creator_login_problem(platform_code: str, page) -> Optional[tuple[str, str]]:
    """打开/复用创作者中心后判断登录态；有问题返回 (状态, 原因)，正常返回 None。

    首次打开和「复用已有会话」都必须走这里。原来复用分支直接返回 success，
    于是 cookie 失效、页面停在 login.html 时前端仍显示「已连接」，用户看到的是
    一个打不开的窗口。

    注意：视频号 / 抖音的创作平台是 SPA，`goto` 到 /platform 时 HTTP 层已经 200，
    客户端脚本随后才决定跳不跳登录页。只看一眼 URL 会把「马上要被踢走」判成已登录，
    所以先等状态落定再判断。
    """
    if platform_code in ("channels", "tencent", "douyin", "kuaishou"):
        state, reason = await _wait_for_login_state(page, platform_code)
        return state, reason
    if platform_code == "bilibili":
        # 未登录会被 passport 接走；这条检查在重构前就有，不能漏。
        current_url = (page.url or "").lower()
        if "passport.bilibili.com" in current_url or "passport.bilibili" in current_url:
            return "session_expired", f"Redirected to bilibili passport: {page.url}"
    if platform_code in ("tiktok", "youtube"):
        await page.wait_for_timeout(2500)  # 等待可能的登录跳转落定
        current_url = (page.url or "").lower()
        if platform_code == "youtube":
            redirected = (
                "accounts.google.com" in current_url
                or "/signin" in current_url
                or ("youtube.com" in current_url and "studio.youtube.com" not in current_url)
            )
        else:
            redirected = (
                "login" in current_url
                or ("tiktok.com" in current_url and "tiktokstudio" not in current_url and "creator" not in current_url)
            )
        if redirected:
            return "session_expired", f"Redirected to login page: {page.url}"
    if platform_code == "weibo":
        # 微博未登录时可能跳转到 passport.weibo.com/visitor/visitor 或 weibo.com/newlogin
        # 并只种下游客 SUB（_2Ak...）；必须结合 URL 与真实登录态 SUB 判定。
        wait_fn = getattr(page, "wait_for_timeout", None)
        if callable(wait_fn):
            with contextlib.suppress(Exception):
                await wait_fn(1500)
        current_url = (getattr(page, "url", "") or "").lower()
        if any(marker in current_url for marker in ("passport.weibo.com", "signin", "signup", "login.php")):
            return "session_expired", f"Redirected to weibo login: {page.url}"
        ctx = getattr(page, "context", None)
        cookies_fn = getattr(ctx, "cookies", None) if ctx is not None else None
        if callable(cookies_fn):
            try:
                cookies = await cookies_fn()
            except Exception:
                cookies = None
            if cookies is not None and not _weibo_cookies_logged_in(cookies):
                return "session_expired", f"Weibo session is guest/unauthenticated: {page.url}"
        elif "newlogin" in current_url:
            return "session_expired", f"Redirected to weibo guest page: {page.url}"
    return None


@app.post("/creator/open")
async def open_creator_center(req: OpenCreatorCenterRequest):
    if not req.account_id:
        return await _open_creator_center(req)
    key = ((req.platform or "").strip().lower(), req.account_id)
    lock = _creator_account_locks.setdefault(key, asyncio.Lock())
    async with lock:
        # 同一组件才复用页面，避免切换创作者中心浏览器后仍停在旧进程里。
        current_browser = _current_creator_browser_id()
        for sid, existing in list(sessions.items()):
            if not (existing.get("type") == "creator_center" and
                    existing.get("account_id") == req.account_id and
                    existing.get("platform") == key[0]):
                continue
            page = existing.get("page")
            same_browser = bool(existing.get("browser_id")) and existing.get("browser_id") == current_browser
            if same_browser and page is not None and not page.is_closed():
                target = req.url or _CREATOR_UPLOAD_URL.get(key[0]) or _PLATFORM_PROFILE_URL.get(key[0])
                if target != existing.get("profile_url"):
                    await _goto_with_retry(page, target, wait_until="domcontentloaded", timeout=req.timeout_ms)
                    existing["profile_url"] = target
                # 复用也要校验登录态：cookie 失效时页面会停在登录页，
                # 原来这里无条件返回 success，前端会显示「已连接」但窗口打不开。
                problem = await _creator_login_problem(key[0], page)
                if problem is not None and problem[0] != "logged_in":
                    state, reason = problem
                    logger.error(f"[Worker] Creator center reuse failed login check: {reason}")
                    await _cleanup_session(sid, existing)
                    sessions.pop(sid, None)
                    return JSONResponse(status_code=401 if state == "session_expired" else 500, content={
                        "success": False,
                        "error": "Login required: cookies may be expired or invalid" if state == "session_expired"
                                 else "Unable to confirm creator login state",
                        "detail": reason,
                    })
                existing["created_at"] = asyncio.get_running_loop().time()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(page.bring_to_front(), timeout=0.8)
                return {"success": True, "data": {"session_id": sid, "url": target,
                        "reused": True, "persistent": existing.get("persistent", False)}}
            await _cleanup_session(sid, existing)
            sessions.pop(sid, None)
        return await _open_creator_center(req)


async def _open_creator_center(req: OpenCreatorCenterRequest):
    """
    打开创作者中心（使用 storage_state 复用登录态）。

    说明：该接口会在运行本服务的机器上打开浏览器窗口（headless=false 时）。
    """
    backend = owned_session = pw = browser = context = None
    try:
        platform_code = (req.platform or "").strip().lower()
        profile_url = (req.url or "").strip() or _CREATOR_UPLOAD_URL.get(platform_code) or _PLATFORM_PROFILE_URL.get(platform_code)
        if not profile_url:
            return JSONResponse(status_code=400, content={"success": False, "error": f"Unsupported platform: {req.platform}"})

        headless = req.headless
        if headless is None:
            headless = _env_bool("PLAYWRIGHT_HEADLESS", True)

        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import create_context_with_policy

        from fastapi_app.services.creator_runtime import start_creator_browser
        backend, owned_session, pw, browser, context = await start_creator_browser(
            platform_code, req.account_id, headless, req.storage_state
        )

        # 对于持久化上下文，复用已有的页面而不是创建新页面（避免 about:blank）
        pages = context.pages
        if pages:
            page = pages[0]
            logger.info(f"[Worker] Reusing existing page: {page.url}")
            await _goto_with_retry(page, profile_url, wait_until="domcontentloaded", timeout=req.timeout_ms)
        else:
            page = await context.new_page()
            logger.info(f"[Worker] Created new page, navigating to {profile_url}")
            await _goto_with_retry(page, profile_url, wait_until="domcontentloaded", timeout=req.timeout_ms)

        # 🔧 调试：记录最终的页面 URL 和 Cookie 数量
        final_url = page.url
        final_cookies = await context.cookies()
        logger.info(f"[Worker] Page loaded: url={final_url}, cookies={len(final_cookies)}")

        # 打开后统一判定登录态：cookie 失效时页面会停在登录页/首页，
        # 返回 401 让前端明确提示「需要重新登录」，而不是给一个打不开的窗口。
        problem = await _creator_login_problem(platform_code, page)
        if problem is not None and problem[0] != "logged_in":
            state, reason = problem
            logger.error(f"[Worker] Creator center login check failed: {reason}")
            try:
                screenshot_path = Path("logs") / f"channels_login_redirect_{req.account_id}.png"
                screenshot_path.parent.mkdir(exist_ok=True)
                await page.screenshot(path=str(screenshot_path), full_page=False)
                logger.info(f"[Worker] Screenshot saved: {screenshot_path}")
            except Exception:
                pass
            with contextlib.suppress(Exception):
                await page.close()
            with contextlib.suppress(Exception):
                await context.close()
            with contextlib.suppress(Exception):
                await browser.close()
            with contextlib.suppress(Exception):
                if backend is not None and owned_session is not None:
                    await backend.stop(owned_session)
                else:
                    await pw.stop()
            return JSONResponse(status_code=401 if state == "session_expired" else 500, content={
                "success": False,
                "error": ("Login required: cookies may be expired or invalid"
                          if state == "session_expired" else "Unable to confirm creator login state"),
                "detail": reason,
            })


        # A restored persistent profile can open other blank tabs or windows.
        # Surface the actual creator tab on the shared desktop, without closing them.
        with contextlib.suppress(Exception):
            await asyncio.wait_for(page.bring_to_front(), timeout=0.8)
        session_id = f"creator_{uuid.uuid4().hex[:12]}"
        now = asyncio.get_running_loop().time()
        async with sessions_lock:
            sessions[session_id] = {
                "type": "creator_center",
                "created_at": now,
                "expires_in": float(req.expires_in),
                "pw": pw,
                "browser": browser,
                "context": context,
                "page": page,
                "profile_url": profile_url,
                "persistent": bool(req.account_id),
                "owned_backend": backend,
                "owned_browser_session": owned_session,
                "account_id": req.account_id,
                "platform": platform_code,
                "browser_id": _current_creator_browser_id(),
            }

        logger.info(f"[Worker] Creator center opened: platform={platform_code} session={session_id}")
        return {"success": True, "data": {"session_id": session_id, "url": profile_url,
                "reused": False, "persistent": bool(req.account_id)}}

    except Exception as e:
        with contextlib.suppress(Exception):
            if backend is not None and owned_session is not None:
                await backend.stop(owned_session)
            else:
                if context is not None: await context.close()
                if browser is not None: await browser.close()
                if pw is not None: await pw.stop()
        err = str(e) or type(e).__name__
        logger.error(f"[Worker] Open creator center failed: {err}", exc_info=True)
        return JSONResponse(status_code=500, content={"success": False, "error": err})


@app.post("/creator/sec-uid")
async def fetch_creator_sec_uid(req: CreatorSecUidRequest):
    """Fetch Douyin sec_uid by opening creator center with storage_state."""
    try:
        platform_code = (req.platform or "").strip().lower()
        if platform_code != "douyin":
            return JSONResponse(status_code=400, content={"success": False, "error": "sec_uid only supported for douyin"})

        profile_url = _PLATFORM_PROFILE_URL.get(platform_code)
        if not profile_url:
            return JSONResponse(status_code=400, content={"success": False, "error": "Missing profile url"})

        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import create_context_with_policy

        headless = req.headless if req.headless is not None else _env_bool("PLAYWRIGHT_HEADLESS", True)
        _append_sec_uid_log(f"start account_id={req.account_id} headless={headless} url={profile_url}")
        pw = await async_playwright().start()
        browser = None
        context = None
        try:
            browser, context, _, _ = await create_context_with_policy(
                pw,
                platform=platform_code,
                account_id=req.account_id,
                headless=headless,
                storage_state=req.storage_state,
                force_ephemeral=bool(req.storage_state),
                launch_kwargs={},
            )
            _append_sec_uid_log("context created")
            page = await context.new_page()
            sec_uid_future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()

            async def _capture_from_response(resp) -> None:
                try:
                    url = resp.url
                    if "/aweme/v1/creator/check/user/" in url:
                        qs = parse_qs(urlparse(url).query)
                        sec_uid_val = (qs.get("sec_uid") or [None])[0]
                        if sec_uid_val and not sec_uid_future.done():
                            sec_uid_future.set_result(sec_uid_val)
                        return
                    if "/passport/user_info/get_sec_ts/" in url:
                        data = await resp.json()
                        if isinstance(data, dict):
                            for key in ("sec_uid", "secUid"):
                                sec_uid_val = data.get(key)
                                if sec_uid_val and not sec_uid_future.done():
                                    sec_uid_future.set_result(str(sec_uid_val))
                                    return
                            user_info = data.get("user_info")
                            if isinstance(user_info, dict):
                                for key in ("sec_uid", "secUid"):
                                    sec_uid_val = user_info.get(key)
                                    if sec_uid_val and not sec_uid_future.done():
                                        sec_uid_future.set_result(str(sec_uid_val))
                                        return
                except Exception:
                    pass

            def _on_response(resp) -> None:
                asyncio.create_task(_capture_from_response(resp))

            page.on("response", _on_response)
            _append_sec_uid_log("response listener attached")

            await page.goto(profile_url, timeout=req.timeout_ms, wait_until="domcontentloaded")
            _append_sec_uid_log(f"page loaded url={page.url}")
            await asyncio.sleep(0.2)

            sec_uid = None
            try:
                sec_uid = await asyncio.wait_for(sec_uid_future, timeout=1.2)
            except Exception:
                sec_uid = None

            _append_sec_uid_log(f"done sec_uid={sec_uid}")
            return {"success": True, "data": {"sec_uid": sec_uid}}
        finally:
            with contextlib.suppress(Exception):
                if context:
                    await context.close()
            with contextlib.suppress(Exception):
                if browser:
                    await browser.close()
            with contextlib.suppress(Exception):
                await pw.stop()
    except Exception as e:
        err = str(e) or type(e).__name__
        _append_sec_uid_log(f"error {err} traceback={traceback.format_exc()}")
        logger.error(f"[Worker] fetch_creator_sec_uid failed: {err}", exc_info=True)
        return JSONResponse(status_code=500, content={"success": False, "error": err})


class CheckLoginStatusRequest(BaseModel):
    """检查账号登录状态请求"""
    account_ids: list[str] | None = Field(default=None, description="账号ID列表(为空则检查下一批)")
    batch_size: int = Field(default=5, ge=1, le=100, description="批量检查数量")


@app.post("/creator/check-login-status")
async def check_login_status_batch(req: CheckLoginStatusRequest):
    """
    批量检查账号登录状态（高并发，直接在Worker内部实现）

    - 如果提供 account_ids，则检查指定账号
    - 如果不提供，则使用轮询策略检查下一批账号
    - 使用高并发 asyncio.gather() 检查
    - 完全在Worker内部实现，无需调用外部 login_status_checker
    """
    try:
        if req.account_ids:
            # 指定账号检查
            logger.info(f"[Worker] 检查指定账号登录状态: {req.account_ids}")
            stats = await _check_specific_accounts_status(req.account_ids)
        else:
            # 轮询策略检查 - 直接在Worker内部实现
            logger.info(f"[Worker] 轮询检查下一批账号登录状态 (batch_size={req.batch_size})")
            stats = await _check_batch_accounts_rotation(batch_size=req.batch_size)

        return {
            "success": True,
            "logged_in": stats["logged_in"],
            "session_expired": stats["session_expired"],
            "errors": stats["errors"],
            "details": stats["details"],
        }

    except Exception as e:
        err = str(e) or type(e).__name__
        logger.error(f"[Worker] check_login_status_batch failed: {err}", exc_info=True)
        return JSONResponse(status_code=500, content={"success": False, "error": err})


async def _check_batch_accounts_rotation(batch_size: int = 5) -> dict:
    """轮询检查下一批账号（直接在Worker内部实现）"""
    from myUtils.cookie_manager import cookie_manager
    from myUtils.login_status_checker import login_status_checker

    # 使用 login_status_checker 的轮询索引
    batch = login_status_checker.get_next_batch_accounts(batch_size)

    if not batch:
        return {
            "checked": 0,
            "logged_in": 0,
            "session_expired": 0,
            "errors": 0,
            "skipped": 0,
            "details": [],
        }

    logger.info(f"[Worker] 开始轮询检查 {len(batch)} 个账号 (直接在Worker内部)")

    # 高并发检查 - 直接调用 Worker 内部方法
    tasks = [
        _check_single_account_login_worker(
            account_id=acc.get("account_id"),
            platform=acc.get("platform"),
            cookie_file=acc.get("cookie_file"),
        )
        for acc in batch
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)

    # 处理结果
    processed_results = []
    for i, result in enumerate(results):
        if isinstance(result, Exception):
            account = batch[i]
            processed_results.append({
                "account_id": account.get("account_id"),
                "platform": account.get("platform"),
                "login_status": "error",
                "error": str(result),
            })
            logger.error(f"[Worker] 检查异常: {account.get('account_id')} - {result}")
        else:
            processed_results.append(result)

    # 统计结果
    stats = {
        "checked": len(processed_results),
        "logged_in": sum(1 for r in processed_results if r["login_status"] == "logged_in"),
        "session_expired": sum(1 for r in processed_results if r["login_status"] == "session_expired"),
        "errors": sum(1 for r in processed_results if r["login_status"] == "error"),
        "skipped": sum(1 for r in processed_results if r["login_status"] == "skipped"),
        "details": processed_results,
    }

    logger.info(
        f"[Worker] 轮询检查完成: "
        f"总数={stats['checked']}, 在线={stats['logged_in']}, "
        f"掉线={stats['session_expired']}, 错误={stats['errors']}, 跳过={stats['skipped']}"
    )

    return stats


def _platform_login_state_for_url(platform: str, final_url: str) -> str:
    """根据打开创作者中心后的最终 URL 判断登录态。

    - youtube：被踢到 Google 登录页（accounts.google.com / /signin）才算掉线；
                停留在 studio.youtube.com 域内即视为已登录。
    - tiktok：被踢到 login 页或普通 tiktok.com 首页（非 tiktokstudio/creator）才算掉线；
                停留在 tiktokstudio / creator 域内即视为已登录。
    - 其它平台：最终 URL 含 "login" 视为掉线，否则已登录。
    """
    url = (final_url or "").lower()
    if platform == "youtube":
        if "accounts.google.com" in url or "/signin" in url:
            return "session_expired"
        # 停在 studio 频道页/内容页/上传页均视为已登录
        return "logged_in" if ("studio.youtube.com" in url or "youtube.com" in url) else "error"
    if platform == "tiktok":
        if "login" in url:
            return "session_expired"
        if "tiktok.com" in url and "tiktokstudio" not in url and "creator" not in url and "video" not in url:
            return "session_expired"
        return "logged_in"
    if platform == "weibo":
        # 微博未登录会被踢到 passport.weibo.com/sso/signin、weibo.com/login.php
        # 或注册页；已登录通常停留在 weibo.com / weibo.com/u/<uid> / weibo.com/ajax/...
        if (
            "passport.weibo.com" in url
            or "signin" in url
            or "signup" in url
            or "login" in url
        ):
            return "session_expired"
        return "logged_in" if "weibo.com" in url else "error"
    if platform == "wechat_mp":
        # 微信公众号 / 服务号：登录后会跳转到 mp.weixin.qq.com/cgi-bin/home?token=...
        if "mp.weixin.qq.com/cgi-bin/home" in url and "token=" in url:
            return "logged_in"
        if "mp.weixin.qq.com" in url:
            return "session_expired"
        return "error"
    return "session_expired" if "login" in url else "logged_in"


async def _check_single_account_login_worker(account_id: str, platform: str, cookie_file: str) -> dict:
    """Check a single account login status inside the worker."""
    import json
    import random
    from myUtils.cookie_manager import cookie_manager

    result = {
        "account_id": account_id,
        "platform": platform,
        "login_status": "unknown",
        "error": None,
    }

    if platform == "bilibili":
        result["login_status"] = "skipped"
        result["error"] = "Bilibili login status is skipped"
        return result

    creator_urls = {
        "douyin": "https://creator.douyin.com/creator-micro/home",
        "xiaohongshu": "https://creator.xiaohongshu.com/new/home",
        "kuaishou": "https://cp.kuaishou.com/profile",
        "channels": "https://channels.weixin.qq.com/platform/home",
        "tencent": "https://channels.weixin.qq.com/platform/home",
        "tiktok": "https://www.tiktok.com/tiktokstudio",
        "youtube": "https://studio.youtube.com",
        # 微博：登录态停留在 weibo.com，未登录会跳 passport/signin
        "weibo": "https://weibo.com/",
        # 微信公众号 / 服务号：带有效 cookie 访问首页会自动跳 /cgi-bin/home?token=...
        "wechat_mp": "https://mp.weixin.qq.com/",
    }

    creator_url = creator_urls.get(platform)
    if not creator_url:
        result["login_status"] = "error"
        result["error"] = f"Unsupported platform: {platform}"
        return result

    cookie_file_path = cookie_manager._resolve_cookie_path(cookie_file)
    if not cookie_file_path.exists():
        result["login_status"] = "error"
        result["error"] = "Cookie file not found"
        return result

    try:
        with open(cookie_file_path, "r", encoding="utf-8") as f:
            storage_state = json.load(f)
    except Exception as e:
        result["login_status"] = "error"
        result["error"] = f"Failed to read cookie file: {e}"
        return result

    browser = None
    context = None
    page = None
    pw = None
    try:
        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import create_context_with_policy

        pw = await async_playwright().start()
        browser, context, _, _ = await create_context_with_policy(
            pw,
            platform=platform,
            account_id=None,
            headless=True,
            storage_state=storage_state,
            force_ephemeral=True,
            disable_proxy=True,
            launch_kwargs={},
        )

        page = await context.new_page()
        logger.info(f"[Worker] Checking {platform} account: {account_id}")
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=30000)

        await asyncio.sleep(random.uniform(1, 2))
        final_url = page.url
        result["final_url"] = final_url

        if platform in {"channels", "tencent"}:
            login_state, reason = await _classify_channels_login_state(page)
            result["login_status"] = "logged_in" if login_state == "logged_in" else "session_expired" if login_state == "session_expired" else "error"
            result["error"] = None if result["login_status"] == "logged_in" else reason
        elif platform == "kuaishou":
            # 快手未登录时 URL 仍为 cp.kuaishou.com/profile（无 login），需 DOM 文本判断
            login_state, reason = await _classify_kuaishou_login_state(page)
            result["login_status"] = "logged_in" if login_state == "logged_in" else "session_expired" if login_state == "session_expired" else "error"
            result["error"] = None if result["login_status"] == "logged_in" else reason
        elif platform == "douyin":
            # 抖音掉线时 URL 不变，只渲染登录框，需 DOM 文本判断
            login_state, reason = await _classify_douyin_login_state(page)
            result["login_status"] = "logged_in" if login_state == "logged_in" else "session_expired" if login_state == "session_expired" else "error"
            result["error"] = None if result["login_status"] == "logged_in" else reason
        elif platform == "weibo":
            # 微博游客页（newlogin / visitor）会种下 _2Ak 游客 SUB；必须同时校验 URL 与真实登录态 SUB。
            url_lower = (final_url or "").lower()
            weibo_cookies = await context.cookies()
            if any(m in url_lower for m in ("passport.weibo.com", "signin", "signup", "login.php")):
                result["login_status"] = "session_expired"
                result["error"] = "redirected to login"
            elif not _weibo_cookies_logged_in(weibo_cookies):
                result["login_status"] = "session_expired"
                result["error"] = "weibo visitor cookie only (not logged in)"
            elif "weibo.com" in url_lower:
                result["login_status"] = "logged_in"
                result["error"] = None
            else:
                result["login_status"] = "error"
                result["error"] = f"unexpected weibo url: {final_url}"
        else:
            # 其它平台按 URL 判定登录态（tiktok/youtube 用域内精确判断，其余看是否跳转登录）
            result["login_status"] = _platform_login_state_for_url(platform, final_url)
            result["error"] = None if result["login_status"] == "logged_in" else "redirected to login" if result["login_status"] == "session_expired" else result.get("error")

        if result["login_status"] == "logged_in":
            logger.info(f"[Worker] Account {account_id} ({platform}) is logged in")
        elif result["login_status"] == "session_expired":
            logger.warning(f"[Worker] Account {account_id} ({platform}) session expired")
        else:
            logger.error(f"[Worker] Account {account_id} ({platform}) status check failed: {result['error']}")

    except Exception as e:
        result["login_status"] = "error"
        result["error"] = str(e)
        logger.error(f"[Worker] {account_id} check failed: {e}")
    finally:
        try:
            if page:
                await page.close()
            if context:
                await context.close()
            if browser:
                await browser.close()
            if pw:
                await pw.stop()
        except Exception as e:
            logger.warning(f"[Worker] Cleanup failed: {e}")

    if result["login_status"] in {"logged_in", "session_expired"}:
        try:
            from myUtils.login_status_checker import login_status_checker

            login_status_checker.update_login_status(account_id, platform, result["login_status"])
        except Exception as e:
            logger.warning(f"[Worker] Failed to persist login status for {account_id}: {e}")

    return result


async def _check_specific_accounts_status(account_ids: list[str]) -> dict:
    """检查指定账号的登录状态(高并发，直接在Worker内部实现)"""
    from myUtils.cookie_manager import cookie_manager

    # 获取指定账号信息
    all_accounts = cookie_manager.list_flat_accounts()
    target_accounts = [
        acc for acc in all_accounts
        if acc.get("account_id") in account_ids and acc.get("platform") != "bilibili"
    ]

    if not target_accounts:
        return {
            "checked": 0,
            "logged_in": 0,
            "session_expired": 0,
            "errors": 0,
            "skipped": 0,
            "details": [],
        }

    count_text = f"{len(target_accounts)} 个账号" if len(target_accounts) > 1 else "账号"
    logger.info(f"[Worker] 开始检查指定的 {count_text}: {[a.get('account_id') for a in target_accounts]}")

    # 并发检查（多个账号时才并发）
    tasks = [
        _check_single_account_login_worker(
            account_id=acc.get("account_id"),
            platform=acc.get("platform"),
            cookie_file=acc.get("cookie_file"),
        )
        for acc in target_accounts
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)

    # 处理结果
    processed_results = []
    for i, result in enumerate(results):
        if isinstance(result, Exception):
            account = target_accounts[i]
            processed_results.append({
                "account_id": account.get("account_id"),
                "platform": account.get("platform"),
                "login_status": "error",
                "error": str(result),
            })
            logger.error(f"[Worker] 检查异常: {account.get('account_id')} - {result}")
        else:
            processed_results.append(result)

    # 统计结果
    stats = {
        "checked": len(processed_results),
        "logged_in": sum(1 for r in processed_results if r["login_status"] == "logged_in"),
        "session_expired": sum(1 for r in processed_results if r["login_status"] == "session_expired"),
        "errors": sum(1 for r in processed_results if r["login_status"] == "error"),
        "skipped": sum(1 for r in processed_results if r["login_status"] == "skipped"),
        "details": processed_results,
    }

    logger.info(
        f"[Worker] 指定账号检查完成: "
        f"总数={stats['checked']}, 在线={stats['logged_in']}, "
        f"掉线={stats['session_expired']}, 错误={stats['errors']}, 跳过={stats['skipped']}"
    )

    return stats


@app.delete("/creator/close/{session_id}")
async def close_creator_center(session_id: str):
    try:
        async with sessions_lock:
            s = sessions.get(session_id)
        if not s:
            return JSONResponse(status_code=404, content={"success": False, "error": "Session not found"})

        await _cleanup_session(session_id, s)
        async with sessions_lock:
            sessions.pop(session_id, None)
        return {"success": True}
    except Exception as e:
        err = str(e) or type(e).__name__
        logger.error(f"[Worker] Close creator center failed: {err}", exc_info=True)
        return JSONResponse(status_code=500, content={"success": False, "error": err})


@app.post("/creator/close-all")
async def close_all_creator_centers():
    """切换创作者中心浏览器后立即生效：关闭所有活跃的创作者中心会话。"""
    async with sessions_lock:
        creator_ids = [sid for sid, s in sessions.items() if s.get("type") == "creator_center"]
    closed = 0
    errors = []
    for sid in creator_ids:
        try:
            async with sessions_lock:
                session = sessions.get(sid)
            if not session or session.get("type") != "creator_center":
                continue
            await _cleanup_session(sid, session)
            async with sessions_lock:
                sessions.pop(sid, None)
            closed += 1
        except Exception as e:
            errors.append(type(e).__name__)
            logger.error(f"[Worker] Close creator center {sid} failed", exc_info=True)
    if errors and closed == 0:
        return JSONResponse(status_code=500, content={"success": False, "closed": 0, "error": errors[0]})
    return {"success": True, "closed": closed, "errors": errors}


async def _cleanup_session(session_id: str, session: Dict[str, Any]) -> None:
    # Creator-center sessions own their Playwright lifecycle.
    if session.get("type") == "creator_center":
        owned_backend = session.get("owned_backend")
        owned_session = session.get("owned_browser_session")
        if owned_backend is not None and owned_session is not None:
            await owned_backend.stop(owned_session)
            return
        page = session.get("page")
        context = session.get("context")
        browser = session.get("browser")
        pw = session.get("pw")
        with contextlib.suppress(Exception):
            if page:
                await page.close()
        with contextlib.suppress(Exception):
            if context:
                await context.close()
        with contextlib.suppress(Exception):
            if browser:
                await browser.close()
        with contextlib.suppress(Exception):
            if pw:
                await pw.stop()
        logger.info(f"[Worker] Creator center session cleaned: {session_id}")
        return

    adapter = session.get("adapter")
    if adapter:
        await adapter.cleanup_session(session_id)


@app.post("/account/enrich")
async def enrich_account(req: EnrichAccountRequest):
    """
    使用 storage_state 重新打开平台页面，提取 user_id/name/avatar 等信息。
    用于“登录成功后信息补全”（DOM + Cookie），避免在 API 进程内运行 Playwright。
    """
    try:
        platform_code = (req.platform or "").lower()
        # QR login uses the pure-HTTP Douyin adapter; enrichment still needs
        # the legacy DOM extractor after loading the exported storage_state.
        adapter_class = DouyinAdapter if platform_code == "douyin" else PLATFORM_ADAPTERS.get(platform_code)
        if not adapter_class:
            return JSONResponse(status_code=400, content={"success": False, "error": f"Unsupported platform: {req.platform}"})

        profile_url = _PLATFORM_PROFILE_URL.get(platform_code)
        if not profile_url:
            return JSONResponse(status_code=400, content={"success": False, "error": f"No profile url for platform: {req.platform}"})

        from utils.automation_provider import async_playwright
        from myUtils.automation_context_factory import create_context_with_policy
        import inspect

        headless = req.headless if req.headless is not None else _env_bool("PLAYWRIGHT_HEADLESS", True)
        adapter = adapter_class(config={"headless": headless, "account_id": req.account_id})

        pw = await async_playwright().start()
        browser = None
        context = None
        try:
            browser, context, _, _ = await create_context_with_policy(
                pw,
                platform=platform_code,
                account_id=req.account_id,
                headless=headless,
                storage_state=req.storage_state,
                force_ephemeral=bool(req.storage_state),
                launch_kwargs={},
            )
            page = await context.new_page()
            await page.goto(profile_url, timeout=req.timeout_ms, wait_until="domcontentloaded")
            await asyncio.sleep(2)

            cookies_list = await context.cookies()

            user_info = None
            extract_fn = getattr(adapter, "_extract_user_info", None)
            if extract_fn:
                try:
                    sig = inspect.signature(extract_fn)
                    if len(sig.parameters) >= 4:
                        user_info = await extract_fn(page, cookies_list, req.storage_state)
                    else:
                        user_info = await extract_fn(page, cookies_list)
                except TypeError:
                    user_info = await extract_fn(page, cookies_list)
            else:
                user_info = None

            if not user_info:
                return {"success": True, "data": {"user_id": None, "name": None, "avatar": None, "extra": None}}

            return {
                "success": True,
                "data": {
                    "user_id": user_info.user_id,
                    "name": user_info.name,
                    "avatar": user_info.avatar,
                    "extra": user_info.extra,
                },
            }
        finally:
            with contextlib.suppress(Exception):
                if context:
                    await context.close()
            with contextlib.suppress(Exception):
                if browser:
                    await browser.close()
            with contextlib.suppress(Exception):
                await pw.stop()

    except Exception as e:
        err = str(e) or repr(e) or type(e).__name__
        logger.error(f"[Worker] enrich_account failed: {err}", exc_info=True)
        return JSONResponse(status_code=500, content={"success": False, "error": err})


@app.post("/qrcode/generate")
async def generate_qrcode(platform: str, account_id: str, headless: bool | None = None, mode: str = "browser", login_role: str = Query("creator", pattern="^(creator|mcn)$"), session_id: str | None = None):
    """
    生成登录二维码

    Args:
        platform: 平台名称 (tencent/douyin/kuaishou/xiaohongshu/bilibili)
        account_id: 账号ID
        headless: 是否无头模式
    """
    try:
        logger.info(f"[Worker] Generate QR: platform={platform} account={account_id}")

        if session_id:
            from automation_worker.remote_login import refresh_qrcode
            session = sessions.get(session_id)
            if not session or session.get('platform') != platform or session.get('account_id') != account_id:
                raise HTTPException(404, '原登录会话不存在，请重新开始登录')
            async with session.setdefault('interaction_lock', asyncio.Lock()):
                data = await refresh_qrcode(session, session_id)
            return {'success': True, 'data': data}

        # One active login attempt per platform/account. Starting a new QR for
        # the same account supersedes the old browser session, while different
        # accounts continue to run independently.
        stale_sessions = []
        async with sessions_lock:
            for stale_id, stale in list(sessions.items()):
                if (
                    stale.get("platform") == platform
                    and stale.get("account_id") == account_id
                    and stale.get("type") != "creator_center"
                ):
                    stale_sessions.append((stale_id, stale))
                    sessions.pop(stale_id, None)
        for stale_id, stale in stale_sessions:
            with contextlib.suppress(Exception):
                await _cleanup_session(stale_id, stale)
            logger.info(
                f"[Worker] Superseded stale QR session: platform={platform} "
                f"account={account_id} session={stale_id[:8]}"
            )

        # 获取平台适配器
        if platform == "douyin":
            # 抖音登录模式：browser=浏览器(正式/当前模拟) http=逆向HTTP(测试)
            _mode = (mode or "browser").strip().lower()
            adapter_class = DouyinHttpAdapter if _mode == "http" else DouyinAdapter
            logger.info(f"[Worker] 抖音登录模式: {_mode} -> adapter={adapter_class.__name__}")
        else:
            adapter_class = PLATFORM_ADAPTERS.get(platform)
        if not adapter_class:
            return JSONResponse(
                status_code=400,
                content={"success": False, "error": f"Unsupported platform: {platform}"}
            )

        if headless is None:
            from fastapi_app.services.login_headed import resolve_login_headless
            headless = resolve_login_headless(platform=platform, env_headless=_env_bool("PLAYWRIGHT_HEADLESS", True))

        # 创建适配器实例
        adapter = adapter_class(config={"headless": headless, "account_id": account_id, "login_role": login_role})

        # 生成二维码
        qr_data = await adapter.get_qrcode()

        # 存储会话信息
        async with sessions_lock:
            sessions[qr_data.session_id] = {
                "platform": platform,
                "account_id": account_id,
                "adapter": adapter,
                "qr_data": qr_data,
                "created_at": asyncio.get_running_loop().time(),
                "expires_in": 3600,  # Browser lifetime is independent of the QR's TTL.
                "interaction_lock": asyncio.Lock(),
            }

        logger.info(f"[Worker] QR generated: session={qr_data.session_id[:8]}")

        return {
            "success": True,
            "data": {
                "session_id": qr_data.session_id,
                "qr_url": qr_data.qr_url,
                "qr_image": qr_data.qr_image,
                "expires_in": qr_data.expires_in,
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        err = str(e) or type(e).__name__
        if isinstance(e, NotImplementedError) and sys.platform == "win32":
            err = (
                f"{err} (Windows asyncio subprocess 未启用；"
                f"policy={asyncio.get_event_loop_policy().__class__.__name__}；"
                "请使用 start_worker.bat 启动 Worker，勿用 reload)"
            )
        logger.error(f"[Worker] QR generation failed: {err}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": err}
        )


@app.get("/qrcode/status/{session_id}")
async def poll_qrcode_status(session_id: str):
    """
    轮询登录状态

    Args:
        session_id: 会话ID
    """
    try:
        # 检查会话是否存在
        async with sessions_lock:
            session = sessions.get(session_id)
        if not session:
            return JSONResponse(status_code=404, content={"success": False, "error": "Session not found or expired"})

        adapter = session["adapter"]

        # 轮询状态
        try:
            async with session.setdefault("interaction_lock", asyncio.Lock()):
                result = session.get("terminal_result")
                if result is None:
                    result = await asyncio.wait_for(adapter.poll_status(session_id), timeout=12.0)
                    if result.status in (LoginStatus.CONFIRMED, LoginStatus.FAILED, LoginStatus.EXPIRED):
                        # Publish the outcome before slow browser shutdown. Keep it
                        # briefly so a lost response can be retried without repolling
                        # a browser that has already been closed.
                        session["terminal_result"] = result
                        session["created_at"] = asyncio.get_running_loop().time()
                        session["expires_in"] = 3600 if result.status == LoginStatus.EXPIRED else 120
                        if result.status != LoginStatus.EXPIRED:
                            task = asyncio.create_task(_cleanup_session(session_id, session))
                            session["terminal_cleanup_task"] = task
                            task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)
                        logger.info(f"[Worker] Login result ready: {session_id[:8]} status={result.status.value}")
        except asyncio.TimeoutError:
            logger.warning(f"[Worker] QR poll timed out: session={session_id[:8]}")
            return {
                "success": True,
                "data": {
                    "status": LoginStatus.WAITING.value,
                    "message": "Login status check timed out; retry polling",
                    "cookies": None,
                    "user_info": None,
                    "full_state": None,
                },
            }

        # 登录成功/失败/过期才清理会话；风控(risk_control)保持会话让用户手动完成验证
        if result.status in (LoginStatus.CONFIRMED, LoginStatus.FAILED, LoginStatus.EXPIRED):
            pass  # Cleanup runs independently of the HTTP response above.
        elif result.status is LoginStatus.RISK_CONTROL:
            if result.verification and not session.get("sms_verification_started"):
                session["sms_verification_started"] = True
                session["created_at"] = asyncio.get_running_loop().time()
            logger.warning(f"[Worker] Risk control, session kept: {session_id[:8]} msg={result.message}")

        return {
            "success": True,
            "data": {
                "status": result.status.value,
                "message": result.message,
                "cookies": result.cookies,
                # Worker-only recovery metadata. Backend must never pass this or cookies to the UI.
                "sms_callback": session.get("sms_callback"),
                "user_info": {
                    "user_id": result.user_info.user_id if result.user_info else None,
                    "name": result.user_info.name if result.user_info else None,
                    "avatar": result.user_info.avatar if result.user_info else None,
                    "extra": result.user_info.extra if result.user_info else None,
                } if result.user_info else None,
                "full_state": result.full_state,
                "verification": result.verification,
            }
        }

    except Exception as e:
        err = str(e) or type(e).__name__
        if isinstance(e, NotImplementedError) and sys.platform == "win32":
            err = (
                f"{err} (Windows asyncio subprocess 未启用；"
                f"policy={asyncio.get_event_loop_policy().__class__.__name__}；"
                "请使用 start_worker.bat 启动 Worker，勿用 reload)"
            )
        logger.error(f"[Worker] Poll status failed: {err}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": err}
        )


class SmsActionRequest(BaseModel):
    action: str = Field(pattern=r"^(request|resend|submit|select_account|identity_qr)$")
    account_choice: str | None = Field(default=None, pattern=r"^[0-9]{1,30}$")
    code: str | None = Field(default=None, pattern=r"^[0-9]{4,8}$", repr=False)


from automation_worker.remote_login import PointerInput, viewport_frame, pointer_input, qrcode_image

@app.get('/qrcode/image/{session_id}')
async def login_qrcode_image(session_id: str):
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, '登录会话不存在')
    async with session.setdefault('interaction_lock', asyncio.Lock()):
        return await qrcode_image(session, session_id)

@app.get('/qrcode/view/{session_id}')
async def login_view(session_id: str):
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, '登录会话不存在')
    lock = session.setdefault('interaction_lock', asyncio.Lock())
    if lock.locked():
        raise HTTPException(503, '登录浏览器正在处理操作，画面稍后自动恢复')
    try:
        async with asyncio.timeout(7):
            async with lock:
                return await viewport_frame(session, session_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.debug(f"Login viewport unavailable: {type(exc).__name__}")
        raise HTTPException(503, '浏览器画面请求未能完成，请稍候；持续失败时请重新打开会话') from None

@app.post('/qrcode/pointer/{session_id}')
async def login_pointer(session_id: str, payload: PointerInput):
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, '登录会话不存在')
    async with session.setdefault('interaction_lock', asyncio.Lock()):
        return await pointer_input(session, session_id, payload)

class SmsLoginStartRequest(BaseModel):
    login_role: str = Field(default="creator", pattern=r"^(creator|mcn)$")
    platform: str = Field(pattern=r"^(douyin|kuaishou|xiaohongshu|bilibili)$")
    account_id: str = Field(min_length=1, max_length=100)
    phone: str = Field(pattern=r"^1[0-9]{10}$", repr=False)
    headless: bool | None = None


@app.post("/sms/start")
async def start_sms_login(payload: SmsLoginStartRequest):
    from app_new.platforms.phone_login import PhoneLoginAdapter
    from fastapi_app.core.config import settings
    from fastapi_app.services.login_headed import resolve_login_headless, shared_display_available
    requires_display = payload.headless is False or (
        payload.platform == "douyin" and payload.headless is None and bool(os.getenv("DISPLAY")))
    if requires_display and sys.platform.startswith("linux") and not shared_display_available():
        return JSONResponse(status_code=409, content={"success": False, "error": "未启动抖音窗口：Docker VNC 共享桌面不可用"})
    headless = payload.headless if payload.headless is not None else resolve_login_headless(
        platform=payload.platform, env_headless=_env_bool("PLAYWRIGHT_HEADLESS", True))
    if requires_display and sys.platform.startswith("linux"):
        headless = False
    adapter = PhoneLoginAdapter(payload.platform, {"headless": headless, "account_id": payload.account_id, "login_role": payload.login_role})
    stale = []
    async with sessions_lock:
        for sid, session in list(sessions.items()):
            if session.get("platform") == payload.platform and session.get("account_id") == payload.account_id and session.get("type") != "creator_center":
                stale.append((sid, session))
                sessions.pop(sid, None)
    for sid, session in stale:
        with contextlib.suppress(Exception):
            await _cleanup_session(sid, session)
    try:
        data = await adapter.start(payload.phone)
        async with sessions_lock:
            sessions[data.session_id] = {
                "platform": payload.platform, "account_id": payload.account_id, "adapter": adapter,
                "qr_data": data, "created_at": asyncio.get_running_loop().time(),
                "expires_in": 600, "interaction_lock": asyncio.Lock(), "type": "sms",
                "sms_callback": {"platform": "douyin", "account_id": payload.account_id,
                                 "workspace_db": str(Path(settings.DATABASE_PATH).resolve())}
                                if payload.platform == "douyin" else None,
            }
        return {"success": True, "data": {"session_id": data.session_id, "qr_image": "", "expires_in": 600,
                                              "verification": await adapter.verification_state()}}
    except Exception:
        with contextlib.suppress(Exception):
            await adapter.cleanup_session(adapter.session_id)
        return JSONResponse(status_code=502, content={"success": False, "error": "平台短信登录页初始化失败，请稍后重试"})


@app.post("/qrcode/sms/{session_id}")
async def qrcode_sms_action(session_id: str, payload: SmsActionRequest):
    async with sessions_lock:
        session = sessions.get(session_id)
    if not session:
        return JSONResponse(status_code=404, content={"success": False, "error": "登录会话已过期"})
    adapter = session["adapter"]
    if not hasattr(adapter, "sms_action"):
        return JSONResponse(status_code=400, content={"success": False, "error": "当前登录方式不支持短信验证"})
    try:
        async with asyncio.timeout(17), session.setdefault("interaction_lock", asyncio.Lock()):
            if payload.action == "select_account":
                result = await adapter.sms_action(session_id, payload.action, account_choice=payload.account_choice)
            else:
                result = await adapter.sms_action(session_id, payload.action, payload.code)
            if (session.get("platform") == "douyin" and payload.action in {"request", "resend"}
                    and result.get("success") is True and hasattr(adapter, "verification_state")):
                result = {**result, "verification": await adapter.verification_state()}
            session["created_at"] = asyncio.get_running_loop().time()
            return result
    except TimeoutError:
        return JSONResponse(status_code=504, content={"success": False, "error": "短信操作等待超时，发送结果未确认。请先检查手机或登录窗口，系统不会自动重发。"})
    except ValueError as exc:
        return JSONResponse(status_code=409, content={"success": False, "error": str(exc)})
    except Exception as exc:
        # Exception messages and traces may contain numbers/codes. Only log the failure class.
        logger.warning("SMS action failed platform=%s action=%s kind=%s",
                       session.get("platform"), payload.action, type(exc).__name__)
        return JSONResponse(status_code=502, content={"success": False, "error": "短信操作未完成，请查看 Docker 桌面的登录窗口；未自动重试。"})


@app.delete("/qrcode/cancel/{session_id}")
async def cancel_qrcode(session_id: str):
    """
    取消登录会话

    Args:
        session_id: 会话ID
    """
    try:
        async with sessions_lock:
            session = sessions.pop(session_id, None)
        if not session:
            return JSONResponse(status_code=404, content={"success": False, "error": "Session not found"})

        # Remove ownership immediately so polling cannot race with cleanup.
        # Browser shutdown may take many seconds; do it in the background so
        # API cancellation stays responsive with many concurrent accounts.
        cleanup_task = asyncio.create_task(_cleanup_session(session_id, session))
        cleanup_task.add_done_callback(
            lambda task: task.exception() if not task.cancelled() else None
        )

        logger.info(f"[Worker] Session cancellation accepted: {session_id[:8]}")

        return {"success": True, "message": "Session cancelled; browser cleanup scheduled"}

    except Exception as e:
        err = str(e) or type(e).__name__
        if isinstance(e, NotImplementedError) and sys.platform == "win32":
            err = (
                f"{err} (Windows asyncio subprocess 未启用；"
                f"policy={asyncio.get_event_loop_policy().__class__.__name__}；"
                "请使用 start_worker.bat 启动 Worker，勿用 reload)"
            )
        logger.error(f"[Worker] Cancel session failed: {err}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": err}
        )


@app.on_event("startup")
async def startup_event():
    """启动事件"""
    logger.info("=" * 60)
    logger.info("Automation Worker Started")
    logger.info("=" * 60)
    logger.info(f"Event Loop Policy: {asyncio.get_event_loop_policy().__class__.__name__}")
    logger.info(f"Supported Platforms: {list(PLATFORM_ADAPTERS.keys())}")
    logger.info("=" * 60)

    async def _periodic_cleanup():
        while True:
            try:
                now = asyncio.get_running_loop().time()
                async with sessions_lock:
                    expired = [
                        (sid, s)
                        for sid, s in sessions.items()
                        if now - float(s.get("created_at", now)) > float(s.get("expires_in", 300))
                    ]
                for sid, s in expired:
                    try:
                        await _cleanup_session(sid, s)
                    except Exception as e:
                        logger.warning(f"[Worker] Periodic cleanup failed: {sid[:8]} {e}")
                    finally:
                        async with sessions_lock:
                            sessions.pop(sid, None)
                await asyncio.sleep(15)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"[Worker] Periodic cleanup loop error: {e}")
                await asyncio.sleep(5)

    global _cleanup_task
    _cleanup_task = asyncio.create_task(_periodic_cleanup())


@app.on_event("shutdown")
async def shutdown_event():
    """关闭事件 - 清理所有会话"""
    logger.info("[Worker] Shutting down, cleaning up sessions...")

    global _cleanup_task
    if _cleanup_task:
        _cleanup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _cleanup_task
        _cleanup_task = None

    async with sessions_lock:
        items = list(sessions.items())

    async def close_one(session_id, session):
        try:
            await _cleanup_session(session_id, session)
        except Exception as e:
            logger.error(f"[Worker] Cleanup failed for {session_id[:8]}: {e}")
    await asyncio.gather(*(close_one(sid, session) for sid, session in items))

    async with sessions_lock:
        sessions.clear()
    logger.info("[Worker] All sessions cleaned")



# Optional project Chrome shares the existing Linux desktop; no extra Compose stack.
from automation_worker.chrome_component import router as chrome_component_router
app.include_router(chrome_component_router)

if __name__ == "__main__":
    # 配置。本机默认只听回环；容器里用 AUTOMATION_WORKER_HOST=0.0.0.0。
    HOST = os.getenv("AUTOMATION_WORKER_HOST", "127.0.0.1").strip() or "127.0.0.1"
    PORT = 7001  # 使用不同的端口，避免与 API 服务冲突

    PORT = int(os.getenv("AUTOMATION_WORKER_PORT", str(PORT)))
    logger.info(f"Starting Automation Worker on http://{HOST}:{PORT}")

    # 启动服务（不使用 reload）
    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        log_level="info",
        loop="asyncio"  # 使用我们设置的事件循环策略
    )
