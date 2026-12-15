# 官方数据中台（巨量算数 / 星图 / 蒲公英 / 花火）

面向使用者的说明：Prism 侧边栏「数据 → 官方数据中台」（页面路由 `/official-data`）对应的后端能力。
统一通过 **TikHub 官方数据回收** 接口查询四个平台的公开数据，并把每次回收的原始响应存成快照，
供历史回看与 Agent 调用。

> 平台口径：用户口中的「抖音巨量」按 **巨量算数（Douyin Index）** 实现；
> TikHub 没有巨量引擎/千川广告接口，广告投放数据不在本中台覆盖范围内（不做编造）。
> 星图优先使用 V2 接口；B站花火只有 REST 接口（无 MCP），本中台走 REST 正常可用。

- 后端前缀：`/api/v1/official-data`
- 服务实现：[`prism_backend/fastapi_app/services/official_data_hub.py`](../prism_backend/fastapi_app/services/official_data_hub.py)
- 路由实现：[`prism_backend/fastapi_app/api/v1/official_data_center/router.py`](../prism_backend/fastapi_app/api/v1/official_data_center/router.py)
- Agent 工具：`official_data_query` / `official_data_history`（登记于
  [`tool_catalog.py`](../prism_backend/fastapi_app/services/tool_catalog.py)，MCP / HTTP tool-catalog / CLI 同时可发现）

## 1. 前置配置

1. 打开 系统设置 → TikHub 数据接口，填入 TikHub API Key 并启用。
2. 未配置时：`GET /health` 返回 `configured:false`；`POST /query` 返回 HTTP 400 +
   `"TikHub API Key 未配置，请在 系统设置 → TikHub 数据接口 配置后重试"`（不会 500）。
3. **计费**：TikHub 为 USD 余额制；**仅 HTTP 200 的请求计费**（空结果同样计费，失败不计费）；
   限流为 **10 RPS / 单个 endpoint**。每个接口单价约 0.001~0.02 USD。
   `persist=true` 只影响本地快照，不会减少或增加计费次数——前端页面需提示「每次查询会计费」。

## 2. API 契约

所有成功响应形如 `{"success": true, "data": ...}`；所有失败响应形如
`{"success": false, "error": "<中文说明>"}`（HTTP 400 / 404 / 502），不返回 500 堆栈。

### GET `/api/v1/official-data/health`

```json
{"success": true, "data": {"configured": true, "platforms": ["douyin_juliang", "xingtu", "xiaohongshu_pgy", "bilibili_huahuo"]}}
```

### GET `/api/v1/official-data/catalog`

平台/动作目录，前端表单与 Agent 发现用（不依赖 TikHub 配置，永远可用）：

```json
{"success": true, "data": {"platforms": [
  {"key": "douyin_juliang", "label": "抖音巨量（巨量算数）", "description": "…",
   "actions": [{"key": "hot_words", "label": "热点词", "method": "GET",
                "path": "/api/v1/douyin/index/fetch_hot_words", "required_params": []}]}
]}}
```

### POST `/api/v1/official-data/query`

请求：

```json
{"platform": "douyin_juliang", "action": "hot_words", "params": {}, "persist": true}
```

- `params` 按「官方参数名」原样透传：
  - GET 动作走 query string；
  - **巨量算数（douyin/index/\*）的 POST 动作官方要求参数走 query string**（不是 JSON body）；
  - 蒲公英、花火的 POST 动作走 JSON body。
- `persist` 默认 `true`：本次原始响应写入本地快照，返回 `snapshot_id`。

成功响应：

```json
{"success": true, "data": {
  "platform": "douyin_juliang", "action": "hot_words",
  "items": [ ...最多 200 条归一化列表... ], "count": 120,
  "raw": {"code": 200, "data": { ... }},
  "snapshot_id": 12, "persisted": true, "elapsed_ms": 356
}}
```

- `items`：从响应 `data` 内递归找第一个列表字段（优先键名
  `list/items/data/authors/users/bloggers/videos/result/rows`），最多返回 200 条；
  找不到列表时 `items=[]`，原始响应仍在 `raw`。蒲公英响应会多包一层信封
  （`data.data`），归一化会继续递归下钻，因此列表与 `total` 能正常取到。
- `count`：找到的列表总长度；未找到列表时尝试取 `total`（含 `data.data.total` 等信封，取不到为 0）。
- **空结果是成功**：HTTP 200 的空列表返回 `success:true` + `count:0`（已计费，不当作失败）。
- 未知 `platform` / `action` → 400 中文并列出可用值；缺少必填参数 → 400 中文并指出参数名；
  TikHub 网络/HTTP/业务错误 → 502 `"TikHub 请求失败：…"` / `"TikHub 接口返回错误：…"`。

### GET `/api/v1/official-data/history?platform=&limit=50`

```json
{"success": true, "data": {"items": [
  {"id": 12, "platform": "douyin_juliang", "action": "hot_words",
   "params_summary": "keyword=美食", "item_count": 120, "created_at": "2026-11-12 14:00:00"}
]}}
```

