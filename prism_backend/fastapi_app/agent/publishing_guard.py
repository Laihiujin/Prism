"""Hermes 发布/预览/草稿的持久 SOUL 规则。"""

from __future__ import annotations

import re
from pathlib import Path

PUBLISHING_GUARD_BEGIN = "<!-- PRISM_PUBLISH_GUARD_BEGIN -->"
PUBLISHING_GUARD_END = "<!-- PRISM_PUBLISH_GUARD_END -->"

PUBLISHING_GUARD_RULE = f"""{PUBLISHING_GUARD_BEGIN}
## Prism 发布 / 预览 / 草稿强制规则

处理任何平台任务前，必须加载 `prism-publish-workflow` 和对应 `prism-publish-<平台>` skill。只用平台专用 `preview_*`、`save_draft_to_<平台>`、`publish_video_to_<平台>`；禁用预设、批量和通用发布入口。先列完整预检，必填未知即停；定稿必须带 `file_id`，保持 `auto_declaration=true`，标题/正文/标签逐字传，先预览或存草稿并逐项回读。真实发布只接受 操作者 在当前对话对具体账号、素材、平台和动作的批准。

视频号预览、草稿、发布必须同时有 4:3 `cover_landscape`（`cover_4x3`）和 3:4 `cover_portrait`（`cover_3x4`）；缺任一张、比例不符或 `cover_check` 未通过就阻断，禁止只传 3:4、截帧替代或重复提交。

登录二维码使用项目 Chromium 无头，B站使用 TV HTTP；发布和创作者中心使用项目 Firefox。driver 必须从 `utils.automation_provider` 取得，让 Chromium 走 Patchright、Firefox 走 Playwright。`--no-sandbox` 仅属于 Chromium，绝不传给 Firefox或公共浏览器 args。若 Firefox 日志出现该参数，立即停止并报告。工具 `success` 不等于发布成功；必须回读平台实际字段，发布后还要回读状态、链接和时间。
{PUBLISHING_GUARD_END}"""


def ensure_publishing_guard(soul_path: Path) -> bool:
    """写入或更新唯一的发布规则块；SOUL 尚未播种时不创建空壳。"""
    try:
        current = soul_path.read_text(encoding="utf-8")
    except OSError:
        return False
    pattern = re.compile(
        re.escape(PUBLISHING_GUARD_BEGIN) + r".*?" + re.escape(PUBLISHING_GUARD_END),
        re.DOTALL,
    )
    if pattern.search(current):
        updated = pattern.sub(PUBLISHING_GUARD_RULE, current, count=1)
    else:
        body = current.rstrip()
        updated = (body + "\n\n" if body else "") + PUBLISHING_GUARD_RULE + "\n"
    if updated == current:
        return False
    soul_path.write_text(updated, encoding="utf-8")
    return True
