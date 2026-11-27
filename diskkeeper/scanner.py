"""Read-only scanner for Diskkeeper.

Walks the allowed roots and returns plain data about sizes and dates.
Metadata only: os.scandir / stat, file names, and Spotlight's last-used date
for .app bundles. It never opens a file, never follows symlinks, and never
descends into protected locations, code folders, or sensitive-named items.

Run directly for a read-only summary:
    python scanner.py
"""
from __future__ import annotations

import argparse
import os
import stat as statmod
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence, Set, Tuple

import config
import rules


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
@dataclass
class Node:
    """One file, folder, app bundle, or symlink, with aggregated metadata.

    For folders, size / newest_* / blockers cover everything inside.
    `blockers` are reasons the item must not be moved as a whole.
    `children` is only filled down to the candidate depth.
    """
    path: Path
    kind: str                      # "file" | "dir" | "app" | "link"
    depth: int
    size: int = 0                  # bytes on disk
    newest_mtime: float = 0.0
    newest_atime: float = 0.0
    spotlight_last_used: Optional[float] = None
    file_count: int = 0
    blockers: Set[str] = field(default_factory=set)
    children: List["Node"] = field(default_factory=list)

    @property
    def last_used(self) -> float:
        return rules.pick_last_used(self.newest_mtime, self.newest_atime,
                                    self.spotlight_last_used)

    @property
    def last_used_source(self) -> str:
        if self.spotlight_last_used is not None and \
                self.spotlight_last_used >= max(self.newest_mtime, self.newest_atime):
            return "spotlight"
        return "mtime" if self.newest_mtime >= self.newest_atime else "atime"


@dataclass
class SkipCounts:
    sensitive: int = 0
    protected: int = 0
    code: int = 0
    unreadable: int = 0
    missing: int = 0
    other_disk: int = 0


@dataclass
class ScanResult:
    roots: List[Node]
    skipped: SkipCounts
    missing_roots: List[Path]
    refused_roots: List[Tuple[Path, str]]
    claude_sandbox_in_scope: bool
    claude_sandbox_exists: bool
    started_at: float
    duration_s: float


def is_sensitive(name: str, is_dir: bool) -> bool:
    """Sensitive-name check using the lists in config.py."""
    return rules.is_sensitive_name(
        name,
        config.SENSITIVE_WORDS,
        config.SENSITIVE_PREFIXES,
        config.SENSITIVE_PHRASES,
        config.SOFTWARE_LICENSE_FILENAMES,
        config.SENSITIVE_WORDS_DOC_ONLY,
        config.DOC_EXTENSIONS,
        is_dir,
    )


