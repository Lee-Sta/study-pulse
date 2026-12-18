import datetime as dt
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


if __name__ == "__main__":
    unittest.main()
