"""Relay user-provided SMS verification through the active Douyin browser.

2026-11 实测页面（抖音「身份验证」弹窗）：

    标题「身份验证」+ 副标题「为保障账号安全，请先完成身份验证…」
    头像 + 昵称
    两个整行可点选项（div 行，带右侧箭头，**不是 button**）：
        1) 接收短信验证码
        2) 发送短信验证
    点 1 之后进入输入阶段：出现验证码输入框 + 发送/重发按钮。

历史坑（务必保留注释，别再踩）：
  1) 旧实现只认「接收短信验证码」为 exact 文本 button，实际是可点 div 行；
  2) 曾用 `_STATE_JS % (...)` 拼 JS 模板，参数数量不匹配就抛 TypeError，
     被外层 except 静默吞掉；
  3) 改为内联字符串后，JS 里的 \n \s \d 被 Python 二次转义，浏览器报
     `SyntaxError: Invalid or unexpected token`。
  2、3 任一都会让 inspect_sms 恒返回 None → poll 恒 waiting →
  **前端永远停在二维码，不跳验证面板**（用户实际症状）。

最终方案：检测用的 JS 放在同目录 douyin_sms_state.js，运行时读取，
不经过任何 Python 字符串转义；逐帧异常写日志而不是静默吞。
"""
import asyncio
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

OPTION_TEXT = "接收短信验证码"
RESEND_RE = re.compile(r"^(重新发送|重新获取|获取验证码|发送验证码)$")

_STATE_JS_PATH = Path(__file__).with_name("douyin_sms_state.js")
_state_js_cache: str | None = None


def _state_js() -> str:
    """读取检测用 JS（缓存）。JS 单独成文件，避免 Python 字符串转义破坏正则。"""
    global _state_js_cache
    if _state_js_cache is None:
        _state_js_cache = _STATE_JS_PATH.read_text(encoding="utf-8")
    return _state_js_cache


async def inspect_sms(page, *, include_input_index=False):
    """在所有 frame 里找短信验证弹窗状态；返回 (frame, state) 或 (None, None)。

    逐帧异常写 warning 而不是静默吞：以前吞异常导致 poll 恒 waiting、
    前端不跳转，排查了很久才发现是 JS 模板/转义报错。
    """
    js = _state_js()
    for frame in page.frames:
        try:
            state = await frame.evaluate(js)
        except Exception as exc:  # noqa: BLE001 - 单帧失败不影响其它 frame
            logger.warning(f"[DouyinSMS] frame evaluate failed url={frame.url[:60]}: {exc}")
            continue
        if state:
            if not include_input_index:
                state.pop("input_index", None)
            return frame, state
    return None, None


async def _click_text_row(frame, text):
    """点「整行可点」的 div 行：先元素点击，失败按 boundingBox 中心坐标兜底。"""
    locator = frame.get_by_text(text, exact=True)
    for index in range(await locator.count()):
        candidate = locator.nth(index)
        try:
            if not await candidate.is_visible():
                continue
        except Exception:
            continue
        try:
            await candidate.click(timeout=3000)
            return True
        except Exception:
            pass
    return False


async def _click_any(frame, names):
    for name in names:
        try:
            loc = frame.get_by_text(name, exact=True)
            for i in range(await loc.count()):
                el = loc.nth(i)
                if await el.is_visible():
                    try:
                        await el.click(timeout=3000)
                        return name
                    except Exception:
                        box = await el.bounding_box()
                        if box:
                            await frame.page.mouse.click(box["x"] + box["width"] / 2,
                                                         box["y"] + box["height"] / 2)
                            return name
        except Exception:
            continue
    return ""


async def _find_visible_input(frame, index):
    if type(index) is not int or index < 0:
        return None
    field = frame.locator("input").nth(index)
    return field if await field.is_visible() else None


async def perform_sms_action(page, action, code=None):
    if action not in {"request", "resend", "submit"}:
        raise ValueError("不支持的短信验证操作")
    if action == "submit" and not re.fullmatch(r"[0-9]{4,8}", code or ""):
        raise ValueError("请输入 4–8 位数字验证码")

    frame, state = await inspect_sms(page, include_input_index=True)
    if not state:
        raise ValueError("当前登录会话不需要短信验证，请等待登录状态更新")

    if action == "request":
        if state["stage"] == "code" and state.get("sent"):
            return {"success": True, "message": "抖音已确认发送短信，请查看手机"}
        if state["stage"] == "choose":
            if not await _click_text_row(frame, OPTION_TEXT):
                raise ValueError("未能点击接收短信验证码，请先关闭远程 Chrome 的遮挡弹窗")
        sent_click = False
        for _ in range(20):
            frame, state = await inspect_sms(page, include_input_index=True)
            if state and state.get("sent"):
                return {"success": True, "message": "抖音已确认发送短信，请查看手机"}
            if state and state.get("error"):
                raise ValueError(state["error"])
            button_index = state.get("send_index") if state else None
            if not sent_click and type(button_index) is int:
                try:
                    await frame.locator('button,[role="button"]').nth(button_index).click(timeout=2500)
                except Exception as exc:
                    raise ValueError("抖音发送按钮没有点到，请关闭远程 Chrome 弹窗后重试") from exc
                sent_click = True
            await asyncio.sleep(0.25)
        raise ValueError("抖音未确认发送短信，请查看远程验证画面；不会自动重发")

    if state["stage"] != "code":
        raise ValueError("请先选择「接收短信验证码」")

    if action == "resend":
        if state.get("resend_after"):
            raise ValueError(f"请等待 {state['resend_after']} 秒后重新发送")
        clicked = await _click_any(frame, ("重新发送", "重新获取", "获取验证码", "发送验证码"))
        if not clicked:
            raise ValueError("未找到重新发送按钮，请在登录浏览器中点击")
        return {"success": True, "message": f"已请求重新发送验证码（{clicked}）"}

    field = await _find_visible_input(frame, state.get("input_index"))
    if field is None:
        raise ValueError("未找到验证码输入框，请在登录浏览器中完成验证")
    await field.fill(code, timeout=3000)

    control = None
    for name in ("验证", "确定", "下一步", "提交", "登录"):
        try:
            loc = frame.get_by_text(name, exact=True)
            for i in range(await loc.count()):
                el = loc.nth(i)
                if await el.is_visible():
                    control = el
                    break
            if control is not None:
                break
        except Exception:
            continue
    if control is None:
        try:
            loc = frame.get_by_role("button", name=re.compile("验证|确定|下一步|提交"))
            for i in range(await loc.count()):
                el = loc.nth(i)
                if await el.is_visible():
                    control = el
                    break
        except Exception:
            control = None
    if control is None:
        raise ValueError("未找到提交按钮，请在登录浏览器中完成验证")
    if not await control.is_enabled():
        raise ValueError("验证码尚不能提交，请检查输入或在登录浏览器中完成验证")
    try:
        await control.click(timeout=3000)
    except Exception:
        box = await control.bounding_box()
        if not box:
            raise ValueError("提交按钮不可点击，请在登录浏览器中完成验证")
        await frame.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    return {"success": True, "message": "验证码已提交，正在等待抖音验证结果"}
