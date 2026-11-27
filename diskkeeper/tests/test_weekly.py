import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertEqual(d["ProgramArguments"][1:], [str(weekly.HERE / "weekly.py"), "scheduled"])
        self.assertEqual(d["StartCalendarInterval"], {"Weekday": 0, "Hour": 10, "Minute": 0})
        self.assertFalse(d["RunAtLoad"])


class FakeLaunchctl:
    """Stands in for launchctl so tests never touch the real launchd."""
    def __init__(self):
        self.loaded = False
        self.disabled = False
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args[0])
        cmd, rc = args[0], 0
        if cmd == "print":
            rc = 0 if self.loaded else 113
        elif cmd == "bootstrap":
            if self.disabled:
                rc = 5
            else:
                self.loaded = True
        elif cmd == "bootout":
            self.loaded = False
        elif cmd == "disable":
            self.disabled = True
        elif cmd == "enable":
            self.disabled = False
        return subprocess.CompletedProcess(args, rc, "", "")


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        t = Path(self._tmp.name)
        self.lc = FakeLaunchctl()
        self.patches = [
            mock.patch.object(weekly, "PLIST_PATH", t / "LaunchAgents" / "job.plist"),
            mock.patch.object(weekly, "LOG_DIR", t / "Logs"),
            mock.patch.object(weekly, "SETTINGS_PATH", t / "settings.json"),
            mock.patch.object(weekly, "LAST_RUN_PATH", t / "last.json"),
            mock.patch.object(weekly, "_launchctl", self.lc),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self._tmp.cleanup()

    def test_on_by_default(self):
        i = weekly.ensure_default()
        self.assertTrue(i["enabled"])
        self.assertEqual((i["weekday"], i["hour"]), (1, 2))  # Monday 2 AM

    def test_turning_off_is_remembered(self):
        weekly.ensure_default()
        weekly.set_schedule(False)
        self.assertTrue(weekly.PLIST_PATH.exists())  # file kept, not trashed
        i = weekly.ensure_default()                  # app opens again
        self.assertFalse(i["enabled"])
        self.assertTrue(i["turned_off"])

    def test_turn_back_on_after_off(self):
        weekly.set_schedule(False)
        i = weekly.set_schedule(True, 3, 18)
        self.assertTrue(i["enabled"])
        self.assertFalse(i["turned_off"])
        with open(weekly.PLIST_PATH, "rb") as f:
            sci = plistlib.load(f)["StartCalendarInterval"]
        self.assertEqual(sci, {"Weekday": 3, "Hour": 18, "Minute": 0})

    def test_keeps_custom_time_on_reopen(self):
        weekly.set_schedule(True, 5, 7)
        self.lc.loaded = False  # e.g. after something unloaded it
        i = weekly.ensure_default()
        self.assertTrue(i["enabled"])
        self.assertEqual((i["weekday"], i["hour"]), (5, 7))

    def test_repairs_missing_python(self):
        weekly.ensure_default()
        with open(weekly.PLIST_PATH, "rb") as f:
            d = plistlib.load(f)
        d["ProgramArguments"][0] = "/nope/python3"
        with open(weekly.PLIST_PATH, "wb") as f:
            plistlib.dump(d, f)
        i = weekly.ensure_default()
        self.assertEqual(i["python"], sys.executable)

    def test_old_default_moves_to_new_default(self):
        weekly.Schedule.install(0, 10, 0)  # Sunday 10:00 from the earlier version
        i = weekly.ensure_default()
        self.assertEqual((i["weekday"], i["hour"]), (1, 2))

    def test_old_job_args_repaired(self):
        weekly.ensure_default()
        with open(weekly.PLIST_PATH, "rb") as f:
            d = plistlib.load(f)
        d["ProgramArguments"][-1] = "run"
        with open(weekly.PLIST_PATH, "wb") as f:
            plistlib.dump(d, f)
        weekly.ensure_default()
        with open(weekly.PLIST_PATH, "rb") as f:
            self.assertEqual(plistlib.load(f)["ProgramArguments"][-1], "scheduled")

    def test_invalid_time_rejected(self):
        with self.assertRaises(weekly.ScheduleError):
            weekly.set_schedule(True, 9, 10)


class ScheduledRunTest(unittest.TestCase):
    """The idle / ask / snooze flow, with every side effect faked."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(weekly, "SETTINGS_PATH", Path(self._tmp.name) / "s.json")
        self.p.start()
        self.scans = 0
        self.waits = 0
        self.asks = 0

    def tearDown(self):
        self.p.stop()
        self._tmp.cleanup()

    def go(self, idles, answers):
        idles, answers = list(idles), list(answers)

        def scan():
            self.scans += 1
            return 0

        def ask():
            self.asks += 1
            return answers.pop(0)

        def wait(_t):
            self.waits += 1

        weekly.scheduled_run(idle_fn=lambda: idles.pop(0), ask_fn=ask, wait_fn=wait, scan_fn=scan)

    def test_idle_scans_without_asking(self):
        self.go([30 * 60], [])
        self.assertEqual((self.scans, self.asks), (1, 0))

    def test_active_scan_now(self):
        self.go([5], ["now"])
        self.assertEqual((self.scans, self.asks, self.waits), (1, 1, 0))

    def test_later_then_idle_scans_quietly(self):
        self.go([5, 3600], ["later"])
        self.assertEqual((self.scans, self.asks, self.waits), (1, 1, 1))

    def test_later_twice_then_now(self):
        self.go([5, 5, 5], ["later", "later", "now"])
        self.assertEqual((self.scans, self.asks, self.waits), (1, 3, 2))

    def test_unknown_idle_asks(self):
        self.go([None], ["now"])
        self.assertEqual(self.asks, 1)


if __name__ == "__main__":
    unittest.main()
