"""Integration tests for AI model config lookup.

These tests never touch the real Prism database. Each test gets its own
throwaway SQLite file under pytest's ``tmp_path``; the router's database
path, the MySQL switch and the legacy env-key fallbacks are all patched so
that nothing outside the temporary directory is read or written.
"""

import importlib
import sqlite3
import sys
from pathlib import Path

import pytest

_BASE_DIR = Path(__file__).resolve().parent.parent
if str(_BASE_DIR) not in sys.path:
    sys.path.append(str(_BASE_DIR))


# Mirrors fastapi_app/db/schema.py (ai_model_configs).
_SCHEMA = """
CREATE TABLE ai_model_configs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service_type TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    api_key TEXT NOT NULL,
    base_url TEXT,
    model_name TEXT,
    extra_config TEXT,
    is_active INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

_SEED_ROWS = [
    ("chat", "siliconflow", "sk-test-chat-key", "https://api.siliconflow.cn/v1", "deepseek-ai/DeepSeek-V2.5", 1),
    ("cover_generation", "volcengine", "sk-test-cover-key", None, "jimeng-4.0", 1),
    ("function_calling", "openai", "sk-test-func-key", "https://api.openai.com/v1", "gpt-4o", 1),
]

# Legacy env fallbacks used by get_ai_config when a row is missing.
_FALLBACK_SETTINGS = (
    "AI_API_KEY",
    "AI_BASE_URL",
    "AI_MODEL",
    "SILICONFLOW_API_KEY",
    "SILICONFLOW_BASE_URL",
    "SILICONFLOW_IMAGE_MODEL",
)


@pytest.fixture
def isolated_ai_db(tmp_path, monkeypatch):
    """Seed a temporary SQLite DB and point the AI router at it only."""
    db_path = tmp_path / "ai_config_test.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(_SCHEMA)
        conn.executemany(
            "INSERT INTO ai_model_configs (service_type, provider, api_key, base_url, model_name, is_active) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            _SEED_ROWS,
        )
    conn.close()

    # Imported lazily so test collection alone does not load the app modules.
    # Use import_module: the ai package re-exports `router` as the APIRouter object.
    ai_router = importlib.import_module("fastapi_app.api.v1.ai.router")

    monkeypatch.setattr(ai_router, "mysql_enabled", lambda: False)
    monkeypatch.setattr(ai_router.settings, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(ai_router.settings, "DATABASE_URL", "")
    for name in _FALLBACK_SETTINGS:
        assert hasattr(ai_router.settings, name), name
        monkeypatch.setattr(ai_router.settings, name, "")

    assert ai_router.settings.DATABASE_PATH == str(db_path)
    assert ai_router.mysql_enabled() is False

    return db_path, ai_router.get_ai_config


def test_get_ai_config(isolated_ai_db):
    _, get_ai_config = isolated_ai_db
    config = get_ai_config("cover_generation")
    assert config is not None, "cover_generation config not found"
    assert config["provider"] == "volcengine"
    assert config["api_key"] == "sk-test-cover-key"


def test_get_ai_config_chat(isolated_ai_db):
    _, get_ai_config = isolated_ai_db
    config = get_ai_config("chat")
    assert config is not None, "chat config not found"
    assert config["provider"] == "siliconflow"
    assert config["api_key"] == "sk-test-chat-key"
    assert config["base_url"] == "https://api.siliconflow.cn/v1"
    assert config.get("model_name") == "deepseek-ai/DeepSeek-V2.5"


def test_openclaw_agent_config(isolated_ai_db):
    db_path, get_ai_config = isolated_ai_db
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM ai_model_configs WHERE service_type = 'function_calling' AND is_active = 1"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None, "Function-calling config not found"
    db_config = dict(row)
    assert db_config["provider"] == "openai"
    assert db_config["api_key"] == "sk-test-func-key"

    config = get_ai_config("function_calling")
    assert config is not None, "Function-calling config not found"
    assert config["provider"] == "openai_compatible"
    assert config["api_key"] == "sk-test-func-key"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
