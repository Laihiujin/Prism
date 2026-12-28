"""抖音滑块验证码自动处理（搜索页 rmc-nocaptcha / verifycenter）。

只做「读图 + 拖动」这类公开页面交互，不碰登录凭据；失败时让上层按
临时风控退避重试，绝不要求人工去桌面点验证码。
"""
from __future__ import annotations

import asyncio
import io
import random
import urllib.request
from typing import Any, Dict, Optional

import cv2
import numpy as np
from PIL import Image

from loguru import logger

_GEO_JS = """() => {
  const box = el => el ? el.getBoundingClientRect().toJSON() : null;
  const bg = document.querySelector('#captcha_verify_image');
  const pc = document.querySelector('#captcha-verify_img_slide');
  if (!bg || !pc) return null;
  return {
    bgSrc: bg.src || '',
    pieceSrc: pc.src || '',
    bgRect: box(bg),
    pieceRect: box(pc),
    bgNaturalW: bg.naturalWidth || 0,
  };
}"""


def _fetch_bytes(url: str) -> Optional[bytes]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[SliderCaptcha] 下载验证码图片失败: {str(exc)[:120]}")
        return None


def _match_gap_left(
    bg_png: bytes, piece_png: bytes, piece_top_disp: float, scale: float,
) -> Optional[Dict[str, float]]:
    """在背景图里定位缺口（滑块内容被压暗的版本），返回自然坐标信息。

    滑块只能横移，缺口与滑块同一行：只在滑块当前所在的行带里搜索，
    避免把背景里同列的暗色景物误判成缺口。背景图里除真缺口外还可能
    有内容不同的干扰暗影，用滑块自身的边缘结构区分二者。
    """
    bg_img = Image.open(io.BytesIO(bg_png))
    piece_img = Image.open(io.BytesIO(piece_png))
    if piece_img.mode != "RGBA":
        return None
    bg = cv2.cvtColor(np.asarray(bg_img.convert("RGB"), dtype=np.uint8), cv2.COLOR_RGB2BGR)
    piece = cv2.cvtColor(np.asarray(piece_img, dtype=np.uint8), cv2.COLOR_RGBA2BGRA)
    if bg.shape[0] < piece.shape[0] or bg.shape[1] < piece.shape[1]:
        return None

    mask = cv2.threshold(piece[:, :, 3], 32, 255, cv2.THRESH_BINARY)[1]
    mask = cv2.erode(mask, np.ones((9, 9), np.uint8))  # 去掉白色描边
    ys, _xs = np.where(mask > 0)
    if ys.size == 0:
        return None
    # 滑块显示坐标 → 自然坐标的行带
    band_top = max(0, int(piece_top_disp / scale) + int(ys.min()) - 8)
    band_bot = min(bg.shape[0], int(piece_top_disp / scale) + int(ys.max()) + 8)

    def edges(im: np.ndarray) -> np.ndarray:
        g = cv2.cvtColor(im[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
        return cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))

    bg_e, pc_e = edges(bg), edges(piece)
    # 行带必须完整容纳模板（含透明边），否则 matchTemplate 断言失败
    top_nat = int(round(piece_top_disp / scale))
    band_top = max(0, top_nat - 8)
    band_bot = min(bg.shape[0], top_nat + piece.shape[0] + 8)
    if band_bot - band_top < pc_e.shape[0]:
        band_top = max(0, band_bot - pc_e.shape[0] - 1)
    strip = bg_e[band_top:band_bot, :]
    if strip.shape[0] < pc_e.shape[0] or strip.shape[1] < pc_e.shape[1]:
        logger.warning("[SliderCaptcha] 搜索行带小于模板，跳过")
        return None
    res = cv2.matchTemplate(strip, pc_e, cv2.TM_CCORR_NORMED, mask=mask)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, maxv, _, maxloc = cv2.minMaxLoc(res)
    if maxv < 0.45:
        logger.info(f"[SliderCaptcha] 缺口匹配置信度过低: {maxv:.3f}")
        return None
    return {
        "left_nat": float(maxloc[0]),
        "confidence": float(maxv),
        "piece_nat_w": float(piece.shape[1]),
    }


