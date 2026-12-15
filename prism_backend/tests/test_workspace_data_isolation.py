"""工作区只存数据：复制/清理都不能把后端源码搬进数据目录。

回归现场（2026-11-20）：`create_workspace(copy_from=...)` 整目录复制 `db/`，
把 `__init__.py`、`createTable.py` 等源码一起搬进 `workspaces/ws-02/db/`。
工作区一旦进入 sys.path（脚本 / PYTHONPATH / 测试），`import db` 就命中这份旧副本，
后端实际运行的是复制那一刻的代码，而不是仓库里改过的代码。
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi_app.services import workspaces


class CopyWorkspaceDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patches = [
            patch.object(workspaces, "workspaces_root", return_value=self.root / "workspaces"),
            patch.object(workspaces, "runtime_data_dir", return_value=self.root),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _seed_source(self, ws_id="ws-01"):
        root = self.root / "workspaces" / ws_id
        (root / "db").mkdir(parents=True, exist_ok=True)
        # 源码：绝对不能复制
        (root / "db" / "__init__.py").write_text("", encoding="utf-8")
        (root / "db" / "createTable.py").write_text("print('old')\n", encoding="utf-8")
        (root / "db" / "__pycache__").mkdir(exist_ok=True)
        (root / "db" / "__pycache__" / "x.pyc").write_bytes(b"\0")
        # 数据：必须复制。用真正的 sqlite 文件，统计接口要能打开它。
        import sqlite3

        for name, table in (("cookie_store.db", "cookie_accounts"), ("database.db", "file_records")):
            conn = sqlite3.connect(str(root / "db" / name))
            try:
                conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
                conn.commit()
            finally:
                conn.close()
        (root / "db" / "database.db-wal").write_bytes(b"live")
        (root / "db" / "database.db-shm").write_bytes(b"live")
        (root / "cookiesFile").mkdir(parents=True, exist_ok=True)
        (root / "cookiesFile" / "channels_x.json").write_text("{}", encoding="utf-8")

    def test_copy_never_brings_source_files(self):
        self._seed_source()
        workspaces._copy_workspace_data("ws-01", "ws-02")
        target = self.root / "workspaces" / "ws-02"
        copied = sorted(p.name for p in (target / "db").iterdir())
        self.assertIn("cookie_store.db", copied)
        self.assertIn("database.db", copied)
        self.assertIn("channels_x.json", [p.name for p in (target / "cookiesFile").iterdir()])
        # 源码 / 缓存 / 活着的 WAL 一个都不能进来
        self.assertNotIn("__init__.py", copied)
        self.assertNotIn("createTable.py", copied)
        self.assertNotIn("__pycache__", copied)
        self.assertNotIn("database.db-wal", copied)
        self.assertNotIn("database.db-shm", copied)

    def test_importing_db_from_workspace_cannot_shadow_the_package(self):
        """复制后工作区 db 目录里没有 __init__.py，就不是 Python 包，能防止遮蔽。"""
        self._seed_source()
        workspaces._copy_workspace_data("ws-01", "ws-02")
        target = self.root / "workspaces" / "ws-02"
        self.assertFalse((target / "db" / "__init__.py").exists())

    def test_purge_removes_stray_code_but_keeps_data(self):
        self._seed_source("ws-02")
        stats_before = workspaces.workspace_stats("ws-02")
        self.assertGreater(stats_before["stray_code_files"], 0)

        result = workspaces.purge_copied_code("ws-02")

        self.assertTrue(result["removed"])
        target = self.root / "workspaces" / "ws-02"
        self.assertEqual(sorted(p.name for p in target.rglob("*.py")), [])
        # 数据库必须原样保留
        self.assertTrue((target / "db" / "cookie_store.db").is_file())
        self.assertTrue((target / "db" / "database.db").is_file())
        stats_after = workspaces.workspace_stats("ws-02")
        self.assertEqual(stats_after["stray_code_files"], 0)

    def test_purge_keeps_accounts_readable(self):
        """清理源码不能让账号统计掉数：cookie_store.db 必须还在。"""
        self._seed_source("ws-02")
        seeded = len(list((self.root / "workspaces" / "ws-02" / "db").glob("*.py")))
        stats_before = workspaces.workspace_stats("ws-02")
        self.assertEqual(stats_before["stray_code_files"], seeded)
        self.assertGreater(seeded, 0)

        workspaces.purge_copied_code("ws-02")

        # 清理后仍能读到同一个库（Windows 上句柄必须及时关闭，否则临时目录删不掉）
        stats_after = workspaces.workspace_stats("ws-02")
        self.assertEqual(stats_after["stray_code_files"], 0)
        self.assertEqual(stats_after["errors"], [])
        self.assertTrue((self.root / "workspaces" / "ws-02" / "db" / "cookie_store.db").is_file())

    def test_create_workspace_does_not_loop_when_registry_ids_lack_dirs(self):
        """注册表已有 ws-01/ws-02 但磁盘尚未建目录时，新建工作区不能死循环，应顺延为 ws-03。"""
        workspaces.save_registry({
            "active": "ws-01",
            "workspaces": [
                {"id": "ws-01", "name": "品牌视频组", "description": "", "created_at": ""},
                {"id": "ws-02", "name": "品牌传播组", "description": "", "created_at": ""},
            ],
        })
        created = workspaces.create_workspace("测试新分区")
        self.assertEqual(created["id"], "ws-03")
        self.assertTrue((self.root / "workspaces" / "ws-03" / "db").is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)