# Local Douyin/TikTok API: V4 and V5 side by side

Both versions are retained locally. They are separate source trees, not a
replacement of one by the other.

| Line | Local directory | Pinned source | Current role |
| --- | --- | --- | --- |
| V4 | prism_backend/douyin_tiktok_api | 5be483808f3d23fda6ae1d204aa857854a174cb9 | Existing Prism integration and account cookies |
| V5 5.1.10 | tools/douyin-tiktok-api-v5 | 5aa03528d2e974a0de23faf86597b5af3420df55 | Complete upstream source retained separately; V5 service not started |

V5 includes src/dtk, web console source, tests, uv.lock, Docker definitions,
and LICENSE/NOTICE. Its byte-for-byte source inventory is stored alongside in
tools/douyin-tiktok-api-v5.PRISM.json. No V4 files or cookies are imported into V5.

## Dependency and data isolation

V4 continues using Prism's existing environment and mount
/api/v1/douyin-tiktok. V5 requires Python >=3.12,<3.14 and its own dependencies.
Do not install V5 into Prism's Python 3.11 environment or overwrite V4 imports.
V5 has separate configuration, PostgreSQL/Redis, identity pool, and API contract.
Only the explicitly mapped read APIs below use the gradual gateway. All other business calls remain V4.

## Optional V5 environment preparation (not executed by this source-retention update)

From tools/douyin-tiktok-api-v5:

```sh
uv sync --frozen --all-extras
uv run dtk --version
```

For an independent Docker deployment, follow docker/README.md in the V5 tree,
generate a NEW V5 .env (do not copy Prism's .env), and use an isolated project:

```sh
docker compose -p prism-dtk-v5 -f docker/compose.yml up -d --build
```

The upstream default is loopback port 8000, separate from Prism's configured
backend port. Check availability before starting. Never use compose down -v
against another project's volumes. Source retention does not establish that
Docker, databases, the V5 console or live downloads have run successfully.

## Endpoint-scoped rollout and rollback

The existing Prism mount /api/v1/douyin-tiktok now uses a gateway; callers do
not need a new URL. Only these GET operations are eligible in phase one:

| Policy key | V4-compatible route suffix | Initial mode |
| --- | --- | --- |
| douyin.video_detail | /api/douyin/web/fetch_one_video?aweme_id=ID | auto |
| tiktok.video_detail | /api/tiktok/web/fetch_one_video?itemId=ID | v4 |
| bilibili.video_detail | /api/bilibili/web/fetch_one_video?bv_id=BV_ID | v4 |

Configure PRISM_DTK_V5_BASE_URL (default http://127.0.0.1:8000) and
PRISM_DTK_V5_API_KEY in the BACKEND environment after separately deploying V5.
Do not put the API key in the routing policy, source manifest or tool arguments.
The key needs the platform read scopes. Nothing imports V4 cookies into V5.
This update retains V5 source and adds the gateway, but does not start a V5
stack or claim that a live platform request succeeded.

- auto: prefer V5; missing key, timeout/connection failure, HTTP 429/5xx,
  pending 202 or incompatible response shape fall back to V4 once.
- A failed API cools down on V4 for 30 seconds in that worker process. Other
  APIs are not switched. Expiry allows the next request to probe V5 again.
- v4: manually pin only that API to V4, without touching other APIs.
- v5: strict V5 for diagnosis, with no automatic fallback.
- HTTP 4xx input/auth/not-found failures are surfaced, not retried on V4.
- V5 data is checked for matching platform/content id and wrapped in the
  existing V4 envelope. Wrong-id or missing raw data never counts as success.
- Caller Cookie/Authorization headers are NOT forwarded to V5. No write,
  account-bound call, unknown query option, pagination or download is retried.
- X-Prism-DTK-Version identifies the responding backend; X-Prism-DTK-Fallback
  carries a bounded reason without keys, cookies or request payloads.

Policy is config/douyin_tiktok_routing.json (override PRISM_DTK_ROUTING_FILE).
Changes are atomic, cross-process writer-locked, and reloaded per request.
Malformed policy conservatively keeps all three APIs on V4. V4 business
errors are propagated; fallback does not promise that V4 itself will succeed.

Shared Agent / MCP / CLI tools (also POST /api/v1/tool-catalog/TOOL_NAME):

```sh
prismenv/bin/python prism_cli.py tool invoke dtk_routing_status --json '{}'
prismenv/bin/python prism_cli.py tool invoke dtk_set_api_mode --json '{"api":"douyin.video_detail","mode":"v4"}'
prismenv/bin/python prism_cli.py tool invoke dtk_set_api_mode --json '{"api":"tiktok.video_detail","mode":"auto"}'
```

Enable one API at a time, verify its live response and diagnostics, pin any
unstable API to v4, then expand auto to the next API. Runtime deployment and
live acceptance remain distinct from fixture regression tests.