async def _find_captcha_frame(page, timeout_s: float = 8.0):
    """等验证码 iframe 渲染出背景图；页面标题先变、iframe 后到，必须等。"""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        for frame in page.frames:
            url = (frame.url or "").lower()
            if "verifycenter" not in url and "captcha" not in url:
                continue
            try:
                if await frame.locator("#captcha_verify_image").count():
                    return frame
            except Exception:  # noqa: BLE001
                continue
        await asyncio.sleep(0.5)
    return None


async def try_solve_slider(page) -> bool:
    """识别并自动通过当前页面上的滑块验证码；成功返回 True。

    几何关系（frame 内坐标）：拼图起点与背景图左缘重合，拖动手柄
    (.captcha-slider-btn) 的位移与拼图位移 1:1，因此拖动距离就是
    缺口左缘在背景图显示坐标里的 x。
    """
    captcha = await _find_captcha_frame(page)
    if captcha is None:
        logger.info("[SliderCaptcha] 未等到验证码 iframe，跳过自动处理")
        return False

    try:
        geo = await captcha.evaluate(_GEO_JS)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[SliderCaptcha] 读取验证码几何失败: {str(exc)[:120]}")
        return False
    if not geo or not geo.get("bgSrc") or not geo.get("pieceSrc"):
        return False

    bg_png = _fetch_bytes(geo["bgSrc"])
    piece_png = _fetch_bytes(geo["pieceSrc"])
    if not bg_png or not piece_png:
        return False
    bg_rect = geo.get("bgRect") or {}
    piece_rect = geo.get("pieceRect") or {}
    nat_w = float(geo.get("bgNaturalW") or 0)
    disp_w = float(bg_rect.get("width") or 0)
    if not nat_w or not disp_w:
        return False
    scale = disp_w / nat_w
    piece_top_disp = float(piece_rect.get("top") or 0) - float(bg_rect.get("top") or 0)
    piece_left_disp = float(piece_rect.get("left") or 0) - float(bg_rect.get("left") or 0)
    info = _match_gap_left(bg_png, piece_png, piece_top_disp, scale)
    if not info:
        return False
    dx = info["left_nat"] * scale - piece_left_disp
    logger.info(
        f"[SliderCaptcha] 缺口定位: 置信度={info['confidence']:.2f} "
        f"自然左缘={info['left_nat']:.0f} 拖动={dx:.1f}px"
    )

    handle = captcha.locator(".captcha-slider-btn").first
    try:
        hb = await handle.bounding_box()
    except Exception:  # noqa: BLE001
        hb = None
    if not hb:
        logger.warning("[SliderCaptcha] 未找到拖动手柄")
        return False
    hx, hy = hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2
    # 人手轨迹：起步慢、中段快、末端减速，带轻微纵向抖动与回拉
    await page.mouse.move(hx, hy)
    await page.mouse.down()
    steps = 32
    for i in range(1, steps + 1):
        p = i / steps
        eased = 3 * p * p - 2 * p * p * p  # smoothstep
        await page.mouse.move(hx + dx * eased, hy + random.uniform(-1.2, 1.2), steps=1)
        await asyncio.sleep(random.uniform(0.006, 0.02))
    await asyncio.sleep(random.uniform(0.05, 0.12))
    await page.mouse.move(hx + dx, hy + 0.5, steps=2)
    await page.mouse.up()
    # 服务端校验需要一点时间；轮询等验证码消失，别过早判失败
    deadline = asyncio.get_running_loop().time() + 9
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.8)
        try:
            if not await captcha.locator("#captcha_verify_image").count():
                return True
        except Exception:  # noqa: BLE001
            return True  # frame 已经销毁 = 通过
    return False
