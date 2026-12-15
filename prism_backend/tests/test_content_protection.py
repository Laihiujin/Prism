"""账号内容素材保护铁律：身份层（SOUL）与终端层（approvals.deny）都必须生效。"""
import fnmatch
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "prism_backend"))
from fastapi_app.agent.content_protection import (
    CONTENT_DELETION_DENY_PATTERNS,
    CONTENT_PROTECTION_RULE,
    ensure_soul_rule,
    merge_deny_patterns,
)


class ContentProtectionTests(unittest.TestCase):
    def test_rule_forbids_known_delete_surfaces(self):
        for token in ("DELETE /api/v1/files/{id}", "batch-delete", "file_records",
                      "DELETE /api/v1/accounts/{id}"):
            self.assertIn(token, CONTENT_PROTECTION_RULE)
        self.assertIn("永远不得删除", CONTENT_PROTECTION_RULE)

    def test_deny_globs_block_delete_commands_but_not_reads(self):
        def blocked(command):
            candidate = command.lower().strip()
            return any(fnmatch.fnmatchcase(candidate, pattern.lower())
                       for pattern in CONTENT_DELETION_DENY_PATTERNS)

        self.assertTrue(blocked("curl -X DELETE http://127.0.0.1:7000/api/v1/files/7"))
        self.assertTrue(blocked("curl http://127.0.0.1:7000/api/v1/files/7 -X DELETE"))
        self.assertTrue(blocked("curl -X POST http://127.0.0.1:7000/api/v1/files/batch-delete -d '{}'"))
        self.assertTrue(blocked("curl -X POST http://127.0.0.1:7000/api/v1/files/groups/delete -d '{}'"))
        self.assertTrue(blocked('sqlite3 db.sqlite "delete from file_records where id=1"'))
        self.assertFalse(blocked("curl http://127.0.0.1:7000/api/v1/files?page=1"))
        self.assertFalse(blocked("rg batch-delete prism_backend"))
        self.assertFalse(blocked("git push --force"))

    def test_merge_keeps_user_globs_and_is_idempotent(self):
        merged = merge_deny_patterns(["git push --force*"])
        self.assertEqual(merged[0], "git push --force*")
        self.assertTrue(set(CONTENT_DELETION_DENY_PATTERNS) <= set(merged))
        self.assertEqual(merged, merge_deny_patterns(merged))
        self.assertEqual(merge_deny_patterns("single"), ["single", *CONTENT_DELETION_DENY_PATTERNS])

    def test_ensure_soul_rule_is_idempotent(self):
        soul = Path(tempfile.mkdtemp()) / "SOUL.md"
        soul.write_text("You are Hermes.", encoding="utf-8")
        self.assertTrue(ensure_soul_rule(soul))
        self.assertFalse(ensure_soul_rule(soul))
        text = soul.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("You are Hermes."))
        self.assertEqual(text.count(CONTENT_PROTECTION_RULE), 1)

    def test_sync_injects_deny_into_runtime_config(self):
        from fastapi_app.agent import hermes_config as hc
        home = Path(tempfile.mkdtemp())
        (home / "config.yaml").write_text(
            "model:\n  default: m\n  provider: custom\n  base_url: http://x\n  api_key: k\n"
            "approvals:\n  mode: 'off'\n  deny: ['git push --force*']\n", encoding="utf-8")
        with patch.object(hc, "get_hermes_home_path", return_value=home), \
                patch.object(hc, "get_source_repo_root", return_value=home), \
                patch.object(hc, "get_repo_root", return_value=home):
            path = hc.sync_agent_config_to_runtime({
                "llm": {"model": "m", "provider": "custom", "base_url": "http://x", "api_key": "k"},
                "runtime": {"max_turns": 12},
            })
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        deny = data["approvals"]["deny"]
        self.assertIn("git push --force*", deny)
        self.assertTrue(set(CONTENT_DELETION_DENY_PATTERNS) <= set(deny))


if __name__ == "__main__":
    unittest.main(verbosity=2)