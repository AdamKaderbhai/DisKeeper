"""Builds Diskkeeper's summary: totals, top items, age buckets, skipped counts.

`build()` returns plain JSON-friendly data (used by the UI bridge);
`format_text()` turns it into the terminal summary.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Dict, List, Optional

import config
import rules

AGE_BUCKETS = [  # (label, min_days inclusive, max_days exclusive)
    ("6-12 months", 0, 365),
    ("1-2 years", 365, 730),
    ("2+ years", 730, float("inf")),
]


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f TB" % n


def tilde(path) -> str:
    s = str(path)
    home = str(config.HOME)
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def item_dict(node, now: float) -> Dict:
    return {
        "path": str(node.path),
        "display_path": tilde(node.path),
        "name": node.path.name,
        "kind": node.kind,
        "size_bytes": node.size,
        "size": human_size(node.size),
        "file_count": node.file_count,
        "last_used": _iso(node.last_used),
        "last_used_source": node.last_used_source,
        "age_days": int(rules.age_days(node.last_used, now)),
    }


def build(result, flagged: List, held: List, policy: rules.Policy, now: float,
          top: Optional[int] = None) -> Dict:
    items = [item_dict(n, now) for n in flagged]
    buckets = []
    for label, lo, hi in AGE_BUCKETS:
        sel = [i for i in items if lo <= i["age_days"] < hi]
        buckets.append({"label": label, "count": len(sel),
                        "size_bytes": sum(i["size_bytes"] for i in sel),
                        "size": human_size(sum(i["size_bytes"] for i in sel))})
    total = sum(i["size_bytes"] for i in items)
    held_size = sum(n.size for n, _ in held)
    s = result.skipped
    return {
        "generated_at": _iso(now),
        "rules": {"min_size_mb": policy.min_size_mb, "inactive_days": policy.inactive_days,
                  "recent_hours": policy.recent_hours},
        "roots": [{"path": str(r.path), "display_path": tilde(r.path), "size_bytes": r.size,
                   "size": human_size(r.size), "file_count": r.file_count}
                  for r in result.roots],
        "missing_roots": [tilde(r) for r in result.missing_roots],
        "refused_roots": [{"path": tilde(r), "reason": why} for r, why in result.refused_roots],
        "flagged_count": len(items),
        "flagged_size_bytes": total,
        "flagged_size": human_size(total),
        "items": items if top is None else items[:top],
        "age_buckets": buckets,
        # Held-back items are counted only: their contents may include
        # sensitive names, so nothing about them is listed.
        "held_back_count": len(held),
        "held_back_size": human_size(held_size),
        "skipped": {"sensitive": s.sensitive, "protected": s.protected, "code": s.code,
                    "unreadable": s.unreadable, "vanished": s.missing,
                    "other_disk": s.other_disk},
        "claude_sandbox": ({"in_scope": True, "exists": result.claude_sandbox_exists}
                           if result.claude_sandbox_in_scope else {"in_scope": False}),
        "scan_seconds": round(result.duration_s, 1),
    }


def format_text(summary: Dict, top: int = 20) -> str:
    out = []
    r = summary["rules"]
    out.append("Diskkeeper scan (read-only, nothing moved)")
    out.append("Rules: at least %g MB, unused for more than %g days\n"
               % (r["min_size_mb"], r["inactive_days"]))
    for root in summary["roots"]:
        out.append("  scanned %-40s %10s  %d files"
                   % (root["display_path"], root["size"], root["file_count"]))
    for m in summary["missing_roots"]:
        out.append("  missing %s" % m)
    for ref in summary["refused_roots"]:
        out.append("  refused %s (%s)" % (ref["path"], ref["reason"]))

    out.append("\nFlagged: %d items, %s reclaimable"
               % (summary["flagged_count"], summary["flagged_size"]))
    for i in summary["items"][:top]:
        out.append("  %10s  %5d days  %-5s %s"
                   % (i["size"], i["age_days"], i["kind"], i["display_path"]))
    if summary["flagged_count"] > top:
        out.append("  ... and %d more" % (summary["flagged_count"] - top))
    if summary["flagged_count"]:
        out.append("  by age: " + ", ".join("%s %d (%s)" % (b["label"], b["count"], b["size"])
                                            for b in summary["age_buckets"]))

    if summary["held_back_count"]:
        out.append("\nHeld back (large and old, but contain something that must not move): "
                   "%d, %s" % (summary["held_back_count"], summary["held_back_size"]))

    s = summary["skipped"]
    out.append("\nSkipped: %d sensitive-named, %d protected, %d code folders, %d unreadable, "
               "%d vanished, %d on other disks"
               % (s["sensitive"], s["protected"], s["code"], s["unreadable"],
                  s["vanished"], s["other_disk"]))
    sb = summary["claude_sandbox"]
    if sb["in_scope"]:
        out.append("Claude sandbox: %s (not scanned, not measured)"
                   % ("present" if sb["exists"] else "not present"))
    out.append("Scan took %.1fs." % summary["scan_seconds"])
    return "\n".join(out)
