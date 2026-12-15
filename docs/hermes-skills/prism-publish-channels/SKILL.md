---
name: prism-publish-channels
description: "Prism 视频号发布：手机预览/存草稿/视频发布、统一封面与视频标注参数、短标题、封面核验与读回，与 CLI/API/MCP 工具契约。"
version: 1.3.0
author: Prism
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Prism, publish, channels]
    related_skills: [prism-project-layout]
prerequisites:
  commands: [prism]
---
# Prism 视频号发布

> **强制前置：** 执行预览、存草稿或发布前必须先读 `prism-publish-workflow`。视频号缺少 4:3 `cover_landscape` 或 3:4 `cover_portrait` 任一封面时必须阻断，不得提交。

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
| 手机预览（不存不发） | `preview_video_channels` |
| 存草稿（默认首选） | `save_draft_to_channels` |
| 视频发布（需确认） | `publish_video_to_channels` |
| 登录 / 校验 | `login_to_channels` / `check_account_channels`（不支持图文） |

预览/草稿/发表共用同一套封面、短标题、清位置、视频标注步骤。

## 视频号映射

| 统一参数 | 视频号字段 | 旧别名 |
|---|---|---|
| `cover_landscape` | 分享卡片 4:3（`cover_4x3`） | `cover_4x3` |
| `cover_portrait` | 个人主页卡片 3:4（`cover_3x4`） | `cover_3x4`、`thumbnail` |
| `declaration` | 视频标注 | `video_mark`；`marketing_mark=true` 等于 `内容包含营销广告`（三个工具都认） |

视频标注原文：`含AI生成内容` / `内容为虚构剧情，仅供娱乐` / `内容包含营销广告` / `个人观点，仅供参考` / `内容为自行拍摄` / `内容为转载`。
自动映射：ai_generated→含AI生成内容，fiction→内容为虚构剧情，仅供娱乐，marketing→内容包含营销广告，opinion→个人观点，仅供参考；无标记=不标注。

其它：`short_title`、`declare_original`（默认 false，只在 true 时代勾条款）、`category`（仅发布）、`schedule`。

## 短标题

视频号唯一的标题位就是短标题（6–16 字）。优先传定稿 `short_title`；留空才从标题推导，推不出就留空并告警。
前端发布页没有短标题输入框 → 需要定稿短标题时走工具。返回 `extras.short_title` 与 `extras.short_title_on_page` 必须一致。

## 封面核验

源图比例须与槽位一致（±1%）、短边 ≥ 600px，否则开浏览器前报错。写入后 MAE 核验（`mae_source ≤ 8` 且 `mae_before > 20`），
任一槽位不通过就停止，不会带着截帧发出。结果在 `cover_check`。

## 坑

- 位置会被自动清为「不显示位置」（`extras.location`）。标签自动去重，只传定稿标签。
- 发表结果 `verified_fields: false` 且 `platform_readback=not_performed`：`status=submitted` 只代表页面跳到了作品列表，不是平台回读。必须到视频号助手作品管理读回短标题、封面、标注、话题。
- 草稿箱：`https://channels.weixin.qq.com/platform/post/draftListManager`。发表页没有「仅自己可见」。
- 批量/预设路径不自动选视频标注；用专用工具。

## 安全基线

- 真发布前必须拿到 操作者 的明确确认；不得删除任何素材、封面、预设、账号、草稿或已发稿件。
- 不提交本地数据（cookies、指纹、代理、数据库、日志）到 Git。
- 其它后端/API 见 `docs/hermes-skills/prism-project-layout/SKILL.md`。
