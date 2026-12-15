"""B站主标题 fail-closed 校验：helper、直传 BilibiliUploader、浏览器草稿 validate_request 三处同一规则。

只用真实函数，不启动浏览器、不发网络请求。80 是仓库按码点计数的规则，平台计数方式未回读验证。
"""
from pathlib import Path

import pytest

from uploader.bilibili_uploader.browser_draft import BilibiliDraftError, BilibiliDraftRequest, validate_request
from uploader.bilibili_uploader.main import BilibiliUploader
from uploader.bilibili_uploader.title_rules import (
    BILIBILI_TITLE_MAX_CODEPOINTS,
    BilibiliTitleError,
    validate_bilibili_title,
)

FAMILY = "\U0001F468\u200d\U0001F469\u200d\U0001F467"  # 1 个可见 emoji = 5 个码点

INVALID = {
    "none": None,
    "empty": "",
    "spaces": "   ",
    "tab_only": "\t",
    "ideographic_space_only": "\u3000",
    "zero": 0,
    "false": False,
    "true": True,
    "int": 123,
    "float": 1.5,
    "list": ["a", "b"],
    "bytes": "标题".encode("utf-8"),
    "lf": "第一行\n第二行",
    "cr": "第一行\r第二行",
    "crlf": "第一行\r\n第二行",
    "trailing_lf": "标题\n",
    "vt": "a\vb",
    "ff": "a\fb",
    "nel": "a\x85b",
    "line_sep": "a\u2028b",
    "para_sep": "a\u2029b",
    "file_sep": "a\x1cb",
    "cjk_81": "字" * 81,
    "ascii_81": "a" * 81,
    "emoji_81": "\U0001F600" * 81,
    "family_17": FAMILY * 17,  # 17 个可见 emoji = 85 码点
    "cjk_79_plus_family": "字" * 79 + FAMILY,  # 80 个可见字符 = 84 码点
}

VALID = {
    "plain": "title",
    "cjk_80": "字" * 80,
    "ascii_80": "a" * 80,
    "emoji_80": "\U0001F600" * 80,  # 80 码点（UTF-16 为 160）
    "family_16": FAMILY * 16,  # 16 个可见 emoji = 80 码点
    "mixed_80": ("中a\U0001F600 " * 20),
    "leading_trailing_spaces": "  标题 保留空格  ",
    "inner_tab": "上集\t下集",
    "hash_kept": "#话题 标题#",
}


def _uploader(title):
    return BilibiliUploader({}, Path("video.mp4"), title, "desc", 160, ["a"], None)


def _draft(tmp_path: Path, title):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    return BilibiliDraftRequest(cookie_file="c.json", file_path=str(video), title=title)


def test_limit_is_repo_codepoint_rule():
    assert BILIBILI_TITLE_MAX_CODEPOINTS == 80
    assert issubclass(BilibiliTitleError, ValueError)


def test_valid_cases_are_exact_lengths():
    assert len(VALID["mixed_80"]) == 80
    assert len(VALID["family_16"]) == 80
    assert len(INVALID["family_17"]) == 85
    assert len(INVALID["cjk_79_plus_family"]) == 84


@pytest.mark.parametrize("title", INVALID.values(), ids=INVALID.keys())
def test_helper_rejects(title):
    with pytest.raises(BilibiliTitleError):
        validate_bilibili_title(title)


@pytest.mark.parametrize("title", VALID.values(), ids=VALID.keys())
def test_helper_returns_title_unchanged(title):
    assert validate_bilibili_title(title) is title


@pytest.mark.parametrize("title", INVALID.values(), ids=INVALID.keys())
def test_direct_uploader_rejects_before_upload(title):
    with pytest.raises(BilibiliTitleError):
        _uploader(title)


@pytest.mark.parametrize("title", VALID.values(), ids=VALID.keys())
def test_direct_uploader_writes_title_verbatim(title):
    assert _uploader(title).data.title == title


@pytest.mark.parametrize("title", INVALID.values(), ids=INVALID.keys())
def test_draft_request_rejects(tmp_path, title):
    with pytest.raises(BilibiliDraftError):
        validate_request(_draft(tmp_path, title))


@pytest.mark.parametrize("title", VALID.values(), ids=VALID.keys())
def test_draft_request_keeps_title_verbatim(tmp_path, title):
    request = _draft(tmp_path, title)
    validate_request(request)
    assert request.title == title


def test_error_messages_name_the_problem(tmp_path):
    with pytest.raises(BilibiliTitleError, match="缺失"):
        validate_bilibili_title(None)
    with pytest.raises(BilibiliTitleError, match="必须是字符串"):
        validate_bilibili_title(0)
    with pytest.raises(BilibiliTitleError, match="空白"):
        validate_bilibili_title("\t ")
    with pytest.raises(BilibiliTitleError, match="U\\+000D"):
        validate_bilibili_title("a\rb")
    with pytest.raises(BilibiliTitleError, match="81 个字符"):
        validate_bilibili_title("字" * 81)
    with pytest.raises(BilibiliDraftError, match="不会自动截断"):
        validate_request(_draft(tmp_path, "a" * 81))
