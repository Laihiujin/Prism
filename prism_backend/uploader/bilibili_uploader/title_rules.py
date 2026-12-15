"""B站稿件主标题 fail-closed 校验：直传 BilibiliUploader 与浏览器草稿/原生投稿共用同一规则。

规则来源是仓库现有约定（工具参数说明「最多 80 字」、browser_draft 原有的 >80 检查），
按 Python 码点（len(str)）计数。B站平台实际如何计数（emoji、组合 emoji、变体选择符、
全角/半角）尚未经平台回读验证，所以这里写的是「仓库规则」，不是「平台已验证规则」。

只做拒绝，不截断、不 strip、不改写：通过校验的标题原样返回。
"""

BILIBILI_TITLE_MAX_CODEPOINTS = 80

# 与 str.splitlines() 的分行字符一致：出现任意一个都会让标题变成多行。
# 制表符 \t 不在其中，它不是换行；只含空白（含 \t）的标题按「空白标题」拒绝。
TITLE_LINE_BREAKS = frozenset("\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029")


class BilibiliTitleError(ValueError):
    """标题缺失、类型不对、为空白、多行或超过仓库长度规则。"""


def validate_bilibili_title(title: object) -> str:
    if title is None:
        raise BilibiliTitleError("B站标题缺失：必须提供字符串标题")
    if not isinstance(title, str):
        raise BilibiliTitleError(
            f"B站标题必须是字符串，收到 {type(title).__name__}；不做隐式转换"
        )
    if not title.strip():
        raise BilibiliTitleError("B站标题不能为空或只含空白")
    breaks = sorted({f"U+{ord(ch):04X}" for ch in title if ch in TITLE_LINE_BREAKS})
    if breaks:
        raise BilibiliTitleError(
            f"B站标题含换行/分行字符（{', '.join(breaks)}），请改成单行标题"
        )
    if len(title) > BILIBILI_TITLE_MAX_CODEPOINTS:
        raise BilibiliTitleError(
            f"B站标题 {len(title)} 个字符（按码点计），超过仓库规则上限 "
            f"{BILIBILI_TITLE_MAX_CODEPOINTS}，不会自动截断，请在发送前修改"
        )
    return title
