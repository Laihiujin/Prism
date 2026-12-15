# Bundled Douyin/TikTok API provenance

- Repository: https://github.com/Evil0ctal/Douyin_TikTok_Download_API
- Compatibility line: v4; last upstream release: V4.1.2.
- Pinned source: `5be483808f3d23fda6ae1d204aa857854a174cb9`.
- Prism integration version: `4.1.2+5be4838.prism` (not a new upstream release).
- License: Apache-2.0; keep LICENSE and source copyright notices.

Do not overwrite this integration from main or Docker latest: those are v5.
V5 is a rewrite with a different API, identity pool and PostgreSQL/Redis
requirements, not an in-place v4 source replacement.

## Update audit

The existing integration already contained the pinned commit's Bilibili download
and cookie-update implementations. They were not new changes in this update.
UPSTREAM.json pins provenance and SHA-256 hashes of original upstream Python
files (not hashes of Prism-adapted files). The API's displayed version now uses
the package version. Dictionary-shaped examples now use openapi_examples so
modern FastAPI/Pydantic can generate valid OpenAPI and serve the docs.

Keep Prism's relative imports, httpx 0.28 compatibility, msToken fallback,
account-isolated cookies/signing, and redacted cookie logs. Do not overwrite
local runtime YAML/cookies with upstream defaults. Login behavior is unchanged.
update_cookie updates in-process shared config and persists YAML; it is not a
cross-process file watcher or the v5 identity pool.

## Regression checks (repository root)

```sh
prismenv/bin/python -m unittest discover -s prism_backend/tests -p 'test_douyin_api_vendor.py' -v
prismenv/bin/python -m unittest discover -s prism_backend/tests -p 'test_douyin_collector_credentials.py' -v
prismenv/bin/python -m unittest discover -s prism_backend/tests -p 'test_douyin_account_session.py' -v
```

Tests use local fixtures. They do not establish live platform availability,
validity of real account cookies, or successful online downloads. Future syncs
must pin a full SHA and preserve the listed adaptations and local config.

## V5 retained alongside V4

The separate V5 source is kept at tools/douyin-tiktok-api-v5, pinned to
5aa03528d2e974a0de23faf86597b5af3420df55 (5.1.10). V4 remains intact.
See docs/douyin-tiktok-local-versions.md for isolation and deployment state.
