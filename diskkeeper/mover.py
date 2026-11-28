"""Moves flagged items to the Trash. Dry run unless apply=True / --apply.

Never deletes. The only operation on user data is shutil.move into the
Trash (and back, for restores), and only on the same disk, so the move is a
plain rename and never a copy-then-delete.

Every item is re-checked right before it moves: fresh scan, same rules,
running apps, lsof. Each successful move is written to manifest.json before
the next one starts.

    python mover.py                       # dry run: what would move
    python mover.py --apply               # move, after typing "move"
    python mover.py --list-runs
    python mover.py --restore RUN_ID      # dry run of putting a run back
    python mover.py --restore RUN_ID --apply
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

import config
import rules
import scanner


class ManifestError(Exception):
    pass


class Manifest:
    """Append-only JSON log of moves and restores. Entries are never removed."""

    VERSION = 1

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Dict:
        if not self.path.exists():
            return {"version": self.VERSION, "moves": [], "restores": []}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise ManifestError("manifest.json is unreadable (%s). Fix or move it aside "
                                "by hand before moving anything." % e)
        if not isinstance(data, dict) or not isinstance(data.get("moves"), list):
            raise ManifestError("manifest.json has an unexpected format.")
        data.setdefault("restores", [])
        return data

    def _write(self, data: Dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)  # atomic swap; old content is a subset of new

    def append_move(self, entry: Dict) -> None:
        data = self.load()
        data["moves"].append(entry)
        self._write(data)

    def append_restore(self, entry: Dict) -> None:
        data = self.load()
        data["restores"].append(entry)
        self._write(data)


def lsof_in_use(path: str, is_dir: bool, timeout: float = 120) -> Optional[bool]:
    """True if any process has the item (or anything inside it) open.
    None if lsof couldn't answer; callers treat that as in use."""
    cmd = ["lsof", "-n", "-P", "-F", "p"] + (["+D", path] if is_dir else ["--", path])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return bool(r.stdout.strip())


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def trash_destination(src: Path, trash: Path, now: float) -> Path:
    """Free name in the Trash, Finder-style: 'Name 14.03.22.ext' on collision."""
    dest = trash / src.name
    if not os.path.lexists(dest):
        return dest
    stamp = datetime.fromtimestamp(now).strftime("%H.%M.%S")
    stem, suffix = (src.stem, src.suffix) if src.suffix else (src.name, "")
    n = 0
    while True:
        tag = stamp if n == 0 else "%s %d" % (stamp, n)
        dest = trash / ("%s %s%s" % (stem, tag, suffix))
        if not os.path.lexists(dest):
            return dest
        n += 1


@dataclass
class MoveResult:
    path: str
    status: str                 # would_move | moved | skipped | failed
    reason: str = ""
    trash_path: str = ""
    size_bytes: int = 0
    last_used: str = ""
    kind: str = ""


def check_trash(trash: Path) -> Path:
    """The Trash must be ~/.Trash, or (for tests) a folder outside home."""
    trash = Path(trash).expanduser().absolute()
    if trash != config.TRASH and rules.is_within(trash, config.HOME):
        raise ValueError("Refusing trash folder %s: must be ~/.Trash or outside home." % trash)
    if not trash.is_dir():
        raise ValueError("Trash folder %s does not exist." % trash)
    return trash


