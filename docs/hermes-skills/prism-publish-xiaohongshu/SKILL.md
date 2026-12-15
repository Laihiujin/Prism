---
name: prism-publish-xiaohongshu
description: "Prism 小红书发布：预览/视频发布、统一竖封面参数、原创默认不勾、内容类型声明提示、话题精确匹配与读回，与 CLI/API/MCP 工具契约。"
version: 1.3.0
author: Prism
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Prism, publish, xiaohongshu]
    related_skills: [prism-project-layout]
prerequisites:
  commands: [prism]
---
# Prism 小红书发布

> **强制前置：** 执行预览、存草稿或发布前必须先读 `prism-publish-workflow`；本 skill 仅补充小红书字段，不得放宽统一硬门。

工具三层暴露：MCP、API（`POST /api/v1/tool-catalog/<name>`）、CLI（`prism tool invoke <name> --json-file -`）。

## 统一参数（四平台通用，先读）

四个平台的发布/预览/草稿工具都认同一组参数，工具内部翻译成平台原生字段：

| 统一参数 | 含义 |
|---|---|
| `cover_landscape` | 横版封面本地路径 |
| `cover_portrait` | 竖版封面本地路径 |
| `declaration` | 声明原文（显式给了就用它，覆盖自动） |
| `auto_declaration` | 默认 `true`：没给 `declaration` 时按素材 `content_labels` 自动选本平台声明 |
| `content_labels` | 直接给标记数组（如 `["ai_generated"]`），不查素材库 |
| `file_id` | 素材 ID，用于查内容标记（不给就按视频文件名找素材） |

- 旧的平台参数名（见本平台映射表）仍可用；新旧同时给且取值不同会报错。
- **写错封面参数名会直接报错**（不再静默丢弃）。
- 自动声明：多个标记按 ai_generated → fiction → marketing → opinion 取第一个。
  没有 `file_id` 且文件名对不上素材时不报错，来源是 `default_no_material`（B站会落到「内容无需标注」）。定稿必须传 `file_id`。
  查素材库失败（数据库或封面库异常）会直接报错，不再按无标记放行，也不会再返回 `lookup_failed`。
  成功时 `declaration_source`（B站为 `creation_statement_source`）为 `explicit` / `explicit_labels` / `material_labels` / `default_no_material` / `auto_declaration_off`。
- 大多数素材含 AI：先 `get_material_content_labels` 确认标了 `ai_generated`，没标就 `set_material_content_labels` 补上或显式传 `declaration`。

## 发布通用规则

1. 标题、描述、标签**逐字用素材定稿**，不改写、不补话题、不用 Hermes 自动生成的文案。
2. 默认只做预览 / 存草稿；真发布（含定时）必须有 操作者 对这一条稿件的明确确认。
3. 工具返回 `success` 只代表流程跑完：发布/存草稿后必须**读回**封面、标签、声明、分区等字段。
4. 用本平台专用工具，不要用 `use_preset_to_publish` / 前端「用预设发布」：预设路径仍会丢封面、分区、声明（已知缺口）。
5. 浏览器按【用途】分引擎（2026-11-11 老大定案，preferences.json 保持 Firefox 不改）：
   - 登录二维码：B站走后端 TV HTTP（出码接口自带）；抖音/快手/视频号/小红书强制 chromium 无头（代码已内置，无需配置）。
   - 发布：按 `runtime-data/platform-browser-preferences.json`（项目自带 Firefox）。
   - 访问创作者中心：Firefox（老大实测可打开）。
6. 日志出现 `Publishing verification watcher ended: …` 而页面上没有验证码时，先停下报告，不要连续重试。
7. 禁止删除素材、封面、文案历史、预设、账号、草稿和已发稿件。

## 工具

| 能力 | 工具 |
|---|---|
| 预览（默认首选，停在「发布」前） | `preview_xiaohongshu` |
| 视频发布（需确认） | `publish_video_to_xiaohongshu` |
| 图文 / 登录 / 校验 | `publish_note_to_xiaohongshu` / `login_to_xiaohongshu` / `check_account_xiaohongshu` |

没有存草稿工具；安全验证一律用预览（发布接口被拦截，回读 `topics_missing`、`topics_exact`、`cover_crop_ratio`、`original_declaration_action`）。

## 小红书映射

| 统一参数 | 小红书字段 | 旧别名 |
|---|---|---|
| `cover_portrait` | 竖封面 3:4 | `thumbnail` |
| `cover_landscape` | 无横封面位：单独给报错，和竖封面一起给则忽略并告警 | — |
| `declaration` / 自动声明 | **不设置**。视频/图文发布时 `declaration` 非空会直接报错；预览只加警告。素材标为 `ai_generated` 时发布和发图文都会拒绝。其它标记在返回里给 `content_declaration_todo`，需在页面手动核对并告诉 操作者 | — |

## 原创声明

`declare_original` **默认 false**（CLI/MCP 工具、预览、批量/预设路径一致）；要勾原创时显式传 `true`。
只点文案恰为「原创声明/声明原创」的开关，找不到就跳过；发布后读回原创标记。

## 限制与坑

- 硬上限（超限报错，不截断）：标题 ≤ 20 字、话题 ≤ 10 个、正文 ≤ 1000 字。定稿超限先报告。
- 新版封面编辑器默认裁成 4:3：上传器先切回旧版，否则裁剪选 3:4；回读封面须竖版且与源图比例差 ≤ 5%，否则报错。
- 话题在联想里**精确**匹配，没有同名话题会被清掉 → `topics_missing` 非空要报告，不要改写定稿话题。
- `schedule` 须 1 小时后 ~ 14 天内；发布建议有头（`headless=false`）。发布按钮最多点 15 次 / 120 秒。
- 发布后到笔记管理读回标题、正文、话题、封面比例、原创。

## 安全基线

- 真发布前必须拿到 操作者 的明确确认；不得删除任何素材、封面、预设、账号、草稿或已发稿件。
- 不提交本地数据（cookies、指纹、代理、数据库、日志）到 Git。
- 其它后端/API 见 `docs/hermes-skills/prism-project-layout/SKILL.md`。
