import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import weekly  # noqa: E402


def summary(count=0, size="0 B", refused=(), missing=()):
    return {"flagged_count": count, "flagged_size": size,
            "refused_roots": [{"path": p, "reason": "x"} for p in refused],
            "missing_roots": list(missing)}


class WeeklyTest(unittest.TestCase):
    def test_quiet_when_nothing_to_say(self):
        self.assertIsNone(weekly.build_message(summary()))

    def test_message_has_totals_only(self):
        msg = weekly.build_message(summary(2, "935.3 MB"))
        self.assertIn("935.3 MB", msg)
        self.assertIn("2 items", msg)
        self.assertNotIn("/", msg)  # no paths in notifications

    def test_reports_unreadable_roots(self):
        msg = weekly.build_message(summary(refused=["~/Downloads"]))
        self.assertIn("~/Downloads", msg)

    def test_plist(self):
        d = weekly.plist_dict("/usr/bin/python3", 0, 10, 0)
        self.assertEqual(d["Label"], weekly.LABEL)
        self.assertEqual(d["ProgramArguments"][1:], [str(weekly.HERE / "weekly.py"), "run"])
        self.assertEqual(d["StartCalendarInterval"], {"Weekday": 0, "Hour": 10, "Minute": 0})
        self.assertFalse(d["RunAtLoad"])


if __name__ == "__main__":
    unittest.main()
