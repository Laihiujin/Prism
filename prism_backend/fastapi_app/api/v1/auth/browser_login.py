"""
TikTok / YouTube / 微博 交互式浏览器登录（方案 C：本机非 headless 弹出浏览器）。

背景：
- 抖音/快手/视频号/小红书/B站 走网页内扫码（/auth/qrcode/*）。
- TikTok / YouTube 无官方网页扫码，需要真实浏览器人工登录（验证码 / Google 2FA）。
  本模块直接在本机调用 CLI 同款登录函数（tiktok_setup / youtube_setup），
  它会弹出一个真实的浏览器窗口让用户完成登录，登录成功后把 cookie
  写入账号 cookie 文件，再由 deep_sync 把账号注册进账号库。
- 微博同样没有可用的扫码通道：走通用手动浏览器登录（Persona 浏览器窗口），
  登录成功后保存 storage_state，并把 $CONFIG 里的 uid/昵称/头像合并进 cookie JSON 的 user_info。

适用：后端/登录在「本机（带桌面/显示器）」运行时，浏览器窗口可见。
（若在无头 Docker 容器内运行，浏览器无法弹出，登录无法人工完成。）
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from fastapi_app.core.config import settings

router = APIRouter(prefix="/auth/login/browser", tags=["浏览器登录"])

# 内存中的登录任务: login_id -> 记录
_tasks: Dict[str, Dict[str, Any]] = {}
_tasks_lock = asyncio.Lock()

# 允许的浏览器登录平台
_BROWSER_LOGIN_PLATFORMS = {"tiktok", "youtube", "weibo"}

# 微博登录入口与成功轮询配置
WEIBO_LOGIN_URL = "https://weibo.com/login.php"
WEIBO_HOME_URL = "https://weibo.com"
_BROWSER_LOGIN_TIMEOUT_SECONDS = 600  # 最多等待 10 分钟人工登录


def _cookie_items(cookies: Any) -> list:
    """把 context.cookies() / storage_state 形态统一成 cookie dict 列表。"""
    if isinstance(cookies, dict):
        cookies = cookies.get("cookies") or []
    if isinstance(cookies, (list, tuple)):
        return [item for item in cookies if isinstance(item, dict)]
    return []


def _is_weibo_visitor_sub(value: Any) -> bool:
    """微博未登录游客票据 SUB 以 ``_2Ak`` 开头，真实登录态通常为 ``_2A25`` 开头。"""
    return str(value or "").strip().startswith("_2Ak")


def _weibo_cookies_contain_sub(cookies: Any) -> bool:
    """微博登录态的核心 cookie 是非游客、非空的 SUB。"""
    for item in _cookie_items(cookies):
        if str(item.get("name") or "") == "SUB":
            val = str(item.get("value") or "").strip()
            if val and not _is_weibo_visitor_sub(val):
                return True
    return False


def _weibo_login_done(url: str, cookies: Any) -> bool:
    """微博登录成功判定（纯函数，便于测试）。

    以 **SUB cookie** 为唯一权威信号：微博登录成功后立刻种下 SUB，
    这是最强、最稳的判据（实测 2026-11-13：登录瞬间 SUB 就写入了 profile）。

    URL 只用于**排除明确的登录页**，不能反过来要求「URL 不含 login」：
    微博登录成功后的落地页是 `https://weibo.com/newlogin?...`，
    也含 "login" 字样；早期用「不含 login」当条件，导致用户已经登录成功
    却一直判为未登录，轮询满 10 分钟超时、cookie 不落盘、账号不入库。
    """
    if not _weibo_cookies_contain_sub(cookies):
        return False
    current = str(url or "").lower()
    if not current:
        # 拿不到 URL 时信任 SUB（有些上下文 cookies() 可用但 url 为空）
        return True
    blocked = ("login.php", "passport.weibo.com", "signin", "/sso/login", "signup")
    return not any(marker in current for marker in blocked)


async def _read_weibo_user_profile(page: Any) -> Dict[str, str]:
    """从当前页面 $CONFIG 读取微博用户 uid/昵称/头像（读不到给空串）。"""
    profile = {"uid": "", "name": "", "avatar": ""}
    try:
        uid = await page.evaluate(
            "() => (window.$CONFIG && (window.$CONFIG.uid || window.$CONFIG.userId)) || ''"
        )
        if uid is not None:
            profile["uid"] = str(uid).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[BrowserLogin] 微博读取 uid 失败: {exc}")
    try:
        extra = await page.evaluate(
            """() => {
                const c = (typeof window !== 'undefined' && window.$CONFIG) || {};
                const u = c.user || {};
                return {
                    name: String(c.nick || c.screen_name || c.userName || u.screen_name || u.name || ''),
                    avatar: String(c.avatar || c.avatar_large || c.profile_image_url || u.avatar_large || u.profile_image_url || '')
                };
            }"""
        )
        if isinstance(extra, dict):
            profile["name"] = str(extra.get("name") or "").strip()
            profile["avatar"] = str(extra.get("avatar") or "").strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[BrowserLogin] 微博读取昵称/头像失败: {exc}")
    return profile


def _merge_weibo_user_info(cookie_path: Path, profile: Dict[str, str]) -> None:
    """把 user_info 合并进已保存的 storage_state（保留 cookies/origins 键）。"""
    try:
        data = json.loads(cookie_path.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    existing = data.get("user_info")
    user_info = dict(existing) if isinstance(existing, dict) else {}
    profile = profile or {}
    uid = str(profile.get("uid") or "").strip()
    name = str(profile.get("name") or "").strip()
    avatar = str(profile.get("avatar") or "").strip()
    if uid:
        user_info["uid"] = uid
        user_info.setdefault("user_id", uid)
    if name:
        user_info["name"] = name
    if avatar:
        user_info["avatar"] = avatar
    data["user_info"] = user_info
    cookie_path.parent.mkdir(parents=True, exist_ok=True)
    cookie_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def _manual_browser_login(
    platform: str, account: str, cookie_path: Path, headless: bool = False
) -> Dict[str, Any]:
    """通用手动浏览器登录（当前支持微博）：弹真实浏览器人工登录后落登录态。

    浏览器后端遵循全局/账号选择（与 creator-center 一致）：
    - patchright（默认）：项目内嵌 Chromium 以账号级 user_data_dir 持久化，登录态天然留在账号目录；
      额外写一份 storage_state，供数据回收/状态校验读取 cookie。
    - persona：Persona profile 负责持指纹与 cookie，结束时落 storage_state。

    不再硬绑定 Persona：Persona 未启动、或它需要的 patchright chromium 被项目禁用
    （Chrome for Testing disabled）时，微博登录不应整条链路失败。
    """
    from fastapi_app.services.browser_backend import get_browser_backend
    from fastapi_app.services.browser_runtime import resolve_browser_backend

    if platform != "weibo":
        raise ValueError(f"不支持的浏览器登录平台: {platform}")

    cookie_path.parent.mkdir(parents=True, exist_ok=True)
    persona_profile_id = f"{platform}_{account}"
    try:
        from myUtils.cookie_manager import cookie_manager

        binding = cookie_manager.get_account_binding(account) or {}
    except Exception:
        binding = {}
    backend_name = resolve_browser_backend(binding)
    backend = get_browser_backend(backend_name or "patchright")
    session = None
    try:
        session = await backend.start(
            account,
            profile={"persona_profile_id": persona_profile_id, "platform": platform},
            headless=headless,
            creator_center=False,
        )
        page = session.page
        await page.goto(WEIBO_LOGIN_URL, wait_until="domcontentloaded")
        logger.info(f"[BrowserLogin] 微博已在浏览器打开登录页，等待用户登录: account={account}")

        ok = False
        for _ in range(_BROWSER_LOGIN_TIMEOUT_SECONDS):
            try:
                cookies = await session.context.cookies()
            except Exception:
                cookies = []
            if _weibo_login_done(page.url, cookies):
                ok = True
                break
            await asyncio.sleep(1)

        if not ok:
            logger.warning(f"[BrowserLogin] 微博等待登录超时: account={account}")
            return {
                "success": False,
                "platform": platform,
                "account": account,
                "account_file": str(cookie_path),
                "error": "等待微博登录超时（10 分钟），请重试",
            }

        # 回到微博首页再取 $CONFIG（登录后 uid/昵称/头像在首页全局变量里）。
        try:
            await page.goto(WEIBO_HOME_URL, wait_until="domcontentloaded")
            await page.wait_for_timeout(1000)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[BrowserLogin] 微博打开首页失败（忽略）: {exc}")
        profile = await _read_weibo_user_profile(page)

        # patchright：账号级 user_data_dir 已持久化登录态，storage_state 只作为
        # cookie 快照供数据回收/状态校验；persona：storage_state 是唯一落盘依赖。
        try:
            await session.context.storage_state(path=str(cookie_path))
            _merge_weibo_user_info(cookie_path, profile)
        except Exception as exc:  # noqa: BLE001
            if backend_name == "persona":
                raise
            logger.warning(f"[BrowserLogin] 微博 storage_state 快照写入失败（登录态仍在账号目录）: {exc}")
        logger.info(
            f"[BrowserLogin] 微博登录态已保存: {cookie_path} backend={backend_name} "
            f"uid={profile.get('uid') or '-'}"
        )
        return {
            "success": True,
            "platform": platform,
            "account": account,
            "account_file": str(cookie_path),
            "persona_profile_id": persona_profile_id if backend_name == "persona" else None,
            "browser_backend": backend_name,
            "user_info": profile,
        }
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[BrowserLogin] 微博登录失败 {account}: {exc}", exc_info=True)
        return {
            "success": False,
            "platform": platform,
            "account": account,
            "account_file": str(cookie_path),
            "error": str(exc) or type(exc).__name__,
        }
    finally:
        if session is not None:
            try:
                await backend.stop(session)
            except Exception:
                pass


def _safe_account_segment(account: str) -> str:
    """账号名安全化：URL 等含 / : ? & @ 的输入会破坏文件路径，替换为下划线。"""
    seg = re.sub(r"[^A-Za-z0-9._-]", "_", str(account or ""))
    return seg.strip("_") or "account"


def _cookie_file_path(platform: str, account: str) -> Path:
    base = Path(settings.COOKIE_FILES_DIR)
    return base / f"{platform}_{_safe_account_segment(account)}.json"


async def _import_from_chrome_profile(platform: str, account: str, cookie_path: Path) -> bool:
    """从本机 Chrome 已登录会话导入：复制 Chrome 的 Cookies/Local State 到
    一个 Prism 专用 profile 目录（非无痕），用其起 Chrome，若平台已登录则
    读取登录态写入 cookie 文件。Chrome 正在运行时也不冲突（用的是副本）。
    """
    import shutil
    from pathlib import Path as _P

    home = _P.home()
    chrome_root = home / "Library" / "Application Support" / "Google" / "Chrome"
    default_dir = chrome_root / "Default"
    cookies_src = default_dir / "Cookies"
    local_state_src = chrome_root / "Local State"
    if not default_dir.is_dir():
        logger.warning(f"[BrowserLogin] 未找到本机 Chrome profile: {default_dir}")
        return False

    def _ignore_cache_dirs(dir: str, names: list) -> set:
        ignored = {
            "Cache", "Code Cache", "GPUCache", "GpuCache", "Service Worker",
            "CacheStorage", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache",
            "GrShaderCache", "ShaderCache", "component_crx_cache", "Crashpad",
            "File System", "OptimizationGuidePredictionModels", "Storage",
        }
        return {n for n in names if n in ignored}

    from fastapi_app.core.config import settings
    profile_dir = _P(settings.BROWSER_PROFILES_DIR) / f"chrome-import-{platform}-{account}"
    if profile_dir.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)
    profile_dir.mkdir(parents=True, exist_ok=True)
    # 复制整个 Default profile（排除缓存），保证 Chrome 读到完整登录态
    shutil.copytree(
        str(default_dir), str(profile_dir / "Default"),
        ignore=_ignore_cache_dirs, dirs_exist_ok=True,
    )
    if local_state_src.exists():
        shutil.copy2(str(local_state_src), str(profile_dir / "Local State"))

    from utils.automation_provider import async_playwright
    from config.conf import LOCAL_CHROME_PATH
    from myUtils.launch_sandbox import prepare_chromium_launch
    from tools import project_browsers

    if not LOCAL_CHROME_PATH or not project_browsers.is_project_executable(LOCAL_CHROME_PATH):
        logger.warning("[BrowserLogin] 没有项目内 Chromium 组件，拒绝用系统浏览器导入登录态")
        return False

    ok = False
    async with async_playwright() as p:
        launch, effective_exe = prepare_chromium_launch(
            {
                "headless": False,
                "user_data_dir": str(profile_dir),
                "executable_path": LOCAL_CHROME_PATH,
            },
            executable_path=LOCAL_CHROME_PATH,
            profile_dir=str(profile_dir),
        )
        launch["executable_path"] = effective_exe
        context = await p.chromium.launch_persistent_context(**launch)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            urls = {
                "youtube": "https://studio.youtube.com",
                "tiktok": "https://www.tiktok.com/tiktokstudio/upload?lang=en",
                "weibo": WEIBO_HOME_URL,
            }
            url = urls.get(platform, urls["tiktok"])
            await page.goto(url, wait_until="domcontentloaded")
            logger.info(f"[BrowserLogin] 已用本机 Chrome profile 打开 {platform}，检测登录态...")
            for _ in range(600):  # 最多 10 分钟
                cur = page.url.lower()
                if platform == "youtube" and "/channel/" in cur:
                    await page.wait_for_timeout(2000)
                    ok = True
                    break
                # tiktok：要求进入创作者后台 tiktokstudio，避免首页误判
                if platform == "tiktok" and "tiktokstudio" in cur and "login" not in cur:
                    await page.wait_for_timeout(1000)
                    ok = True
                    break
                # weibo：URL 在 weibo.com 且 cookie 有 SUB（登录态核心 cookie）
                if platform == "weibo":
                    if _weibo_login_done(page.url, await context.cookies()):
                        await page.wait_for_timeout(1000)
                        ok = True
                        break
                await asyncio.sleep(1)
            if ok:
                cookie_path.parent.mkdir(parents=True, exist_ok=True)
                await context.storage_state(path=str(cookie_path))
                logger.info(f"[BrowserLogin] 已从本机 Chrome 导入 {platform} 登录态: {cookie_path}")
        finally:
            try:
                await context.close()
            except Exception:
                pass
    return ok


async def _persona_login(platform: str, account: str, cookie_path: Path, headless: bool = False) -> Dict[str, Any]:
    """通过 PersonaBackend 起 persona profile 浏览器做交互式登录（tiktok/youtube）。

    若该账号已有有效 cookie 文件，则直接复用（不重新登录），返回 success=True
    （上层 browser_login_status 会用 add_account 把它加入账号库）。
    """
    # 已有有效登录态？直接入库，避免强制重新登录
    if cookie_path.exists():
        try:
            if platform == "youtube":
                from uploader.youtube_uploader.main_refactored import cookie_auth as _yt_auth
                _valid = await _yt_auth(str(cookie_path))
            else:
                from uploader.tk_uploader.main_chrome import cookie_auth as _tt_auth
                _valid = await _tt_auth(str(cookie_path))
            if _valid:
                logger.info(f"[BrowserLogin] {platform} 已有有效登录态，直接复用入库: {cookie_path}")
                return {
                    "success": True,
                    "platform": platform,
                    "account": account,
                    "account_file": str(cookie_path),
                    "reused": True,
                }
        except Exception as exc:
            logger.warning(f"[BrowserLogin] cookie 校验异常，进入登录流程: {exc}")

    from fastapi_app.services.browser_backend import get_browser_backend

    persona_profile_id = f"{platform}_{account}"
    backend = get_browser_backend("persona")
    session = None
    try:
        session = await backend.start(
            account,
            profile={"persona_profile_id": persona_profile_id},
            headless=headless,
        )
        page = session.page
        if platform == "youtube":
            url = "https://studio.youtube.com"
        else:  # tiktok
            url = "https://www.tiktok.com/login?lang=en"
        await page.goto(url, wait_until="domcontentloaded")
        logger.info(f"[BrowserLogin] {platform} 已在 Persona 浏览器打开登录页，等待用户登录...")

        ok = False
        for _ in range(600):  # 最多 10 分钟
            current = page.url.lower()
            if platform == "youtube":
                if "/channel/" in current:
                    await page.wait_for_timeout(2000)
                    ok = True
                    break
            else:  # tiktok
                if "login" not in current and "tiktok.com" in current:
                    await page.wait_for_timeout(1000)
                    ok = True
                    break
            await asyncio.sleep(1)

        if ok:
            cookie_path.parent.mkdir(parents=True, exist_ok=True)
            await session.context.storage_state(path=str(cookie_path))
            logger.info(f"[BrowserLogin] {platform} 登录态已保存: {cookie_path}")
        else:
            logger.warning(f"[BrowserLogin] {platform} 等待登录超时")
        return {
            "success": ok,
            "platform": platform,
            "account": account,
            "account_file": str(cookie_path),
            "persona_profile_id": persona_profile_id,
        }
    except Exception as exc:
        logger.error(f"[BrowserLogin] persona 登录失败 {platform}/{account}: {exc}", exc_info=True)
        return {"success": False, "platform": platform, "account": account, "account_file": str(cookie_path)}
    finally:
        if session is not None:
            try:
                await backend.stop(session)
            except Exception:
                pass


async def _run_login(platform: str, account: str, cookie_path: Path) -> Dict[str, Any]:
    """在后台任务中运行平台登录；本机运行时会弹出真实浏览器窗口。"""
    if platform == "weibo":
        # 微博：手动浏览器登录（$CONFIG 取 uid + storage_state 落库）。
        return await _manual_browser_login(platform, account, cookie_path)
    if platform == "tiktok":
        from uploader.tk_uploader.main_chrome import tiktok_setup
        result = await tiktok_setup(str(cookie_path), handle=True)
        return {"success": bool(result), "platform": platform, "account": account, "account_file": str(cookie_path)}
    if platform == "youtube":
        from uploader.youtube_uploader.main_refactored import youtube_setup
        result = await youtube_setup(str(cookie_path), handle=True, return_detail=True, headless=False)
        if isinstance(result, dict):
            ok = bool(result.get("success"))
        else:
            ok = bool(result)
        return {"success": ok, "platform": platform, "account": account, "account_file": str(cookie_path)}
    raise ValueError(f"不支持的浏览器登录平台: {platform}")


@router.post("/start", summary="启动 TikTok/YouTube/微博 浏览器登录")
async def browser_login_start(
    platform: str = Query(..., description="平台: tiktok / youtube / weibo"),
    account_id: str = Query(..., description="账号ID"),
):
    platform = (platform or "").lower()
    if platform not in _BROWSER_LOGIN_PLATFORMS:
        raise HTTPException(status_code=400, detail=f"平台 {platform} 不支持浏览器登录")

    cookie_path = _cookie_file_path(platform, account_id)
    cookie_path.parent.mkdir(parents=True, exist_ok=True)

    login_id = str(uuid.uuid4())
    task = asyncio.create_task(_run_login(platform, account_id, cookie_path))

    async with _tasks_lock:
        _tasks[login_id] = {
            "platform": platform,
            "account_id": account_id,
            "cookie_file": str(cookie_path),
            "task": task,
            "status": "running",
            "result": None,
            "error": None,
        }

    logger.info(f"[BrowserLogin] started platform={platform} account={account_id} login_id={login_id[:8]}")

    return {
        "success": True,
        "login_id": login_id,
        "message": "已启动浏览器登录，请在本机弹出的浏览器窗口中完成登录",
        "account_file": str(cookie_path),
    }


@router.post("/import-chrome", summary="从本机 Chrome 导入已登录账号")
async def browser_login_import_chrome(
    platform: str = Query(..., description="平台: tiktok / youtube / weibo"),
    account_id: str = Query(..., description="账号ID"),
):
    """复制本机 Chrome 的 Cookies/Local State 到 Prism 专用 profile，起浏览器
    读取已登录会话并入库（非无痕，不需要 Chrome 关闭）。"""
    platform = (platform or "").lower()
    if platform not in _BROWSER_LOGIN_PLATFORMS:
        raise HTTPException(status_code=400, detail=f"平台 {platform} 不支持从 Chrome 导入")

    cookie_path = _cookie_file_path(platform, account_id)
    cookie_path.parent.mkdir(parents=True, exist_ok=True)

    async def _run():
        ok = await _import_from_chrome_profile(platform, account_id, cookie_path)
        return {"success": ok, "platform": platform, "account": account_id, "account_file": str(cookie_path)}

    task = asyncio.create_task(_run())
    login_id = str(uuid.uuid4())
    async with _tasks_lock:
        _tasks[login_id] = {
            "platform": platform,
            "account_id": account_id,
            "cookie_file": str(cookie_path),
            "task": task,
            "status": "running",
            "result": None,
            "error": None,
        }
    logger.info(f"[BrowserLogin] 从本机 Chrome 导入: platform={platform} account={account_id} login_id={login_id[:8]}")
    return {
        "success": True,
        "login_id": login_id,
        "message": "正在从本机 Chrome 导入，请稍候（会自动检测平台登录态）",
        "account_file": str(cookie_path),
    }


@router.get("/status", summary="查询浏览器登录状态")
async def browser_login_status(login_id: str = Query(..., description="登录会话ID")):
    async with _tasks_lock:
        rec = _tasks.get(login_id)
    if not rec:
        raise HTTPException(status_code=404, detail="登录会话不存在或已过期")

    task: asyncio.Task = rec["task"]

    if not task.done():
        return {"success": True, "status": "running", "message": "请在本机弹出的浏览器窗口中完成登录，等待确认..."}

    # 任务已完成
    if rec["status"] == "running":
        try:
            rec["result"] = task.result()
            rec["status"] = "success" if (rec["result"] or {}).get("success") else "failed"
            if rec["status"] == "success":
                # 登录成功：显式把新 cookie 文件注册为账号，再 deep_sync 补全信息。
                # 注意：deep_sync_accounts 已关闭「自动添加磁盘新文件」，
                # 所以这里必须显式入库，否则账号不会出现（未回收）。
                try:
                    from myUtils.cookie_manager import cookie_manager
                    cookie_file = rec["cookie_file"]
                    if cookie_file and Path(cookie_file).exists():
                        if rec["platform"] == "youtube":
                            # YouTube：统一走 uploader 的自动入库（反查真实 channel_id /
                            # 占位保留原文件名），避免 add_account 对占位 user_id 的
                            # 文件名规范化（youtube_youtube_xxx.json）覆盖占位记录。
                            try:
                                from uploader.youtube_uploader.main_refactored import _auto_register_account
                                await _auto_register_account(cookie_file, original_account=rec.get("account_id"))
                                logger.info(
                                    f"[BrowserLogin] YouTube 已自动入库: account_id={rec.get('account_id')} file={cookie_file}"
                                )
                            except Exception as exc:
                                logger.warning(f"[BrowserLogin] YouTube 自动入库失败: {exc}")
                        else:
                            import json as _json
                            data = _json.load(open(cookie_file, "r", encoding="utf-8"))
                            details = {
                                "account_id": rec["account_id"],
                                "cookie": data if isinstance(data, dict) else {},
                                "note": rec["account_id"],
                            }
                            # 提取 user_id；提取不到时用兜底 ID（先入库，后续可补全）
                            try:
                                uid = cookie_manager._extract_user_id_from_cookie(rec["platform"], data)
                            except Exception:
                                uid = None
                            if not uid:
                                uid = f"{rec['platform']}_{rec['account_id']}"
                            details["user_id"] = uid
                            cookie_manager.add_account(rec["platform"], details)
                            logger.info(f"[BrowserLogin] 已注册账号: platform={rec['platform']} user_id={uid} file={cookie_file}")

                            # TikHub 反查补全真实账号名/昵称/头像（TikTok 登录后自动填入）
                            try:
                                from myUtils.tikhub_client import get_tikhub_client

                                tikhub = get_tikhub_client()
                                if tikhub:
                                    # user_id 可能是兜底占位符，回退用账号 name/note 反查
                                    lookup = str(uid)
                                    if lookup.startswith(f"{rec['platform']}_"):
                                        lookup = (details.get("name") or details.get("note") or "").strip() or lookup
                                    async with tikhub as client:
                                        profile = await client.fetch_account_profile(rec["platform"], lookup)
                                    if profile:
                                        update_kwargs = {}
                                        if profile.get("user_id") and str(profile["user_id"]) != str(uid):
                                            update_kwargs["user_id"] = str(profile["user_id"])
                                        if profile.get("name"):
                                            update_kwargs["name"] = str(profile["name"])
                                        if profile.get("original_name"):
                                            update_kwargs["original_name"] = str(profile["original_name"])
                                        if profile.get("avatar"):
                                            update_kwargs["avatar"] = str(profile["avatar"])
                                        if update_kwargs:
                                            cookie_manager.update_account(rec["account_id"], **update_kwargs)
                                            logger.info(
                                                f"[BrowserLogin] TikHub 反查补全账号: platform={rec['platform']} "
                                                f"name={profile.get('name')} avatar={'yes' if profile.get('avatar') else 'no'}"
                                            )
                            except Exception as enrich_exc:
                                logger.warning(f"[BrowserLogin] TikHub enrich failed: {enrich_exc}")
                    await asyncio.to_thread(cookie_manager.deep_sync_accounts)
                except Exception as exc:
                    logger.warning(f"[BrowserLogin] deep_sync failed: {exc}")
        except Exception as exc:
            rec["status"] = "failed"
            rec["error"] = str(exc) or type(exc).__name__
            logger.error(f"[BrowserLogin] login task error: {rec['error']}", exc_info=True)

    if rec["status"] == "success":
        return {
            "success": True,
            "status": "success",
            "message": "登录成功",
            "account_file": rec["cookie_file"],
            "result": rec["result"],
        }

    if rec["status"] == "failed":
        return {
            "success": False,
            "status": "failed",
            "message": rec["error"] or "登录失败",
            "account_file": rec["cookie_file"],
        }

    return {"success": True, "status": "running", "message": "登录中..."}


@router.delete("/cancel/{login_id}", summary="取消浏览器登录")
async def browser_login_cancel(login_id: str):
    async with _tasks_lock:
        rec = _tasks.pop(login_id, None)
    if not rec:
        raise HTTPException(status_code=404, detail="登录会话不存在")
    task: asyncio.Task = rec["task"]
    if not task.done():
        task.cancel()
    return {"success": True, "message": "登录会话已取消"}
