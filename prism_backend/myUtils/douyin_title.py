"""抖音作品标题发布前校验：超长、多行、含 # 话题时直接报错，不替用户改写定稿标题。

上限 30 沿用本仓库现有规则（myUtils/platform_metadata_adapter.py 抖音 title_max_length=30，
发布页「填写作品标题」输入框）。这里按 Python 字符（Unicode 码点）计数；抖音对 emoji、
组合字符的计数方式未经平台实测，所以填入后仍要回读输入框，值不一致即停止发布。
"""

from __future__ import annotations

DOUYIN_TITLE_MAX_LENGTH = 30


class DouyinTitleError(ValueError):
    """定稿标题不符合抖音标题规则；在上传前抛出。"""


def validate_douyin_title(title, *, allow_empty: bool = False) -> str:
    """返回去掉首尾空白后的标题；不合规则抛 DouyinTitleError，绝不截断或删字。"""
    text = str(title or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise DouyinTitleError("抖音标题为空：请传定稿标题")
    if "\n" in text or "\r" in text:
        raise DouyinTitleError("抖音标题只能一行：定稿标题含换行，不会只取第一行，请改用单行标题、正文放 description")
    if "#" in text:
        raise DouyinTitleError("抖音标题含 #：不会自动删掉 # 后的内容，请把话题放到 tags/description")
    if len(text) > DOUYIN_TITLE_MAX_LENGTH:
        raise DouyinTitleError(
            f"抖音标题共 {len(text)} 字（按 Unicode 字符计），超过上限 {DOUYIN_TITLE_MAX_LENGTH} 字，"
            "不会自动截断；请改短后重新确认定稿")
    return text
