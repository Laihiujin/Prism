# Contributing to Prism

Thank you for your interest in contributing to **Prism**!

## Development Setup

1. Clone the repository and copy the environment template:
   ```bash
   cp env.example .env
   ```
2. Install Python dependencies and the `prism` CLI in editable mode:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt -r requirements-dev.txt
   pip install -e .
   ```
3. Install frontend dependencies:
   ```bash
   cd prism_frontend && npm install
   ```

## Adding a Platform Adapter or Built-in Tool

- **Platform Adapters**: Implement login, publish, and verification logic under `prism_backend/platforms/<platform>/` and register it in `prism_backend/platforms/registry.py`.
- **Exposing a Tool to MCP / API / CLI**: Decorate your handler with `@prism_tool` or register a `ToolSpec` in `prism_backend/fastapi_app/services/tool_catalog.py`. See [docs/tool-catalog-registration.md](./docs/tool-catalog-registration.md).
- **Built-in Hermes Skills**: Edit only the canonical source files under `docs/hermes-skills/**`.

## Security & Repo Hygiene

- **Never commit** `.env`, cookies, browser profiles, fingerprints, proxy lists, local SQLite databases, logs, or real account identifiers.
- Always run `git status --short` before opening a Pull Request.
- Keep UI borders aligned with the theme token (`border-border`) rather than hardcoded pure-white borders.
