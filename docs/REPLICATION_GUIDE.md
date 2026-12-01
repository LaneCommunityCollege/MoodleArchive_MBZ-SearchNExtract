# Replication Guide: Searching a Moodle Backup Archive for a Program's Curriculum

**Audience:** Academic Technology Center staff and academic support staff who want to repeat this process for a different program, subject or set of courses.
**First used:** Culinary Arts, November 2026 (Food Safety & Sanitation; Plated Desserts). See [CULINARY_2026_RUN.md](CULINARY_2026_RUN.md).

---

## 1. What this process does

Given a folder of Moodle course backups (`.mbz`) and a list of topics, the process:

1. Reads the text inside every file and Moodle activity in every backup (slides, documents, PDFs, spreadsheets, H5P, pages, books, assignments, forum prompts and quiz questions) and builds a searchable index.
2. Finds everything that matches each topic's keyword lists.
3. Combines duplicates: identical files reused across terms, and revised versions of the same material.
4. Rates each item High, Medium or Low and sorts it by resource type into browsable folders.
5. Exports the matching quiz questions as QTI 1.2 question banks that Canvas can import.
6. Produces a digest of the High and Medium items, which a reviewer (a person, Claude, or both) uses to sort material into proposed course units and write the instructor documents.

Every result records where it came from (course, term, section, activity and original file name), and every exported file is copied byte-for-byte from the backup.

Steps 1–5 are deterministic scripts: the same inputs always give the same outputs. Step 6 involves judgment, which is where an AI assistant was used for Culinary (see [AI_ASSISTED_REVIEW.md](AI_ASSISTED_REVIEW.md)).

## 2. How the pieces fit together

```
 Offline .mbz archive
        |
        |  (separate tool) participant-data scrubber  -> backups with no student data
        v
 mbz_index.py ----------> index.sqlite  (text of every file and activity + provenance)
        |
        v
 mbz_search.py  x N  ---> results/<topic>_core/, results/<topic>_broad/ ...
        |                  results.csv, by_course.csv, query.txt, artifacts/, items/, text/
        v
 mbz_dedupe.py ---------> results/consolidated/
        |                  clusters.csv, versions.csv, occurrences.csv, artifacts/
        v
 mbz_triage.py ---------> results/consolidated/
        |                  triage.csv, summary.txt, browse/1 High|2 Medium/<topic>/<type>/
        +------------------------------+
        v                              v
 mbz_qti_export.py              review_extract.py -> texts.jsonl
   qti/qti_<topic>.zip          review_digest.py  -> digest.md
   qti/review_<topic>.html             |
   qti/questions.csv                   v
                                Review: sort into units, write instructor documents
                                (person and/or Claude)
```

Script dependencies: the scripts import from each other, so **keep all `.py` files in the same folder**. `mbz_dedupe.py` imports from `mbz_search.py`; `mbz_triage.py` imports from `mbz_dedupe.py`; `mbz_qti_export.py` and `review_extract.py` import from `mbz_index.py`.

Data dependencies: `mbz_dedupe.py` re-runs each search folder's `query.txt` against the index, so the **same index file** must be used from step 2 onward. `mbz_qti_export.py` re-reads `questions.xml` from the **original backups**, so the backups must still be at the paths recorded during indexing.

## 3. Information to gather before starting

| Question | Why it matters | Culinary example |
| --- | --- | --- |
| Which proposed courses or topics? | Each topic gets its own keyword lists, folders and question bank | `food_safety`, `plated_desserts` |
| Which backups are in scope, and where are they? | Sets the input folder and any file-name filters | `ca_courses/` folder copied from the offline archive drives |
| How are the backup files named? | `--pattern` filters work on file names (for example the course shortname) | `backup-moodle2-course-<id>-ca_175_f21_(...)-<date>-nu.mbz` |
| Has student data been removed? | **Required.** These tools do not filter user data | Scrubbed with the separate participant-data scrubber |
| Who can supply subject vocabulary? | Keyword lists decide what is found | Culinary faculty review of the term lists |
| Is AI-assisted review approved for this content? | Text read by Claude is sent to Anthropic for processing | Course content only; no student data |
| Where will results be shared, and with whom? | Decides what to package (see section 8) | Google Drive folder for Culinary instructors |
| Which LMS and question format? | QTI 1.2 targets Canvas classic question banks | Canvas |

