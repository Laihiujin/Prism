import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "fastapi_app/api/v1/analytics/bilibili_metrics.py"
spec = importlib.util.spec_from_file_location("bilibili_metrics", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class BilibiliMetricsTests(unittest.TestCase):
    def test_detail_fields(self):
        result = module.detail_metrics({"code": 0, "data": {"stat": {
            "view": 418158, "like": 17901, "reply": 310, "favorite": 681, "share": 133}}})
        self.assertEqual(result, {"play_count": 418158, "like_count": 17901,
            "comment_count": 310, "collect_count": 681, "share_count": 133})

    def test_actual_zero_is_valid(self):
        self.assertEqual(module.detail_metrics({"code": 0, "data": {"stat": {
            "view": 0, "like": 0, "reply": 0, "favorite": 0, "share": 0}}})["share_count"], 0)

    def test_missing_is_not_zero(self):
        with self.assertRaises(ValueError):
            module.detail_metrics({"code": 0, "data": {"stat": {"view": 10}}})

    def test_unavailable_video(self):
        with self.assertRaises(ValueError):
            module.detail_metrics({"code": 62012, "message": "62012"})

if __name__ == "__main__":
    unittest.main()
