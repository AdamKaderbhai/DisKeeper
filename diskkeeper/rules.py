"""Decision logic for Diskkeeper.

Pure functions only: nothing here touches the disk. The scanner produces
plain data (scanner.Node), these functions decide what is flagged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

SECONDS_PER_DAY = 86400
MB = 1024 * 1024

# Split points: any non-alphanumeric run, lower->Upper camelCase boundaries,
# and (for a second, finer pass) letter<->digit boundaries.
_NON_ALNUM = re.compile(r"[^0-9A-Za-z]+")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_LETTER_DIGIT = re.compile(r"(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])")


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------
def name_words(name: str) -> List[str]:
    """Split a file name into lowercase words.

    "MyPassport_2023.pdf" -> ["my", "passport", "2023", "pdf",
                              "my", "passport", "2023", "pdf"]
    "ID123" -> ["id123", "id", "123"]
    The list contains both the coarse words and their letter/digit pieces.
    """
    coarse: List[str] = []
    for chunk in _NON_ALNUM.split(name):
        if chunk:
            coarse.extend(p for p in _CAMEL.split(chunk) if p)
    words = [w.lower() for w in coarse]
    fine: List[str] = []
    for w in words:
        parts = [p for p in _LETTER_DIGIT.split(w) if p]
        if len(parts) > 1:
            fine.extend(parts)
    return words + fine


def is_sensitive_name(
    name: str,
    words: Iterable[str],
    prefixes: Sequence[str],
    phrases: Sequence[str] = (),
    license_exempt: Iterable[str] = (),
    doc_only_words: Iterable[str] = (),
    doc_extensions: Iterable[str] = (),
    is_dir: bool = False,
) -> bool:
    """True if a file/folder name looks like a confidential document.

    `doc_only_words` match only for folders, or for files whose extension is
    in `doc_extensions` (so "passport id.jpg" matches but "css.id" doesn't).
    """
    lowered = name.lower()
    exempt_license = lowered in set(license_exempt)
    word_set = set(words)
    doc_only = set(doc_only_words)
    ext = lowered.rsplit(".", 1)[1] if "." in lowered.strip(".") else ""
    # Folders count unless dotted like app/index names ("sih.css.id").
    doc_like = (is_dir and "." not in name) or (not is_dir and ext in set(doc_extensions))
    tokens = name_words(name)
    for tok in tokens:
        if tok in word_set:
            return True
        if doc_like and tok in doc_only:
            return True
        for pre in prefixes:
            if tok.startswith(pre):
                if exempt_license and pre in ("license", "licence"):
                    continue
                return True
    if phrases:
        joined = "".join(_NON_ALNUM.split(lowered))
        for ph in phrases:
            if ph in joined:
                return True
    return False


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
def is_within(path: Path, ancestor: Path) -> bool:
    """True if path == ancestor or path is inside ancestor (lexical check)."""
    try:
        path.relative_to(ancestor)
        return True
    except ValueError:
        return False


def is_home_or_top_level(path: Path, home: Path) -> bool:
    """The home folder itself, or anything directly inside it."""
    return path == home or path.parent == home


def is_protected(path: Path, protected: Iterable[Path]) -> bool:
    """True if path is a protected location, is inside one, or contains one."""
    for prot in protected:
        if is_within(path, prot) or is_within(prot, path):
            return True
    return False


def is_inside_allowed_root(path: Path, roots: Iterable[Path]) -> bool:
    """True only if path is strictly inside one of the roots (not the root)."""
    for root in roots:
        if path != root and is_within(path, root):
            return True
    return False


def touches_claude_sandbox(path: Path, sandbox: Path) -> bool:
    """True if path is the sandbox, inside it, or contains it."""
    return is_within(path, sandbox) or is_within(sandbox, path)


# ---------------------------------------------------------------------------
# Size / age
# ---------------------------------------------------------------------------
def is_heavy(size_bytes: int, min_size_mb: float) -> bool:
    return size_bytes >= min_size_mb * MB


def is_inactive(last_used: float, now: float, inactive_days: float) -> bool:
    return (now - last_used) > inactive_days * SECONDS_PER_DAY


def is_recently_modified(newest_mtime: float, now: float, recent_hours: float) -> bool:
    return (now - newest_mtime) < recent_hours * 3600


def age_days(last_used: float, now: float) -> float:
    return max(0.0, (now - last_used) / SECONDS_PER_DAY)


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Policy:
    """Everything evaluate() needs, so it stays independent of config.py."""
    home: Path
    roots: Sequence[Path]
    protected: Sequence[Path]
    sandbox: Path
    min_size_mb: float
    inactive_days: float
    recent_hours: float

    @classmethod
    def from_config(cls, cfg) -> "Policy":
        return cls(
            home=cfg.HOME,
            roots=tuple(cfg.ALLOWED_ROOTS),
            protected=tuple(cfg.PROTECTED_PATHS),
            sandbox=cfg.CLAUDE_SANDBOX_PATH,
            min_size_mb=cfg.MIN_SIZE_MB,
            inactive_days=cfg.INACTIVE_DAYS,
            recent_hours=cfg.RECENT_HOURS,
        )


@dataclass(frozen=True)
class Decision:
    flag: bool
    reason: str


# Human-readable labels for scanner blockers.
BLOCKER_LABELS = {
    "sensitive": "contains a sensitive-named item",
    "protected": "contains a protected location",
    "code": "contains a code folder",
    "sandbox": "contains the Claude sandbox",
    "in_use": "contains a running app",
    "unreadable": "has unreadable parts",
    "mount": "contains another disk",
    "too_deep": "nested too deeply to measure",
}


def evaluate(node, policy: Policy, now: float) -> Decision:
    """Decide whether one scanned item should be flagged.

    `node` needs: path, size, last_used, newest_mtime, blockers.
    Safety checks run first; any failure means "not flagged".
    """
    path: Path = node.path
    if is_home_or_top_level(path, policy.home):
        return Decision(False, "home or top-level folder")
    if not is_inside_allowed_root(path, policy.roots):
        return Decision(False, "outside allowed roots")
    if is_protected(path, policy.protected):
        return Decision(False, "protected location")
    if touches_claude_sandbox(path, policy.sandbox):
        return Decision(False, "Claude sandbox")
    if node.blockers:
        labels = sorted(BLOCKER_LABELS.get(b, b) for b in node.blockers)
        return Decision(False, "held back: " + ", ".join(labels))
    if is_recently_modified(node.newest_mtime, now, policy.recent_hours):
        return Decision(False, "modified in the last %g hours" % policy.recent_hours)
    if not is_heavy(node.size, policy.min_size_mb):
        return Decision(False, "below size threshold")
    if not is_inactive(node.last_used, now, policy.inactive_days):
        return Decision(False, "used recently")
    return Decision(True, "heavy and inactive")


def select_candidates(nodes, policy: Policy, now: float) -> List:
    """Walk scanned nodes top-down and return the flagged ones.

    A flagged folder is taken whole and not looked into further. A folder
    that isn't flagged has its children considered instead (the scanner only
    supplies children down to the configured candidate depth, and never for
    apps or code folders).
    """
    flagged: List = []
    stack = list(nodes)
    while stack:
        node = stack.pop()
        decision = evaluate(node, policy, now)
        if decision.flag:
            flagged.append(node)
        elif node.children:
            stack.extend(node.children)
    flagged.sort(key=lambda n: n.size, reverse=True)
    return flagged


def held_back(nodes, policy: Policy, now: float) -> List:
    """Heavy + inactive items that were NOT flagged because of a blocker.

    Useful in the report ("these would qualify but contain something we
    must not move"). Only top-most such items are returned.
    """
    out: List = []
    stack = list(nodes)
    while stack:
        node = stack.pop()
        d = evaluate(node, policy, now)
        if d.flag:
            continue
        if (node.blockers and is_heavy(node.size, policy.min_size_mb)
                and is_inactive(node.last_used, now, policy.inactive_days)
                and not node.children):
            out.append((node, d.reason))
        elif node.children:
            stack.extend(node.children)
    return out


def pick_last_used(mtime: float, atime: float, spotlight_last_used: Optional[float]) -> float:
    """Last-used time for an item.

    Spotlight's kMDItemLastUsedDate (apps) when available, otherwise the
    newest of mtime/atime. Always the newest of the available signals, so an
    ambiguous item looks *more* recent, never less.
    """
    candidates = [mtime, atime]
    if spotlight_last_used is not None:
        candidates.append(spotlight_last_used)
    return max(candidates)