## 4. Environment requirements

| Requirement | Detail |
| --- | --- |
| Operating system | macOS or Linux. Tested on macOS (Homebrew Python 3.14) and Linux (Python 3.10 and 3.13). Windows should work for the Python scripts but is untested; the `.sh` files need WSL or Git Bash |
| Python | 3.9 or newer. Check with `python3 --version` |
| SQLite FTS5 | Bundled with standard Python builds. Check: `python3 -c "import sqlite3; sqlite3.connect(':memory:').execute('create virtual table t using fts5(x)')"`. No output means it works |
| PDF library | `pymupdf` (recommended) or `pypdf`. Without one, PDFs are indexed by name only |
| Virtual environment | Needed on macOS with Homebrew Python (`pip install` fails with "externally-managed-environment"). `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt` |
| LibreOffice (optional) | Used only by `review_extract.py` to convert legacy .ppt/.doc/.xls for clean text. Auto-detected, including the standard macOS app location |
| Disk space | The index is small relative to the archive (text only). Search exports and the consolidated folder hold copies of matched files; for Culinary the consolidated `artifacts/` folder was 4.3 GB and `browse/` (High and Medium) about 2.7 GB of hard links |
| Time | Each compressed backup is decompressed from start to finish once for indexing and again for each export. Large (3–4 GB) backups take several minutes each; empty courses take under a second. All steps are resumable or quick to re-run |
| Keep-awake | Long runs stop if the computer sleeps. On macOS, prefix the command with `caffeinate -i` (`run_pipeline.sh` does this) |
| Network | None. Everything runs offline. Only the optional AI-assisted review sends text out |
| Test-only packages | `python-docx`, `python-pptx`, `reportlab` (used to build the synthetic test backups) |

**Verify the installation** before touching real data:

```bash
pip install python-docx python-pptx reportlab   # test-only
bash tests/run_tests.sh                          # should end with ALL TESTS PASSED
```

## 5. Running the process

The quickest route is to copy `run_pipeline.sh`, edit its CONFIG block (backup folder, index name, terms folder, QTI options) and run it. Each step can also be run on its own; full options are in [README.md](../README.md) and [CODE_REFERENCE.md](CODE_REFERENCE.md).

### Step 0. Prepare the backups

- Copy the in-scope backups from the archive to a working folder on a local drive, or point at them directly if the drive is fast and stays mounted.
- Confirm each backup has been through the participant-data scrubber.
- **Pilot first:** pick one small and one large backup and run steps 1–4 on just those (`mbz_index.py file1.mbz file2.mbz --db pilot.sqlite`). Check the results against what you know is in those courses before indexing everything.

### Step 1. Index

```bash
caffeinate -i python3 mbz_index.py <backup-folder> --db <program>.sqlite [--pattern "*xyz*"]
```

**Check:** the coverage table printed at the end. It shows how many unique files were fully readable (`ok`), roughly readable (`crude`, legacy Office), scanned PDFs (`no_text_layer`), images and media. Large `no_text_layer` or `image` counts mean content the search cannot see. Also check for `ERROR` lines (corrupt backups); they are logged and skipped.

### Step 2. Search

Run one search per term file. Keep **core** and **broad** lists separate so they can be compared.

```bash
python3 mbz_search.py --db <program>.sqlite --out results/<topic>_core --terms terms/<topic>_core.txt --text --no-export
```

**Check:** `by_course.csv` (which courses carry the topic) and the top rows of `results.csv`. Refine the term lists and repeat with `--no-export` until the results look right, then run once more without `--no-export`. See [SEARCH_TERMS_GUIDE.md](SEARCH_TERMS_GUIDE.md).

### Step 3. Consolidate duplicates

```bash
python3 mbz_dedupe.py --db <program>.sqlite --out results/consolidated results/<topic>_core results/<topic>_broad ...
```

**Check:** `versions.csv`. Spot-check pairs with similarity between 0.70 and 0.80 and confirm they really are versions of the same material. Adjust `--threshold` and re-run into a new, empty folder if needed.

