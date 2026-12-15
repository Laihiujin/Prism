---
name: prism-publish-bilibili
description: "Prism B站发布：存草稿/视频发布/分P、统一封面与创作声明参数、自动路由到原生投稿页、分区、商单规则与读回，与 CLI/API/MCP 工具契约。"
version: 1.7.0
author: Prism
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Prism, publish, bilibili]
    related_skills: [prism-project-layout]
prerequisites:
  commands: [prism]
---
# Prism B站发布

> **强制前置：** 执行预览、存草稿或发布前必须先读 `prism-publish-workflow`；本 skill 仅补充 B站字段，不得放宽统一硬门。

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
| 存草稿（默认首选） | `save_draft_to_bilibili` |
| 视频发布（需确认） | `publish_video_to_bilibili` |
| 分P发布 | `publish_multipart_to_bilibili` |
| 打开投稿页查看 | `open_creator_publish_page` |
| 读回已发稿件 | `bilibili_fetch_video_detail`（BV 号） |
| 登录 / 校验 | `login_to_bilibili` / `check_account_bilibili`（不支持图文） |

## B站映射

| 统一参数 | B站字段 | 旧别名 |
|---|---|---|
| `cover_landscape` | 按图片比例放入 `cover_16x9`（个人空间）或 `cover_4x3`（首页推荐），比例误差 > 2% 报错 | `cover_16x9`、`cover_4x3`、`cover`/`thumbnail`（单封面） |
| `cover_portrait` | 无竖封面位：单独给报错，和横封面一起给则忽略并告警 | — |
| `declaration` | 创作声明 | `creation_statement` |
| `category` | 新版分区名，如 `科技数码`（库通道 `human_type2=1012`） | 旧 `tid` |

两张封面只给一张时，另一张由中心裁切自动派生（返回 `warnings` 里写明）。

创作声明原文：`内容无需标注` / `含AI生成内容` / `含虚构演绎内容` / `内容含营销信息` / `个人观点，仅供参考` / `内容为转载`。
自动映射：ai_generated→含AI生成内容，fiction→含虚构演绎内容，marketing→内容含营销信息，opinion→个人观点，仅供参考；
无标记/找不到素材/`auto_declaration=false` → `内容无需标注`。`copyright=2`（转载）固定为 `内容为转载`，与其它显式声明冲突会报错。

## 自动路由（`publish_video_to_bilibili`）

出现以下任一项时**自动走浏览器原生投稿页**，不用再手动传 `native_page`：
双封面（含 `cover_landscape`）、`category`、显式声明、`content_labels`、素材标记得出非「无需标注」的声明、`commercial`、`hide_in_space`、`native_page`。
返回 `routing.native_page` / `routing.reasons` 说明为什么走了哪条路。

- **Prism 的原生页自动化还没实现定时**（B站页面本身能否定时**未验证**，不要说成平台不支持）：上述字段和 `schedule` 同时给会直接报错，未提交。
  大多数素材标了 `ai_generated`，默认就会走原生页 → 含 AI 的稿件目前不能定时。**不要为了定时去掉 AI 声明**，报告给 操作者，等原生页定时实现。
- 其余情况走 biliup CLI / python 库（单封面、转载 `copyright=2`+`source`、`dynamic`、`is_only_self` 等稿件开关、定时）。
- 分区必填：`category` 或 `tid` 至少给一个。不要依赖旧 `tid` 默认值（160→「日常」已无效）；用 `category="科技数码"`。
- `publish_multipart_to_bilibili` 不支持原生页字段（双封面/分区名/声明/商单），传了直接报错。

## CLI 透传：`tid_v2` / `extra_fields`（只在 `publish_video_to_bilibili`）

本机 biliup-cli 1.2.11（`~/.prism/tools/biliup/windows-x86_64/biliup.exe`）原生支持，Prism 原样转成命令行参数：

| 参数 | 转成 | 规则 |
|---|---|---|
| `tid_v2` | `--tid-v2 <u32>` | 正整数 1..4294967295；**必须同时给旧 `tid`** |
| `extra_fields` | `--extra-fields '<JSON>'` | JSON 对象（也接受 JSON 字符串），≤ 8KB |