class Mover:
    def __init__(
        self,
        policy: rules.Policy,
        trash: Path = None,
        manifest_path: Path = None,
        in_use: Callable[[str, bool], Optional[bool]] = lsof_in_use,
        running_apps: Optional[Iterable[str]] = None,
        clock: Callable[[], float] = time.time,
    ):
        self.policy = policy
        self.trash = check_trash(trash if trash is not None else config.TRASH)
        self.manifest = Manifest(manifest_path if manifest_path is not None
                                 else config.MANIFEST_PATH)
        self.in_use = in_use
        self.running_apps = running_apps
        self.clock = clock

    def _fresh_scanner(self) -> scanner.Scanner:
        return scanner.Scanner(
            roots=self.policy.roots, protected=self.policy.protected,
            home=self.policy.home, sandbox=self.policy.sandbox,
            running_apps=(self.running_apps if self.running_apps is not None
                          else scanner.running_app_paths()),
        )

    def _check(self, path: Path, sc: scanner.Scanner) -> MoveResult:
        """Re-validate one item. Returns status 'would_move' or 'skipped'."""
        node = sc.scan_item(path)
        if node is None:
            return MoveResult(str(path), "skipped",
                              "no longer eligible (gone, protected, or sensitive)")
        base = dict(size_bytes=node.size, last_used=_iso(node.last_used), kind=node.kind)
        d = rules.evaluate(node, self.policy, self.clock())
        if not d.flag:
            return MoveResult(str(path), "skipped", d.reason, **base)
        busy = self.in_use(str(path), node.kind in ("dir", "app"))
        if busy is None:
            return MoveResult(str(path), "skipped", "could not confirm it is not in use", **base)
        if busy:
            return MoveResult(str(path), "skipped", "open in another app", **base)
        try:
            if os.lstat(path).st_dev != os.stat(self.trash).st_dev:
                return MoveResult(str(path), "skipped", "on a different disk than the Trash",
                                  **base)
        except OSError as e:
            return MoveResult(str(path), "skipped", "could not stat: %s" % e.strerror, **base)
        dest = trash_destination(path, self.trash, self.clock())
        return MoveResult(str(path), "would_move", "", str(dest), **base)

    def run(self, paths: Iterable, apply: bool = False, run_id: Optional[str] = None) -> Dict:
        """Check every path; move the eligible ones only if apply=True."""
        run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        if apply:
            self.manifest.load()  # refuse to start if the manifest is broken
        sc = self._fresh_scanner()
        results: List[MoveResult] = []
        for raw in paths:
            path = Path(raw)
            res = self._check(path, sc)
            if res.status == "would_move" and apply:
                res = self._move(res, run_id)
            results.append(res)
        moved = [r for r in results if r.status in ("moved", "would_move")]
        return {
            "run_id": run_id,
            "applied": apply,
            "results": [asdict(r) for r in results],
            "count": len(moved),
            "size_bytes": sum(r.size_bytes for r in moved),
        }

    def _move(self, res: MoveResult, run_id: str) -> MoveResult:
        src, dest = Path(res.path), Path(res.trash_path)
        if os.path.lexists(dest):
            res.status, res.reason = "skipped", "Trash name taken"
            return res
        try:
            shutil.move(str(src), str(dest))
        except OSError as e:
            res.status, res.reason = "failed", "move failed: %s" % e
            return res
        if os.path.lexists(src) or not os.path.lexists(dest):
            res.status, res.reason = "failed", "move did not complete as expected; check both"
            # Still log it so nothing is lost track of.
        else:
            res.status = "moved"
        self.manifest.append_move({
            "run_id": run_id,
            "timestamp": _iso(self.clock()),
            "original_path": res.path,
            "trash_path": res.trash_path,
            "size_bytes": res.size_bytes,
            "last_used": res.last_used,
            "kind": res.kind,
            "status": res.status,
        })
        return res

    def restore(self, run_id: str, apply: bool = False) -> Dict:
        """Put a run's items back where they came from (dry run by default)."""
        data = self.manifest.load()
        entries = [m for m in data["moves"] if m["run_id"] == run_id and m.get("status") == "moved"]
        done = {(r["run_id"], r["original_path"]) for r in data["restores"]
                if r.get("status") == "restored"}
        results = []
        for m in entries:
            src, dest = Path(m["trash_path"]), Path(m["original_path"])
            if (run_id, m["original_path"]) in done:
                results.append({"path": str(dest), "status": "skipped", "reason": "already restored"})
                continue
            if not (rules.is_within(src, self.trash) and src != self.trash) or \
                    not rules.is_inside_allowed_root(dest, self.policy.roots):
                results.append({"path": str(dest), "status": "skipped",
                                "reason": "outside the Trash or allowed roots"})
                continue
            if not os.path.lexists(src):
                results.append({"path": str(dest), "status": "skipped",
                                "reason": "no longer in the Trash"})
                continue
            if os.path.lexists(dest):
                results.append({"path": str(dest), "status": "skipped",
                                "reason": "something already exists at the original path"})
                continue
            if not dest.parent.is_dir():
                results.append({"path": str(dest), "status": "skipped",
                                "reason": "original folder no longer exists"})
                continue
            if not apply:
                results.append({"path": str(dest), "status": "would_restore", "reason": ""})
                continue
            try:
                shutil.move(str(src), str(dest))
                status, reason = "restored", ""
            except OSError as e:
                status, reason = "failed", str(e)
            self.manifest.append_restore({
                "run_id": run_id, "timestamp": _iso(self.clock()),
                "original_path": str(dest), "trash_path": str(src), "status": status,
            })
            results.append({"path": str(dest), "status": status, "reason": reason})
        return {"run_id": run_id, "applied": apply, "results": results}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _outside_home_or_default(raw: Optional[str], default: Path, what: str) -> Path:
    if raw is None:
        return default
    p = Path(raw).expanduser().absolute()
    if rules.is_within(p, config.HOME):
        sys.exit("Refusing --%s inside your home folder (testing only, use /tmp)." % what)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    import report

    ap = argparse.ArgumentParser(description="Move flagged items to the Trash (dry run by default).")
    scanner.add_scan_args(ap)
    ap.add_argument("--apply", action="store_true", help="actually move (asks to confirm)")
    ap.add_argument("--yes", action="store_true", help="skip the typed confirmation (tests)")
    ap.add_argument("--restore", metavar="RUN_ID", help="put a previous run back")
    ap.add_argument("--list-runs", action="store_true")
    ap.add_argument("--trash", help="testing only: trash folder outside home")
    ap.add_argument("--manifest", help="testing only: manifest path outside home")
    args = ap.parse_args(argv)

    trash = _outside_home_or_default(args.trash, config.TRASH, "trash")
    manifest = _outside_home_or_default(args.manifest, config.MANIFEST_PATH, "manifest")
    if args.trash and not args.root:
        sys.exit("--trash is for testing and needs --root too.")

    if args.list_runs:
        data = Manifest(manifest).load()
        runs: Dict[str, List] = {}
        for m in data["moves"]:
            runs.setdefault(m["run_id"], []).append(m)
        for rid, ms in runs.items():
            print("%s  %s  %d items  %s" % (rid, ms[0]["timestamp"], len(ms),
                                           report.human_size(sum(m["size_bytes"] for m in ms))))
        if not runs:
            print("No moves recorded.")
        return 0

    result, flagged, held, policy, now = scanner.run_scan(args)
    mover = Mover(policy, trash=trash, manifest_path=manifest)

    if args.restore:
        out = mover.restore(args.restore, apply=False)
        for r in out["results"]:
            print("  %-14s %s %s" % (r["status"], report.tilde(r["path"]), r["reason"]))
        if not args.apply or not any(r["status"] == "would_restore" for r in out["results"]):
            print("\nDry run. Nothing moved." if not args.apply else "\nNothing to restore.")
            return 0
        if not args.yes and input("\nType 'restore' to put these back: ").strip() != "restore":
            print("Cancelled.")
            return 1
        out = mover.restore(args.restore, apply=True)
        for r in out["results"]:
            print("  %-14s %s %s" % (r["status"], report.tilde(r["path"]), r["reason"]))
        return 0

    plan = mover.run([n.path for n in flagged], apply=False)
    for r in plan["results"]:
        line = "  %-10s %10s  %s" % (r["status"], report.human_size(r["size_bytes"]),
                                     report.tilde(r["path"]))
        print(line + ("  (%s)" % r["reason"] if r["reason"] else ""))
    print("\n%d items, %s would go to the Trash." % (plan["count"],
                                                     report.human_size(plan["size_bytes"])))
    if not args.apply:
        print("Dry run. Nothing moved. Use --apply to move.")
        return 0
    if plan["count"] == 0:
        return 0
    if not args.yes and input("Type 'move' to send these to the Trash: ").strip() != "move":
        print("Cancelled. Nothing moved.")
        return 1
    to_move = [r["path"] for r in plan["results"] if r["status"] == "would_move"]
    out = mover.run(to_move, apply=True, run_id=plan["run_id"])
    for r in out["results"]:
        print("  %-10s %s %s" % (r["status"], report.tilde(r["path"]), r["reason"]))
    print("\nRun %s: moved %d items, %s. Logged to %s."
          % (out["run_id"], sum(1 for r in out["results"] if r["status"] == "moved"),
             report.human_size(sum(r["size_bytes"] for r in out["results"]
                                   if r["status"] == "moved")), manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