### Step 4. Triage

```bash
python3 mbz_triage.py --db <program>.sqlite --consolidated results/consolidated --terms terms/*.txt
```

**Check:** `summary.txt`, then open about 20 High and 20 Low items. If useful material is landing in Low (for example terse recipe sheets or photo-heavy decks), lower `--min-words` or `--high-words`; if High is crowded, raise `--high-terms`.

### Step 5. Export quiz questions

```bash
python3 mbz_qti_export.py --db <program>.sqlite --consolidated results/consolidated \
    --out results/consolidated/qti --tiers High Medium --group topic
```

**Check:** `questions.csv` for skipped questions and reasons, and the `review_<topic>.html` pages. Import one package into a Canvas sandbox (Course Settings → Import Course Content → QTI .zip file) and check one question of each type, and one with an image, before anything goes to a real course.

### Step 6. Prepare and run the review

```bash
python3 review_extract.py results/consolidated review/texts.jsonl
python3 review_digest.py --consolidated results/consolidated --texts review/texts.jsonl \
    --terms terms/*.txt --out review/digest.md
```

The digest lists every High and Medium item with its outline, sorted by topic density. The reviewer sorts items into units, notes currency issues and identifies gaps. For Culinary this produced two documents: a unit-by-unit **inventory** and an **instructor guide**. See [AI_ASSISTED_REVIEW.md](AI_ASSISTED_REVIEW.md) for the method, prompts and document structure.

## 6. What to change for a new program or subject

### Must change

| Item | Where | How |
| --- | --- | --- |
| Keyword lists | `terms/` | Replace the Culinary files with `<topic>_core.txt` and `<topic>_broad.txt` for each new topic. **The naming is required:** `mbz_triage.py` and `review_digest.py` derive topic names from it, and the topic name becomes folder names, QTI file names and bank titles. Use lowercase with underscores (`wound_care`, not `Wound Care`). Keep only active lists in the folder, because the scripts read `terms/*.txt` |
| Backup set | Command line / `run_pipeline.sh` | Point at the new backup folder; use `--pattern` to filter by file name if the folder holds other programs |
| Index file name | Command line | Use a new `.sqlite` per program (`nursing.sqlite`); do not mix programs in one index unless you want cross-program results |
| README's Culinary section | `README.md` → "Suggested searches for Culinary" | Replace with the new program's targeted queries, or remove |

### Review and tune

| Setting | Where | Default | When to change |
| --- | --- | --- | --- |
| Near-duplicate threshold | `mbz_dedupe.py --threshold` | 0.7 | Raise if unrelated items are grouped; lower if obvious revisions stay separate |
| Value rules | `mbz_triage.py --high-terms / --high-words / --min-words` | 3 / 150 / 40 | Subjects with terse materials (formulas, recipes, code) may need lower word thresholds |
| Quiz tiers and grouping | `mbz_qti_export.py --tiers / --group` | High / category | Culinary used `High Medium` and `topic` to avoid many tiny banks |
| Result limit | `mbz_search.py --limit` | 5000 | Raise for very broad lists |

### Code-level changes (only if needed)

| Need | File and location |
| --- | --- |
| A Moodle activity plugin is miscategorized (shows as "Other activities (xyz)") | `mbz_triage.py`, `MOD_CATEGORY` dictionary. Example: map `kalvidres` (Kaltura video) to `"Activity wrappers"` |
| Very large files skipped (`too_large`) | `mbz_index.py`, `MAX_BLOB_BYTES` (default 500 MB) |
| Settings or other noise appearing as text | `mbz_index.py`, `NOISE_TAGS` and `PHP_SERIAL_RE` |
| A new file type to read | `mbz_index.py`, `extract_bytes()` and `extract_zip()` (detection is by file content, not extension) |
| A question type to export | `mbz_qti_export.py`, `parse_question()` and `build_item()` |

No changes are needed for Moodle version differences between 3.x and 4.x; both backup layouts are handled.

## 7. Governance checklist

