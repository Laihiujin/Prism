from pathlib import Path

from fastapi_app.agent.publishing_guard import (
    PUBLISHING_GUARD_BEGIN,
    PUBLISHING_GUARD_END,
    PUBLISHING_GUARD_RULE,
    ensure_publishing_guard,
)


def test_publishing_guard_appends_once_and_is_idempotent(tmp_path: Path):
    soul = tmp_path / "SOUL.md"
    soul.write_text("identity\n", encoding="utf-8")
    assert ensure_publishing_guard(soul) is True
    assert ensure_publishing_guard(soul) is False
    text = soul.read_text(encoding="utf-8")
    assert text.count(PUBLISHING_GUARD_BEGIN) == 1
    assert text.count(PUBLISHING_GUARD_END) == 1
    assert "cover_landscape" in text
    assert "utils.automation_provider" in text


def test_publishing_guard_replaces_an_old_marked_block(tmp_path: Path):
    soul = tmp_path / "SOUL.md"
    soul.write_text(
        f"before\n\n{PUBLISHING_GUARD_BEGIN}\nold\n{PUBLISHING_GUARD_END}\n\nafter\n",
        encoding="utf-8",
    )
    assert ensure_publishing_guard(soul) is True
    text = soul.read_text(encoding="utf-8")
    assert "old" not in text
    assert PUBLISHING_GUARD_RULE in text
    assert text.startswith("before") and text.rstrip().endswith("after")


def test_publishing_guard_does_not_seed_a_missing_soul(tmp_path: Path):
    soul = tmp_path / "SOUL.md"
    assert ensure_publishing_guard(soul) is False
    assert not soul.exists()
