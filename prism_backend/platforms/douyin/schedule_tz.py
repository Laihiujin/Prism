"""抖音定时发布的时区归一化（纯标准库，可离线单测）。

抖音创作者中心的「日期和时间」输入框按北京时间理解。上游可能传入带时区的
datetime（如 ISO ``...Z`` 解析出的 UTC 时间）：直接 ``strftime`` 会把 UTC 墙钟
时间当北京时间输入，定时提前 8 小时。这里统一换算成北京时间的 naive datetime。

- 带时区的 datetime：换算到北京时间后去掉 tzinfo；
- naive datetime：保持原样（沿用现有「按本地墙钟时间理解」的行为）；
- 字符串：``Z`` 按 UTC 解析，不再被当成本地时间直接剥掉。

北京时间用固定 UTC+8（中国无夏令时）：Windows 上的 Python 默认没有 IANA 时区库，
仓库依赖里也没有 tzdata，``ZoneInfo("Asia/Shanghai")`` 在宿主机上会直接报错。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
DOUYIN_SCHEDULE_FORMAT = "%Y-%m-%d %H:%M"
_FALLBACK_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")


def to_beijing_naive(value: datetime) -> datetime:
    """带时区 → 北京时间 naive；naive 原样返回。"""
    if value.tzinfo is None or value.utcoffset() is None:
        return value
    return value.astimezone(BEIJING_TZ).replace(tzinfo=None)


def parse_schedule_text(text: str) -> Optional[datetime]:
    """解析定时字符串并归一化为北京时间 naive；无法解析返回 None。"""
    s = str(text or "").strip()
    if not s:
        return None
    if s[-1] in "Zz":
        s = s[:-1] + "+00:00"
    try:
        return to_beijing_naive(datetime.fromisoformat(s))
    except ValueError:
        pass
    plain = s.replace("T", " ")
    for fmt in _FALLBACK_FORMATS:
        try:
            return datetime.strptime(plain, fmt)
        except ValueError:
            continue
    return None


def format_douyin_schedule(value: datetime) -> str:
    """抖音「日期和时间」输入框要的文本（北京时间墙钟）。"""
    return to_beijing_naive(value).strftime(DOUYIN_SCHEDULE_FORMAT)
