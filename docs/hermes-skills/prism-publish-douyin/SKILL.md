---
name: prism-publish-douyin
description: "Prism 抖音发布：预览/存草稿/视频发布、统一封面与声明参数、读回核对，与 CLI/API/MCP 工具契约。"
version: 1.3.0
author: Prism
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Prism, publish, douyin]
    related_skills: [prism-project-layout]
prerequisites:
  commands: [prism]
---
# Prism 抖音发布

> **强制前置：** 执行预览、存草稿或发布前必须先读 `prism-publish-workflow`；本 skill 仅补充抖音字段，不得放宽统一硬门。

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
| 预览（停在「发布」前，绝不发布） | `publish_video_to_douyin` + `preview=true`（推荐）/ `douyin_preview` |
| 存草稿（默认首选） | `save_draft_to_douyin` |
| 视频发布（需确认） | `publish_video_to_douyin` |
| 图文 / 登录 / 校验 | `publish_note_to_douyin` / `login_to_douyin` / `check_account_douyin` |

三个视频工具（含 `douyin_preview`）都支持统一参数。`douyin_preview` 也认 `schedule` / `who_can_see` / `save_permission` / `location` / `hotspot` / `collection`；这些和 `platform_settings.douyin` 里的同名字段冲突会报错。不认识的参数名直接报错，不会静默丢掉。预览仍停在发布前，`platform_readback=not_performed`。

## 抖音映射

| 统一参数 | 抖音字段 | 旧别名 |
|---|---|---|
| `cover_landscape` | 横封面 4:3（`thumbnail_landscape`） | `thumbnail_landscape` |
| `cover_portrait` | 竖封面 3:4（`thumbnail_portrait`） | `thumbnail_portrait`、`thumbnail` |
| `declaration` | 自主声明 | — |

只有一张封面时也可用 `cover_file` + `cover_orientation`（landscape/portrait）。

自主声明原文：`内容由AI生成` / `虚构演绎，仅供娱乐` / `内容含营销推广信息` / `内容为个人观点或见解` / `内容为转载信息` / `无需添加自主声明`。
自动映射：ai_generated→内容由AI生成，fiction→虚构演绎，仅供娱乐，marketing→内容含营销推广信息，opinion→内容为个人观点或见解；
无标记时**不选**任何声明（确认非 AI 才显式传 `无需添加自主声明`）。声明设置失败会直接报错。存草稿的 `marketing_declaration=true` 等同显式传营销声明。

## 其它参数

`who_can_see`（公开/好友可见/仅自己可见）、`save_permission`、`location`、`hotspot`、`collection`、`product_link`/`product_title`（短标题截到 10 字）、
`mini_program_*`、`random_cover`、`schedule`、`preview`。草稿另有 `paid_price`/`paid_title`/`paid_free_trial`（未实测，付费协议须用户本人勾）。

## 坑

- 标题超过 **30** 个 Unicode 字符、含换行或含 `#` 时，工具在上传前直接报错，不会截断、取首行或删掉 `#` 后面的内容。定稿超限先报告，不要自己改。emoji 的平台计数未经实测，填写后的回读仍要核对。
- 草稿存在浏览器本地（localStorage），工具写回 `account_file`，只有用同一状态文件打开上传页才有「继续编辑」；上传页「放弃」会丢草稿，别点。
- 批量/预设路径的**公开真发布**是另一套实现（只有单张封面，不自动选声明）；用专用工具。
- 话题用定稿 `tags` 原样传；一次输入完整 `#关键词` 再空格确认，避免 `##` 或粘连。
- 禁止生产使用 `app_new/platforms/douyin_http.py`。

## 安全基线

- 真发布前必须拿到 操作者 的明确确认；不得删除任何素材、封面、预设、账号、草稿或已发稿件。
- 不提交本地数据（cookies、指纹、代理、数据库、日志）到 Git。
- 其它后端/API 见 `docs/hermes-skills/prism-project-layout/SKILL.md`。
