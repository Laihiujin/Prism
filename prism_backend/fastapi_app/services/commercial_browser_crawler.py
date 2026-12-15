"""商业平台自有浏览器登录态管理与直采爬虫（小红书蒲公英 / 抖音星图 / 抖音巨量算数 / B站花火）。

核心设计：
- 全部 4 个商业平台均支持在「官方数据中台 -> 商业数据」内直接网页扫码登录（独立于顶部账号管理）。
- 二维码只返回纯净的二维码 PNG（不截整页背景），扫码确认后自动落盘为 `commercial_<platform>.json`。
- 直采优先复用本地已保存的商业登录态，0 第三方 API 费用，结果统一入库快照。
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx
from loguru import logger

from fastapi_app.core.config import settings
from fastapi_app.services.official_data_hub import OfficialDataHub, normalize_payload

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

COMMERCIAL_PLATFORMS: Dict[str, Dict[str, Any]] = {
    "xiaohongshu_pgy": {
        "label": "小红书蒲公英",
        "login_url": "https://pgy.xiaohongshu.com/",
        "domain": "xiaohongshu.com",
        "worker_platform": "xiaohongshu",
        "fallback_account_platform": "xiaohongshu",
        "scan_tip": "请使用小红书 App 扫码登录蒲公英",
        "actions": [
            {"key": "content_square", "label": "内容广场关键词搜索", "required_params": ["keyword"]},
            {"key": "bloggers", "label": "博主广场搜索", "required_params": ["keyword"]},
            {"key": "blogger_detail", "label": "博主核心数据", "required_params": ["user_id"]},
        ],
    },
    "xingtu": {
        "label": "抖音星图",
        "login_url": "https://www.xingtu.cn/ad/creator/market",
        "domain": "xingtu.cn",
        "worker_platform": "douyin",
        "fallback_account_platform": "douyin",
        "scan_tip": "请使用抖音 App 扫码登录星图",
        "actions": [
            {"key": "search_creator", "label": "星图达人搜索", "required_params": ["keyword"]},
            {"key": "creator_detail", "label": "星图达人详情", "required_params": ["o_author_id"]},
        ],
    },
    "douyin_juliang": {
        "label": "抖音巨量（巨量算数）",
        "login_url": "https://trendinsight.oceanengine.com/arithmetic-index",
        "domain": "douyin.com",
        "worker_platform": "douyin",
        "fallback_account_platform": "douyin",
        "scan_tip": "请使用抖音 App 扫码登录巨量算数",
        "actions": [
            {"key": "hot_words", "label": "抖音热点词", "required_params": []},
            {"key": "keyword_trend", "label": "关键词热度趋势", "required_params": ["keyword"]},
        ],
    },
    "bilibili_huahuo": {
        "label": "B站花火",
        "login_url": "https://huahuo.bilibili.com/",
        "domain": "bilibili.com",
        "worker_platform": "bilibili",
        "fallback_account_platform": "bilibili",
        "scan_tip": "请使用哔哩哔哩 App 扫码登录花火",
        "actions": [
            {"key": "search_upper", "label": "花火 UP 主搜索", "required_params": ["keyword"]},
            {"key": "popular_up_list", "label": "花火热门 UP 主榜", "required_params": []},
        ],
    },
}

_ACTIVE_LOGIN_SESSIONS: Dict[str, Dict[str, Any]] = {}
_QR_TTL_SECONDS = 180


@dataclass
class _CommercialQrSession:
    session_id: str
    platform: str
    created_at: float
    mode: str = "playwright"  # playwright | bilibili_http
    pw: Any = None
    browser: Any = None
    ctx: Any = None
    page: Any = None
    bili_qrcode_key: str = ""
    status: str = "waiting"  # waiting | scanned | confirmed | expired | failed
    qr_image: str = ""
    message: str = "请使用手机 App 扫码登录"
    cookie_count: int = 0
    saved_at: Optional[str] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_QR_SESSIONS: Dict[str, _CommercialQrSession] = {}


def _cookie_file_path(platform: str) -> Path:
    cookie_dir = Path(settings.COOKIE_FILES_DIR)
    cookie_dir.mkdir(parents=True, exist_ok=True)
    return cookie_dir / f"commercial_{platform}.json"


def _parse_cookie_string(cookie_str: str, domain: str) -> Dict[str, Any]:
    cookies: List[Dict[str, Any]] = []
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, val = part.split("=", 1)
        name = name.strip()
        val = val.strip()
        if not name:
            continue
        cookies.append(
            {
                "name": name,
                "value": val,
                "domain": f".{domain.lstrip('.')}",
                "path": "/",
                "httpOnly": False,
                "secure": True,
                "sameSite": "Lax",
            }
        )
    return {"cookies": cookies, "origins": []}


def _extract_cookie_list(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, dict):
        if isinstance(data.get("cookies"), list):
            return [c for c in data["cookies"] if isinstance(c, dict) and c.get("name")]
        if isinstance(data.get("cookie_info"), dict) and isinstance(data["cookie_info"].get("cookies"), list):
            return [c for c in data["cookie_info"]["cookies"] if isinstance(c, dict) and c.get("name")]
    if isinstance(data, list):
        return [c for c in data if isinstance(c, dict) and c.get("name")]
    return []


def _cookies_to_header(cookies: List[Dict[str, Any]], domain_filter: Optional[str] = None) -> str:
    pairs: List[str] = []
    seen = set()
    for c in cookies:
        name = str(c.get("name") or "").strip()
        val = c.get("value")
        if not name or val is None:
            continue
        if domain_filter:
            dom = str(c.get("domain") or "")
            if dom and domain_filter not in dom:
                continue
        if name in seen:
            continue
        seen.add(name)
        pairs.append(f"{name}={val}")
    return "; ".join(pairs)


def _load_commercial_state(platform: str) -> Tuple[Optional[Dict[str, Any]], str]:
    spec = COMMERCIAL_PLATFORMS.get(platform)
    if not spec:
        return None, "none"

    path = _cookie_file_path(platform)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            cookies = _extract_cookie_list(raw)
            if cookies:
                return {"cookies": cookies, "origins": raw.get("origins", []) if isinstance(raw, dict) else []}, "dedicated"
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[CommercialBrowser] 读取 {path} 失败: {exc}")

    try:
        from myUtils.cookie_manager import cookie_manager  # noqa: PLC0415

        fallback_plat = spec["fallback_account_platform"]
        for acc in cookie_manager.list_flat_accounts():
            if str(acc.get("platform") or "").lower() != fallback_plat:
                continue
            cookie_file = acc.get("cookie_file") or ""
            if not cookie_file:
                continue
            raw = cookie_manager._read_cookie_file(cookie_file) or {}
            cookies = _extract_cookie_list(raw)
            if cookies:
                return {"cookies": cookies, "origins": raw.get("origins", []) if isinstance(raw, dict) else []}, "workspace_account"
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[CommercialBrowser] 复用主平台 Cookie 跳过: {exc}")

    return None, "none"


def get_commercial_login_status() -> Dict[str, Any]:
    statuses: Dict[str, Any] = {}
    for key, spec in COMMERCIAL_PLATFORMS.items():
        path = _cookie_file_path(key)
        state, source = _load_commercial_state(key)
        cookies = _extract_cookie_list(state) if state else []
        updated_at: Optional[str] = None
        if path.exists():
            try:
                updated_at = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                updated_at = None
        active = _ACTIVE_LOGIN_SESSIONS.get(key)
        statuses[key] = {
            "platform": key,
            "label": spec["label"],
            "login_url": spec["login_url"],
            "logged_in": bool(cookies),
            "source": source,
            "cookie_count": len(cookies),
            "updated_at": updated_at,
            "active_session_id": active.get("session_id") if active else None,
            "actions": spec["actions"],
        }
    return {"platforms": statuses}


async def open_commercial_login(platform: str) -> Dict[str, Any]:
    spec = COMMERCIAL_PLATFORMS.get(platform)
    if not spec:
        raise ValueError(f"不支持的商业登录平台：{platform}")

    from automation_worker.client import get_worker_client  # noqa: PLC0415

    existing_state, _ = _load_commercial_state(platform)
    client = get_worker_client()
    data = await client.open_creator_center(
        platform=spec["worker_platform"],
        storage_state=existing_state or {},
        account_id=f"commercial_{platform}",
        apply_fingerprint=True,
        headless=False,
        url=spec["login_url"],
        expires_in=1800,
    )
    session_id = data.get("session_id")
    _ACTIVE_LOGIN_SESSIONS[platform] = {
        "session_id": session_id,
        "opened_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "url": spec["login_url"],
    }
    return {
        "platform": platform,
        "label": spec["label"],
        "session_id": session_id,
        "url": spec["login_url"],
        "message": f"已在远程桌面打开 {spec['label']}",
    }


def save_commercial_cookies(platform: str, cookie_text: str) -> Dict[str, Any]:
    spec = COMMERCIAL_PLATFORMS.get(platform)
    if not spec:
        raise ValueError(f"不支持的商业登录平台：{platform}")

    raw = (cookie_text or "").strip()
    if not raw:
        raise ValueError("Cookie 内容不能为空")

    if raw.startswith("{") or raw.startswith("["):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON 格式无效：{exc}") from exc
        cookies = _extract_cookie_list(parsed)
        if not cookies:
            raise ValueError("JSON 中未解析到有效 cookies 字段")
        state = {
            "cookies": cookies,
            "origins": parsed.get("origins", []) if isinstance(parsed, dict) else [],
        }
    else:
        state = _parse_cookie_string(raw, spec["domain"])
        if not state["cookies"]:
            raise ValueError("未解析到有效 Cookie 键值对，请检查粘贴内容")

    path = _cookie_file_path(platform)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _ACTIVE_LOGIN_SESSIONS.pop(platform, None)
    return {
        "platform": platform,
        "label": spec["label"],
        "cookie_count": len(state["cookies"]),
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def clear_commercial_cookies(platform: str) -> Dict[str, Any]:
    spec = COMMERCIAL_PLATFORMS.get(platform)
    if not spec:
        raise ValueError(f"不支持的商业登录平台：{platform}")
    path = _cookie_file_path(platform)
    if path.exists():
        path.unlink()
    _ACTIVE_LOGIN_SESSIONS.pop(platform, None)
    return {"platform": platform, "cleared": True}


# ===========================================================================
# 网页内纯二维码扫码登录（小红书蒲公英 / 抖音星图 / 抖音巨量算数 / B站花火）
# ===========================================================================


async def _close_qr_session(session_id: str) -> None:
    sess = _QR_SESSIONS.pop(session_id, None)
    if not sess:
        return
    try:
        if sess.browser:
            await sess.browser.close()
    except Exception:
        pass
    try:
        if sess.pw:
            await sess.pw.stop()
    except Exception:
        pass


async def _gc_qr_sessions() -> None:
    now = time.time()
    expired = [sid for sid, s in list(_QR_SESSIONS.items()) if now - s.created_at > _QR_TTL_SECONDS + 30]
    for sid in expired:
        await _close_qr_session(sid)


def _render_qr_data_url(content: str) -> str:
    import qrcode  # noqa: PLC0415

    img = qrcode.make(content, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


async def _extract_pure_qr_from_page(page: Any) -> Optional[str]:
    """只提取页面（或任意 iframe）里真正的方形二维码 data URL 或元素截图，绝不截整页背景。"""
    js_find = """() => {
      const ok = (s) => typeof s === 'string' && s.startsWith('data:image/') && s.length > 800;
      const imgs = Array.from(document.querySelectorAll('img'));
      // 1) alt / aria-label 明确标注二维码
      for (const img of imgs) {
        const label = (img.getAttribute('aria-label') || img.getAttribute('alt') || '').toLowerCase();
        if (/二维码|qrcode|qr\\s*code/.test(label) && ok(img.src)) return img.src;
      }
      // 2) 方形 data:image/png（120~360px）
      for (const img of imgs) {
        const r = img.getBoundingClientRect();
        if (r.width >= 110 && r.height >= 110 && r.width <= 380 && Math.abs(r.width - r.height) <= 30 && ok(img.src)) {
          return img.src;
        }
      }
      // 3) 方形 canvas
      for (const c of document.querySelectorAll('canvas')) {
        const r = c.getBoundingClientRect();
        if (r.width >= 110 && r.height >= 110 && r.width <= 380 && Math.abs(r.width - r.height) <= 30) {
          try {
            const url = c.toDataURL('image/png');
            if (ok(url)) return url;
          } catch (e) {}
        }
      }
      return null;
    }"""

    for target in [page, *page.frames]:
        try:
            src = await target.evaluate(js_find)
            if isinstance(src, str) and src.startswith("data:image/"):
                return src
        except Exception:
            continue

    # 尝试对明确的二维码选择器做元素截图（绝不截整页）
    selectors = [
        'img[aria-label="二维码"]',
        'img[alt="二维码"]',
        "#douyin_login_comp_scan_code_qrcode img",
        "img.css-1lhmg90",
        "img[src*='qrcode']",
        "canvas[class*='qr']",
        "div[class*='qrcode'] img",
        "div[class*='qrcode'] canvas",
    ]
    for target in [page, *page.frames]:
        for sel in selectors:
            try:
                loc = target.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    box = await loc.bounding_box()
                    if box and 100 <= box["width"] <= 400 and 100 <= box["height"] <= 400:
                        raw = await loc.screenshot(type="png")
                        return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
            except Exception:
                continue
    return None


def _is_commercial_logged_in(platform: str, url: str, cookies: List[Dict[str, Any]]) -> bool:
    cur = (url or "").lower()
    names = {str(c.get("name") or "") for c in cookies if c.get("value")}
    if platform == "xiaohongshu_pgy":
        if any(m in cur for m in ("/login", "passport", "signin")):
            return False
        return bool(names & {"customer-sso-sid", "galaxy_creator_session_id", "web_session", "x-user-id-pgy"})
    if platform == "xingtu":
        if any(m in cur for m in ("/login", "passport", "sso.oceanengine", "open.douyin.com")):
            return False
        return "xingtu.cn" in cur and bool(names & {"sessionid", "sessionid_ss", "star_sessionid", "gftoken", "sid_tt"})
    if platform == "douyin_juliang":
        if "/login" in cur or "passport" in cur:
            return False
        return ("creator.douyin.com" in cur or "oceanengine.com" in cur) and bool(
            names & {"sessionid", "sessionid_ss", "sid_tt", "passport_csrf_token"}
        )
    if platform == "bilibili_huahuo":
        return "SESSDATA" in names
    return False


async def _start_bilibili_huahuo_qrcode() -> Dict[str, Any]:
    """B站花火走官方 Passport HTTP 出码，200ms 返回高清纯二维码。"""
    headers = {"User-Agent": DEFAULT_UA, "Referer": "https://huahuo.bilibili.com/"}
    async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
        resp = await client.get("https://passport.bilibili.com/x/passport-login/web/qrcode/generate")
        body = resp.json()
    if body.get("code") != 0 or not (body.get("data") or {}).get("url"):
        raise RuntimeError(f"B站出码失败：{body.get('message') or '未知错误'}")

    qr_url = body["data"]["url"]
    qr_key = body["data"]["qrcode_key"]
    qr_image = _render_qr_data_url(qr_url)
    sid = f"cqr_bilibili_huahuo_{secrets.token_hex(6)}"
    spec = COMMERCIAL_PLATFORMS["bilibili_huahuo"]
    _QR_SESSIONS[sid] = _CommercialQrSession(
        session_id=sid,
        platform="bilibili_huahuo",
        created_at=time.time(),
        mode="bilibili_http",
        bili_qrcode_key=qr_key,
        status="waiting",
        qr_image=qr_image,
        message=spec["scan_tip"],
    )
    return {
        "session_id": sid,
        "platform": "bilibili_huahuo",
        "label": spec["label"],
        "status": "waiting",
        "qr_image": qr_image,
        "expires_in": _QR_TTL_SECONDS,
        "message": spec["scan_tip"],
    }


async def start_commercial_qrcode(platform: str) -> Dict[str, Any]:
    """启动商业平台网页内纯二维码扫码登录（支持 蒲公英 / 星图 / 巨量算数 / B站花火）。"""
    spec = COMMERCIAL_PLATFORMS.get(platform)
    if not spec:
        raise ValueError(f"不支持的商业扫码平台：{platform}")

    await _gc_qr_sessions()
    for sid, s in list(_QR_SESSIONS.items()):
        if s.platform == platform:
            await _close_qr_session(sid)

    if platform == "bilibili_huahuo":
        return await _start_bilibili_huahuo_qrcode()

    from utils.automation_provider import async_playwright  # noqa: PLC0415
    from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

    pw = await async_playwright().start()
    browser = ctx = None
    try:
        browser, ctx, _, _ = await create_context_with_policy(
            pw,
            platform=spec["worker_platform"],
            account_id=None,
            headless=True,
            storage_state={},
            force_ephemeral=True,
            disable_proxy=True,
        )
        page = await ctx.new_page()
        await page.set_viewport_size({"width": 1280, "height": 800})

        if platform == "xiaohongshu_pgy":
            await page.goto("https://pgy.xiaohongshu.com/", wait_until="domcontentloaded", timeout=35000)
            await asyncio.sleep(3.0)
            login_btn = page.get_by_text("登录", exact=False).first
            if await login_btn.count() > 0:
                await login_btn.click(timeout=5000)
                await asyncio.sleep(2.0)
            # 精准点击登录框右上角粉色二维码切换角标（避开下方遮罩 div）
            sw = page.locator("img[src*='qr_code'], .login-box img").first
            if await sw.count() > 0:
                box = await sw.bounding_box()
                if box:
                    await page.mouse.click(box["x"] + box["width"] - 10, box["y"] + 10)
                    await asyncio.sleep(2.5)

        elif platform == "douyin_juliang":
            # 巨量算数 / 抖音指数与抖音创作者登录态互通，直达纯净扫码页
            await page.goto(
                "https://creator.douyin.com/creator-micro/login?enter_from=qr",
                wait_until="domcontentloaded",
                timeout=35000,
            )
            await asyncio.sleep(3.5)

        elif platform == "xingtu":
            # 星图达人/创作者入口支持直接拉起抖音 App 扫码授权
            await page.goto(
                "https://sso.oceanengine.com/xingtu/login?role=2",
                wait_until="domcontentloaded",
                timeout=35000,
            )
            await asyncio.sleep(3.0)
            # 勾选协议复选框最左边缘，避免误点协议外链
            cb = page.locator("input[type='checkbox'], .byted-checkbox-inner, .byted-checkbox").first
            if await cb.count() > 0:
                cbox = await cb.bounding_box()
                if cbox:
                    await page.mouse.click(cbox["x"] + 8, cbox["y"] + cbox["height"] / 2)
                    await asyncio.sleep(0.5)
            dy_btn = page.get_by_text("我是抖音达人", exact=False).first
            if await dy_btn.count() > 0:
                await dy_btn.click(force=True)
                await asyncio.sleep(4.0)
            # 如果弹出新页（排除 protocol 协议页），切换到扫码页
            for pg in ctx.pages:
                if "protocol" not in (pg.url or "").lower() and pg != page:
                    page = pg
                    break
            # 若星图未跳出二维码，兜底拉起抖音官方扫码页（同一抖音登录态）
            qr_try = await _extract_pure_qr_from_page(page)
            if not qr_try:
                await page.goto(
                    "https://creator.douyin.com/creator-micro/login?enter_from=qr",
                    wait_until="domcontentloaded",
                    timeout=35000,
                )
                await asyncio.sleep(3.5)

        # 轮询最多 10 秒等待纯二维码渲染完成
        qr_image: Optional[str] = None
        for _ in range(10):
            qr_image = await _extract_pure_qr_from_page(page)
            if qr_image:
                break
            await asyncio.sleep(1.0)

        if not qr_image:
            raise RuntimeError(f"未能从 {spec['label']} 提取到二维码，请点击「刷新二维码」重试")

        sid = f"cqr_{platform}_{secrets.token_hex(6)}"
        _QR_SESSIONS[sid] = _CommercialQrSession(
            session_id=sid,
            platform=platform,
            created_at=time.time(),
            mode="playwright",
            pw=pw,
            browser=browser,
            ctx=ctx,
            page=page,
            status="waiting",
            qr_image=qr_image,
            message=spec["scan_tip"],
        )
        return {
            "session_id": sid,
            "platform": platform,
            "label": spec["label"],
            "status": "waiting",
            "qr_image": qr_image,
            "expires_in": _QR_TTL_SECONDS,
            "message": spec["scan_tip"],
        }
    except Exception:
        if browser:
            try:
                await browser.close()
            except Exception:
                pass
        try:
            await pw.stop()
        except Exception:
            pass
        raise


async def poll_commercial_qrcode(session_id: str) -> Dict[str, Any]:
    sess = _QR_SESSIONS.get(session_id)
    if not sess:
        return {"session_id": session_id, "status": "expired", "message": "扫码会话已失效，请重新获取二维码"}

    async with sess.lock:
        if sess.status == "confirmed":
            return {
                "session_id": session_id,
                "platform": sess.platform,
                "status": "confirmed",
                "cookie_count": sess.cookie_count,
                "saved_at": sess.saved_at,
                "message": "扫码登录成功，登录态已保存",
            }
        if time.time() - sess.created_at > _QR_TTL_SECONDS:
            await _close_qr_session(session_id)
            return {"session_id": session_id, "platform": sess.platform, "status": "expired", "message": "二维码已过期，请刷新重试"}

        # B站花火纯 HTTP 轮询
        if sess.mode == "bilibili_http":
            try:
                headers = {"User-Agent": DEFAULT_UA, "Referer": "https://huahuo.bilibili.com/"}
                async with httpx.AsyncClient(headers=headers, timeout=15.0) as client:
                    resp = await client.get(
                        "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                        params={"qrcode_key": sess.bili_qrcode_key},
                    )
                    body = resp.json()
                    data = body.get("data") or {}
                    code = data.get("code")
                    if code == 0:
                        cookies = [
                            {
                                "name": k,
                                "value": v,
                                "domain": ".bilibili.com",
                                "path": "/",
                                "httpOnly": False,
                                "secure": True,
                                "sameSite": "Lax",
                            }
                            for k, v in resp.cookies.items()
                        ]
                        state = {"cookies": cookies, "origins": []}
                        _cookie_file_path("bilibili_huahuo").write_text(
                            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                        sess.status = "confirmed"
                        sess.cookie_count = len(cookies)
                        sess.saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        await _close_qr_session(session_id)
                        return {
                            "session_id": session_id,
                            "platform": sess.platform,
                            "status": "confirmed",
                            "cookie_count": sess.cookie_count,
                            "saved_at": sess.saved_at,
                            "message": "B站花火扫码登录成功，登录态已保存",
                        }
                    if code == 86090:
                        sess.status = "scanned"
                        sess.message = "已扫码，请在 B 站 App 点击确认登录"
                    elif code == 86038:
                        await _close_qr_session(session_id)
                        return {"session_id": session_id, "platform": sess.platform, "status": "expired", "message": "二维码已过期，请刷新重试"}
                remaining = max(0, int(_QR_TTL_SECONDS - (time.time() - sess.created_at)))
                return {
                    "session_id": session_id,
                    "platform": sess.platform,
                    "status": sess.status,
                    "remaining_seconds": remaining,
                    "message": sess.message,
                }
            except Exception as exc:  # noqa: BLE001
                return {"session_id": session_id, "platform": sess.platform, "status": "waiting", "message": f"轮询重试中：{exc}"}

        # Playwright 轮询（蒲公英 / 星图 / 巨量）
        try:
            cookies = await sess.ctx.cookies()
            cur_url = sess.page.url
            logged_in = _is_commercial_logged_in(sess.platform, cur_url, cookies)
            # 星图若走了抖音创作者扫码页，检测到创作者登录成功后同步访问一次 xingtu 拿星图域 Cookie
            if not logged_in and sess.platform == "xingtu" and _is_commercial_logged_in("douyin_juliang", cur_url, cookies):
                logged_in = True
                try:
                    await sess.page.goto("https://www.xingtu.cn/ad/creator/market", wait_until="domcontentloaded", timeout=15000)
                    await asyncio.sleep(2.0)
                except Exception:
                    pass

            if logged_in:
                state = await sess.ctx.storage_state()
                path = _cookie_file_path(sess.platform)
                path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                sess.status = "confirmed"
                sess.cookie_count = len(state.get("cookies") or [])
                sess.saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                sess.message = "扫码登录成功，登录态已保存"
                await _close_qr_session(session_id)
                return {
                    "session_id": session_id,
                    "platform": sess.platform,
                    "status": "confirmed",
                    "cookie_count": sess.cookie_count,
                    "saved_at": sess.saved_at,
                    "message": sess.message,
                }

            body_text = ""
            try:
                body_text = await sess.page.inner_text("body")
            except Exception:
                pass
            if any(k in body_text for k in ("已扫码", "请在手机上确认", "扫描成功")):
                sess.status = "scanned"
                sess.message = "已扫码，请在手机端点击确认登录"

            remaining = max(0, int(_QR_TTL_SECONDS - (time.time() - sess.created_at)))
            return {
                "session_id": session_id,
                "platform": sess.platform,
                "status": sess.status,
                "remaining_seconds": remaining,
                "message": sess.message,
            }
        except Exception as exc:  # noqa: BLE001
            await _close_qr_session(session_id)
            return {"session_id": session_id, "platform": sess.platform, "status": "failed", "message": f"扫码状态检查异常：{exc}"}


async def cancel_commercial_qrcode(session_id: str) -> Dict[str, Any]:
    await _close_qr_session(session_id)
    return {"session_id": session_id, "cancelled": True}


# ===========================================================================
# 商业平台直采（蒲公英 / 星图 / 巨量算数 / B站花火）
# ===========================================================================


async def _crawl_pgy_direct(action: str, params: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    cookies = _extract_cookie_list(state)
    cookie_header = _cookies_to_header(cookies, "xiaohongshu.com") or _cookies_to_header(cookies)
    if not cookie_header:
        raise RuntimeError("小红书蒲公英缺少有效登录态，请先扫码登录")

    headers = {
        "User-Agent": DEFAULT_UA,
        "Cookie": cookie_header,
        "Referer": "https://pgy.xiaohongshu.com/",
        "Origin": "https://pgy.xiaohongshu.com",
        "Accept": "application/json, text/plain, */*",
    }

    keyword = str(params.get("keyword") or params.get("search_word") or "").strip()
    page_num = int(params.get("page_num") or 1)
    page_size = min(int(params.get("page_size") or 20), 50)

    if action == "blogger_detail":
        user_id = str(params.get("user_id") or "").strip()
        if not user_id:
            raise ValueError("请填写蒲公英博主 user_id")
        async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
            r1 = await client.get(f"https://pgy.xiaohongshu.com/api/solar/cooperator/user/blogger/{user_id}")
            r2 = await client.get(
                "https://pgy.xiaohongshu.com/api/pgy/kol/data/core_data",
                params={"userId": user_id, "business": 0, "noteType": 3, "advertiseSwitch": 1, "dateType": 1},
            )
            d1 = r1.json() if r1.status_code == 200 else {}
            d2 = r2.json() if r2.status_code == 200 else {}
            if (d1.get("code") in (-1, 401, 403, 902)) or r1.status_code in (401, 403):
                raise RuntimeError("蒲公英登录态已过期或无权限，请重新扫码登录")
            return {"data": {"blogger": d1.get("data") or d1, "core_data": d2.get("data") or d2}}

    captured: List[Dict[str, Any]] = []
    from utils.automation_provider import async_playwright  # noqa: PLC0415
    from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

    pw = await async_playwright().start()
    browser = ctx = None
    try:
        browser, ctx, _, _ = await create_context_with_policy(
            pw,
            platform="xiaohongshu",
            account_id=None,
            headless=True,
            storage_state=state,
            force_ephemeral=True,
            disable_proxy=True,
        )
        page = await ctx.new_page()

        async def _on_response(resp):
            url = resp.url
            if any(
                marker in url
                for marker in (
                    "/api/pgy/content_square/search_note",
                    "/api/solar/cooperator/blogger",
                    "/api/solar/cooperator/user/blogger",
                    "/api/pgy/kol/",
                )
            ):
                try:
                    if resp.status == 200:
                        body = await resp.json()
                        if isinstance(body, dict) and body.get("data"):
                            captured.append({"url": url, "body": body})
                except Exception:
                    pass

        page.on("response", _on_response)
        target = (
            f"https://pgy.xiaohongshu.com/solar/pre-trade/note-square?keyword={quote(keyword)}"
            if action == "content_square"
            else f"https://pgy.xiaohongshu.com/solar/pre-trade/blogger-list?keyword={quote(keyword)}"
        )
        await page.goto(target, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(4.0)

        if "login" in page.url.lower() or "passport" in page.url.lower():
            raise RuntimeError("蒲公英跳转到登录页，请重新扫码登录")

        if not captured and action == "content_square":
            res = await page.evaluate(
                """async ({kw, pn, ps}) => {
                    const r = await fetch('https://edith.xiaohongshu.com/api/pgy/content_square/search_note_v2', {
                        method: 'POST',
                        credentials: 'include',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({keyword: kw, pageNum: pn, pageSize: ps})
                    });
                    return await r.json();
                }""",
                {"kw": keyword, "pn": page_num, "ps": page_size},
            )
            if isinstance(res, dict) and res.get("data"):
                captured.append({"url": "search_note_v2", "body": res})

        if not captured:
            raise RuntimeError("未从蒲公英页面捕获到数据（请确认登录账号已开通蒲公英权限）")
        return captured[-1]["body"]
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def _crawl_xingtu_direct(action: str, params: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    keyword = str(params.get("keyword") or "").strip()
    o_author_id = str(params.get("o_author_id") or "").strip()

    # 如果用户在「星图达人详情」里填的是昵称（如“影视飓风”）而不是纯数字 ID，自动转为按关键词搜达人
    effective_action = action
    if action == "creator_detail":
        if not o_author_id:
            raise ValueError("请填写星图达人 ID 或达人昵称")
        if not o_author_id.isdigit():
            effective_action = "search_creator"
            keyword = o_author_id

    from utils.automation_provider import async_playwright  # noqa: PLC0415
    from myUtils.automation_context_factory import create_context_with_policy  # noqa: PLC0415

    captured: List[Dict[str, Any]] = []
    pw = await async_playwright().start()
    browser = ctx = None
    try:
        browser, ctx, _, _ = await create_context_with_policy(
            pw,
            platform="douyin",
            account_id=None,
            headless=True,
            storage_state=state,
            force_ephemeral=True,
            disable_proxy=True,
        )
        page = await ctx.new_page()

        async def _on_response(resp):
            url = resp.url
            if any(
                marker in url
                for marker in (
                    "/gw/api/gsearch/",
                    "/gw/api/author/",
                    "search_for_author_square",
                    "get_author_base_info",
                )
            ):
                try:
                    if resp.status == 200:
                        body = await resp.json()
                        if isinstance(body, dict) and (body.get("authors") or body.get("data") or body.get("base_resp")):
                            captured.append({"url": url, "body": body})
                except Exception:
                    pass

        page.on("response", _on_response)
        if effective_action == "creator_detail":
            target = f"https://www.xingtu.cn/ad/creator/author-homepage/douyin-video/{quote(o_author_id)}"
        else:
            target = f"https://www.xingtu.cn/ad/creator/market?keyword={quote(keyword)}"

        await page.goto(target, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(4.5)

        if any(m in page.url.lower() for m in ("login", "passport", "sso")):
            raise RuntimeError("星图登录态已过期或当前账号未开通星图客户权限")
        if not captured:
            raise RuntimeError("未从星图页面捕获到达人数据（请确认登录账号已开通星图客户/品牌方权限）")
        return captured[-1]["body"]
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def _fallback_xingtu_tikhub(action: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """当本地抖音号未开通星图品牌客户权限时，自动尝试 TikHub 已开通的星图 v1 公开接口作为备用。"""
    from myUtils.tikhub_client import get_tikhub_client  # noqa: PLC0415

    client = get_tikhub_client()
    if client is None:
        return None
    raw_id = str(params.get("o_author_id") or "").strip()
    kw = str(params.get("keyword") or (raw_id if raw_id and not raw_id.isdigit() else "")).strip()
    try:
        if action == "creator_detail" and raw_id.isdigit():
            return await client.request_path(
                "/api/v1/douyin/xingtu/kol_base_info_v1",
                method="GET",
                params={"kolId": raw_id},
            )
        if kw:
            return await client.request_path(
                "/api/v1/douyin/xingtu/search_kol_v1",
                method="GET",
                params={"keyword": kw, "page": 1, "limit": 20},
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CommercialBrowser] TikHub 星图备用失败: {exc}")
    return None


async def _crawl_juliang_direct(action: str, params: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """使用抖音/巨量登录态抓取抖音热点词或关键词热度趋势。"""
    cookies = _extract_cookie_list(state)
    cookie_header = _cookies_to_header(cookies, "douyin.com") or _cookies_to_header(cookies)
    headers = {
        "User-Agent": DEFAULT_UA,
        "Cookie": cookie_header,
        "Referer": "https://www.douyin.com/",
    }
    if action == "hot_words":
        async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
            r = await client.get(
                "https://www.douyin.com/aweme/v1/web/hot/search/list/",
                params={"device_platform": "webapp", "aid": "6383", "channel": "channel_pc_web", "detail_list": "1"},
            )
            body = r.json() if r.status_code == 200 else {}
            word_list = ((body.get("data") or {}).get("word_list")) or []
            if not word_list:
                raise RuntimeError("未拉取到抖音热点词，请重新扫码登录巨量算数")
            return {"data": word_list}

    keyword = str(params.get("keyword") or "").strip()
    if not keyword:
        raise ValueError("请输入查询关键词 keyword")
    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        r = await client.get(
            "https://trendinsight.oceanengine.com/api/open/index/get_multi_keyword_hot_trend",
            params={"keyword_list": keyword},
        )
        if r.status_code == 200:
            body = r.json()
            if isinstance(body, dict) and body.get("data"):
                return body
    raise RuntimeError("巨量算数关键词趋势直采未返回数据（可能需要重新扫码或切换 TikHub 备用）")


async def _crawl_huahuo_direct(action: str, params: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    cookies = _extract_cookie_list(state)
    cookie_header = _cookies_to_header(cookies, "bilibili.com") or _cookies_to_header(cookies)
    if not cookie_header:
        raise RuntimeError("B站花火缺少有效登录态，请先扫码登录")
    headers = {
        "User-Agent": DEFAULT_UA,
        "Cookie": cookie_header,
        "Referer": "https://huahuo.bilibili.com/",
    }
    keyword = str(params.get("keyword") or "").strip()
    async with httpx.AsyncClient(headers=headers, timeout=20.0, follow_redirects=True) as client:
        if action == "popular_up_list":
            r = await client.get("https://api.bilibili.com/x/web-interface/ranking/v2", params={"rid": 0, "type": "all"})
            body = r.json() if r.status_code == 200 else {}
            items = ((body.get("data") or {}).get("list")) or []
            return {"data": items}
        if not keyword:
            raise ValueError("请输入搜索关键词 keyword")
        r = await client.get(
            "https://api.bilibili.com/x/web-interface/search/type",
            params={"search_type": "bili_user", "keyword": keyword, "page": 1, "page_size": 20},
        )
        body = r.json() if r.status_code == 200 else {}
        items = ((body.get("data") or {}).get("result")) or []
        return {"data": items}


async def crawl_commercial_browser(
    *,
    platform: str,
    action: str,
    params: Optional[Dict[str, Any]] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    started = time.perf_counter()
    params = params or {}
    if platform not in COMMERCIAL_PLATFORMS:
        raise ValueError(f"不支持的商业直采平台：{platform}")

    state, source = _load_commercial_state(platform)
    if not state:
        label = COMMERCIAL_PLATFORMS[platform]["label"]
        raise RuntimeError(f"尚未登录 {label}，请先点击上方「扫码登录」")

    crawl_mode = "browser"
    if platform == "xiaohongshu_pgy":
        payload = await _crawl_pgy_direct(action, params, state)
    elif platform == "xingtu":
        try:
            payload = await _crawl_xingtu_direct(action, params, state)
        except RuntimeError as direct_err:
            fb = await _fallback_xingtu_tikhub(action, params)
            if fb is not None:
                payload = fb
                crawl_mode = "tikhub_backup"
            else:
                raise direct_err
    elif platform == "douyin_juliang":
        payload = await _crawl_juliang_direct(action, params, state)
    else:
        payload = await _crawl_huahuo_direct(action, params, state)

    normalized = normalize_payload(payload)
    snapshot_id: Optional[int] = None
    persisted = False
    if persist:
        hub = OfficialDataHub()
        snapshot_id = hub._save_snapshot(
            platform=platform,
            action=f"{crawl_mode}:{action}",
            params=params,
            item_count=normalized["count"],
            payload=payload,
        )
        persisted = True

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        "platform": platform,
        "action": action,
        "crawl_mode": crawl_mode,
        "cookie_source": source,
        "items": normalized["items"],
        "count": normalized["count"],
        "raw": normalized["raw"],
        "snapshot_id": snapshot_id,
        "persisted": persisted,
        "elapsed_ms": elapsed_ms,
    }
