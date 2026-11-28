"""Diskkeeper configuration.

Everything Diskkeeper is allowed to look at, and everything it must leave
alone, is defined here. Do not widen ALLOWED_ROOTS or shrink PROTECTED_PATHS /
the sensitive-name lists unless the owner asks explicitly.
"""
from __future__ import annotations

from pathlib import Path


def _p(s: str) -> Path:
    """Expand ~ explicitly and return an absolute Path (symlinks not resolved)."""
    return Path(s).expanduser().absolute()


HOME = _p("~")
TRASH = _p("~/.Trash")

# Diskkeeper's own state (move log, settings). Kept outside the code so the
# engine can live inside Diskkeeper.app and be replaced on update.
DATA_DIR = _p("~/Library/Application Support/Diskkeeper")
MANIFEST_PATH = DATA_DIR / "manifest.json"

# --------------------------------------------------------------------------
# Scan roots: an explicit allowlist. Only items *inside* these are candidates.
# --------------------------------------------------------------------------
ALLOWED_ROOTS = [
    _p("~/Library/Caches"),
    _p("~/Downloads"),
    # Added by the owner 2026-11-28: tool caches that are re-downloaded on demand.
    _p("~/.cache"),
    _p("~/.m2/repository"),
    _p("~/.npm"),
    _p("~/Library/Developer/CoreSimulator/Caches"),
]

# --------------------------------------------------------------------------
# Protected locations: never scanned, never moved, even inside an allowed
# root. Anything that *contains* one of these is also never moved.
# The home folder itself and every direct child of it are protected by rule
# in rules.py (is_home_or_top_level), independent of this list.
# --------------------------------------------------------------------------
PROTECTED_PATHS = [
    _p("~/Pictures"),                          # Photos library
    _p("~/Library/Messages"),
    _p("~/Library/Keychains"),
    _p("~/Library/Mail"),
    _p("~/Library/Mobile Documents"),          # iCloud Drive
    _p("~/Library/CloudStorage"),              # Dropbox / Google Drive / OneDrive
    _p("~/Library/Photos"),
    _p("~/Library/Application Support/Claude"),
    _p("~/Documents"),
    _p("~/Desktop"),
    _p("~/.Trash"),
    _p("~/.ssh"),
    _p("~/.gnupg"),
    # Code folders
    _p("~/Personal_Projects"),
    _p("~/Developer"),
    _p("~/Projects"),
    _p("~/Code"),
    _p("~/code"),
    _p("~/src"),
    _p("~/repos"),
    _p("~/git"),
    _p("~/GitHub"),
    # Diskkeeper's own folders
    Path(__file__).resolve().parent,
    DATA_DIR,
]

# Any folder containing one of these is treated as a code folder: skipped
# entirely and never moved (nor is anything that contains it).
CODE_MARKERS = (".git",)

# The Claude app sandbox. Never read, list, measure, or move. If a scan root
# would contain it, Diskkeeper only notes that it exists.
CLAUDE_SANDBOX_PATH = _p("~/Library/Application Support/Claude/vm_bundles")

# --------------------------------------------------------------------------
# Sensitive names: if a file or folder name matches, it is skipped entirely
# (not listed, not measured, name never shown; only counted). Any folder that
# contains a sensitive-named item is never moved as a whole either.
#
# Names are split into lowercase words ("MyPassport_2023.pdf" ->
# my, passport, 2023, pdf). A name matches if any word equals an entry in
# SENSITIVE_WORDS or starts with an entry in SENSITIVE_PREFIXES.
# --------------------------------------------------------------------------
SENSITIVE_WORDS = frozenset({
    "idcard", "ssn", "sin", "nin",
    "w4", "w9", "i9", "p60",
    "visa", "will",
})

# Short, ambiguous words that also show up all over app caches ("css.id",
# "IdIndex", "_userId_"). These only count for folders and for files with a
# document/image extension (DOC_EXTENSIONS). Owner approved 2026-11-27.
SENSITIVE_WORDS_DOC_ONLY = frozenset({
    "id", "ids", "dl", "w2", "1040", "1099",
})

DOC_EXTENSIONS = frozenset({
    "pdf", "jpg", "jpeg", "png", "heic", "heif", "tif", "tiff", "gif", "bmp",
    "webp", "doc", "docx", "pages", "rtf", "txt", "odt", "xls", "xlsx",
    "numbers", "csv", "key", "ppt", "pptx", "zip",
})

SENSITIVE_PREFIXES = (
    "passport", "license", "licence", "ssn", "socialsecurity",
    "tax", "bank", "statement", "visa", "birth", "medical",
    "identity", "identification", "driverslicen", "drivinglicen",
    "payslip", "paystub", "salary", "insurance", "mortgage",
    "diploma", "transcript", "immigration", "greencard", "citizenship",
    "residencepermit", "prescription", "password", "passwd",
)

# Multi-word phrases, matched against the name with all separators removed
# ("Social_Security card" -> "socialsecuritycard").
SENSITIVE_PHRASES = (
    "socialsecurity", "birthcertificate", "driverslicense", "driverlicense",
    "drivinglicence", "drivinglicense", "greencard", "residencepermit",
    "idcard", "taxreturn", "bankstatement",
)

# Standard software license files (e.g. inside package caches) are not
# personal documents. These exact names (case-insensitive) are exempt from
# the "license"/"licence" match only.
SOFTWARE_LICENSE_FILENAMES = frozenset({
    "license", "license.txt", "license.md", "license.rst",
    "licence", "licence.txt", "licence.md",
    "license-mit", "license.mit", "license-apache", "license.apache",
    "licenses",
})

# --------------------------------------------------------------------------
# Thresholds
# --------------------------------------------------------------------------
MIN_SIZE_MB = 200          # heavy: at or above this size
INACTIVE_DAYS = 180        # inactive: last used longer ago than this
RECENT_HOURS = 24          # never touch anything modified this recently

# How many levels below a scan root to look for candidates. Depth 1 is a
# direct child of the root. If a folder can't be moved as a whole (it's
# active, or contains something protected/sensitive), its children are
# considered instead, down to this depth.
MAX_CANDIDATE_DEPTH = 3

# Safety stop for pathological nesting.
MAX_WALK_DEPTH = 200
