import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms import publish_verification as pv


class _Field:
    def __init__(self, visible=True):
        self.visible = visible
    async def is_visible(self):
        return self.visible
    async def is_enabled(self):
        return True


class _Candidates:
    def __init__(self, fields):
        self.fields = fields
    async def count(self):
        return len(self.fields)
    def nth(self, index):
        return self.fields[index]


class _BrokenFrame:
    """Stands in for a navigating frame / patchright internal error."""
    def locator(self, _selector):
        return self
    async def count(self):
        raise RuntimeError("Cannot read properties of undefined (reading '_client')")


class _Frame:
    def __init__(self, fields):
        self.fields = fields
    def locator(self, _selector):
        return _Candidates(self.fields)


class _Page:
    def __init__(self, frames):
        self.frames = frames
        self.closed = False
    def is_closed(self):
        return self.closed
    def on(self, *_args):
        pass
    async def wait_for_url(self, *_a, **_k):
        return None
    async def wait_for_selector(self, *_a, **_k):
        return None
    async def wait_for_timeout(self, *_a, **_k):
        await asyncio.sleep(0)


class _Context:
    def __init__(self, page):
        self.pages = [page]
    def set_default_timeout(self, _ms):
        pass
    def on(self, *_args):
        pass
    async def new_page(self):
        return self.pages[0]


class TransientProbeErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_broken_frame_is_skipped_and_real_input_still_found(self):
        real = _Field()
        page = _Page([_BrokenFrame(), _Frame([_Field(visible=False), real])])
        self.assertIs(await pv.code_input(page), real)

    async def test_only_broken_frames_means_no_verification(self):
        self.assertIsNone(await pv.code_input(_Page([_BrokenFrame(), _BrokenFrame()])))

    async def test_watcher_survives_internal_errors(self):
        page = _Page([_BrokenFrame()])
        pv.attach_context(_Context(page), {"platform": 5, "account": "fixture", "task_id": "t"})
        await asyncio.sleep(2.5)  # several watcher rounds
        self.assertIsNone(getattr(page, "_prism_verification_error", None))
        await page.wait_for_timeout(10)  # guarded wait must not raise
        page.closed = True

    async def test_real_verification_failure_still_blocks(self):
        page = _Page([_Frame([_Field()])])
        original = pv.verify_page
        async def failing(*_a, **_k):
            return False
        pv.verify_page = failing
        self.addCleanup(setattr, pv, "verify_page", original)
        pv.attach_context(_Context(page), {"platform": 3, "account": "fixture", "task_id": "t"})
        await asyncio.sleep(0.5)
        self.assertEqual(getattr(page, "_prism_verification_error", None), "RuntimeError")
        with self.assertRaises(RuntimeError):
            await page.wait_for_timeout(10)
        page.closed = True


if __name__ == "__main__":
    unittest.main()