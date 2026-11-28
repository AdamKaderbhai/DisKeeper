"""Weekly read-only scan with a macOS notification. Never moves anything.

The Diskkeeper window turns this on by default the first time it opens, and
has a switch to turn it off or change the day/time. From the terminal:

    python weekly.py run          # scan now and notify
    python weekly.py scheduled    # what launchd calls: ask first if you're busy
    python weekly.py install      # schedule it: Mondays 2:00 AM by default
    python weekly.py install --weekday 3 --hour 18   # Wednesdays 6 PM
    python weekly.py off          # pause it (remembered; the app won't re-enable it)
    python weekly.py status
    python weekly.py uninstall    # remove the job entirely; its file goes to the Trash

Weekday: 0 = Sunday ... 6 = Saturday. If the Mac is asleep at that time,
launchd starts the job when it wakes. If nobody has touched the keyboard or
mouse for IDLE_MINUTES, it scans quietly. Otherwise it asks "Scan now" or
"In an hour". Output goes to ~/Library/Logs/Diskkeeper/weekly.log.
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import config
import report
import rules
import scanner

HERE = Path(__file__).resolve().parent
LABEL = "com.diskkeeper.weekly"
PLIST_PATH = config.HOME / "Library" / "LaunchAgents" / (LABEL + ".plist")
LOG_DIR = config.HOME / "Library" / "Logs" / "Diskkeeper"
SETTINGS_PATH = config.DATA_DIR / "settings.json"
LAST_RUN_PATH = config.DATA_DIR / "last_weekly.json"
WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
DEFAULT_WHEN = {"weekday": 1, "hour": 2, "minute": 0}   # Monday 2:00 AM
IDLE_MINUTES = 10          # no keyboard/mouse input this long = not in use
SNOOZE_MINUTES = 60
ASK_TIMEOUT_S = 15 * 60    # an unanswered prompt counts as "in an hour"


class ScheduleError(Exception):
    pass


# ---------------------------------------------------------------------------
# Diskkeeper's own small state files (never user data)
# ---------------------------------------------------------------------------
class State:
    @staticmethod
    def _read(path: Path) -> Dict:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write(path: Path, data: Dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)

    @classmethod
    def settings(cls) -> Dict:
        return cls._read(SETTINGS_PATH)

    @classmethod
    def update_settings(cls, **changes) -> None:
        data = cls.settings()
        data.update(changes)
        cls._write(SETTINGS_PATH, data)

    @classmethod
    def last_run(cls) -> Dict:
        return cls._read(LAST_RUN_PATH)

    @classmethod
    def save_last_run(cls, data: Dict) -> None:
        cls._write(LAST_RUN_PATH, data)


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


def problems(summary: Dict) -> List[str]:
    return [r["path"] for r in summary["refused_roots"]] + list(summary["missing_roots"])


def build_message(summary: Dict) -> Optional[str]:
    """Notification text (totals only, no paths of items), or None."""
    parts = []
    if summary["flagged_count"]:
        n = summary["flagged_count"]
        parts.append("%s could be freed (%d item%s). Open Diskkeeper to review."
                     % (summary["flagged_size"], n, "" if n == 1 else "s"))
    blocked = problems(summary)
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
    State.save_last_run({
        "at": summary["generated_at"],
        "flagged_count": summary["flagged_count"],
        "flagged_size": summary["flagged_size"],
        "problems": problems(summary),
    })
    msg = build_message(summary)
    if msg is None and always_notify:
        msg = "Nothing large and unused right now."
    if msg:
        notify(msg)
    return 0


# ---------------------------------------------------------------------------
# Scheduled run: scan quietly if the Mac is idle, otherwise ask first
# ---------------------------------------------------------------------------
def idle_seconds() -> Optional[float]:
    """Seconds since the last keyboard/mouse input, or None if unknown."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m.group(1)) / 1e9 if m else None


