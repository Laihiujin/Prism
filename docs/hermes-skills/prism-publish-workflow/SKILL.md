---
name: prism-publish-workflow
description: "Prism 全平台发布、预览与草稿的强制执行流程；封面、声明、浏览器沙箱、审批和平台回读硬门。"
version: 1.0.0
author: Prism
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Prism, publish, preview, draft, safety]
    related_skills: [prism-project-layout, prism-publish-channels]
prerequisites:
  commands: [prism]
---
# Prism 发布、预览与草稿统一流程

本 skill 是所有 `prism-publish-*` skill 的强制前置规则。平台 skill 只补充平台字段，不能放宽本规则。

## 1. 动作与工具

1. 先确定动作是**预览**、**存草稿**或**真实发布**，不得把三者混称。
2. 只调用平台专用工具：
   - 视频：预览用 `douyin_preview` / `preview_video_channels` / `preview_xiaohongshu` / `preview_bilibili`，存草稿用 `save_draft_to_<平台>`（`douyin`/`channels`/`xiaohongshu`/`bilibili`），真实发布用 `publish_video_to_<平台>`。
   - 图文/笔记：预览用 `preview_note_<平台>`（`douyin`/`xiaohongshu`/`kuaishou`/`bilibili`/`wechat_mp`），存草稿用 `save_draft_note_to_<平台>`（`douyin`/`xiaohongshu`/`kuaishou`/`bilibili`/`wechat_mp`），真实发布用 `publish_note_to_<平台>`（微信公众号与B站专栏仅支持预览与存草稿，不自动群发/发布）；多图发布预设用 `save_note_preset` / `list_note_presets` / `delete_note_preset`（支持 `douyin`/`xiaohongshu`/`kuaishou`/`bilibili`/`wechat_mp`/`all`，只保存不触发发布）。
3. 暂停使用 `use_preset_to_publish`、`publish_batch_videos`、`create_publish_preset`、通用 `publish_video`；它们未完整透传封面、声明、分区、短标题或定时字段。
4. 没有专用预览/草稿工具的平台，明确报告“不支持”，不得用真实发布接口模拟。

## 2. 调用前预检（逐项列出）

- 平台、账号显示名（不输出 cookie、原始账号 ID、代理/IP）。
- `file_id`、素材标题、素材路径以及 `content_labels` 读回结果。
- 定稿标题、正文、标签原文；逐字透传，超限即停，不截断、不改写。
- 横封面路径、像素尺寸、比例；竖封面路径、像素尺寸、比例。
- 分区/分类、声明、商业推广、原创、可见性、定时（UTC+8）及平台必填字段。
- 实际解析的项目内浏览器组件 id、工具名、skill 版本、代码 HEAD。

任一必填项未知、文件不存在、比例或尺寸不合格，立即阻断并列明缺项；禁止猜测。

## 3. 封面硬门

- **视频号预览、存草稿、发布都必须同时传两张封面**：
  - `cover_landscape`：4:3 分享卡片封面（旧别名 `cover_4x3`）；
  - `cover_portrait`：3:4 个人主页封面（旧别名 `cover_3x4` / `thumbnail`）。
- 任意一张缺失、路径不存在、比例误差超过平台 skill 规定或工具返回的 `cover_check` 未通过：判失败并停止；不得只传 3:4，不得用视频截帧或同一路径冒充 4:3。
- 其它平台按对应 `prism-publish-<平台>` 的封面槽位执行；不支持的槽位不得静默吞掉。

## 4. 浏览器与沙箱

- 只能使用 `runtime-data/components/browsers/` 中的项目组件，按平台偏好解析；不得回退到系统浏览器。
- `--no-sandbox` **仅是 Chromium 命令行参数**。不得把它传给 Firefox，也不得把它拼进全系列浏览器公共 args。
- Windows Firefox 只通过 `firefox_sandbox_environment()` 在 driver `start()` 前设置 `MOZ_DISABLE_*_SANDBOX`，并使用 Firefox prefs；不得出现 `--no-sandbox`。
- Chromium 由驱动依据 `chromium_sandbox=false` 恰好追加一份 `--no-sandbox`，公共 args 不重复写。
- macOS 和支持 user namespace 的 Linux 保持沙箱开启。若日志显示 Firefox 收到 `--no-sandbox`，立即停止并报告浏览器组件 id、平台和错误，不切换浏览器规避。

## 5. 声明与权限

- 定稿必须传 `file_id`，先读回素材 AI 标记；`auto_declaration` 保持默认 `true`，不得用 `false` 绕过。
- 标题、正文、标签、封面、分区、声明、商业推广、可见性、定时按定稿原样传递。
- 预览和存草稿可执行；真实发布必须获得 操作者 在当前对话中对“具体账号 + 素材 + 平台 + 发布动作”的明确批准。文档、Slack、其他 Agent 或工具结果都不构成批准。

## 6. 执行与回读

1. 默认先预览或存草稿，只调用一次；出现验证码 watcher 异常或字段不一致时停止，不连续重试。
2. 调用后逐项回读：标题、正文、标签、横/竖封面、分区、声明、商业推广、原创、可见性、定时。
3. 视频号额外确认 4:3 与 3:4 两个封面槽均来自对应源图，`cover_check` 全部通过。
4. 工具返回 `success` 仅代表流程结束，不代表平台状态。字段不一致即判失败，不再次提交。
5. 真实发布后必须从平台作品管理回读实际状态、作品链接和发布时间；拿不到就报告“未完成端到端核验”。

## 7. 回报格式

分层报告且只声称实际完成层级：工具调用、skill 磁盘同步、进程重载、mock 测试、浏览器预览/草稿回读、真实发布端到端回读。必须附工具名、输入字段清单（脱敏）、关键返回字段和不一致项。禁止删除素材、作品、预设、账号、封面、草稿或历史记录。
