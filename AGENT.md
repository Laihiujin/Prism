# AGENT.md

## AI Agent Context

- Canonical project layout and tool reference live in `docs/hermes-skills/prism-project-layout/SKILL.md`.
- Built-in HermesAgent preloads `prism-project-layout` automatically (`DEFAULT_PRELOAD_SKILL` in `prism_backend/fastapi_app/agent/hermes_agent.py`).
- Single source of truth for built-in skills: edit only `docs/hermes-skills/**`; runtime copies are synchronized automatically via `sync_project_skills`.

## Repo Hygiene

- GitHub carries only source code, docs, sanitized examples, and build scripts.
- Never commit real account data, cookies, browser profiles, fingerprints, proxy/IP pools, logs, local databases, `.env`, or other runtime artifacts.
- Never include raw account identifiers, cookie values, API keys, or proxy IPs in commit messages, PR descriptions, screenshots, or debug output.
- Keep UI borders on the themed token (`border-border`) rather than hardcoded opaque white (`border-white`).

## Third-Party Licensing

- `docs/hermes-skills/` is Prism-authored and safe to redistribute.
- Never vendor third-party skills or incompatible-license code without verifying license compatibility and updating `NOTICE.txt`.