def ask() -> str:
    """Dialog with two buttons. Returns "now" or "later" (also on no answer)."""
    try:
        r = subprocess.run(
            ["osascript", "-e", "on run argv",
             "-e", 'display dialog (item 1 of argv) with title "Diskkeeper" '
                   'buttons {"In an hour", "Scan now"} default button "Scan now" '
                   'with icon note giving up after (item 2 of argv as integer)',
             "-e", "end run",
             "It's time for the weekly Diskkeeper scan. It only looks at file "
             "names, sizes, and dates, and doesn't move anything.",
             str(ASK_TIMEOUT_S)],
            capture_output=True, text=True, timeout=ASK_TIMEOUT_S + 60,
        )
    except (OSError, subprocess.SubprocessError):
        return "later"
    return "now" if "button returned:Scan now" in r.stdout and "gave up:true" not in r.stdout \
        else "later"


def wait_until(target: float) -> None:
    """Sleep until a wall-clock time (works across the Mac sleeping)."""
    while True:
        left = target - time.time()
        if left <= 0:
            return
        time.sleep(min(60.0, left))


def scheduled_run(
    idle_fn: Callable[[], Optional[float]] = idle_seconds,
    ask_fn: Callable[[], str] = ask,
    wait_fn: Callable[[float], None] = wait_until,
    scan_fn: Callable[[], int] = None,
) -> int:
    scan_fn = scan_fn or run
    while True:
        idle = idle_fn()
        if idle is not None and idle >= IDLE_MINUTES * 60:
            print("Mac idle for %d min; scanning." % (idle // 60))
            return scan_fn()
        choice = ask_fn()
        if choice == "now":
            print("Owner chose Scan now.")
            return scan_fn()
        print("Snoozed for %d minutes." % SNOOZE_MINUTES)
        State.update_settings(snoozed_until=time.strftime(
            "%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + SNOOZE_MINUTES * 60)))
        wait_fn(time.time() + SNOOZE_MINUTES * 60)


# ---------------------------------------------------------------------------
# launchd
# ---------------------------------------------------------------------------
def _target() -> str:
    return "gui/%d/%s" % (os.getuid(), LABEL)


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def plist_dict(python: str, weekday: int, hour: int, minute: int) -> Dict:
    log = str(LOG_DIR / "weekly.log")
    return {
        "Label": LABEL,
        "ProgramArguments": [python, str(HERE / "weekly.py"), "scheduled"],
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
    """Writes/reads Diskkeeper's own LaunchAgent file. Touches nothing else."""

    @staticmethod
    def is_loaded() -> bool:
        return _launchctl("print", _target()).returncode == 0

    @staticmethod
    def read() -> Optional[Dict]:
        try:
            with open(PLIST_PATH, "rb") as f:
                return plistlib.load(f)
        except (OSError, ValueError, plistlib.InvalidFileException):
            return None

    @classmethod
    def install(cls, weekday: int, hour: int, minute: int) -> None:
        if not (0 <= weekday <= 6 and 0 <= hour <= 23 and 0 <= minute <= 59):
            raise ScheduleError("Invalid day or time.")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = plistlib.dumps(plist_dict(sys.executable, weekday, hour, minute))
        with open(PLIST_PATH, "wb") as f:
            f.write(data)
        _launchctl("enable", _target())
        if cls.is_loaded():
            _launchctl("bootout", _target())
        r = _launchctl("bootstrap", "gui/%d" % os.getuid(), str(PLIST_PATH))
        if r.returncode != 0:
            raise ScheduleError("launchctl bootstrap failed: %s"
                                % (r.stderr.strip() or r.returncode))

    @classmethod
    def turn_off(cls) -> None:
        """Pause: unload and mark disabled. The job file stays in place."""
        if cls.is_loaded():
            _launchctl("bootout", _target())
        _launchctl("disable", _target())

    @classmethod
    def uninstall(cls) -> bool:
        cls.turn_off()
        if not PLIST_PATH.exists():
            return False
        dest = config.TRASH / PLIST_PATH.name
        if dest.exists():
            dest = config.TRASH / ("%s %s.plist" % (LABEL, time.strftime("%H.%M.%S")))
        shutil.move(str(PLIST_PATH), str(dest))
        return True


# ---------------------------------------------------------------------------
# What the app calls
# ---------------------------------------------------------------------------
def info() -> Dict:
    """Current schedule + last run, for the UI and `status`."""
    data = Schedule.read()
    when = dict(DEFAULT_WHEN)
    if data and isinstance(data.get("StartCalendarInterval"), dict):
        sci = data["StartCalendarInterval"]
        when = {"weekday": sci.get("Weekday", 0), "hour": sci.get("Hour", 10),
                "minute": sci.get("Minute", 0)}
    return {
        "enabled": bool(data) and Schedule.is_loaded(),
        "installed": bool(data),
        "turned_off": State.settings().get("weekly_scan") is False,
        **when,
        "idle_minutes": IDLE_MINUTES,
        "python": data["ProgramArguments"][0] if data else None,
        "last_run": State.last_run() or None,
    }


def ensure_default() -> Dict:
    """On by default: schedule it unless the owner turned it off. Also
    re-loads a job file that exists but isn't loaded, and repairs one that
    points at a Python that no longer exists."""
    cur = info()
    if cur["turned_off"]:
        return cur
    data = Schedule.read() or {}
    args = data.get("ProgramArguments") or []
    outdated = bool(data) and (args[-1:] != ["scheduled"]
                               or args[1:2] != [str(HERE / "weekly.py")])
    broken = cur["python"] and not Path(cur["python"]).exists()
    when = (cur["weekday"], cur["hour"], cur["minute"])
    if not State.settings().get("custom_time"):
        when = (DEFAULT_WHEN["weekday"], DEFAULT_WHEN["hour"], DEFAULT_WHEN["minute"])
    moved_default = when != (cur["weekday"], cur["hour"], cur["minute"])
    if not cur["installed"] or broken or outdated or moved_default or not cur["enabled"]:
        Schedule.install(*when)
    return info()


def set_schedule(enabled: bool, weekday: int = DEFAULT_WHEN["weekday"],
                 hour: int = DEFAULT_WHEN["hour"], minute: int = 0) -> Dict:
    if enabled:
        Schedule.install(int(weekday), int(hour), int(minute))
        custom = (int(weekday), int(hour), int(minute)) != (
            DEFAULT_WHEN["weekday"], DEFAULT_WHEN["hour"], DEFAULT_WHEN["minute"])
        State.update_settings(weekly_scan=True, custom_time=custom)
    else:
        Schedule.turn_off()
        State.update_settings(weekly_scan=False)
    return info()


def status() -> int:
    i = info()
    if not i["installed"]:
        print("Not scheduled. Run: python weekly.py install (or open the app)")
    else:
        print("Weekly scan: %s, %s at %s" % (
            "on" if i["enabled"] else "off", WEEKDAYS[i["weekday"]],
            time.strftime("%-I:%M %p", time.strptime("%d:%d" % (i["hour"], i["minute"]), "%H:%M"))))
        print("Python:      %s" % i["python"])
        print("Log:         %s" % (LOG_DIR / "weekly.log"))
    lr = i["last_run"]
    if lr:
        print("Last run:    %s, %d items, %s" % (lr["at"], lr["flagged_count"], lr["flagged_size"]))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Diskkeeper weekly scan (read-only).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="scan now and send a notification")
    r.add_argument("--always-notify", action="store_true",
                   help="notify even when there's nothing to report")
    sub.add_parser("scheduled", help="what launchd runs: scan if idle, otherwise ask")
    i = sub.add_parser("install", help="schedule (or reschedule) the weekly scan")
    i.add_argument("--weekday", type=int, default=DEFAULT_WHEN["weekday"], choices=range(7),
                   help="0=Sunday ... 6=Saturday (default 1, Monday)")
    i.add_argument("--hour", type=int, default=DEFAULT_WHEN["hour"], choices=range(24))
    i.add_argument("--minute", type=int, default=0, choices=range(60))
    sub.add_parser("off", help="pause the weekly scan (remembered)")
    sub.add_parser("uninstall", help="remove the schedule entirely")
    sub.add_parser("status")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "run":
            return run(args.always_notify)
        if args.cmd == "scheduled":
            return scheduled_run()
        if args.cmd == "install":
            set_schedule(True, args.weekday, args.hour, args.minute)
            return status()
        if args.cmd == "off":
            set_schedule(False)
            return status()
        if args.cmd == "uninstall":
            moved = Schedule.uninstall()
            State.update_settings(weekly_scan=False)
            print("Removed." + (" The job file is in the Trash." if moved else ""))
            return 0
        return status()
    except ScheduleError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    sys.exit(main())