# ---------------------------------------------------------------------------
# macOS helpers (metadata only)
# ---------------------------------------------------------------------------
def spotlight_last_used(path: str) -> Optional[float]:
    """kMDItemLastUsedDate via mdls, as a Unix timestamp, or None."""
    try:
        out = subprocess.run(
            ["mdls", "-name", "kMDItemLastUsedDate", "-raw", path],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not out or out == "(null)":
        return None
    try:
        return datetime.strptime(out, "%Y-%m-%d %H:%M:%S %z").timestamp()
    except ValueError:
        return None


def running_app_paths() -> Set[str]:
    """Paths of .app bundles that currently have a running process."""
    try:
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    apps: Set[str] = set()
    for line in out.splitlines():
        line = line.strip()
        idx = line.find(".app/")
        if idx != -1:
            apps.add(line[: idx + 4])
        elif line.endswith(".app"):
            apps.add(line)
    return apps


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------
class Scanner:
    def __init__(
        self,
        roots: Sequence[Path] = None,
        protected: Sequence[Path] = None,
        home: Path = None,
        sandbox: Path = None,
        code_markers: Sequence[str] = None,
        max_candidate_depth: int = None,
        max_walk_depth: int = None,
        running_apps: Optional[Iterable[str]] = None,
        spotlight: Callable[[str], Optional[float]] = spotlight_last_used,
    ):
        self.roots = [Path(r) for r in (roots if roots is not None else config.ALLOWED_ROOTS)]
        self.protected = [Path(p) for p in (protected if protected is not None else config.PROTECTED_PATHS)]
        self.home = Path(home) if home is not None else config.HOME
        self.sandbox = Path(sandbox) if sandbox is not None else config.CLAUDE_SANDBOX_PATH
        self.code_markers = tuple(code_markers if code_markers is not None else config.CODE_MARKERS)
        self.max_candidate_depth = (max_candidate_depth if max_candidate_depth is not None
                                    else config.MAX_CANDIDATE_DEPTH)
        self.max_walk_depth = max_walk_depth if max_walk_depth is not None else config.MAX_WALK_DEPTH
        self.spotlight = spotlight

        self._protected_set = {str(p) for p in self.protected} | {str(self.sandbox), str(self.home)}
        self._sandbox_str = str(self.sandbox)
        apps = running_apps if running_apps is not None else running_app_paths()
        # Only running apps inside a scan root matter.
        self._running = [a for a in apps
                         if any(rules.is_within(Path(a), r) for r in self.roots)]
        self.skipped = SkipCounts()
        self._seen_inodes: Set[Tuple[int, int]] = set()

    # -- name check -------------------------------------------------------
    @staticmethod
    def _is_sensitive(name: str, is_dir: bool) -> bool:
        return is_sensitive(name, is_dir)

    def _disk_bytes(self, st: os.stat_result) -> int:
        if st.st_nlink > 1 and not statmod.S_ISDIR(st.st_mode):
            key = (st.st_dev, st.st_ino)
            if key in self._seen_inodes:
                return 0
            self._seen_inodes.add(key)
        return getattr(st, "st_blocks", 0) * 512 or st.st_size

    def _contains_running_app(self, path: str) -> bool:
        prefix = path + os.sep
        return any(a == path or a.startswith(prefix) for a in self._running)

    def _is_code_folder(self, path: str) -> bool:
        return any(os.path.lexists(os.path.join(path, m)) for m in self.code_markers)

    # -- walking ----------------------------------------------------------
    def _scan_dir(self, path: str, depth: int, dev: int, st: os.stat_result) -> Node:
        kind = "app" if path.endswith(".app") else "dir"
        node = Node(Path(path), kind, depth, size=self._disk_bytes(st),
                    newest_mtime=st.st_mtime, newest_atime=st.st_atime)
        if self._running and self._contains_running_app(path):
            node.blockers.add("in_use")
        if depth > self.max_walk_depth:
            node.blockers.add("too_deep")
            return node

        keep_children = kind == "dir" and depth < self.max_candidate_depth
        try:
            it = os.scandir(path)
        except FileNotFoundError:
            self.skipped.missing += 1
            node.blockers.add("unreadable")
            return node
        except OSError:
            self.skipped.unreadable += 1
            node.blockers.add("unreadable")
            return node

        with it:
            for entry in it:
                child = self._scan_entry(entry, depth + 1, dev, node)
                if child is None:
                    continue
                node.size += child.size
                node.file_count += child.file_count
                if child.newest_mtime > node.newest_mtime:
                    node.newest_mtime = child.newest_mtime
                if child.newest_atime > node.newest_atime:
                    node.newest_atime = child.newest_atime
                node.blockers |= child.blockers
                if keep_children:
                    node.children.append(child)

        if kind == "app" and depth <= self.max_candidate_depth:
            node.spotlight_last_used = self.spotlight(path)
        return node

    def _scan_entry(self, entry: os.DirEntry, depth: int, dev: int, parent: Node) -> Optional[Node]:
        path, name = entry.path, entry.name
        try:
            entry_is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            entry_is_dir = True  # unknown: use the stricter folder rule

        if self._is_sensitive(name, entry_is_dir):
            self.skipped.sensitive += 1
            parent.blockers.add("sensitive")
            return None
        if path == self._sandbox_str:
            parent.blockers.add("sandbox")
            return None
        if path in self._protected_set:
            self.skipped.protected += 1
            parent.blockers.add("protected")
            return None

        try:
            st = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            self.skipped.missing += 1
            return None
        except OSError:
            self.skipped.unreadable += 1
            parent.blockers.add("unreadable")
            return None

        mode = st.st_mode
        if statmod.S_ISLNK(mode):
            return Node(Path(path), "link", depth, size=self._disk_bytes(st),
                        newest_mtime=st.st_mtime, newest_atime=st.st_atime, file_count=1)
        if statmod.S_ISDIR(mode):
            if st.st_dev != dev:
                self.skipped.other_disk += 1
                parent.blockers.add("mount")
                return None
            if self._is_code_folder(path):
                self.skipped.code += 1
                parent.blockers.add("code")
                return None
            return self._scan_dir(path, depth, dev, st)
        return Node(Path(path), "file", depth, size=self._disk_bytes(st),
                    newest_mtime=st.st_mtime, newest_atime=st.st_atime, file_count=1)

    # -- entry point ------------------------------------------------------
    def _root_refusal(self, root: Path) -> Optional[str]:
        if root == self.home:
            return "is the home folder"
        for prot in self.protected:
            if rules.is_within(root, prot):
                return "is inside a protected location"
        if rules.is_within(root, self.sandbox):
            return "is inside the Claude sandbox"
        return None

    def scan(self) -> ScanResult:
        started = time.time()
        self.skipped = SkipCounts()
        self._seen_inodes = set()
        root_nodes: List[Node] = []
        missing: List[Path] = []
        refused: List[Tuple[Path, str]] = []

        for root in self.roots:
            why = self._root_refusal(root)
            if why:
                refused.append((root, why))
                continue
            try:
                st = os.lstat(root)
            except FileNotFoundError:
                missing.append(root)
                continue
            except OSError:
                refused.append((root, "is unreadable"))
                continue
            if statmod.S_ISLNK(st.st_mode) or not statmod.S_ISDIR(st.st_mode):
                refused.append((root, "is not a real folder"))
                continue
            try:
                os.scandir(root).close()
            except OSError:
                refused.append((root, "can't be read (macOS privacy settings?)"))
                continue
            root_nodes.append(self._scan_dir(str(root), 0, st.st_dev, st))

        in_scope = any(rules.is_within(self.sandbox, r) for r in self.roots)
        # Existence only (a single lstat). Never listed, measured, or opened.
        exists = os.path.lexists(self.sandbox) if in_scope else False

        return ScanResult(
            roots=root_nodes,
            skipped=self.skipped,
            missing_roots=missing,
            refused_roots=refused,
            claude_sandbox_in_scope=in_scope,
            claude_sandbox_exists=exists,
            started_at=started,
            duration_s=time.time() - started,
        )

    def scan_item(self, path: Path) -> Optional[Node]:
        """Fresh metadata for a single item (used by the mover to re-check
        right before moving). Returns None if it vanished, or if the item or
        any folder between it and its scan root is sensitive, protected, or
        a code folder. Children are not kept."""
        self.skipped = SkipCounts()
        self._seen_inodes = set()
        path = Path(path)
        p = str(path)

        root = next((r for r in self.roots if path != r and rules.is_within(path, r)), None)
        if root is None:
            return None
        # Every folder between the root and the item must pass the name checks.
        cur = path.parent
        while cur != root:
            if self._is_sensitive(cur.name, True) or str(cur) in self._protected_set \
                    or self._is_code_folder(str(cur)):
                return None
            cur = cur.parent

        try:
            st = os.lstat(p)
        except OSError:
            return None
        is_dir = statmod.S_ISDIR(st.st_mode)
        if self._is_sensitive(path.name, is_dir) or p in self._protected_set \
                or p == self._sandbox_str:
            return None
        if statmod.S_ISLNK(st.st_mode) or not is_dir:
            kind = "link" if statmod.S_ISLNK(st.st_mode) else "file"
            node = Node(path, kind, self.max_candidate_depth, size=self._disk_bytes(st),
                        newest_mtime=st.st_mtime, newest_atime=st.st_atime, file_count=1)
            return node
        if self._is_code_folder(p):
            return None
        return self._scan_dir(p, self.max_candidate_depth, st.st_dev, st)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def validate_cli_roots(paths: List[str]) -> List[Path]:
    """--root replaces the allowlist for testing. Only folders outside the
    home folder (e.g. /tmp) or inside an existing allowed root are accepted."""
    out = []
    for raw in paths:
        p = Path(raw).expanduser().absolute()
        inside_home = rules.is_within(p, config.HOME)
        inside_allowed = any(rules.is_within(p, r) for r in config.ALLOWED_ROOTS)
        if inside_home and not inside_allowed:
            sys.exit("Refusing --root %s: inside your home folder but not inside "
                     "an allowed root in config.py." % raw)
        out.append(p)
    return out


def add_scan_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--root", action="append", help="scan this folder instead "
                    "(testing; must be outside home or inside an allowed root)")
    ap.add_argument("--min-size-mb", type=float, default=config.MIN_SIZE_MB)
    ap.add_argument("--inactive-days", type=float, default=config.INACTIVE_DAYS)


def run_scan(args) -> Tuple[ScanResult, List[Node], list, rules.Policy, float]:
    """Scan + decide, from parsed CLI args. Shared by scanner/mover/app."""
    roots = validate_cli_roots(args.root) if args.root else list(config.ALLOWED_ROOTS)
    result = Scanner(roots=roots).scan()
    policy = rules.Policy(
        home=config.HOME, roots=tuple(roots), protected=tuple(config.PROTECTED_PATHS),
        sandbox=config.CLAUDE_SANDBOX_PATH, min_size_mb=args.min_size_mb,
        inactive_days=args.inactive_days, recent_hours=config.RECENT_HOURS,
    )
    now = time.time()
    flagged = rules.select_candidates(result.roots, policy, now)
    held = rules.held_back(result.roots, policy, now)
    return result, flagged, held, policy, now


def main(argv: Optional[List[str]] = None) -> int:
    import report

    ap = argparse.ArgumentParser(description="Diskkeeper read-only scan.")
    add_scan_args(ap)
    ap.add_argument("--top", type=int, default=20, help="how many flagged items to list")
    args = ap.parse_args(argv)
    result, flagged, held, policy, now = run_scan(args)
    print(report.format_text(report.build(result, flagged, held, policy, now), top=args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
