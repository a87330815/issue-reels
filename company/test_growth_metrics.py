import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("optimization", Path(__file__).with_name("daily_optimization.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class GrowthMetricsTests(unittest.TestCase):
    def test_missing_followers_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "insights.csv"
            path.write_text("media_id,views,follows\na,10,\nb,20,0\nc,30,2\n", encoding="utf-8")
            rows = mod.load_instagram_csv(path)
            self.assertEqual([r["followers_gained"] for r in rows], [None, 0, 2])

    def test_separate_platforms_and_unknown_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "insights.csv").write_text("media_id,views,saved,shares\na,10,1,1\n", encoding="utf-8")
            (root / "youtube_insights.json").write_text(json.dumps({"recent_videos": [{"title":"YT", "views":100}]}), encoding="utf-8")
            old_data, old_out = mod.DATA, mod.OUT
            try:
                mod.DATA, mod.OUT = root, root / "report.json"
                mod.main()
                report = json.loads(mod.OUT.read_text(encoding="utf-8"))
                self.assertEqual(report["top_posts_by_platform"]["youtube"][0]["title"], "YT")
                self.assertIsNone(report["top_posts_by_platform"]["instagram"][0]["followers"])
                self.assertEqual(report["facebook_status"], "not_collected")
            finally:
                mod.DATA, mod.OUT = old_data, old_out

if __name__ == "__main__":
    unittest.main()
