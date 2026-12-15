"""微博扫码登录（Weibo QR-code login）—— 平台专属后端路由。

挂载位置：``fastapi_app/api/v1/router.py``
    api_router.include_router(weibo_qrcode_router)   # router 自带 /platforms/weibo 前缀

接口（与前端 ``src/components/account/weibo-qrcode-login.tsx`` 对应）：

    POST   /api/v1/platforms/weibo/qrcode/start          出码 → { qrid, image(data URL), expires_in }
    GET    /api/v1/platforms/weibo/qrcode/poll?qrid=...  pending / scanned / confirmed / expired / failed
    POST   /api/v1/platforms/weibo/qrcode/finish?qrid=...&redirect=...  换 Cookie、落盘、注册账号
    DELETE /api/v1/platforms/weibo/qrcode/{qrid}         释放扫码会话

设计要点：
  * 二维码会话由本模块在进程内存中保管（qrid → requests.Session + 元数据），
    因为扫码确认后的 Cookie 交换必须在同一个 CookieJar 上完成；后端重启后重新出码即可。
  * 只用 requests + 桌面 UA + Referer https://weibo.com/；微博对非浏览器 UA 的请求返回 403。
  * Cookie 文件与账号入库复用仓库既有链路：``myUtils.cookie_manager.cookie_manager``
    （目录 = settings.COOKIE_FILES_DIR，文件名 = ``weibo_<uid>.json``），
    与浏览器登录接口返回的 account_file 完全一致。
  * 不落任何密钥：不写 token、不写明文密码，只保存平台下发的 Cookie。

历史的 ``POST /api/v1/auth/qrcode/generate?platform=weibo`` 仍会返回「微博不支持扫码登录」，
本模块有意不动它（避免影响现有前端分支）。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import requests
from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/platforms/weibo", tags=["微博扫码登录"])

# --------------------------------------------------------------------------- #
# 常量                                                                        #
# --------------------------------------------------------------------------- #

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": DESKTOP_UA,
    "Referer": "https://weibo.com/",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

QR_IMAGE_URL = "https://login.sina.com.cn/sso/qrcode/image"
QR_CHECK_URL = "https://login.sina.com.cn/sso/qrcode/check"
SSO_LOGIN_URL = "https://login.sina.com.cn/sso/login.php"

# 二维码默认有效期（秒），微博侧约 5 分钟，这里做本地兜底。
QR_TTL_SECONDS = 300
JSONP_CALLBACK = "STK"

# poll 已确认但没有回调地址（微博只回 alt 票据）时给前端的占位值。
# 早期前端要求 redirect 非空才调 finish；finish 把这个值当作「无地址」忽略。
ALT_SENTINEL = "alt"

# 微博 retcode（实测 50114001 = 未使用；其余按公开实现的通用约定处理，
# 未知值一律透传 msg 并保持 pending，便于按实际返回微调本表）
RETCODE_SUCCESS = 20000000
RETCODE_UNUSED = 50114001        # 未使用（未扫码）
RETCODE_SCANNED = 50114002       # 已扫描，待手机端确认
RETCODE_EXPIRED = 50114003       # 二维码失效 / 已过期
RETCODE_EXPIRED_ALT = 50114004   # 个别返回里的失效码
WEIBO_COOKIE_DOMAINS = (
    ".weibo.com",
    ".weibo.cn",
    ".sina.com.cn",
    "login.sina.com.cn",
    "passport.weibo.cn",
    "passport.weibo.com",
)


# --------------------------------------------------------------------------- #
# 会话模型                                                                    #
# --------------------------------------------------------------------------- #


@dataclass
class _QrSession:
    qrid: str
    http: requests.Session
    created_at: float
    account_id: str
    name: str = ""
    note: str = ""
    status: str = "pending"          # pending | scanned | confirmed | expired | failed
    redirect: Optional[str] = None
    alt: Optional[str] = None        # 确认时微博只回的裸票据（ALT-...），finish 阶段用它换 Cookie
    message: str = ""
    account: Optional[Dict[str, Any]] = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def expired(self) -> bool:
        return time.time() - self.created_at > QR_TTL_SECONDS


_SESSIONS: Dict[str, _QrSession] = {}
_SESSIONS_LOCK = threading.Lock()


def _gc_sessions() -> None:
    """清理过期会话，避免内存泄漏（每 5 分钟 QR 量级很小，够用）。"""
    now = time.time()
    with _SESSIONS_LOCK:
        for qrid in [k for k, v in _SESSIONS.items() if now - v.created_at > QR_TTL_SECONDS * 2]:
            _SESSIONS.pop(qrid, None)


def _get_session(qrid: str) -> _QrSession:
    with _SESSIONS_LOCK:
        session = _SESSIONS.get(qrid)
    if session is None:
        # 前端把 404/410 当作「二维码已过期，请重新获取」
        raise HTTPException(status_code=404, detail="二维码会话不存在或已过期，请重新获取二维码")
    return session


# --------------------------------------------------------------------------- #
# 请求 / 响应模型                                                              #
# --------------------------------------------------------------------------- #


class WeiboQrStartRequest(BaseModel):
    account_id: Optional[str] = None
    name: Optional[str] = None
    note: Optional[str] = None


class WeiboQrStartResponse(BaseModel):
    success: bool = True
    qrid: str
    image: str
    expires_in: int = QR_TTL_SECONDS
    message: str = ""


class WeiboQrPollResponse(BaseModel):
    success: bool = True
    status: str
    redirect: Optional[str] = None
    message: str = ""


def _new_http_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(BASE_HEADERS)
    return session


def _jsonp_unwrap(text: str, callback: str = JSONP_CALLBACK) -> Dict[str, Any]:
    """把 `window.STK && STK({...});` 解成 dict；本身就是 JSON 时也能用。"""
    body = (text or "").strip()
    if not body:
        return {}
    start = body.find("(")
    end = body.rfind(")")
    if start != -1 and end > start:
        body = body[start + 1 : end]
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        # 个别返回是 `STK && STK({...})` 之外的回调名，退化为取第一个 {...} 片段
        match = re.search(r"\{.*\}", body, re.S)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            logger.warning("weibo jsonp unwrap failed: %s", text[:200])
            return {}
    return data if isinstance(data, dict) else {}


def _abs_url(url: str) -> str:
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url


def _image_data_url(session: requests.Session, image_url: str, timeout: float = 10.0) -> str:
    """把二维码图片取回来转成 data URL。

    正向代理/内网环境下前端可能拿不到 v2.qr.weibo.cn 的图片，转 data URL 更稳；
    下载失败时退回 https 直链（前端 <img> 照样能显示）。
    """
    try:
        resp = session.get(image_url, timeout=timeout, headers={**BASE_HEADERS, "Referer": "https://weibo.com/"})
        # 微博的图片 CDN 偶尔在 IEND 之后补一个换行，严格解码器会因此报「数据损坏」，这里去掉尾部空白
        content = (resp.content or b"").rstrip()
        if resp.ok and content:
            content_type = resp.headers.get("Content-Type", "image/png").split(";")[0].strip() or "image/png"
            encoded = base64.b64encode(content).decode("ascii")
            return f"data:{content_type};base64,{encoded}"
    except requests.RequestException as exc:
        logger.warning("weibo qr image download failed: %s", exc)
    return image_url


# --------------------------------------------------------------------------- #
# 微博接口封装                                                                #
# --------------------------------------------------------------------------- #


def weibo_qr_create(session: requests.Session) -> Tuple[str, str]:
    """创建二维码，返回 (qrid, 图片 URL)。"""
    params = {"entry": "weibo", "size": "240", "callback": JSONP_CALLBACK, "_rand": str(random.random())}
    resp = session.get(QR_IMAGE_URL, params=params, timeout=15)
    resp.raise_for_status()
    payload = _jsonp_unwrap(resp.text)
    data = payload.get("data") or {}
    qrid = str(data.get("qrid") or "")
    image = _abs_url(str(data.get("image") or ""))
    if payload.get("retcode") != RETCODE_SUCCESS or not qrid or not image:
        raise HTTPException(
            status_code=502,
            detail=f"微博二维码获取失败：{payload.get('msg') or '返回内容异常'}",
        )
    return qrid, image


def weibo_qr_check(session: requests.Session, qrid: str) -> Dict[str, Any]:
    """查询扫码状态，返回原始 payload（retcode/msg/data）。"""
    params = {"entry": "weibo", "callback": JSONP_CALLBACK, "qrid": qrid, "_rand": str(random.random())}
    resp = session.get(QR_CHECK_URL, params=params, timeout=15)
    resp.raise_for_status()
    return _jsonp_unwrap(resp.text)


def _map_check_status(payload: Dict[str, Any]) -> Tuple[str, Optional[str], str, Optional[str]]:
    """把微博 retcode 映射成 pending / scanned / confirmed / expired / failed。

    返回 (status, redirect, message, alt)；alt 为确认阶段的裸票据（ALT-...）。
    """
    retcode = payload.get("retcode")
    msg = str(payload.get("msg") or "")
    data = payload.get("data") or {}

    # 只要返回里带了登录回调地址，无论 retcode 是什么都按「已确认」处理
    if isinstance(data, dict):
        early = data.get("url") or data.get("redirect") or data.get("redirect_url") or data.get("crossDomainUrl")
        if early:
            return "confirmed", _abs_url(str(early)), msg or "已确认登录", None

    if retcode == RETCODE_SUCCESS:
        redirect = ""
        if isinstance(data, dict):
            redirect = (
                data.get("url")
                or data.get("redirect")
                or data.get("redirect_url")
                or data.get("crossDomainUrl")
                or ""
            )
            if not redirect:
                alt = data.get("alt")
                # alt 常是 `sinaSSOController.doCrossDomainCallBack({...})` 形式的 JS，取出其中的 url
                if isinstance(alt, str) and "url" in alt:
                    match = re.search(r"url\s*[:=]\s*['\"]([^'\"]+)['\"]", alt)
                    if match:
                        redirect = match.group(1)
        if redirect:
            return "confirmed", _abs_url(str(redirect)), msg or "已确认登录", None
        if isinstance(data, dict) and data.get("alt"):
            # 实测（2026-11-20 抓包）：确认时 data 只有裸票据 alt="ALT-..."，
            # 不带任何 url 字段。此时按已确认处理，alt 存入会话，
            # finish 阶段再用它走 sso/login.php 换 crossDomainUrl 取 Cookie。
            return "confirmed", None, msg or "已确认登录（用 alt 换取 Cookie）", str(data.get("alt"))
        return "failed", None, msg or "已确认，但未取到登录回调地址", None

    if retcode == RETCODE_UNUSED:
        return "pending", None, msg or "未使用", None
    if retcode == RETCODE_SCANNED:
        return "scanned", None, msg or "已扫描，等待确认", None
    # 失效判定以文案为准：微博不同入口的失效码并不统一（50114003/50114004 都出现过）
    if any(word in msg for word in ("失效", "过期", "超时", "expired")):
        return "expired", None, msg or "二维码已失效", None
    if any(word in msg for word in ("确认", "登录成功", "通过")):
        return "scanned", None, msg, None
    # 未知 retcode 不直接判死：保持在 pending，让本地 TTL 兜底过期，
    # 避免微博调整返回码时把整条扫码链路打成「失败」。
    return "pending", None, msg or f"等待确认（retcode={retcode}）", None


def weibo_exchange_cookies(session: requests.Session, redirect: str) -> None:
    """用扫码确认后的回调地址换取 Cookie（SUB/SUBP 等），全部落在 session 的 CookieJar 上。"""
    params = {"url": redirect, "_rand": str(random.random())}
    resp = session.get(SSO_LOGIN_URL, params=params, timeout=20, allow_redirects=True)
    resp.raise_for_status()

    # 返回通常是 JS：location.replace("https://passport.weibo.com/...&_rand=...")
    # 需要再走一次，才能把 .weibo.com/.weibo.cn 的 Cookie 拿全。
    match = re.search(r"location\.replace\(\s*['\"]([^'\"]+)['\"]", resp.text)
    if not match:
        match = re.search(r"url\s*[:=]\s*['\"](https://[^'\"]+)['\"]", resp.text)
    if match:
        follow = match.group(1).replace("\\/", "/")
        try:
            session.get(_abs_url(follow), timeout=20, allow_redirects=True)
        except requests.RequestException as exc:
            logger.warning("weibo cross-domain follow failed: %s", exc)


def _first_cookie(session: requests.Session, name: str) -> str:
    """安全读取同名 Cookie 的值。

    微博登录成功后会在 .weibo.com / .weibo.cn / passport.weibo.com 等多个域下
    各发一份同名 SUB。此时 requests 的 ``session.cookies.get("SUB")`` 会抛
    ``CookieConflictError``（多个同名 cookie 无法确定取哪个），不是取不到值。
    这里直接迭代 jar，取第一个非空值。
    """
    for cookie in session.cookies:
        if cookie.name == name and (cookie.value or "").strip():
            return str(cookie.value)
    return ""


def _cookie_names(session: requests.Session) -> List[str]:
    return sorted({c.name for c in session.cookies if (c.value or "").strip()})


def weibo_exchange_alt(session: requests.Session, alt: str) -> Dict[str, Any]:
    """用确认阶段的裸票据 alt（ALT-...）换取各域 Cookie。

    实测（2026-11-20 抓包）：check 确认时只返回 data.alt，没有 url。
    标准流程：GET sso/login.php?entry=weibo&returntype=TEXT&crossdomain=1&cdult=3
              &domain=weibo.com&alt=<alt>&savestate=30

    返回体一次带回三样东西（实测原文）：
        {"retcode":"0","uid":"7852115291","nick":"_Siulai",
         "crossDomainUrlList":["https://passport.krcom.cn/...","https://passport.weibo.cn/...",
                               "https://passport.weibo.com/wbsso/login?ticket=ST-..."]}

    所以 **uid 和昵称这里就有，不需要再调 getUserInfo**（那条接口容易被风控挡）。
    逐个访问 crossDomainUrlList 可以把各域 Cookie 补齐；失败不影响 uid。

    返回 {"uid", "nick", "urls"}，供 finish 直接入库。
    """
    params = {
        "entry": "weibo",
        "returntype": "TEXT",
        "crossdomain": 1,
        "cdult": 3,
        "domain": "weibo.com",
        "alt": alt,
        "savestate": 30,
        "_rand": str(random.random()),
    }
    resp = session.get(SSO_LOGIN_URL, params=params, timeout=20, allow_redirects=False)
    resp.raise_for_status()

    payload = _jsonp_unwrap(resp.text)
    info: Dict[str, Any] = {"uid": "", "nick": "", "urls": []}
    if not isinstance(payload, dict):
        logger.warning("weibo alt exchange: unexpected payload %s", resp.text[:200])
        return info

    info["uid"] = str(payload.get("uid") or "").strip()
    info["nick"] = str(payload.get("nick") or "").strip()

    url_list: List[str] = []
    raw_list = payload.get("crossDomainUrlList")
    if isinstance(raw_list, list):
        url_list = [str(u) for u in raw_list if u]
    # 兼容个别入口直接给单个 url 字段的情况
    single = payload.get("crossDomainUrl") or payload.get("url")
    if single and str(single) not in url_list:
        url_list.append(str(single))
    info["urls"] = url_list

    if not url_list:
        logger.warning("weibo alt exchange: no crossDomainUrlList, raw head=%s", resp.text[:200])

    # 跟随各域地址补齐 .weibo.com/.weibo.cn 的 SUB。
    # 这里必须 catch 宽异常：CookieJar 里已有多域同名 Cookie 时，
    # 某些 requests 版本会在发送阶段抛 CookieConflictError（不是 RequestException）。
    for url in url_list:
        try:
            session.get(_abs_url(url.replace("\\/", "/")), timeout=20, allow_redirects=True)
        except Exception as exc:  # noqa: BLE001 - 单域失败不应中断整体登录
            logger.warning("weibo alt cross-domain follow failed (%s): %s", url[:80], exc)

    # 预热访问一次 weibo.com 首页，促成 XSRF-TOKEN / 会话 Cookie 完整落入 CookieJar。
    try:
        session.get("https://weibo.com/", timeout=15, headers=BASE_HEADERS, allow_redirects=True)
    except Exception as exc:  # noqa: BLE001
        logger.info("weibo home warmup after alt exchange skipped: %s", exc)

    return info


def _inline_weibo_avatar(url: str) -> str:
    """将微博图床头像转成 data URL，避免公网隧道/防盗链/CSP 下前端裂图。"""
    raw = str(url or "").strip()
    if not raw or raw.startswith("data:image/"):
        return raw
    if not raw.startswith(("http://", "https://")):
        return raw
    try:
        resp = requests.get(
            raw,
            timeout=10,
            headers={"User-Agent": BASE_HEADERS["User-Agent"], "Referer": "https://weibo.com/"},
        )
        content = getattr(resp, "content", None) or b""
        if resp.ok and 100 <= len(content) <= 256 * 1024:
            ct = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if not ct.startswith("image/"):
                ct = "image/png" if content[:4] == b"\x89PNG" else "image/jpeg"
            return f"data:{ct};base64," + base64.b64encode(content).decode("ascii")
    except requests.RequestException as exc:
        logger.info("weibo inline avatar fetch skipped: %s", exc)
    return raw


def _safe_json(resp: requests.Response) -> Dict[str, Any]:
    """容错解析 JSON（微博偶尔返回 HTML 错误页）。"""
    try:
        data = resp.json()
    except (ValueError, requests.RequestException):
        return {}
    return data if isinstance(data, dict) else {}


def weibo_fetch_profile(session: requests.Session, known_uid: str = "") -> Dict[str, str]:
    """登录后读取 uid / screen_name / avatar。

    微博没有稳定公开接口，这里按「优先 API → 再兜底 Cookie/HTML」的顺序尝试：
      1) https://weibo.com/ajax/setting/getUserInfo
      2) https://weibo.com/ajax/profile/info?uid=<uid>
      3) 从 SUB cookie（base64 后形如 `_2A25...` 的串）里正则取 uid
      4) 从 https://weibo.com/ 首页 HTML 的 $CONFIG['uid'] 里取
    """
    profile: Dict[str, str] = {}
    # 调用方已从 alt 兑换拿到 uid 时先填进来：头像只能按 uid 查 profile/info，
    # 否则会在 uid 尚未解析时跳过那一步，入库后账号没有头像。
    known_uid = str(known_uid or "").strip()
    if known_uid:
        profile["uid"] = known_uid

    def _absorb(user: Any) -> None:
        if not isinstance(user, dict):
            return
        uid = user.get("id") or user.get("idstr") or user.get("uid")
        if uid and not profile.get("uid"):
            profile["uid"] = str(uid)
        name = user.get("screen_name") or user.get("name")
        if name and not profile.get("screen_name"):
            profile["screen_name"] = str(name)
        # 头像字段名不统一：优先高清/大图，再退普通字段
        avatar = (
            user.get("avatar_hd")
            or user.get("avatar_large")
            or user.get("profile_image_url")
            or user.get("avatar")
        )
        if avatar and not profile.get("avatar"):
            profile["avatar"] = str(avatar)

    def _ajax_headers() -> Dict[str, str]:
        hdrs = {
            **BASE_HEADERS,
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
        }
        xsrf = _first_cookie(session, "XSRF-TOKEN")
        if xsrf:
            hdrs["X-XSRF-TOKEN"] = xsrf
        return hdrs

    try:
        resp = session.get("https://weibo.com/ajax/setting/getUserInfo", timeout=15, headers=_ajax_headers())
        if resp.ok:
            payload = _safe_json(resp)
            data = payload.get("data") if isinstance(payload, dict) else None
            _absorb(data if isinstance(data, dict) else payload)
    except requests.RequestException as exc:
        logger.info("weibo getUserInfo failed: %s", exc)

    if profile.get("uid") and (not profile.get("screen_name") or not profile.get("avatar")):
        try:
            resp = session.get(
                "https://weibo.com/ajax/profile/info",
                params={"uid": profile["uid"]},
                timeout=15,
                headers=_ajax_headers(),
            )
            if resp.ok:
                payload = _safe_json(resp)
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    _absorb(data.get("user"))
        except requests.RequestException as exc:
            logger.info("weibo profile/info failed: %s", exc)

    if not profile.get("uid"):
        # SUB cookie 的结构：`_2A25<...>`，其中第二段前后的数字串即 uid，正则兜底足够用。
        # 必须用 _first_cookie：多域同名 SUB 时 cookies.get 会抛 CookieConflictError。
        sub = _first_cookie(session, "SUB")
        if sub:
            match = re.search(r"_2A25([0-9]{5,})", str(sub))
            if match:
                profile["uid"] = match.group(1)

    if not profile.get("uid"):
        try:
            resp = session.get("https://weibo.com/", timeout=15, headers=BASE_HEADERS)
            match = re.search(r"\$CONFIG\['uid'\]\s*=\s*'(\d+)'", resp.text) if resp.ok else None
            if match:
                profile["uid"] = match.group(1)
        except requests.RequestException as exc:
            logger.info("weibo home page uid probe failed: %s", exc)

    # 头像/昵称收尾：uid 可能是上面几步才解析出来的，前面那次 profile/info 就没跑成。
    # 这里按最终 uid 再补一次，确保入库的账号带头像。
    if profile.get("uid") and (not profile.get("avatar") or not profile.get("screen_name")):
        try:
            resp = session.get(
                "https://weibo.com/ajax/profile/info",
                params={"uid": profile["uid"]},
                timeout=15,
                headers=_ajax_headers(),
            )
            if resp.ok:
                payload = _safe_json(resp)
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    _absorb(data.get("user"))
        except requests.RequestException as exc:
            logger.info("weibo avatar backfill failed: %s", exc)

    # 最终公开兜底：若 PC ajax 接口被风控挡住未返回头像，用移动端公开资料接口补全。
    if profile.get("uid") and (not profile.get("avatar") or not profile.get("screen_name")):
        try:
            m_resp = requests.get(
                "https://m.weibo.cn/api/container/getIndex",
                params={"type": "uid", "value": profile["uid"]},
                timeout=12,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
                    ),
                    "Referer": f"https://m.weibo.cn/u/{profile['uid']}",
                    "Accept": "application/json, text/plain, */*",
                    "X-Requested-With": "XMLHttpRequest",
                },
            )
            if m_resp.ok:
                payload = _safe_json(m_resp)
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    _absorb(data.get("userInfo"))
        except requests.RequestException as exc:
            logger.info("weibo mobile avatar fallback failed: %s", exc)

    if profile.get("avatar"):
        profile["avatar"] = _inline_weibo_avatar(profile["avatar"])

    return profile


# --------------------------------------------------------------------------- #
# 本地落地：cookie 文件 + 账号入库（复用仓库既有 cookie_manager）               #
# --------------------------------------------------------------------------- #


def _serialize_cookies(session: requests.Session) -> List[Dict[str, Any]]:
    """转成与其它平台一致的 Playwright storage_state 片段（cookies:[...]）。"""
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for cookie in session.cookies:
        domain = cookie.domain or ""
        if not any(domain == d or domain.endswith(d.lstrip(".")) or d.endswith(domain) for d in WEIBO_COOKIE_DOMAINS):
            continue
        # 同名 Cookie 可能同时出现在 .weibo.com 与 passport.weibo.com 下，按 (name, domain, path) 去重
        key = (cookie.name, domain, cookie.path or "/")
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "name": cookie.name,
                "value": cookie.value,
                "domain": domain,
                "path": cookie.path or "/",
                # Playwright 里 -1 表示会话 Cookie；requests 的 None 同样按会话处理
                "expires": float(cookie.expires) if cookie.expires else -1,
                "httpOnly": bool(cookie.has_nonstandard_attr("HttpOnly")),
                "secure": bool(cookie.secure),
                "sameSite": "Lax",
            }
        )
    return items


def register_weibo_account(
    *,
    account_id: str,
    name: str,
    user_id: str,
    avatar: str,
    note: str,
    cookies: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """走既有账号链路入库（同一张账号表、同一份 cookie 文件）。

    cookie_manager.add_account 会：
      * 按 ``weibo_<user_id>.json`` 落在 settings.COOKIE_FILES_DIR；
      * 同平台同 user_id 已存在时覆盖原账号（不新增重复账号）；
      * user_id 缺失时尝试用后端快速校验补全。
    """
    try:
        from myUtils.cookie_manager import cookie_manager

        cookie_manager.add_account(
            "weibo",
            {
                "id": account_id,
                "account_id": account_id,
                "name": name or user_id or account_id,
                "cookie": {"cookies": cookies, "origins": []},
                "status": "valid",
                "user_id": user_id or None,
                "avatar": avatar or None,
                "original_name": name or None,
                "note": note or None,
            },
        )
    except ValueError as exc:
        # 与浏览器登录不同，扫码链路拿不到 uid 时仍然把 cookie 落盘重试一次：
        # 只有「确实取不到 user_id」才会走到这里，直接给出可执行的提示。
        raise HTTPException(status_code=502, detail=f"微博账号入库失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
        logger.exception("weibo account register failed")
        raise HTTPException(status_code=502, detail=f"微博账号入库失败：{exc}") from exc

    resolved = None
    try:
        resolved = cookie_manager.get_account_by_id(account_id)
    except Exception:  # noqa: BLE001 - 回读失败不影响入库结果
        resolved = None
    if isinstance(resolved, dict):
        return resolved
    return {"account_id": account_id, "name": name, "user_id": user_id or None}


# --------------------------------------------------------------------------- #
# 路由                                                                        #
# --------------------------------------------------------------------------- #


@router.post("/qrcode/start", response_model=WeiboQrStartResponse)
async def weibo_qrcode_start(
    payload: Optional[WeiboQrStartRequest] = Body(default=None),
    account_id: Optional[str] = Query(default=None, description="账号ID（前端预生成的 account_xxx）"),
) -> WeiboQrStartResponse:
    """创建微博扫码会话，返回 qrid 与二维码图片（data URL）。"""
    _gc_sessions()

    body = payload or WeiboQrStartRequest()
    resolved_account_id = (body.account_id or account_id or "").strip() or f"account_{int(time.time() * 1000)}"

    http = _new_http_session()
    try:
        # requests 是同步库：放到线程池，避免阻塞事件循环
        qrid, image_url = await asyncio.to_thread(weibo_qr_create, http)
        image = await asyncio.to_thread(_image_data_url, http, image_url)
    except HTTPException:
        http.close()
        raise
    except requests.RequestException as exc:
        http.close()
        raise HTTPException(status_code=502, detail=f"微博二维码获取失败：{exc}") from exc

    session = _QrSession(
        qrid=qrid,
        http=http,
        created_at=time.time(),
        account_id=resolved_account_id,
        name=(body.name or "").strip(),
        note=(body.note or "").strip(),
    )
    with _SESSIONS_LOCK:
        _SESSIONS[qrid] = session

    return WeiboQrStartResponse(qrid=qrid, image=image, expires_in=QR_TTL_SECONDS)


@router.get("/qrcode/poll", response_model=WeiboQrPollResponse)
async def weibo_qrcode_poll(qrid: str = Query(..., min_length=1)) -> WeiboQrPollResponse:
    """查询扫码状态：pending / scanned / confirmed / expired / failed。"""
    session = _get_session(qrid)

    if session.status == "confirmed" and (session.redirect or session.alt):
        return WeiboQrPollResponse(
            status="confirmed",
            redirect=session.redirect,
            message=session.message,
        )
    if session.expired and session.status in ("pending", "scanned"):
        session.status = "expired"
        session.message = session.message or "二维码已过期，请重新获取"
        return WeiboQrPollResponse(status="expired", message=session.message)

    try:
        payload = await asyncio.to_thread(weibo_qr_check, session.http, qrid)
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"微博状态查询失败：{exc}") from exc

    with session.lock:
        status, redirect, message, alt = _map_check_status(payload)
        session.status = status
        # 保留首次确认时的回调地址：后续 check 若返回不带 alt 的载荷，
        # 不能把已确认的 redirect 覆盖成空，否则 finish 会 400「缺少回调地址」。
        session.redirect = redirect or session.redirect
        session.alt = alt or session.alt
        session.message = message

    return WeiboQrPollResponse(
        status=session.status,
        # 已确认但微博只回 alt 票据（没有回调地址）时，给前端一个占位标记：
        # 已部署的旧前端要求 redirect 非空才会调 finish，空字符串会被它当成失败。
        # finish 认得这个标记并忽略它，真正的换 Cookie 由 session.alt 完成。
        redirect=(
            session.redirect
            if session.redirect
            else (ALT_SENTINEL if session.status == "confirmed" and session.alt else None)
        ),
        message=session.message,
    )


@router.post("/qrcode/finish")
async def weibo_qrcode_finish(
    qrid: str = Query(..., min_length=1),
    redirect: Optional[str] = Query(default=None, description="poll 返回的登录回调地址；省略时用会话里缓存的"),
) -> Dict[str, Any]:
    """用回调地址换取 Cookie，落盘 cookies 并注册微博账号。"""
    session = _get_session(qrid)

    if session.account:
        return {"success": True, "account": session.account, "message": "账号已绑定"}

    target = (redirect or session.redirect or "").strip()
    # 旧前端把占位标记当 redirect 传回来；它不是真实地址，忽略掉走 alt 分支。
    if target == ALT_SENTINEL or not target.lower().startswith(("http://", "https://")):
        target = ""
    alt = (session.alt or "").strip()

    exchange: Dict[str, Any] = {}
    if target:
        try:
            await asyncio.to_thread(weibo_exchange_cookies, session.http, target)
        except Exception as exc:  # noqa: BLE001 - 多域同名 Cookie 会抛 CookieConflictError
            raise HTTPException(status_code=502, detail=f"微博 Cookie 换取失败：{exc}") from exc
    elif alt:
        # 实测主流路径：确认回包只有 alt 票据，没有回调地址，用 alt 换 crossDomainUrlList。
        # 该接口同时直接返回 uid / nick，优先用它们，避免再走易被风控的 getUserInfo。
        try:
            exchange = await asyncio.to_thread(weibo_exchange_alt, session.http, alt)
        except Exception as exc:  # noqa: BLE001 - 同上
            raise HTTPException(status_code=502, detail=f"微博 Cookie 换取失败（alt）：{exc}") from exc

    cookies = _serialize_cookies(session.http)
    if not cookies:
        raise HTTPException(
            status_code=502,
            detail=f"微博登录未返回任何 Cookie（已拿到名称：{_cookie_names(session.http) or '无'}）",
        )

    # 把 alt 已给出的 uid 传进去：头像/昵称只能按 uid 查 profile/info，
    # 不传就会在 uid 未解析时跳过，导致入库账号没有头像。
    profile = await asyncio.to_thread(
        weibo_fetch_profile, session.http, str(exchange.get("uid") or "").strip()
    )
    user_id = (str(exchange.get("uid") or "").strip() or (profile.get("uid") or "")).strip()
    screen_name = (str(exchange.get("nick") or "").strip() or (profile.get("screen_name") or "")).strip()
    avatar = (profile.get("avatar") or "").strip()

    if not user_id:
        raise HTTPException(
            status_code=502,
            detail=(
                "微博已登录但取不到 uid（alt 返回无 uid、profile 也无 uid）。"
                f"当前 cookie：{_cookie_names(session.http)}；"
                "请在账号「编辑」里手动补填微博 uid"
            ),
        )

    display_name = session.name or screen_name or user_id or session.account_id
    account = await asyncio.to_thread(
        register_weibo_account,
        account_id=session.account_id,
        name=display_name,
        user_id=user_id,
        avatar=avatar,
        note=session.note,
        cookies=cookies,
    )

    with session.lock:
        session.status = "confirmed"
        session.redirect = target
        session.account = account
        session.message = "微博账号已绑定"

    return {"success": True, "account": account, "message": "微博账号已绑定"}


@router.delete("/qrcode/{qrid}")
async def weibo_qrcode_close(qrid: str) -> Dict[str, Any]:
    """显式释放扫码会话（前端「结束登录会话」/关闭弹窗时可选调用）。"""
    with _SESSIONS_LOCK:
        session = _SESSIONS.pop(qrid, None)
    if session is not None:
        try:
            session.http.close()
        except Exception:  # noqa: BLE001 - 关闭失败无需影响调用方
            pass
    return {"success": True}
