# SectorZero · Deleted-File & Metadata Recovery Trainer

A practice tool for trainee forensic investigators. It **invents a crime**, builds a **fake disk image** where the crime
happened (deleted files, files split into pieces, wiped directory entries, a hidden volume, faked timestamps), lets the
trainee recover the evidence and rebuild the timeline, then **scores the attempt automatically** against the answer key
it generated. No real case data is ever used.

## Run it

Double-click **`run.bat`**. The first run sets everything up, then the app opens at http://127.0.0.1:8000.

### As a desktop app

Double-click **`install_app.bat`** once. It adds a **SectorZero** icon to the Desktop and Start Menu. The icon opens the
trainer in its own window (no browser tabs or address bar), and closing the window stops the server. It needs Edge or Chrome;
without either, it falls back to the normal browser. To turn on the Claude mentor, put an Anthropic API key in
`mentor_key.txt` in this folder. `uninstall_app.bat` removes the shortcuts.

### On an iPhone (hosted on Vercel)

1. Deploy: `npx vercel --prod` from this folder (the config is in `vercel.json` and `api/index.py`).
2. In the Vercel dashboard: **Storage → Create → Upstash for Redis (free) → connect it to this project**, then redeploy.
   This keeps sessions between requests. Without it the app still runs, but sessions can reset.
3. Optional: add `ANTHROPIC_API_KEY` under **Settings → Environment Variables** to turn on the Claude mentor.
4. On the iPhone, open the site in **Safari → Share → Add to Home Screen**. It then opens full screen with its own icon.

On phones the app shows a bottom tab bar and hides the explanations and tutorial (the desktop keeps them). The disk image
download is desktop-only, because 16 MiB is over Vercel's response limit.

Or manually:

```bash
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn main:app --app-dir backend --port 8000
```

## For judges: 2-minute tour

1. Open the app and press **Watch the 90-second demo**. It plays a full investigation with captions and ends on the score.
2. Press **Try the guided tutorial** to do one yourself, with a step-by-step checklist.
3. Open any item in the Evidence locker and press **DNA** to see the Evidence DNA profile.
4. Press **Ask AI mentor** and try **Spot contradictions** or ask "is this file trustworthy?".

## What the trainee does

| Screen | Purpose |
|---|---|
| Files | File list, including deleted files (red, first letter wiped). Recover them, check their dates. |
| Disk blocks | The raw disk. Search for file signatures (`%PDF`, `#AUDITLOG`, `HVOL` …), select blocks in order, rebuild files. Open the hidden volume. |
| Evidence locker | Recovered files with SHA-256, content, raw bytes and embedded metadata. Mark what is real evidence. |
| Timeline | Put events in order. `+` buttons next to log lines and dates add events quickly. |
| Score report | Score plus the answer key: the real story, files, dates and timeline. |

## Scoring

| Metric | Weight | Measures |
|---|---|---|
| File recovery | 35% | Share of each target file restored, compared block by block with the original |
| Metadata precision | 20% | Restored names, faked timestamps caught (F1), real times found |
| Timeline accuracy | 35% | Events found, order (longest increasing subsequence), time within 2 / 10 minutes |
| False positives | 10% | Evidence or events that are not part of the incident |

Each hint costs 3 points. The AI mentor is free, and the number of questions is shown on the report.

## Evidence DNA

Every item in the evidence locker has a DNA profile with eight strands.

| # | Strand | Who fills it |
|---|---|---|
| 1 | Origin: live file, undeleted, rebuilt from free space, or from the hidden volume | Tool (measured) |
| 2 | Timestamp consistency: file-system dates vs dates inside the file, date ordering | Tool (measured) |
| 3 | Metadata: author, embedded dates, EXIF, PDF info | Tool (measured) |
| 4 | SHA-256 and integrity: fingerprint, start/end markers, size vs directory entry | Tool (measured) |
| 5 | Relationships: other files that mention this item (with the lines) | Tool (measured) |
| 6 | Independent corroboration: which other items confirm it | Trainee |
| 7 | Manipulation risk: low / medium / high (+ real time) | Trainee, graded |
| 8 | Causal relevance: central / supporting / unrelated | Trainee, graded |