- 只走 biliup CLI。和这些同时给会**报错**（不静默丢字段）：`category`、双封面/`cover_landscape`、显式声明或素材标记自动声明、`commercial`、`native_page`、`hide_in_space`（原生页）；
  本地封面、`copyright=2`/`source`、`dynamic`、`is_only_self` 等稿件开关（python 库）。封面要用 http URL。素材含 AI 时不要用这两个参数（AI 声明只在原生页设置），**不要为此去掉声明**。
- `tid_v2` 与 `category`（分区名）同时给报错；`tid_v2` 和 `human_type2`（1012=科技数码）**对应关系未验证**，工具不换算，不要自己拿 1012 当 tid_v2。
- `extra_fields` 不能覆盖管理字段（`title`/`desc`/`tid`/`tid_v2`/`dtime`/`is_only_self`/`copyright`/`cover`/`tag`/`aid` 等，及商单 `porder`/`adorder_type`/`commercial`），
  不能含 cookie/token/csrf/SESSDATA/bili_jct 等凭据（任意层级），违者报错且不回显取值。
- 可以和 `schedule`（`--dtime`）一起用。CLI 帮助写的是定时须距提交 > 4 小时，比 2 小时校验更严，定时至少留 4 小时以上。
- **透传 ≠ 已验证支持**：AI 声明、4:3 封面、商单等字段经 `extra_fields` 发出后B站是否采纳**未验证**；返回 `cli_forwarded` + `unverified`，发布后必须用 `bilibili_fetch_video_detail` 读回。
  已实测可用的商单、AI 声明、双封面仍走原生页。存草稿和分P工具不接受这两个参数（报错）。

## 商单（务必遵守）

- 参数：`commercial=true`，`commercial_tab`（`视频带货` 默认 / `花火官方合作` / `其他`），`commercial_option`（视频带货默认 `投稿后再添加商品`），
  `其他` 须同时给 `commercial_industry` / `commercial_brand`（须 B站已备案，如 `示例品牌`）/ `commercial_form`（如 `定制软广`），文字与页面完全一致。
- **商单与仅自己可见互斥**，同时传直接报错。
- **发布后商单锁定**：无法再改私密、无法去掉商单 → 发布前确认 操作者 要公开。
- **带商单存草稿不可靠**：重开草稿可能提示花火商单已失效并移除；看 `readback.commercial_checked` / `readback.reopen_notices`，从草稿投稿前要在页面重新勾选。
- 投稿前检查封面上传响应（双封面须 2 次成功），否则不投稿。投稿后**没有自动读回**：用 `bilibili_fetch_video_detail` 读回封面、标签、分区、声明、商单。

## 存草稿（`save_draft_to_bilibili`）

走原生页只点「存草稿」，拦截投稿接口，回读草稿并在 `mismatches` 列出未生效字段（`success` 只在全部生效时为真）。
支持统一参数、`category`、`matrix_covers`（最多 5 组 `{cover_4x3, cover_16x9}`）、`only_self`（注意发布工具叫 `is_only_self`）、`commercial*`、`watermark`、`close_danmu`、`close_reply`、`selection_reply`。
草稿不保存 copyright（按声明推断）；草稿箱上限 30 条：`https://member.bilibili.com/platform/upload-manager/article?group=draft`。

## 坑

- 判断登录用创作者中心页面（`open_creator_publish_page` + 截图），不要信 `check_account_bilibili`（biliup token 过期也会 false）。
- 定时须 ≥2h 且 ≤15d；标题 ≤ 80 字；标签只用定稿（例：`示例品牌产品`、`示例旗舰产品`、`双摄守护一眼AI心`、`解锁品质生活`）。
- 登录：本机终端 `biliup login` 或账号页扫码（`/api/v1/auth/qrcode/generate?platform=bilibili`）；风控时在弹出窗口手动过验证。

## 安全基线

- 真发布前必须拿到 操作者 的明确确认；不得删除任何素材、封面、预设、账号、草稿或已发稿件。
- 不提交本地数据（cookies、指纹、代理、数据库、日志）到 Git。
- 其它后端/API 见 `docs/hermes-skills/prism-project-layout/SKILL.md`。
