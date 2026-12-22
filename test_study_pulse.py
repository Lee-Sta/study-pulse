import datetime as dt
import tempfile
import unittest
from pathlib import Path

import study_pulse


class SampleDataTest(unittest.TestCase):
    root = Path(__file__).parent / "sample_data"

    def test_error_rows(self):
        errors, warnings = study_pulse.parse_errors(self.root / "03-错题本.md")
        self.assertEqual(len(errors), 6)
        self.assertEqual(warnings, [])
        self.assertEqual(errors[0]["type"], "条件遗漏")

    def test_error_rows_keep_only_needed_fields(self):
        errors, _ = study_pulse.parse_errors(self.root / "03-错题本.md")
        self.assertEqual(set(errors[0]), {"date", "knowledge", "type", "status"})

    def test_queue_rows(self):
        queue, warnings = study_pulse.parse_queue(self.root / "04-复习队列.md", dt.date(2026, 12, 18))
        self.assertEqual(len(queue), 6)
        self.assertEqual(warnings, [])
        self.assertTrue(any(item["overdue"] for item in queue))

    def test_time(self):
        time = study_pulse.parse_time(self.root / "15-学习计时.json")
        self.assertEqual(time["segments"], 6)
        self.assertAlmostEqual(time["minutes"] / 60.0, 5.0, places=1)

    def test_render_contains_sections(self):
        html = study_pulse.render(self.root, dt.date(2026, 12, 18))
        self.assertIn("错因分布", html)
        self.assertIn("接下来先做哪一件事", html)
        self.assertNotIn("D:\\dsh", html)

    def test_render_contains_trust_sections(self):
        html = study_pulse.render(self.root, dt.date(2026, 12, 18))
        self.assertIn("数据说明：只读本地三个文件", html)
        self.assertIn("这份报告不做什么", html)
        self.assertIn("R1 错因分布", html)
        self.assertIn("依据", html)
        self.assertIn("边界", html)
        self.assertNotIn("直接代换", html)
        self.assertNotIn("先检查前提", html)

    def test_suggestions_are_explainable(self):
        data = study_pulse.collect(self.root, dt.date(2026, 12, 18))
        suggestions = study_pulse.build_suggestions(
            data["errors"], data["queue"], data["time"], dt.date(2026, 12, 18)
        )
        self.assertGreaterEqual(len(suggestions), 3)
        for item in suggestions:
            self.assertEqual(set(item), {"rule", "claim", "evidence", "limit", "next"})
            self.assertTrue(item["evidence"])
            self.assertTrue(item["limit"])
            self.assertTrue(item["next"])
        self.assertEqual(suggestions[0]["rule"], "R1 错因分布")
        self.assertIn("3 条", suggestions[0]["evidence"])

    def test_small_sample_does_not_label(self):
        errors = [
            {"date": "2026-12-10", "knowledge": "示例", "type": "条件遗漏", "status": "待复盘"},
            {"date": "2026-12-11", "knowledge": "示例", "type": "条件遗漏", "status": "待复盘"},
        ]
        empty_time = {"minutes": 0, "by_tag": {}, "days": [], "segments": 0}
        suggestions = study_pulse.build_suggestions(errors, [], empty_time, dt.date(2026, 12, 18))
        self.assertEqual(suggestions[0]["rule"], "R0 样本不足")
        self.assertIn("暂不判断", suggestions[0]["claim"])
        self.assertNotIn("出现最多的是", suggestions[0]["claim"])

    def test_manifest_reports_sources(self):
        data = study_pulse.collect(self.root, dt.date(2026, 12, 18))
        manifest = study_pulse.build_data_manifest(self.root, data)
        self.assertEqual(len(manifest), 3)
        self.assertEqual([item["file"] for item in manifest], [
            "03-错题本.md", "04-复习队列.md", "15-学习计时.json"
        ])
        self.assertEqual([item["count"] for item in manifest], [6, 6, 6])
        self.assertTrue(all(item["status"] == "已读取" for item in manifest))

    def test_missing_file_warning_hides_local_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "03-错题本.md"
            _, warnings = study_pulse.parse_errors(missing)
        self.assertEqual(len(warnings), 1)
        self.assertIn("03-错题本.md", warnings[0])
        self.assertNotIn(tmp, warnings[0])

    def test_no_network_imports(self):
        source = Path(study_pulse.__file__).read_text(encoding="utf-8")
        for token in ("import requests", "import urllib", "import socket", "from urllib", "from socket"):
            self.assertNotIn(token, source)


if __name__ == "__main__":
    unittest.main()

