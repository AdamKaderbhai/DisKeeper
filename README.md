# Diskkeeper

A small Mac app that finds large folders and files you haven't touched in a long time, moves them to the Trash, and shows you a report so you can review everything before the Trash is emptied.

Diskkeeper never deletes anything. Every move is logged, so anything can be put back.

## What it does

- **Scans** the folders you allow: `~/Library/Caches`, `~/Downloads`, and the tool caches `~/.cache`, `~/.m2/repository`, `~/.npm`, and `~/Library/Developer/CoreSimulator/Caches`.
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

Diskkeeper scans on its own once a week, Mondays at 2:00 AM by default, and sends a notification with the total, for example "935 MB could be freed (2 items)". It never moves anything; you still review and move in the window. If there's nothing to report, it stays quiet.

- If nobody has used the keyboard or mouse for 10 minutes, it scans quietly.
- If you're using the Mac, it asks first: **Scan now** or **In an hour**. "In an hour" checks again an hour later, and scans quietly if you've stepped away by then. Not answering the prompt counts as "In an hour".
- A sleeping Mac isn't woken up for this. If it's asleep at 2 AM, the check happens when it wakes, so you'll usually get the prompt then.

This is on by default: the first time you open the window, it sets itself up. Use the **Weekly scan** card in the window to turn it off or pick another day and time. If you turn it off, it stays off. **Scan again** at the top still scans right away whenever you want.

Behind the scenes, macOS's scheduler (launchd) runs `weekly.py scheduled` in the background, so the window doesn't need to be open. The output goes to `~/Library/Logs/Diskkeeper/weekly.log`.

macOS may not let a background job read `~/Downloads`. If the card says the last run couldn't read a folder, open **System Settings > Privacy & Security > Full Disk Access** and add the Python shown by `python weekly.py status`.

From the terminal, if you prefer:

```
python weekly.py status
python weekly.py run                            # scan and notify now
python weekly.py scheduled                      # try the idle check / prompt
python weekly.py install --weekday 3 --hour 18  # 0 = Sunday ... 6 = Saturday
python weekly.py off                            # pause (remembered)
python weekly.py uninstall                      # remove; the job file goes to the Trash
```

## Files

- `manifest.json`: log of every move. Keep this file if you want to restore anything later.
- `config.py`: your allowlist and thresholds.

## Limits

- It can't see inside apps' private data beyond file names and sizes.
- macOS often doesn't update the "last opened" date for files, so for regular files it uses the modified date. Apps use Spotlight's last-opened date.
- It won't move anything that's currently open, a running app, or changed in the last 24 hours.
- It won't move a folder that contains anything sensitive, protected, or a code project (a `.git` folder). It looks inside instead and may flag the safe parts.
- It only moves items on the same disk as the Trash, so a move is always a rename and never a copy-and-delete.
