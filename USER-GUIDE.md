# Local Disk Analyzer — User Guide

> For people who run the ready-made executable. Building from source is covered in [README.md](README.md).

## What it is

A Windows disk-space analyser. Unlike most cleanup tools, it does not just say
“8 GB can be cleaned” — it tells you **which app each folder belongs to**.

Each row is one app: how much it occupies, how much of that is cleanable cache,
what the folder holds, and why some of it must stay. You decide after looking,
instead of pointing a “clean everything” button at a list of `AppData\Local\…` paths.

## Requirements

| | |
| --- | --- |
| OS | Windows 10 / 11, 64-bit |
| Rights | Administrator (needed to walk whole drives and clean cache) |
| Network | Not required — the app is fully offline |
| Install | None. No Python, no runtime |

## Download and unzip

Recommended: `LocalDiskAnalyzer-en-v1.5.0-win64.zip`. After unzipping you get:

```
LocalDiskAnalyzer-en.exe   the application
software_rules.json        built-in rules
software_database.db       recognition data (643 apps/games, 1,573 path rules)
使用说明.txt / USER-GUIDE   this guide
```

Keep these files in the same folder when running. The single `LocalDiskAnalyzer-en.exe`
also works on its own (rules and data are embedded), but keeping them together makes
updating the recognition data easy.

> Not sure what triggered a row? Double-click it — the full path is shown.

## First run

1. Double-click `LocalDiskAnalyzer-en.exe`.
2. Approve the **UAC** prompt (the blue window). Without it, parts of the system are unreadable and the scan is incomplete.
3. If Windows SmartScreen appears (“Windows protected your PC”), choose **More info → Run anyway**. The binary is not code-signed.
4. Some antivirus products flag disk-cleanup tools; allow it if prompted.

## Three steps

### 1. Pick a location

Choose a drive (e.g. `C:\`) from the drop-down, or **Choose folder** to analyse a single directory.

> Scanning one folder shows “N more locations are not counted”. To include an app's
> folders on other drives, enable **Also scan other locations** in Settings.

### 2. Scan

Press **Start scan**. Scanning is read-only: nothing is deleted, moved or modified.
You can stop at any time — partial results are still usable and exportable.

### 3. Read the table

| Column | Meaning |
| --- | --- |
| Software / folder | The app, with its English name; one row per app |
| Total size | Everything the app occupies, cache and protected data included |
| Cleanable | The part that is verified cache — the only part that can be cleaned |
| Details | What the app is, what the folder holds, and why some of it is protected |

Click a header to sort; use the search box for a name, description or path;
filter with **All / Cleanable / Protected / Unidentified**.

## The four safety states

| State | Meaning | Cleanable? |
| --- | --- | --- |
| **Cleanable (cache)** | Verified cache folders | Yes, after you confirm |
| **Protected (read-only)** | Settings, chat history, project files, saves | No — the button stays disabled |
| **Never delete** | System folders, drivers, security software | No |
| **Unknown, protected by default** | Nothing reliable matched | No — left untouched |

**Recognised ≠ allowed to delete.** Knowing a row is WeChat tells you whose data it
is; it does not grant permission to remove it.

## Cleaning cache

1. Select a row → **Clean cache**.
2. The dialog lists **every absolute path and size** that will be removed — the real plan, not an estimate.
3. Choose how:
   - **Move to Recycle Bin (default, recommended)** — restorable;
   - **Delete permanently** — you must pick this and confirm again.
4. What happens:
   - only the **contents** of cache folders are removed; the folders themselves stay;
   - protected paths are skipped even if they live inside a cache folder;
   - a locked file is logged as one failure and does not stop the rest;
   - afterwards the app re-counts every location of that software and refreshes the table.
5. When nothing safe is left, the button disables itself: *“no cache that is safe to clean.”*

> Files moved to the Recycle Bin still occupy disk space until you empty it.
> The tool never empties the Recycle Bin for you.

## Uninstalling an app

Select a row → **Uninstall…**. This runs the app's **own uninstaller**, exactly as
Control Panel would. The tool never deletes an installation folder itself.

## Exporting a report

**Export report** writes a single HTML file you can open offline or send to someone.
It uses the same data as the window, so the numbers always agree.

## FAQ

**A row says “Unknown, protected by default” — can I clean it?**
Not directly. Select it to see the path, and only act once you know what it is.
You can register a folder as your own rule:

```
software_db.py --learn "D:\SomeApp\Cache" --name "SomeApp"
```

Rules are written as *protected* unless you explicitly request cache rights, and the
safety checks still apply.

**Why is Clean cache greyed out?**
That row has no verified cache that passes the safety checks — it may be a read-only
recognition rule, a protected path, or a folder outside this scan.

**Why is there no “clean everything” button?**
By design. Every deletion is reviewed against a list, so chat history, project files
and game saves cannot disappear in one click.

**The scan is slow.**
A first scan of `C:` usually takes from tens of seconds to a few minutes depending on
file count (slower on spinning disks). Reading install records before the scan adds
a little time.

**Does it upload anything?**
No. The program contains no network code. Reports and logs stay on your machine.

**Where are the logs?**
`logs\app.log` next to the program; if that folder is not writable,
`%LOCALAPPDATA%\LocalDiskAnalyzer\logs\app.log`.

**Can I update the recognition data?**
Yes. Replace `software_database.db` (and/or `software_rules.json`) next to the
executable with a newer copy — no reinstall needed. The app prefers files next to
itself and only falls back to the embedded copy.

## Removing the tool

There is no service, no start-up entry and no installer. Delete the folder.
If you ever ran it from a read-only location, also delete `%LOCALAPPDATA%\LocalDiskAnalyzer`.

## Safety and disclaimer

- Scanning is read-only; deletion only happens in the cleanup step you confirm.
- Protection rules (system folders, settings, chat history, saves) always win.
- Back up important data before cleaning. The tool is provided “as is”; the author is
  not liable for data loss or system problems.