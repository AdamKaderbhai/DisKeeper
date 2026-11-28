"""JSON bridge between Diskkeeper.app (Swift) and the Python engine.

One command per process: the app runs
    python3 engine.py <command>
with a JSON object on stdin, and reads one JSON object from stdout.
Every reply has "ok": true/false; failures carry "error".

Commands:
    scan                                  read-only scan + report
    preview_move     {"paths": [...]}     re-check items; moves nothing
    move             {"paths": [...]}     move to the Trash (re-checked again)
    history                               past runs from the manifest
    preview_restore  {"run_id": "..."}    what a restore would do
    restore          {"run_id": "..."}    put a run back
    schedule_get / schedule_ensure
    schedule_set     {"enabled": bool, "weekday": 0-6, "hour": 0-23}
    info                                  roots, protected paths, thresholds

The app shows the preview_move list in a confirmation sheet and only sends
`move` after the owner confirms. The mover re-checks every item regardless.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

import config
import mover
import report
import rules
import scanner
import weekly


@dataclass
class Context:
    """Where to scan and move. Tests swap in temp folders."""
    roots: List[Path] = field(default_factory=lambda: list(config.ALLOWED_ROOTS))
    trash: Optional[Path] = None
    manifest_path: Optional[Path] = None
    mover_kwargs: Dict = field(default_factory=dict)
    min_size_mb: float = config.MIN_SIZE_MB

    def policy(self) -> rules.Policy:
        return rules.Policy(
            home=config.HOME, roots=tuple(self.roots), protected=tuple(config.PROTECTED_PATHS),
            sandbox=config.CLAUDE_SANDBOX_PATH, min_size_mb=self.min_size_mb,
            inactive_days=config.INACTIVE_DAYS, recent_hours=config.RECENT_HOURS,
        )

    def mover(self) -> mover.Mover:
        return mover.Mover(self.policy(), trash=self.trash, manifest_path=self.manifest_path,
                           **self.mover_kwargs)

    def manifest(self) -> mover.Manifest:
        return mover.Manifest(self.manifest_path or config.MANIFEST_PATH)


def _rows(results: List[Dict]) -> List[Dict]:
    out = []
    for r in results:
        size = r.get("size_bytes", 0)
        out.append({
            "path": r["path"], "display_path": report.tilde(r["path"]),
            "name": Path(r["path"]).name, "status": r["status"], "reason": r.get("reason", ""),
            "size_bytes": size, "size": report.human_size(size) if size else "",
        })
    return out


def _paths(payload: Dict) -> List[str]:
    paths = payload.get("paths")
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ValueError("Expected a list of paths.")
    return paths


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_scan(ctx: Context, payload: Dict) -> Dict:
    pol = ctx.policy()
    result = scanner.Scanner(roots=ctx.roots).scan()
    now = time.time()
    flagged = rules.select_candidates(result.roots, pol, now)
    held = rules.held_back(result.roots, pol, now)
    summary = report.build(result, flagged, held, pol, now)
    for item, node in zip(summary["items"], flagged):
        item["root"] = next((report.tilde(r) for r in ctx.roots
                             if rules.is_within(node.path, r)), "")
    return summary


def cmd_preview_move(ctx: Context, payload: Dict) -> Dict:
    out = ctx.mover().run(_paths(payload), apply=False)
    rows = _rows(out["results"])
    ok = [r for r in rows if r["status"] == "would_move"]
    total = sum(r["size_bytes"] for r in ok)
    return {"results": rows, "count": len(ok), "size_bytes": total,
            "size": report.human_size(total)}


def cmd_move(ctx: Context, payload: Dict) -> Dict:
    out = ctx.mover().run(_paths(payload), apply=True)
    rows = _rows(out["results"])
    ok = [r for r in rows if r["status"] == "moved"]
    total = sum(r["size_bytes"] for r in ok)
    return {"run_id": out["run_id"], "results": rows, "count": len(ok),
            "size_bytes": total, "size": report.human_size(total)}


def cmd_history(ctx: Context, payload: Dict) -> Dict:
    data = ctx.manifest().load()
    restored = {(r["run_id"], r["original_path"]) for r in data["restores"]
                if r.get("status") == "restored"}
    runs: Dict[str, Dict] = {}
    for m in data["moves"]:
        run = runs.setdefault(m["run_id"], {"run_id": m["run_id"], "timestamp": m["timestamp"],
                                            "count": 0, "size_bytes": 0, "restored": 0,
                                            "items": []})
        if m.get("status") != "moved":
            continue
        back = (m["run_id"], m["original_path"]) in restored
        run["count"] += 1
        run["size_bytes"] += m["size_bytes"]
        run["restored"] += int(back)
        run["items"].append({
            "original_path": m["original_path"], "display_path": report.tilde(m["original_path"]),
            "trash_path": m["trash_path"], "name": Path(m["original_path"]).name,
            "size_bytes": m["size_bytes"], "size": report.human_size(m["size_bytes"]),
            "kind": m.get("kind", ""), "restored": back,
        })
    out = sorted(runs.values(), key=lambda r: r["timestamp"], reverse=True)
    for r in out:
        r["size"] = report.human_size(r["size_bytes"])
    return {"runs": out}


def _restore_rows(results: List[Dict]) -> List[Dict]:
    return [{"path": r["path"], "display_path": report.tilde(r["path"]),
             "name": Path(r["path"]).name, "status": r["status"], "reason": r["reason"],
             "size_bytes": 0, "size": ""} for r in results]


def cmd_preview_restore(ctx: Context, payload: Dict) -> Dict:
    rows = _restore_rows(ctx.mover().restore(str(payload.get("run_id", "")), apply=False)["results"])
    return {"results": rows, "count": sum(1 for r in rows if r["status"] == "would_restore")}


def cmd_restore(ctx: Context, payload: Dict) -> Dict:
    rows = _restore_rows(ctx.mover().restore(str(payload.get("run_id", "")), apply=True)["results"])
    return {"results": rows, "count": sum(1 for r in rows if r["status"] == "restored")}


def cmd_schedule_get(ctx: Context, payload: Dict) -> Dict:
    return weekly.info()


def cmd_schedule_ensure(ctx: Context, payload: Dict) -> Dict:
    return weekly.ensure_default()


def cmd_schedule_set(ctx: Context, payload: Dict) -> Dict:
    return weekly.set_schedule(bool(payload.get("enabled")),
                               int(payload.get("weekday", weekly.DEFAULT_WHEN["weekday"])),
                               int(payload.get("hour", weekly.DEFAULT_WHEN["hour"])), 0)


def cmd_info(ctx: Context, payload: Dict) -> Dict:
    return {
        "roots": [report.tilde(r) for r in ctx.roots],
        "protected": [report.tilde(p) for p in config.PROTECTED_PATHS],
        "min_size_mb": ctx.min_size_mb,
        "inactive_days": config.INACTIVE_DAYS,
        "recent_hours": config.RECENT_HOURS,
        "data_dir": str(config.DATA_DIR),
        "engine_dir": str(Path(__file__).resolve().parent),
        "log": str(weekly.LOG_DIR / "weekly.log"),
    }


COMMANDS: Dict[str, Callable[[Context, Dict], Dict]] = {
    "scan": cmd_scan,
    "preview_move": cmd_preview_move,
    "move": cmd_move,
    "history": cmd_history,
    "preview_restore": cmd_preview_restore,
    "restore": cmd_restore,
    "schedule_get": cmd_schedule_get,
    "schedule_ensure": cmd_schedule_ensure,
    "schedule_set": cmd_schedule_set,
    "info": cmd_info,
}


def handle(command: str, payload: Dict, ctx: Optional[Context] = None) -> Dict:
    fn = COMMANDS.get(command)
    if fn is None:
        return {"ok": False, "error": "Unknown command: %s" % command}
    try:
        out = fn(ctx or Context(), payload or {})
    except (mover.ManifestError, weekly.ScheduleError, ValueError, OSError,
            subprocess.SubprocessError) as e:
        return {"ok": False, "error": str(e)}
    out["ok"] = True
    return out


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(json.dumps({"ok": False, "error": "No command given."}))
        return 2
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        print(json.dumps({"ok": False, "error": "Input wasn't valid JSON."}))
        return 2
    print(json.dumps(handle(argv[0], payload)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
