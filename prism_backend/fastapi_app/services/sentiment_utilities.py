"""Public link identification and local keyword suggestions. No outbound requests."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

_HOSTS = {
    "douyin.com": "douyin", "www.douyin.com": "douyin", "v.douyin.com": "douyin",
    "xiaohongshu.com": "xiaohongshu", "www.xiaohongshu.com": "xiaohongshu", "xhslink.com": "xiaohongshu",
    "kuaishou.com": "kuaishou", "www.kuaishou.com": "kuaishou", "v.kuaishou.com": "kuaishou",
    "bilibili.com": "bilibili", "www.bilibili.com": "bilibili", "b23.tv": "bilibili",
    "tiktok.com": "tiktok", "www.tiktok.com": "tiktok", "vm.tiktok.com": "tiktok", "vt.tiktok.com": "tiktok",
    "www.xingtu.cn": "xingtu", "xingtu.cn": "xingtu", "pgy.xiaohongshu.com": "xiaohongshu_pgy",
}
_SHORT = {"v.douyin.com", "xhslink.com", "v.kuaishou.com", "b23.tv", "vm.tiktok.com", "vt.tiktok.com"}
_COMMERCIAL = {"xingtu": "https://www.xingtu.cn/", "xiaohongshu_pgy": "https://pgy.xiaohongshu.com/"}
_CONTENT = {
    "douyin": (r"/video/(\d+)", "https://www.douyin.com/video/{}"),
    "xiaohongshu": (r"/(?:explore|discovery/item)/([0-9a-fA-F]{16,32})", "https://www.xiaohongshu.com/explore/{}"),
    "kuaishou": (r"/(?:short-video|photo)/([A-Za-z0-9_-]+)", "https://www.kuaishou.com/short-video/{}"),
    "bilibili": (r"/video/((?:BV[A-Za-z0-9]+|av\d+))", "https://www.bilibili.com/video/{}"),
    "tiktok": (r"(/@[A-Za-z0-9._]+/(?:video|photo)/\d+)", "https://www.tiktok.com{}"),
}
_SHARE_URL = re.compile(r"https?://[^\s<>\x22\x27，。；！？、（）【】]+", re.I)
_KEYWORDS = {
    "口碑": ("测评", "真实体验", "优缺点", "推荐", "避雷"),
    "售后": ("质量问题", "故障", "安装", "维修", "售后", "保修"),
    "购买": ("价格", "怎么买", "对比", "值不值得买"),
}


def normalize_share_links(text: str) -> list[dict]:
    """Identify known share links without following redirects or returning sensitive parameters."""
    links = list(dict.fromkeys(m.rstrip(".,;!?)]}") for m in _SHARE_URL.findall(text)))
    if not links:
        raise ValueError("请粘贴含有 http 或 https 链接的分享文本")
    if len(links) > 25:
        raise ValueError("每次最多转换 25 个链接，不影响采集任务数量")
    result = []
    for link in links:
        try:
            parsed = urlsplit(link)
            host = parsed.hostname or ""
            if parsed.username or parsed.password or parsed.port not in (None, 80, 443):
                host = ""
        except ValueError:
            host = ""
        platform = _HOSTS.get(host)
        row = {"platform": platform, "kind": "unsupported", "url": None, "note": "不支持或不是标准平台链接"}
        if platform in _COMMERCIAL:
            row.update(kind="commercial", url=_COMMERCIAL[platform], note="商业后台入口，需要该平台的授权登录")
        elif host in _SHORT:
            row.update(kind="short", note="已识别平台短链；未联网展开，请复制跳转后的作品链接")
        elif platform in _CONTENT:
            pattern, formatter = _CONTENT[platform]
            match = re.fullmatch(pattern, parsed.path.rstrip("/"))
            if match:
                note = "已提取作品标准链接；未验证公开可访问性"
                if platform == "xiaohongshu" and "xsec_token" in parse_qs(parsed.query):
                    note = "标准链接不带分享凭证；若平台要求查看原分享，请使用原链接"
                row.update(kind="content", url=formatter.format(match.group(1)), note=note)
            else:
                row.update(kind="platform", note="已识别平台，但没有找到可转换的作品路径")
        result.append(row)
    return result


def expand_monitoring_keywords(seed: str) -> list[dict]:
    word = " ".join(seed.split())
    if not 1 <= len(word) <= 80:
        raise ValueError("请输入 1 至 80 个字符的品牌或型号")
    return [
        {"group": group, "keyword": f"{word} {suffix}", "source": "rule"}
        for group, suffixes in _KEYWORDS.items() for suffix in suffixes
        if not word.endswith(suffix)
    ]
