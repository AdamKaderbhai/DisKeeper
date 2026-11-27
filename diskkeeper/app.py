"""Diskkeeper: find large, long-unused files and move them to the Trash.

Backend: scanner.py (read-only metadata), rules.py (decisions), mover.py
(moves to ~/.Trash, logs to manifest.json). Frontend: ui/index.html, shown in
a native window by pywebview, same pattern as Wakeful.

    python app.py              # open the window
    python app.py --dry-run    # print the report in the terminal, no window
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

import config
import mover
import report
import rules
import scanner
import weekly

UI_PATH = Path(__file__).resolve().parent / "ui" / "index.html"


class Api:
    """Methods the frontend calls (window.pywebview.api.*).

    Moving is a two-step handshake: preview_move() re-checks the chosen
    items and returns the exact list plus a one-time token; move() only
    moves what that preview approved, and only with that token.
    """

    def __init__(self, roots: Optional[List[Path]] = None, trash: Optional[Path] = None,
                 manifest_path: Optional[Path] = None, mover_kwargs: Optional[Dict] = None,
                 min_size_mb: Optional[float] = None):
        # Leading underscores keep these hidden from JS.
        self._roots = list(roots) if roots is not None else list(config.ALLOWED_ROOTS)
        self._trash = trash
        self._manifest_path = manifest_path
        self._mover_kwargs = mover_kwargs or {}
        self._min_size_mb = min_size_mb if min_size_mb is not None else config.MIN_SIZE_MB
        self._lock = threading.Lock()
        self._policy = self._make_policy()
        self._flagged: Dict[str, object] = {}     # path -> Node from the last scan
        self._pending: Optional[Dict] = None       # last approved preview
        self._pending_restore: Optional[Dict] = None
        self._startup_error: Optional[str] = None

    # -- helpers ------------------------------------------------------------
    def _make_policy(self) -> rules.Policy:
        return rules.Policy(
            home=config.HOME, roots=tuple(self._roots), protected=tuple(config.PROTECTED_PATHS),
            sandbox=config.CLAUDE_SANDBOX_PATH, min_size_mb=self._min_size_mb,
            inactive_days=config.INACTIVE_DAYS, recent_hours=config.RECENT_HOURS,
        )

    def _mover(self) -> mover.Mover:
        return mover.Mover(self._policy, trash=self._trash, manifest_path=self._manifest_path,
                           **self._mover_kwargs)

    @staticmethod
    def _error(msg: str) -> Dict:
        return {"ok": False, "error": msg}

    # -- scanning -----------------------------------------------------------
    def scan(self) -> Dict:
        with self._lock:
            result = scanner.Scanner(roots=self._roots).scan()
            now = time.time()
            flagged = rules.select_candidates(result.roots, self._policy, now)
            held = rules.held_back(result.roots, self._policy, now)
            self._flagged = {str(n.path): n for n in flagged}
            self._pending = None
            summary = report.build(result, flagged, held, self._policy, now)
            summary["ok"] = True
            return summary

    # -- moving -------------------------------------------------------------
    def preview_move(self, paths) -> Dict:
        """Re-check the chosen items (nothing moves) and return the exact list."""
        with self._lock:
            chosen = [str(p) for p in (paths or [])]
            unknown = [p for p in chosen if p not in self._flagged]
            if unknown:
                return self._error("Some items weren't in the last scan. Scan again.")
            if not chosen:
                return self._error("Nothing selected.")
            try:
                plan = self._mover().run(chosen, apply=False)
            except (ValueError, mover.ManifestError) as e:
                return self._error(str(e))
            approved = [r["path"] for r in plan["results"] if r["status"] == "would_move"]
            token = uuid.uuid4().hex
            self._pending = {"token": token, "paths": approved, "run_id": plan["run_id"]}
            return {"ok": True, "token": token, **self._present(plan)}

    def move(self, token) -> Dict:
        """Move exactly what the last preview approved."""
        with self._lock:
            pending, self._pending = self._pending, None  # one use only
            if not pending or token != pending["token"]:
                return self._error("This confirmation expired. Review the list again.")
            if not pending["paths"]:
                return self._error("Nothing to move.")
            try:
                out = self._mover().run(pending["paths"], apply=True, run_id=pending["run_id"])
            except (ValueError, mover.ManifestError) as e:
                return self._error(str(e))
            for r in out["results"]:
                if r["status"] == "moved":
                    self._flagged.pop(r["path"], None)
            return {"ok": True, **self._present(out)}

    @staticmethod
    def _present(out: Dict) -> Dict:
        rows = []
        for r in out["results"]:
            rows.append({
                "path": r["path"], "display_path": report.tilde(r["path"]),
                "status": r["status"], "reason": r["reason"],
                "size_bytes": r["size_bytes"], "size": report.human_size(r["size_bytes"]),
            })
        ok = [r for r in rows if r["status"] in ("would_move", "moved")]
        total = sum(r["size_bytes"] for r in ok)
        return {"run_id": out["run_id"], "applied": out["applied"], "results": rows,
                "count": len(ok), "size": report.human_size(total), "size_bytes": total}

    # -- history / restore ----------------------------------------------------
    def history(self) -> Dict:
        try:
            data = mover.Manifest(self._manifest_path or config.MANIFEST_PATH).load()
        except mover.ManifestError as e:
            return self._error(str(e))
        restored = {(r["run_id"], r["original_path"]) for r in data["restores"]
                    if r.get("status") == "restored"}
        runs: Dict[str, Dict] = {}
        for m in data["moves"]:
            run = runs.setdefault(m["run_id"], {"run_id": m["run_id"], "timestamp": m["timestamp"],
                                                "count": 0, "size_bytes": 0, "restored": 0})
            if m.get("status") != "moved":
                continue
            run["count"] += 1
            run["size_bytes"] += m["size_bytes"]
            if (m["run_id"], m["original_path"]) in restored:
                run["restored"] += 1
        out = sorted(runs.values(), key=lambda r: r["timestamp"], reverse=True)
        for r in out:
            r["size"] = report.human_size(r["size_bytes"])
        return {"ok": True, "runs": out}

    def preview_restore(self, run_id) -> Dict:
        with self._lock:
            try:
                out = self._mover().restore(str(run_id), apply=False)
            except (ValueError, mover.ManifestError) as e:
                return self._error(str(e))
            token = uuid.uuid4().hex
            self._pending_restore = {"token": token, "run_id": str(run_id)}
            rows = [{"display_path": report.tilde(r["path"]), "status": r["status"],
                     "reason": r["reason"]} for r in out["results"]]
            return {"ok": True, "token": token, "run_id": str(run_id), "results": rows,
                    "count": sum(1 for r in rows if r["status"] == "would_restore")}

    def restore(self, token) -> Dict:
        with self._lock:
            pending, self._pending_restore = self._pending_restore, None
            if not pending or token != pending["token"]:
                return self._error("This confirmation expired. Review the list again.")
            try:
                out = self._mover().restore(pending["run_id"], apply=True)
            except (ValueError, mover.ManifestError) as e:
                return self._error(str(e))
            rows = [{"display_path": report.tilde(r["path"]), "status": r["status"],
                     "reason": r["reason"]} for r in out["results"]]
            return {"ok": True, "results": rows,
                    "count": sum(1 for r in rows if r["status"] == "restored")}

    # -- weekly scan ------------------------------------------------------------
    def get_schedule(self) -> Dict:
        return {"ok": True, **weekly.info(), "startup_error": self._startup_error}

    def set_schedule(self, enabled, weekday=0, hour=10) -> Dict:
        try:
            return {"ok": True, **weekly.set_schedule(bool(enabled), int(weekday), int(hour), 0),
                    "startup_error": None}
        except (weekly.ScheduleError, ValueError, OSError) as e:
            return self._error("Couldn't change the weekly scan: %s" % e)

    def open_trash(self) -> Dict:
        """Show the Trash in Finder so the owner can review it."""
        subprocess.run(["open", str(self._trash or config.TRASH)], check=False)
        return {"ok": True}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Diskkeeper")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the report in the terminal instead of opening the window")
    args = ap.parse_args(argv)

    if args.dry_run:
        return scanner.main([])

    try:
        import webview
    except ImportError:
        sys.exit("pywebview isn't installed. Run: pip install -r requirements.txt\n"
                 "(or use --dry-run for the terminal report)")

    api = Api()
    # Weekly scans are on by default (unless the owner turned them off).
    try:
        weekly.ensure_default()
    except (weekly.ScheduleError, OSError) as e:
        api._startup_error = "Couldn't set up the weekly scan: %s" % e
    webview.create_window("Diskkeeper", str(UI_PATH), js_api=api,
                          width=980, height=820, min_size=(760, 600))
    webview.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
