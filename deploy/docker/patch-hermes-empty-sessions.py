"""Compatibility shim for the pinned pre-runtime-ledger Hermes build."""
from pathlib import Path
import sys

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
anchor = '    def count_empty_sessions(self) -> int:\n'
helper = '''    def _empty_session_where_without_gateway_history(self, conn):
        # Older Hermes must not touch records covered by the newer database trigger.
        # Some stores have no gateway tables. Keep the trigger untouched.
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        where = self._EMPTY_SESSION_WHERE
        if "session_admissions" in tables:
            where += " AND NOT EXISTS (SELECT 1 FROM session_admissions WHERE target_session_id = sessions.id)"
        if "worker_executions" in tables:
            where += " AND NOT EXISTS (SELECT 1 FROM worker_executions WHERE session_id = sessions.id)"
        return where

'''
before = '        return self._read_one(f"SELECT COUNT(*) FROM sessions WHERE {self._EMPTY_SESSION_WHERE}")[0]'
after = '''        with self._read_ctx() as conn:
            where = self._empty_session_where_without_gateway_history(conn)
            return conn.execute(f"SELECT COUNT(*) FROM sessions WHERE {where}").fetchone()[0]'''
delete_before = 'f"SELECT id FROM sessions WHERE {self._EMPTY_SESSION_WHERE}"'
delete_after = 'f"SELECT id FROM sessions WHERE {self._empty_session_where_without_gateway_history(conn)}"'
for needle in (anchor, before, delete_before):
    if text.count(needle) != 1:
        raise SystemExit("Unexpected upstream session sweep source; refusing compatibility patch")
text = text.replace(anchor, helper + anchor).replace(before, after).replace(delete_before, delete_after)
compile(text, str(path), "exec")
path.write_text(text, encoding="utf-8", newline="\n")
