# Diskkeeper

A small Mac app that finds large folders and files you haven't touched in a long time, moves them to the Trash, and shows you a report so you can review everything before the Trash is emptied.

Diskkeeper never deletes anything. Every move is logged, so anything can be put back.

## What it does

- **Scans** the folders you allow (for example `~/Library/Caches` and `~/Downloads`).
- **Finds** items that are both large and inactive.
- **Moves** them to the Trash after you confirm.
- **Reports** what moved, how much space you got back, and where each item came from.
- **Leaves alone** your photos, messages, keychain, mail, iCloud Drive, your home folder, and anything with a name that looks sensitive, like passport, ID, or tax.

It only reads file names, sizes, and dates. It never opens or reads your files.

## Quick start

Requirements: macOS, Python 3.9 or newer.

```
cd diskkeeper
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Scan without moving anything (the default):

```
python app.py --dry-run
```

Open the window to review the report:

```
python app.py
```

Tick the items you want gone and click **Review & move to Trash…**. Diskkeeper re-checks each one and shows the exact list (and anything it skipped, with the reason). Nothing moves until you click **Move to Trash** in that list.

The same from the terminal:

```
python mover.py            # dry run: what would move
python mover.py --apply    # move, after typing "move"
```

Run the tests with `python -m unittest discover -s tests`.

## Reviewing and restoring

1. After a move, click **Open Trash** (or open the Trash in Finder). The items are there with their original names. If a name was already taken in the Trash, a time is added, like `Codex 14.03.22.dmg`.
2. Each move is recorded in `manifest.json` with the original path, Trash path, size, last-used date, and a run id.
3. To put a whole run back, open **Past moves and restore** in the window and click **Put back…**, or run `python mover.py --list-runs` and then `python mover.py --restore RUN_ID --apply`. It never overwrites something that's already at the original path.

Finder's own **Put Back** command doesn't work for these items, because Finder only remembers where things came from when Finder trashed them itself. Use the restore above, or drag the item back by hand.

Trash items stay there until you empty it. If you turn on Finder's automatic Trash cleanup, macOS removes them after 30 days.

To turn that on: open Finder, go to **Settings > Advanced**, and check **Remove items from the Trash after 30 days**.

## Configuration

Edit `config.py`:

- `ALLOWED_ROOTS`: the only folders Diskkeeper will scan.
- `PROTECTED_PATHS`: folders it will never touch, even inside an allowed root.
- `SENSITIVE_NAME_PATTERNS`: name patterns that cause an item to be skipped entirely.
- `SENSITIVE_WORDS_DOC_ONLY`: short words like "id" that only count for documents, images, and folders (so app cache files like `css.id` aren't caught).
- `MIN_SIZE_MB`: how large an item must be to get flagged. Default: 200.
- `INACTIVE_DAYS`: how long an item must be unused. Default: 180.
- `RECENT_HOURS`: anything modified this recently is never touched. Default: 24.
- `MAX_CANDIDATE_DEPTH`: how far inside a scanned folder to look when a folder can't move as a whole. Default: 3.

## Running it weekly

Planned, not built yet: a `launchd` job that runs the read-only scan once a week and sends a notification with the summary.

## Files

- `manifest.json`: log of every move. Keep this file if you want to restore anything later.
- `config.py`: your allowlist and thresholds.

## Limits

- It can't see inside apps' private data beyond file names and sizes.
- macOS often doesn't update the "last opened" date for files, so for regular files it uses the modified date. Apps use Spotlight's last-opened date.
- It won't move anything that's currently open, a running app, or changed in the last 24 hours.
- It won't move a folder that contains anything sensitive, protected, or a code project (a `.git` folder). It looks inside instead and may flag the safe parts.
- It only moves items on the same disk as the Trash, so a move is always a rename and never a copy-and-delete.
