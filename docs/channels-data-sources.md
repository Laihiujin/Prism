# 视频号数据采集：两种数据源

视频号的作品数据有两套来源，能力不同，前端「数据采集」页（`/analytics/videos/channels`）
右侧的数据源下拉可以选。

| | 创作者后台 `creator_center` | TikHub 公开 `tikhub` |
|---|---|---|
| 速度 | 慢（要起浏览器 + 加载后台） | 快（纯 HTTP，单页 15 条约 1 秒） |
| 播放量 | **有**（后台指标） | **没有**（公开视图 `read_count` 恒为 0） |
| 完播率/跳出率 | 取决于后台字段 | 无 |
| 标题/封面/时长/链接 | 有 | 有 |
| 点赞/评论/转发/收藏 | 有 | 有 |
| 登录要求 | **必须有效登录态** | 只需 TikHub Key |
| 换账号/改版影响 | 后台改版可能失效（有探测兜底） | 官方改版需更新端点 |

`auto` 是默认：先走创作者后台，登录失效或接口不通才回退 TikHub，并在返回里标明
`data_source_used` 与 `login_required`，不让人误以为拿到了深度数据。

## 接口

`POST /api/v1/analytics/collect/channels`

```json
{ "platform": "channels", "data_source": "auto" }
```

- `data_source`：`creator_center` / `tikhub` / `auto`（不传 = auto）。其他值 → 400 中文。
- 指定 `creator_center` 时**不会**静默回退：登录失效直接返回
  `login_required: true` + `final_url`，让人知道该去重新扫码。
- 指定 `tikhub` 时只走公开接口，播放量写 NULL。

## 关键实现约束（都是实测结论）

1. **账号存的 `user_id` 是 `sph…` 公开短号，TikHub 只接受 `v2_…@finder`。**
   直接透传会 422。必须先 `fetch_channel_id_to_username` 解析（0.01$/次）。
2. **解析接口会「模糊搜索」。** 传不存在的短号（如 `sphNOTEXIST000`）会返回
   **另一个真实账号**。所以解析后必须用 `fetch_channel_info(raw=true)` 的
   `Channels ID` 核对，不一致就中止，否则会把别人的作品写进本账号。
3. **封面在 `media.cover_url`，不在 `cover_img_url`。** 后者是账号头像，
   整个列表共用同一张。且微信 CDN 防盗链，裸 `cover_url` 返回 **HTTP 400**，
   必须拼上 `cover_url_token` 才是 200。
4. **分页只看游标，别看 `up_continue`。** 该字段实测恒为 0（即使还有下一页），
   误用会导致只抓一页。正确做法：`data.last_buffer`（顶层）+ 游标重复/为空即停。
5. **替代登录态的纯 HTTP 不可行。** 带 cookie 直接请求后台接口返回 HTML/鉴权失败
   （微信需要前端签名），所以创作者后台链路必须走浏览器上下文，在页面内 `fetch`。
6. **播放量缺失要写 NULL，不能写 0。** `metrics_unavailable` 机制会把不可用指标
   落成 NULL，前端显示「未取得」；写 0 会被当成「真的零播放」。

## 后台接口探测

微信后台接口路径/请求体不保证稳定。`channels_collector._probe_post_list` 会在已登录
页面里逐个试候选组合，命中后把 `{path, body}` 缓存到
`runtime-data/channels_backend_probe.json`，后续直接复用，避免每次试错。
全部候选失败时明确报错，**不写入任何数据**。

## 登录失效怎么办

在「账号管理」里对该视频号账号重新扫码登录。判断方式：

```bash
curl -X POST http://127.0.0.1:3000/api/v1/creator/check-login-status \
  -H 'Content-Type: application/json' \
  -d '{"account_ids":["prism_channels"]}'
```

返回 `session_expired` + `final_url: .../login.html` 即需要重登。

## 测试

- `tests/test_channels_creator_center.py`（12）：后台字段映射（含播放量）、登录保护、
  接口探测缓存、数据源调度（400/回退/不静默降级）。
- `tests/test_data_recovery_extensions.py`（59）：TikHub 解析、封面 token、
  头像不冒充封面、短号解析与核对、翻页语义。