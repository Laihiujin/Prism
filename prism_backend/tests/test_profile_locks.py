"""陈旧 profile 锁清理：容器重建后 Chrome 不能再被旧 hostname 卡死。

回归的现场（2026-11-20）：Compose 重建容器把 hostname 从 ``b1aa261d7bb6``
换成 ``d1d1c124d9cb``，持久卷上的 ``SingletonLock -> b1aa261d7bb6-2119`` 让
Chrome 认为 profile 被「另一台电脑」占用，创作者中心永远打不开，前端只报
``启动 Chromium 失败`` / ``Target page, context or browser has been closed``。

这些用例只跑 POSIX（Chrome 在 Windows 不用这套符号链接锁）。
"""
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from myUtils import profile_locks


@unittest.skipUnless(os.name == "posix", "Chrome 单例锁只在 POSIX 用符号链接")
class StaleSingletonLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = Path(self.tmp.name)
        self.local = socket.gethostname()

    def _make_lock(self, target: str, companions: bool = True):
        (self.profile / "SingletonLock").symlink_to(target)
        if companions:
            (self.profile / "SingletonCookie").symlink_to("11110258762789725118")
            (self.profile / "SingletonSocket").symlink_to("/tmp/x/SingletonSocket")

    def test_other_host_lock_is_cleared(self):
        """重建前那代容器的 hostname：必然失效，必须清掉。"""
        self._make_lock("b1aa261d7bb6-2119")
        removed = profile_locks.clear_stale_singleton_locks(self.profile)
        self.assertTrue(any("other-host:b1aa261d7bb6" in item for item in removed))
        self.assertFalse((self.profile / "SingletonLock").is_symlink())
        # 伴生文件跟着一起清，避免残留半套锁（它们都是断链，只能用 is_symlink 判断）。
        self.assertFalse((self.profile / "SingletonCookie").is_symlink())
        self.assertFalse((self.profile / "SingletonSocket").is_symlink())

    def test_dead_pid_on_same_host_is_cleared(self):
        self._make_lock(f"{self.local}-999999")
        removed = profile_locks.clear_stale_singleton_locks(self.profile)
        self.assertTrue(any("dead-pid:999999" in item for item in removed))
        self.assertFalse((self.profile / "SingletonLock").is_symlink())

    def test_live_pid_on_same_host_is_kept(self):
        """真的有实例在用：不能删，否则两个进程会同时写同一份 cookie。"""
        self._make_lock(f"{self.local}-{os.getpid()}")
        removed = profile_locks.clear_stale_singleton_locks(self.profile)
        self.assertEqual(removed, [])
        self.assertTrue((self.profile / "SingletonLock").is_symlink())
        # SingletonCookie 指向一个不存在的目标，断链时 exists() 为 False，必须按链接判断。
        self.assertTrue((self.profile / "SingletonCookie").is_symlink())

    def test_profile_without_lock_is_untouched(self):
        removed = profile_locks.clear_stale_singleton_locks(self.profile)
        self.assertEqual(removed, [])
        self.assertEqual(list(self.profile.iterdir()), [])

    def test_missing_directory_is_not_an_error(self):
        removed = profile_locks.clear_stale_singleton_locks(self.profile / "absent")
        self.assertEqual(removed, [])

    def test_none_input_is_ignored(self):
        self.assertEqual(profile_locks.clear_stale_singleton_locks(None), [])

    def test_other_host_lock_is_kept_while_a_local_process_uses_the_profile(self):
        """本容器里确实有活进程用着该目录：即使 hostname 对不上也不能删。"""
        self._make_lock("b1aa261d7bb6-2119")
        with patch.object(profile_locks, "_profile_in_use_by_local_process", return_value=4242):
            removed = profile_locks.clear_stale_singleton_locks(self.profile)
        self.assertEqual(removed, [])
        self.assertTrue((self.profile / "SingletonLock").is_symlink())


if __name__ == "__main__":
    unittest.main(verbosity=2)