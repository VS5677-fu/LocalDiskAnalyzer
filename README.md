# Local Disk Analyzer

> One row per app: see whose 4.2 GB it is, and what breaks if you delete it.

Most cleanup tools answer one question: **“how much can I free?”**
This one answers the question that actually matters first: **“whose files are these?”**

![Main window](docs/screenshot-en.png)

*Screenshot uses demo data; names, descriptions and safety states come from the real program.*

## Download and run (Windows 10/11 x64)

**👉 [Get the latest release](../../releases/latest)**

Two editions, same engine — pick your language:

| Edition | File | Interface |
| --- | --- | --- |
| English | `LocalDiskAnalyzer-en-v1.6.0-win64.zip` | Fully English UI and report |
| 中文 | `LocalDiskAnalyzer-v1.6.0-win64.zip` | Fully Chinese UI and report |

Both are portable: unzip, run the `.exe`, approve the UAC prompt. **No Python, no runtime, no installer.**
Single-file builds are attached too, if you only want the executable.

> The binaries are not code-signed, so Windows SmartScreen may warn once:
> choose **More info → Run anyway**.

## Why it is different

| | Typical cleaner | Local Disk Analyzer |
| --- | --- | --- |
| What you see | A list of folders and a total | **One row per app**: total size, cleanable size, what the folder is |
| What you don't know | What is this 8 GB? What breaks? | The Details column explains what the app is and why some folders must stay |
| Permission model | Recognised ⇒ deletable | **Recognised ≠ allowed to delete.** Knowing a folder belongs to an app grants no cleanup right |
| States | Cleanable / not | Cleanable (cache) · Protected (read-only) · Never delete · Unknown (protected by default) |
| Deletion | One big button | Every absolute path and size listed, Recycle Bin by default |
| Network | Often uploads file lists | **Fully offline** — no account, no telemetry, no upload |

## What it does

- **Groups by software.** Folders scattered across `Program Files`, `AppData`, `ProgramData` and `Documents` collapse into one row. When an app keeps several cache folders (for example Edge's `ShaderCache`, `GrShaderCache` and `BrowserMetrics`), one click covers all of them — not just the first.
- **Explains the row.** The Details column tells you what the app is, what that folder holds, and why it is protected — for example *“WeChat — messaging app from Tencent. Temporary cache is cleanable; chat history, received files and login state are protected.”*
- **Keeps cleanup on a short leash.** Only cache folders that the recognition data marks as verified, and that pass every safety check, can enter a cleanup plan.
- **Classifies content too.** Files that belong to no app are grouped as images, video, audio, documents, archives, source code, databases, fonts or logs. These groups are for analysis only — always protected, never cleaned.
- **Uninstalls through the app itself.** The Uninstall button runs the app's own uninstaller after you confirm; the tool never deletes an installation folder by hand.
- **Exports an offline report.** A single HTML file you can open or send; the report and the window share the same data source.

## How to use it

1. Pick a drive (or **Choose folder**) and press **Start scan**. Scanning is read-only and can be stopped; partial results are still usable.
2. Read the table: **Software / folder · Total size · Cleanable · Details**.
3. Filter with the search box or the state chips; click a column header to sort.
4. Select a row → **Show paths**, **Clean cache** or **Uninstall…**.
5. Before anything is deleted, a dialog lists every path and size. The default is **move to Recycle Bin**; permanent deletion is a separate, explicit choice. Only the contents of cache folders are removed — the folder itself stays.

When nothing safe is left to clean, the button disables itself and says *“no cache that is safe to clean.”*

## Safety model

| Measure | What it means |
| --- | --- |
| Read-only scan | No file is created, moved or deleted while scanning |
| Protection first | `protect_patterns`, system folders, user settings, chat history and game saves always win over cleanup rules |
| Cache allowlist | Only verified cache folders can be cleaned at all |
| Per-path review | Absolute path, existence, path boundary, depth, leaf-name allowlist, symlinks and reparse points are checked for every target |
| Recycle Bin by default | Permanent deletion must be chosen explicitly and confirmed twice |
| Fail-soft | A locked file is logged and skipped; the remaining paths still run |
| Accounting check | Cleanable + protected + unidentified must equal the scanned size — the UI and the report both verify it |

## Recognition data

| Item | Count |
| --- | --- |
| Software / game entries | 643 |
| Path rules | 1,573 |
| Aliases | 3,407 |
| Protection patterns | 26 |
| Rules explicitly verified as cleanable cache | 140 |

That ratio is deliberate: **most of the data exists to answer “whose is this?”, not to grant deletion.**

## Two editions

The English build is generated from the same sources by `tools/build_en.py`:
UI strings, dialogs, the HTML report and the built-in rule text are translated; software names come from the English names in the recognition data.
Safety classification, cleanup permissions and protection patterns are byte-for-byte the same in both editions.
The Chinese build is the reference implementation.

## Build from source

```bat
git clone https://github.com/VS5677-fu/LocalDiskAnalyzer.git
cd LocalDiskAnalyzer

py -3.11 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -r requirements.txt

:: build the local recognition database (generated from the seed data)
python software_db.py --build

python main.py
```

Build a single-file executable:

```bat
build.bat
```

The script reuses an existing `.venv`, installs dependencies, runs PyInstaller, rebuilds and validates the database, then copies `software_rules.json` and `software_database.db` next to the EXE.
Output: `dist\LocalDiskAnalyzer.exe`.

## Project layout

```text
main.py                  UI + scan / grouping / cleanup pipeline
analyzer_ui.py           Presentation only: layout and the native result table
software_db.py           SQLite recognition database: build, validate, query, CLI
evidence.py              Offline install-record collection (uninstall entries, PE version info, AppX)
footprint.py             Software entities and footprints (many paths → one software_id)
game_evidence.py         Bounded offline Steam / Epic manifests (grants no cleanup rights)
software_rules.json      Built-in, hand-verified rules
software_seed.json       Seed data used to build the database
LocalDiskAnalyzer.spec   PyInstaller build definition
build.bat                One-click build
tools/build_en.py        Generates the English edition from the same sources
tests/                   Unit tests (only touch their own temp folders)
docs/                    Documentation and screenshots
```

## Command line

```text
python software_db.py --build        Rebuild the database from JSON + seed (atomic replace)
python software_db.py --validate     Validate integrity and rule safety
python software_db.py --stats        Print stats
python software_db.py --explain "C:\..."   Explain why a path is (not) recognised
python software_db.py --learn "C:\..." --name "Some App"
```

`--learn` writes a user rule as **protected** by default; `--allow-cache` is required to even request cleanup rights, and it still has to pass the safety checks.

## Tests

```bat
python -m unittest discover -s tests -t .
```

Destructive tests only touch folders the tests create themselves — never your real cache, never a real uninstaller.

## Limitations

- Windows 10 / 11 x64 only; the executable requests administrator rights.
- Recognition is strict path matching. Folders it cannot identify are reported as unidentified and protected by default — it does not guess.
- A Steam library hidden in an unregistered folder can be missed.
- “Logical size moved to the Recycle Bin” is not the same as free space; the tool never empties the Recycle Bin.
- There is no “clean everything” button. That is the point: every deletion is reviewed.

## Privacy

- Fully offline: no network code, no account, no upload of file names or paths.
- The registry is read-only.
- Reports and logs stay on your machine.

## License

[MIT](LICENSE)

## 中文说明

- 中文版使用说明：[使用说明.md](使用说明.md)
- 中文变更记录：[README_中文.md](README_中文.md)