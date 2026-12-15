"""The embedded Hermes prism MCP entry starts its child with UTF-8 stdio."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi_app.agent import hermes_config as c


class PrismMcpEntryTests(unittest.TestCase):
    def test_entry_forces_utf8_and_keeps_backend_paths(self):
        env = c._build_prism_mcp_server_entry()["env"]
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(env["PYTHONPATH"], str(c.get_backend_root()))
        self.assertEqual(env["PRISM_APP_ROOT"], str(c.get_repo_root()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
