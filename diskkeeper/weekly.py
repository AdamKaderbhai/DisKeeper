"""Weekly read-only scan with a macOS notification. Never moves anything.

    python weekly.py run          # scan now and notify (what launchd calls)
    python weekly.py install      # schedule it: Sundays 10:00 by default
    python weekly.py install --weekday 3 --hour 18   # Wednesdays 18:00
    python weekly.py status
    python weekly.py uninstall    # unschedule; the job file goes to the Trash

Weekday: 0 = Sunday ... 6 = Saturday. If the Mac is asleep at that time,
launchd runs the scan when it wakes. Output goes to
~/Library/Logs/Diskkeeper/weekly.log.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

import config
import report
import rules
import scanner

HERE = Path(__file__).resolve().parent
LABEL = "com.diskkeeper.weekly"
PLIST_PATH = config.HOME / "Library" / "LaunchAgents" / (LABEL + ".plist")
LOG_DIR = config.HOME / "Library" / "Logs" / "Diskkeeper"
WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


# ---------------------------------------------------------------------------
# Scan + notify
# ---------------------------------------------------------------------------
def notify(message: str, title: str = "Diskkeeper") -> None:
    """macOS notification. Text is passed as an argument, never spliced into
    the AppleScript source."""
    subprocess.run(
        ["osascript", "-e", "on run argv",
         "-e", "display notification (item 1 of argv) with title (item 2 of argv)",
         "-e", "end run", message, title],
        capture_output=True, timeout=30, check=False,
    )


def build_message(summary: dict) -> Optional[str]:
    """Notification text, or None if there's nothing worth saying."""
    parts = []
    if summary["flagged_count"]:
        n = summary["flagged_count"]
        parts.append("%s could be freed (%d item%s). Open Diskkeeper to review."
                     % (summary["flagged_size"], n, "" if n == 1 else "s"))
    blocked = [r["path"] for r in summary["refused_roots"]] + summary["missing_roots"]
    if blocked:
        parts.append("Couldn't scan %s. See the log." % ", ".join(blocked))
    return " ".join(parts) or None


def run(always_notify: bool = False) -> int:
    roots = list(config.ALLOWED_ROOTS)
    result = scanner.Scanner(roots=roots).scan()
    policy = rules.Policy.from_config(config)
    now = time.time()
    flagged = rules.select_candidates(result.roots, policy, now)
    held = rules.held_back(result.roots, policy, now)
    summary = report.build(result, flagged, held, policy, now)

    print("=== %s ===" % summary["generated_at"])
    print(report.format_text(summary))
    msg = build_message(summary)
    if msg is None and always_notify:
        msg = "Nothing large and unused right now."
    if msg:
        notify(msg)
    return 0


# ---------------------------------------------------------------------------
# launchd
# ---------------------------------------------------------------------------
def _domain() -> str:
    return "gui/%d" % os.getuid()


def plist_dict(python: str, weekday: int, hour: int, minute: int) -> dict:
    log = str(LOG_DIR / "weekly.log")
    return {
        "Label": LABEL,
        "ProgramArguments": [python, str(HERE / "weekly.py"), "run"],
        "WorkingDirectory": str(HERE),
        "StartCalendarInterval": {"Weekday": weekday, "Hour": hour, "Minute": minute},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "Nice": 10,
        "RunAtLoad": False,
    }


class Schedule:
    """Writes/removes Diskkeeper's own LaunchAgent file. Touches nothing else."""

    @staticmethod
    def is_loaded() -> bool:
        r = subprocess.run(["launchctl", "print", "%s/%s" % (_domain(), LABEL)],
                           capture_output=True, text=True, check=False)
        return r.returncode == 0

    @classmethod
    def install(cls, weekday: int, hour: int, minute: int) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = plistlib.dumps(plist_dict(sys.executable, weekday, hour, minute))
        with open(PLIST_PATH, "wb") as f:
            f.write(data)
        if cls.is_loaded():
            subprocess.run(["launchctl", "bootout", "%s/%s" % (_domain(), LABEL)],
                           capture_output=True, check=False)
        r = subprocess.run(["launchctl", "bootstrap", _domain(), str(PLIST_PATH)],
                           capture_output=True, text=True, check=False)
        if r.returncode != 0:
            sys.exit("launchctl bootstrap failed: %s" % (r.stderr.strip() or r.returncode))

    @classmethod
    def uninstall(cls) -> bool:
        if cls.is_loaded():
            subprocess.run(["launchctl", "bootout", "%s/%s" % (_domain(), LABEL)],
                           capture_output=True, check=False)
        if not PLIST_PATH.exists():
            return False
        dest = config.TRASH / PLIST_PATH.name
        if dest.exists():
            dest = config.TRASH / ("%s %s.plist" % (LABEL, time.strftime("%H.%M.%S")))
        shutil.move(str(PLIST_PATH), str(dest))
        return True

    @staticmethod
    def read() -> Optional[dict]:
        if not PLIST_PATH.exists():
            return None
        with open(PLIST_PATH, "rb") as f:
            return plistlib.load(f)


def status() -> int:
    data = Schedule.read()
    if not data:
        print("Not scheduled. Run: python weekly.py install")
        return 0
    when = data["StartCalendarInterval"]
    print("Scheduled: %s at %02d:%02d (%s)" % (
        WEEKDAYS[when["Weekday"]], when["Hour"], when["Minute"],
        "loaded" if Schedule.is_loaded() else "NOT loaded, run install again"))
    print("Python:    %s" % data["ProgramArguments"][0])
    print("Log:       %s" % data["StandardOutPath"])
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Diskkeeper weekly scan (read-only).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="scan now and send a notification")
    r.add_argument("--always-notify", action="store_true",
                   help="notify even when there's nothing to report")
    i = sub.add_parser("install", help="schedule the weekly scan")
    i.add_argument("--weekday", type=int, default=0, choices=range(7),
                   help="0=Sunday ... 6=Saturday (default 0)")
    i.add_argument("--hour", type=int, default=10, choices=range(24))
    i.add_argument("--minute", type=int, default=0, choices=range(60))
    sub.add_parser("uninstall", help="remove the schedule")
    sub.add_parser("status")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        return run(args.always_notify)
    if args.cmd == "install":
        Schedule.install(args.weekday, args.hour, args.minute)
        print("Scheduled the read-only scan for %s at %02d:%02d."
              % (WEEKDAYS[args.weekday], args.hour, args.minute))
        return status()
    if args.cmd == "uninstall":
        moved = Schedule.uninstall()
        print("Unscheduled." + (" The job file is in the Trash." if moved else ""))
        return 0
    return status()


if __name__ == "__main__":
    sys.exit(main())
