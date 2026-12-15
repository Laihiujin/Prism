import unittest
from unittest import mock

from myUtils import browser_context
from uploader.bilibili_uploader.browser_draft import BilibiliDraftError, pick_category

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FIREFOX = "/opt/browsers/firefox-1511/firefox/Nightly.app/Contents/MacOS/firefox"


class LaunchOptionsForEngineTest(unittest.TestCase):
    def setUp(self):
        base_ff = {"headless": False, "args": [], "executable_path": FIREFOX}
        base_chr = {"headless": False, "args": ["--disable-blink-features=AutomationControlled"], "executable_path": CHROME}
        patches = [
            mock.patch.object(browser_context, "build_firefox_args", side_effect=lambda: dict(base_ff, args=[])),
            mock.patch.object(browser_context, "build_browser_args", side_effect=lambda: dict(base_chr, args=list(base_chr["args"]))),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_firefox_ignores_chromium_binary_and_flags_from_caller(self):
        # platforms/douyin/upload.py passes build_browser_args() as extra launch options.
        caller = {"executable_path": CHROME, "args": ["--no-sandbox", "--no-proxy-server"], "channel": "chrome"}
        opts = browser_context._build_launch_opts("firefox", True, ["--lang=zh-CN"], None, caller)
        self.assertEqual(opts["executable_path"], FIREFOX)
        self.assertEqual(opts["args"], [])
        self.assertNotIn("channel", opts)

    def test_chromium_ignores_firefox_binary(self):
        opts = browser_context._build_launch_opts("chromium", True, None, None, {"executable_path": FIREFOX})
        self.assertEqual(opts["executable_path"], CHROME)

    def test_matching_caller_binary_still_wins(self):
        pinned = "/opt/other/Chromium"
        opts = browser_context._build_launch_opts("chromium", True, None, None, {"executable_path": pinned, "args": ["--x"]})
        self.assertEqual(opts["executable_path"], pinned)
        self.assertEqual(opts["args"], ["--x"])


class BilibiliCategoryTest(unittest.TestCase):
    LABELS = ["生活", "科技数码", "知识", "汽车"]

    def test_exact_name(self):
        self.assertEqual(pick_category("汽车", self.LABELS), 3)

    def test_old_short_name_maps_to_renamed_category(self):
        self.assertEqual(pick_category("科技", self.LABELS), 1)

    def test_ambiguous_name_is_rejected(self):
        with self.assertRaises(BilibiliDraftError):
            pick_category("科", ["科技数码", "科普"])

    def test_missing_name_lists_options(self):
        with self.assertRaisesRegex(BilibiliDraftError, "汽车"):
            pick_category("游戏", self.LABELS)


if __name__ == "__main__":
    unittest.main()