- [ ] Student and participant data removed before indexing.
- [ ] AI-assisted review approved for this content under Lane's AI guidance (only scrubbed course text is sent).
- [ ] Publisher and certification-body materials (textbook slides, licensed handouts) flagged for licence checks before reuse.
- [ ] Instructor documents carry a disclaimer that groupings and recommendations are AI-assisted and need checking.
- [ ] Working files containing extracted text deleted or stored with the project when the review ends.

## 8. Packaging results for instructors

Share only what instructors need:

| Include | Leave out |
| --- | --- |
| `browse/` (High and Medium, sorted by topic and type; optionally without the `Quiz questions` subfolders) | `artifacts/` (duplicates `browse/` and adds Low items) |
| `qti/` (question banks and review pages) | `versions.csv`, `clusters.csv` (technical) |
| `triage.csv`, `occurrences.csv` | The `.sqlite` index, search folders, review working files |
| The inventory and instructor guide | |

`browse/` uses hard links on macOS and Linux, so it takes no extra local disk space. Google Drive and most zip tools copy hard links as full files, so uploading both `browse/` and `artifacts/` doubles the upload.

Large PowerPoint files often contain embedded video or narration that the Google Drive preview won't play; tell instructors to download and open them in PowerPoint.

## 9. Known limitations

- **Keyword search only.** Material that covers a topic without using any listed term is not found. Mitigation: good broad lists, faculty input, and re-runs with new terms.
- **Not searched:** images, video and audio, Kaltura-hosted media (titles only), and scanned PDFs without a text layer. The coverage table counts them.
- **Legacy Office files** (.ppt/.doc/.xls) are read roughly by the indexer. They are searchable, and `review_extract.py` gives clean text if LibreOffice is available.
- **Dates:** backup dates can mislead. Courses restored and re-backed-up later (for example "Restore (DEV)" copies) carry recent backup dates. Use the term code in the course name to judge age.
- **Short items** (under about 25 words: labels, one-line questions) are de-duplicated only when identical.
- **QTI:** cloze, drag-and-drop, select-missing-words, calculated and random questions are not exported. Short-answer questions keep only full-credit answers. Image links in QTI should be confirmed in a Canvas sandbox.
- **Index built before a fix:** the settings-string filter in `mbz_index.py` was added after the Culinary index was built. `mbz_dedupe.py` and `mbz_triage.py` filter it too, so old indexes still work; a fresh index is cleaner.

## 10. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `error: externally-managed-environment` on `pip install` | Homebrew Python (PEP 668). Use a virtual environment (section 4) |
| `FileNotFoundError: terms/...txt` | Term files are not in a `terms/` folder next to where the command runs. Move them or give full paths |
| `Query error` | Unbalanced quotes or parentheses in `--query`. Wrap the query in single quotes and use double quotes for phrases |
| A run stops partway | Computer slept or a drive unmounted. Re-run the same command; finished backups are skipped |
| `Output folder ... is not empty` (dedupe) | Use a new `--out` folder or delete the old consolidated folder first |
| Many identical one-line items in High/Medium | Usually activity wrappers or labels. Confirm they are categorized as wrappers; add the plugin to `MOD_CATEGORY` if not |
| `question not found in questions.xml` in `questions.csv` | The backup moved, or the question's name/category changed between indexing and export. Keep backups at their indexed paths |
| `review_extract.py` shows `conversion failed` | LibreOffice could not open that file; the script falls back to rough text automatically |

## 11. Documents in this package

| Document | Purpose |
| --- | --- |
| [README.md](../README.md) | User guide for running each tool, reading the outputs and writing searches |
| [REPLICATION_GUIDE.md](REPLICATION_GUIDE.md) | This document |
| [CODE_REFERENCE.md](CODE_REFERENCE.md) | Script-by-script reference: options, inputs, outputs, database schema, extension points |
| [SEARCH_TERMS_GUIDE.md](SEARCH_TERMS_GUIDE.md) | How to build and test keyword lists for a new subject |
| [AI_ASSISTED_REVIEW.md](AI_ASSISTED_REVIEW.md) | How the review and instructor documents were produced with Claude, with reusable prompts |
| [CULINARY_2026_RUN.md](CULINARY_2026_RUN.md) | Record of the first run: settings, counts, issues and outcomes |
