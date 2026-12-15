---
name: prism-account-login-api
description: "登录/账号态一律走 API，不开浏览器；登录类任务交子智能体。"
version: 1.0.0
author: Prism
license: MIT
platforms: [windows, linux, macos]
metadata:
  hermes:
    tags: [Prism, login, account]
    related_skills: [prism-project-layout]
---

# 账号态与登录：API 优先，禁止开浏览器

视频号/抖音/B站 的登录和账号检查都有 API 通道，**秒级返回**；浏览器通道要起进程、
加载页面、等 DOM，一分钟起步，还容易触发平台风控。所以：

## 1. 先查状态（永远先做这一步）

```bash
prism tool invoke list_accounts --json '{}'
prism tool invoke check_account_channels --json '{"account_file":"…/cookiesFile/channels_xxx.json"}'
prism tool invoke check_account_douyin   --json '{"account_file":"…/cookiesFile/douyin_xxx.json"}'
prism tool invoke check_account_bilibili --json '{"account_file":"…/cookiesFile/bilibili_xxx.json"}'
```

`check_account_*` 返回 `success: true` 就是登录态有效，**不要再去打开投稿页“验证”**。

## 2. 需要重新登录：二维码走 API

**账号位（account_id）不需要事先存在，也不需要先建账号**：随便起一个新字符串就能出码，
扫完码后端自己落库。用户对「要先有账号才能出码」这句话发过多次火，任何把出码失败归因到
「账号库 0 个 / 没有账号位」的说法都是错的——先怀疑通路，不是账号。

```bash
prism tool invoke prism_login_qrcode_image --json '{"platform":"tencent","account_id":"new_tencent_1"}'
prism tool invoke prism_login_qrcode_status --json '{"session_id":"..."}'
```

把 `image_path` 用 `MEDIA:` 发给用户扫，轮询到 `confirmed` 即可。

**不要调** `login_to_douyin` / `login_to_channels` / `start_login_qrcode` /
`open_creator_publish_page` —— 它们会在这台电脑上弹出有头浏览器窗口。

## 2.1 扫码后弹出「账号选择」：截图发群，等用户定，绝不自己选

视频号（以及其它多身份平台）扫码后常返回 `status: risk_control`、`stage: account_selection`，
`get_login_status` 的 `verification.accounts` 会列出这一颗码能登的多个身份
（如「管理员 示例账号」与「运营者 示例品牌官号」）。**这一步必须人来定**：

1. `get_login_browser_frame` 拿当前帧（返回 `data:image/jpeg;base64,...`），
   去掉前缀 `base64.b64decode` 落盘成 png/jpg 到 `$LOCALAPPDATA/hermes/cache/scratch/`；
2. 把这张图用 `MEDIA:<绝对路径>` 发到群里，同行写清可选项（名字 + 角色）和「你定哪个，我选」；
3. **等用户在群里明确说选哪个**，再用 `login_verification_action`
   （`action: select_account`、`account_choice: <get_login_status 返回的 account_id>`）；
4. 用户不回复就不要选、不要重出码、不要猜「官号应该是某某」——选错身份会把发布落到别人的号上。

`account_choice` 只认 `get_login_status` 里那个 `account_id`（不透明 token），
不要用平台 uid 或显示名去填。

## 3. 抖音特殊通道

`sync_douyin_http_login_state`：从已绑定的 Persona Profile 复用登录态，纯 HTTP，最快。
抖音的 Cookie 校验不要用浏览器，用 `check_account_douyin`。

## 4. 开浏览器 ≠ 登录检查

投稿页打不开（被重定向回首页）**不等于掉线**：

- 先 `check_account_*` 确认 cookie；
- 若 cookie 有效但投稿页重定向 → 是账号侧限制（发布权限/管理员验证），
  需要人工处理，别反复重试、也别反复扫码。

## 5. 把登录类任务丢给子智能体

`delegation` 已开。登录检查、二维码生成、账号列表这类**只读/单步**任务，
用子智能体跑（`delegate_task`），主会话只收结论，不占上下文。

子智能体只做只读与 `prism_login_qrcode_*`；**不要**让子智能体点投稿、发作品。

## 6. 账号选择：必须截图征询，不许自己选

登录流程只要出现「选择账号 / 选身份 / 多号并列」这一步：

1. **截图当前选择页，发到群里问用户**，停在这里等答复；不要按名字、头像、粉丝数自己判断哪个是官号。
2. 截图只截选择区域，遮住无关私密信息；群里配一句「账号选择需确认」，不解释接口与页面结构。
3. 用户点名账号后再继续到 `confirmed`；等不到回复就一直等，不要重试、不要换平台。
4. **登录前先确认工作区**：Prism 官号相关一律在「品牌视频组 - Prism官号」池里登，登进测试池等于白扫，需要重来。
5. 同一账号同一时间只允许一个 bot 出码；别的 bot 已经在出码时停手，等它出完或用户改派。
