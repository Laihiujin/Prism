# AGENTS.md

Guidelines for AI coding agents and built-in HermesAgent working inside the Prism repository:

1. **Repo Hygiene**: Never output or commit credentials, API keys, cookies, raw account identifiers, proxy IPs, or local databases.
2. **Publishing Safety**:
   - Prefer platform-specific publish / draft / preview tools (`publish_video_to_<platform>`, `save_draft_to_<platform>`).
   - Preserve user-approved titles, descriptions, and tags verbatim.
   - Always preview or save a draft before live publishing, and confirm explicit user approval before triggering a live publish.
   - Verify post-publish state via platform readback rather than relying solely on API return status.
3. **Single Source of Skills**: Edit built-in skills only under `docs/hermes-skills/**` and sync via `sync_project_skills`.
4. **Clean Built-in Architecture**: Keep all core capabilities self-contained inside `prism_backend` and `prism_frontend`; expose new capabilities via `@prism_tool` in `prism_backend/fastapi_app/services/tool_catalog.py`.
