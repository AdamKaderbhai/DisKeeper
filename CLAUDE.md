# CLAUDE.md: Diskkeeper

Guidance for Claude Code when working on this repo. Read this before changing anything.

## What this project is

Diskkeeper is a small macOS app that finds large, long-unused files in an allowlist of folders, moves them to the Trash (never deletes them), and shows a simple report so the owner can review everything before the Trash is emptied.

It is a Python app with a pywebview front end, the same stack as Wakeful. The core logic is plain code. No AI model runs inside the app.

## Hard safety rules (never break these)

1. **Never delete.** Only `shutil.move` into `~/.Trash`. Never call `os.remove`, `shutil.rmtree`, `rm`, or `unlink` on user data.
2. **Never read file contents.** Use only metadata: `os.scandir`, `os.stat` (size, mtime, atime), and file names. Do not `open()` any user file. Do not parse PDFs, images, documents, or anything inside a file.
3. **Never scan or move names that look confidential.** If a file or folder name matches the sensitive-name list in `config.py` (passport, ID, license, SSN, tax, bank, statement, visa, birth, medical, etc.), skip it entirely. Do not list it, measure it, or show its name. Count skipped items only, as a number.
4. **Never touch protected locations.** These are never scanned or moved, even if they appear inside an allowed root. The list lives in `config.py` as `PROTECTED_PATHS` and includes at least:
   - `~/Pictures` (Photos library)
   - `~/Library/Messages`
   - `~/Library/Keychains`
   - `~/Library/Mail`
   - `~/Library/Mobile Documents` (iCloud Drive)
   - the home folder itself and its top-level personal folders (`Documents`, `Desktop`, `Desktop` project folders, and any code folders)
5. **Never move the home directory or any top-level folder in it.** Only items inside allowed scan roots can be flagged. Scan roots are an explicit allowlist, never the whole home folder.
6. **Never touch the Claude app sandbox.** Do not read, move, list, or otherwise interact with `~/Library/Application Support/Claude/vm_bundles`, and do not start, install, or download anything related to it. The owner has explicitly banned re-downloading it. If it shows up in a scan, do not flag it. Report only that it exists and its size, as informational.
7. **Dry run is the default.** Nothing moves unless the user runs `--apply` or clicks Move in the UI. Even then, the UI must show the exact list first and require a confirm click.
8. **Every move is logged.** Append each move to `manifest.json` with: original path, new Trash path, size in bytes, last-used date, timestamp, and a run id. The manifest is what makes restores possible.
9. **Never move anything that is currently in use.** Skip any `.app` that is running (check with `ps`) and any file open by a process (skip if `lsof` reports it, or simply skip anything modified in the last 24 hours).

## Definition of "inactive" and "heavy"

- **Heavy:** size at or above `min_size_mb` in config (default 200 MB), for files, or folder total size at or above the same threshold.
- **Inactive:** last-used date older than `inactive_days` (default 180).
  - For `.app` bundles: use `mdls -name kMDItemLastUsedDate -raw <path>` (Spotlight metadata, not file content).
  - For other items: use the newest of `st_mtime` and `st_atime`. Note that macOS often does not update `atime`, so `mtime` is usually the reliable one.
- An item must be both heavy and inactive to be flagged.

## Architecture

```
diskkeeper/
  app.py            # pywebview window and JS bridge (Api class), same pattern as Wakeful
  scanner.py        # walks allowed roots, returns metadata only (no file reads)
  rules.py          # heavy/inactive/protected/sensitive checks, pure functions, unit-tested
  mover.py          # moves flagged items to ~/.Trash, writes manifest, dry-run aware
  report.py         # builds the summary: totals, top items, age buckets, skipped counts
  config.py         # allowlist, protected paths, sensitive-name patterns, thresholds
  ui/index.html     # single-file front end: summary cards, sortable table, Move button
  tests/            # rules.py and mover.py must have tests before any move is enabled
  manifest.json     # runtime log of moves (gitignored)
  README.md
```

Keep the scanner, rules, and mover separate. The scanner returns plain data. Rules decide. The mover acts. This keeps the dangerous part (moving) small and testable.

## Coding conventions

- Python 3.11+, standard library first. Use `pywebview` only for the UI.
- Pure functions in `rules.py` so the decision logic can be tested without touching the disk.
- Use `pathlib` for paths. Always expand `~` explicitly.
- Handle `PermissionError` and missing files gracefully. Skip and count them, never crash the scan.
- No file content reads anywhere in the codebase. Add a test that asserts this if practical.
- Keep the UI as one HTML file, matching the Wakeful front end style.

## Workflow for Claude Code

1. Build and test the scanner first. It must work read-only and print a summary.
2. Build `rules.py` with tests before anything else touches files.
3. Build `mover.py` in dry-run mode only. Get the manifest format right before enabling moves.
4. Add the UI last, with the confirm step.
5. Never run `mover.py --apply` against the real home folder during development. Test against a temporary folder under `/tmp` instead.
6. Do not run any command that starts the Claude app, the Claude sandbox, or any download.

## What not to do

- Do not add cloud sync, telemetry, or network calls. Everything stays local.
- Do not add an "empty trash" feature. Emptying the Trash is always the owner's manual action.
- Do not add a feature that deletes the manifest or past logs.
- Do not widen the allowlist or remove protected paths without the owner asking explicitly.
