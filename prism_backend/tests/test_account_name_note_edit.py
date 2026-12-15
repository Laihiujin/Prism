"""账号编辑：账号名 / 备注分离编辑，以及「还原账号名」。

覆盖：
- update_account 只改传入的字段（改备注不动账号名，改账号名不动备注）
- 备注清空后落库为 "-"，避免列表用备注顶替账号名
- extract_platform_identity 从本账号自己的 cookie 文件还原平台显示名
- 解析不到时返回 None（前端提示手动填写），不借用其他账号资料
"""
import gc
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from myUtils.cookie_manager import CookieManager


def _make_manager(root: Path) -> CookieManager:
    manager = CookieManager.__new__(CookieManager)
    manager.db_path = root / "accounts.db"
    manager.cookies_dir = root / "cookiesFile"
    manager.cookies_dir.mkdir()
    manager.lock = __import__("threading").RLock()
    with closing(sqlite3.connect(manager.db_path)) as connection:
        connection.execute(
            "CREATE TABLE cookie_accounts ("
            "account_id TEXT, platform TEXT, platform_code INTEGER, name TEXT, status TEXT, "
            "cookie_file TEXT, last_checked TEXT, avatar TEXT, original_name TEXT, note TEXT, user_id TEXT, "
            "login_status TEXT, proxy_id TEXT, persona_profile_id TEXT, browser_backend TEXT, persona_proxy TEXT)"
        )
        connection.execute(
            "INSERT INTO cookie_accounts (account_id, platform, platform_code, name, status, cookie_file, "
            "last_checked, avatar, original_name, note, user_id) VALUES "
            "('acc-1', 'xiaohongshu', 5, '自定义名', 'valid', 'acc-1.json', '2026-11-13T00:00:00Z', NULL, '原始昵称', '旧备注', 'uid-1')"
        )
        connection.commit()
    (manager.cookies_dir / "acc-1.json").write_text(
        json.dumps({"user_info": {"user_id": "uid-1", "name": "原始昵称", "avatar": "https://example.invalid/a.png"}}),
        encoding="utf-8",
    )
    return manager


class AccountNameNoteEditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.manager = _make_manager(self.root)

    def tearDown(self):
        gc.collect()  # Windows 上 sqlite 连接未回收时删不掉临时库文件
        self._tmp.cleanup()

    def _row(self):
        return self.manager.get_account_by_id("acc-1")

    def test_note_only_update_keeps_account_name(self):
        self.assertTrue(self.manager.update_account("acc-1", note="只改备注"))
        row = self._row()
        self.assertEqual(row["note"], "只改备注")
        self.assertEqual(row["name"], "自定义名")

    def test_name_only_update_keeps_note(self):
        self.assertTrue(self.manager.update_account("acc-1", name="新账号名"))
        row = self._row()
        self.assertEqual(row["name"], "新账号名")
        self.assertEqual(row["note"], "旧备注")

    def test_blank_note_falls_back_to_dash(self):
        self.assertTrue(self.manager.update_account("acc-1", note="   "))
        self.assertEqual(self._row()["note"], "-")

    def test_extract_platform_identity_reads_own_cookie_file(self):
        self.assertEqual(self.manager.extract_platform_identity("acc-1"), "原始昵称")

    def test_extract_platform_identity_returns_none_without_cookie_file(self):
        (self.manager.cookies_dir / "acc-1.json").unlink()
        self.assertIsNone(self.manager.extract_platform_identity("acc-1"))

    def test_extract_platform_identity_ignores_placeholder_equal_to_id(self):
        (self.manager.cookies_dir / "acc-1.json").write_text(
            json.dumps({"user_info": {"user_id": "uid-1", "name": "uid-1"}}), encoding="utf-8"
        )
        self.assertIsNone(self.manager.extract_platform_identity("acc-1"))

    def test_restore_name_flow_updates_name_only(self):
        detected = self.manager.extract_platform_identity("acc-1")
        self.manager.update_account("acc-1", name=detected)
        row = self._row()
        self.assertEqual(row["name"], "原始昵称")
        self.assertEqual(row["note"], "旧备注")


if __name__ == "__main__":
    unittest.main()