The tool **never says whether evidence is trustworthy**. It shows measured facts, and the trainee decides.
That teaches *how* to trust evidence. The report compares each judgement with the answer key.

## AI mentor (a guide, not an answer machine)

Six modes: **Ask a question** (nudge / hint / explain), **Find connections** (correlate evidence),
**Spot contradictions**, **Test a hypothesis**, **How to corroborate** an item, and **Challenge my assumptions**.

- The model **never receives the answer key**. It gets the trainee's own work, facts the tool measured
  (Evidence DNA, contradictions in the trainee's timeline), and a summary of what *kinds* of things are still missing.
- It is **never told whether the trainee's judgements are right**, so it can't confirm or deny them.
- It **teaches how to judge trustworthiness** (provenance, integrity, internal consistency, corroboration, signs of
  interference, fit) and never rules on a specific item.
- Every reply is **checked on the server**. Replies that contain unfound answers (file names, event times) or verdicts
  ("this file is genuine", "your flag is correct") are replaced.
- Uses Claude (`claude-opus-5`) through the official Anthropic Python SDK, with server-side refusal fallback enabled.
  Set `ANTHROPIC_API_KEY` to turn it on. **Without a key, a built-in offline mentor** answers every mode from the same data.

## Adversarial suspect ("fights back")

Tick **Suspect fights back** when starting a case (case codes then look like `SZ-MA-12345`). The suspect covers their tracks:

- **Planted evidence.** A fabricated document, such as a fake "automatic cleanup" report or a fake manager approval, typed in
  Notepad and back-dated. Its dates agree inside and out, so the date check alone won't catch it. The trainee must use
  **corroboration**: the audit log shows `notepad.exe` writing it, and its claims contradict other recovered evidence.
- **Cleared event log.** `Security.log` now starts with EventID 1102 ("audit log was cleared") and the logon record is gone.
  An older copy survives in free space (`#EVTLOG` signature) and has to be carved.

Planted files count as manipulated evidence in grading, and the report labels them "planted evidence".

## Real disk image export

Every case can be downloaded as a **16 MiB raw disk image** (`.img`) from the Case briefing screen, for use in
**Autopsy, FTK Imager or The Sleuth Kit**:

| Sector | Contents |
|---|---|
| 0 | MBR with one partition entry (type 0x04, FAT16) |
| 2048 | FAT16 volume `SECTORZERO`: the case's files, with long file names |
| 26624 | A second FAT16 volume holding the hidden files. It is **not** in the partition table |

Deleted files keep their `0xE5` directory entries (long names included) with zeroed FAT chains. Wiped entries
exist only as data in unallocated clusters. Fragmented files have a live file between their pieces, so a contiguous
undelete fails. Partly overwritten files lose their tail cluster. Faked dates are in the real FAT date fields.
Because real clusters are 512 bytes, fragmented and overwritten documents are padded inside their body to span several clusters.

`tests/test_diskimage.py` checks every image with an independent FAT reader (pyfatfs) plus a raw directory parser.

## Cases

- Two stories: **insider data leak** and **invoice fraud cover-up**, with random names, dates, devices and amounts.
- **Easy / medium / hard**: fragmentation, partial overwrites, a fragmented audit log, decoy signatures.
- Every case has a **seed**. The same seed rebuilds the exact same disk.

## Project layout

```
backend/generator.py   case + disk image generator (ground truth)
backend/scoring.py     grading against ground truth
backend/evidence.py    Evidence DNA facts + observations on the trainee's work
backend/mentor.py      AI mentor + spoiler/verdict guard + offline fallback
backend/diskimage.py   real FAT16 disk image export (MBR + partition + hidden volume)
backend/main.py        FastAPI server
frontend/              single-page app (no build step)
tests/                 engine + mentor tests
```

Run the tests: `tests\test_engine.py`, `tests\test_mentor.py` and `tests\test_diskimage.py` with `.venv\Scripts\python`.
The disk image test needs the test-only packages: `.venv\Scripts\python -m pip install -r requirements-dev.txt`.