- 按 id 倒序；`platform` 可选（只允许四个平台 key）；`limit` 1~200，默认 50。

### GET `/api/v1/official-data/history/{snapshot_id}`

返回快照详情：`{id, platform, action, params, params_summary, item_count, created_at, payload}`
（`params` 与 `payload` 均为解析后的 JSON）。不存在 → 404 `"快照不存在：…"`。

## 3. 平台与动作目录（spec §2.4）

| platform | action | method | path | 必填参数 |
|---|---|---|---|---|
| douyin_juliang | hot_words | GET | `/api/v1/douyin/index/fetch_hot_words` | - |
| douyin_juliang | hot_topic | GET | `/api/v1/douyin/index/fetch_current_hot_topic` | - |
| douyin_juliang | keyword_trend | POST | `/api/v1/douyin/index/fetch_multi_keyword_hot_trend` | keyword_list, start_date, end_date |
| douyin_juliang | daren_search | POST | `/api/v1/douyin/index/fetch_daren_sug_great_user_list` | keyword |
| xingtu | search_creator | GET | `/api/v1/douyin/xingtu_v2/search_creator` | - |
| xingtu | creator_detail | GET | `/api/v1/douyin/xingtu_v2/get_author_base_info` | o_author_id |
| xingtu | ranking | GET | `/api/v1/douyin/xingtu_v2/get_ranking_list_data` | code, qualifier, version, period, date |
| xingtu | kolid | GET | `/api/v1/douyin/xingtu_v2/get_xingtu_kolid_by_uid` | uid |
| xiaohongshu_pgy | bloggers | POST | `/api/v1/xiaohongshu/pgy/get_blogger_list` | page_num, page_size, keyword, column, sort, search_type |
| xiaohongshu_pgy | blogger_detail | POST | `/api/v1/xiaohongshu/pgy/get_blogger_detail` | user_id |
| xiaohongshu_pgy | content_square | POST | `/api/v1/xiaohongshu/pgy/get_content_square` | biz_type, page_num, page_size |
| xiaohongshu_pgy | keyword_stat | POST | `/api/v1/xiaohongshu/pgy/get_keyword_stat` | search_word |
| bilibili_huahuo | search_upper | POST | `/api/v1/bilibili/huahuo/search_upper` | nickname_or_mids 或 main_search（二选一） |
| bilibili_huahuo | upper_detail | GET | `/api/v1/bilibili/huahuo/upper_detail` | upper_mid |
| bilibili_huahuo | upper_base_info | GET | `/api/v1/bilibili/huahuo/upper_base_info` | mid |
| bilibili_huahuo | popular_up_list | GET | `/api/v1/bilibili/huahuo/popular_up_list` | - |
| bilibili_huahuo | popular_avid_list | GET | `/api/v1/bilibili/huahuo/popular_avid_list` | - |

参数名与官方文档一致；`keyword_list` 为英文逗号分隔的关键词。日期格式以官方返回的
「有效日期」接口为准（如 `2026-11-01`）。

## 4. 快照存储

- SQLite：`settings.DATABASE_PATH`（开发环境 `prism_backend/db/database.db`）；
- 表由服务首次写入时自动创建（`CREATE TABLE IF NOT EXISTS`）：

```sql
CREATE TABLE IF NOT EXISTS official_data_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  action TEXT NOT NULL,
  params TEXT,
  item_count INTEGER DEFAULT 0,
  payload TEXT,
  created_at TEXT
);
```

- 只增不删；删除快照请走数据库运维流程（当前没有删除接口）。

## 5. Agent / MCP / CLI 调用

| 工具 | 参数 | 说明 |
|---|---|---|
| `official_data_query` | `{platform, action, params?, persist?}` | 等价于 `POST /query`，返回归一化 data |
| `official_data_history` | `{platform?, limit?}` | 等价于 `GET /history` |
| `weibo_collect` | `{account_ids?, platform?=weibo}` | 回收微博账号数据（TikHub 微博 API） |
| `wechat_mp_collect` | `{username, max_articles?}` | 回收微信公众号文章数据（profile + stats） |

示例（MCP / tool-catalog API / CLI 同一份参数 schema）：

```bash
prism tool invoke official_data_query --json '{"platform":"xingtu","action":"search_creator","params":{"keyword":"美食"}}'
prism tool invoke official_data_history --json '{"platform":"xingtu","limit":10}'
```

HTTP tool-catalog 入口：`GET /api/v1/tool-catalog` 可列出以上工具，`POST /api/v1/tool-catalog/official_data_query` 调用。

## 6. 已知限制

- 本机开发环境未配置真实 TikHub Key：全部单测使用 fake client，**不代表真实 API 已验证**；
  真实计费/字段差异需配置 key 后按平台抽样回读确认。
- 官方返回结构不固定：`items` 只做通用归一化，具体字段请展开 `raw` 查看。
- 大响应只截取前 200 条 items，完整数据在快照 `payload` 中。