# Moodle Backup Content Search

Python tools for finding course material on a topic across a large archive of Moodle `.mbz` backups. The results record which course and term each match came from, and the matching files themselves are copied out of the backups.

Built for the Culinary program's curriculum expansion in November 2026 (Food Safety & Sanitation, Plated Desserts). Nothing in the code is specific to Culinary, so it works for any program or topic.

**This README is the user guide for running the tools.** To repeat the process for another program, start with [docs/REPLICATION_GUIDE.md](docs/REPLICATION_GUIDE.md).

### Package contents

| Path | What it is |
| --- | --- |
| `mbz_index.py` | Step 1. Reads every backup and builds a searchable SQLite index of the text *inside* course content and files |
| `mbz_search.py` | Step 2. Searches the index; writes a spreadsheet of matches with course provenance and exports the matching files |
| `mbz_dedupe.py` | Step 3. Merges search folders; groups exact and near-duplicate versions, keeping the newest |
| `mbz_triage.py` | Step 4. Rates each group High/Medium/Low and sorts it by resource type into browsable folders |
| `mbz_qti_export.py` | Step 5. Exports selected quiz questions as QTI 1.2 question banks for Canvas |
| `review_extract.py`, `review_digest.py` | Step 6. Prepare clean text and a one-page-per-topic digest for the unit-mapping review |
| `run_pipeline.sh` | Example script that runs steps 1–6 with one config block |
| `terms/` | The Culinary keyword lists, as working examples |
| `tests/` | Synthetic backups and an end-to-end test (`bash tests/run_tests.sh`) |
| `requirements.txt` | Python packages |
| `docs/` | Replication guide, code reference, search-terms guide, review guide, Culinary run log |

---

## Contents

1. [Assumptions](#assumptions)
2. [Requirements](#requirements)
3. [Quick start](#quick-start)
4. [Step by step](#step-by-step)
5. [Understanding the output](#understanding-the-output)
6. [Writing searches](#writing-searches)
7. [Suggested searches for Culinary](#suggested-searches-for-culinary)
8. [What is and isn't searchable](#what-is-and-isnt-searchable)
9. [Using Claude with the results](#using-claude-with-the-results)
10. [Limitations and troubleshooting](#limitations-and-troubleshooting)

---

## Assumptions

- **Backups have no user data.** Student and participant data must be removed with the scrubbing script *before* indexing. These tools don't filter user data.
- **Backups are read, never modified.** Both scripts open `.mbz` files read-only.
- **Formats:** works with both `.mbz` formats Moodle has used (tar.gz and zip). It is written to handle Moodle 3.x and 4.x backups. Validate on a few real backups before a full run (see [Limitations](#limitations-and-troubleshooting)).

## Requirements

- Python 3.9 or newer (`python3 --version`)
- PyMuPDF, for PDF text (recommended). On macOS with Homebrew Python, `pip install` is blocked system-wide (PEP 668), so use a virtual environment in the project folder:
  ```
  python3 -m venv .venv
  source .venv/bin/activate        # repeat in every new Terminal window
  pip install -r requirements.txt
  ```
  If PyMuPDF won't install, `pip install pypdf` works as a slower fallback. Without either, PDFs are indexed by name and location only, and reported as `no_pdf_library`.
- Everything else uses the Python standard library.
- Disk space: the index is typically a small fraction of the backup size. Exported artifacts take as much space as the files you export.

## Quick start

```bash
# 1. Build the index (run once; re-running only processes new or changed backups)
python3 mbz_index.py /Volumes/Archive/culinary_backups --db culinary.sqlite

# 2. Search, using one of the supplied term lists
python3 mbz_search.py --db culinary.sqlite --out results/food_safety_core \
    --terms terms/food_safety_core.txt --text

# 3. Open results/food_safety_core/results.csv in Excel or Google Sheets
```

## Step by step

### 1. Index the backups

```bash
python3 mbz_index.py /path/to/backups --db culinary.sqlite
```

- The folder is scanned **recursively** for `*.mbz`.
- To index only some backups by file name, add one or more `--pattern` options. Matching ignores case:
  ```bash
  python3 mbz_index.py /path/to/backups --db culinary.sqlite --pattern "*culinary*" --pattern "*CA_*"
  ```
- Each backup is read in **one sequential pass** without unpacking it. A file that appears in many backups (the same slide deck reused every term) is extracted only once.
- **It is resumable.** If the run stops, run the same command again: finished backups are skipped. A backup that fails (for example, a corrupt archive) is logged and the run continues.
- When the run finishes, it prints a **coverage table** showing how many unique files were fully indexed and how many weren't (see [What is and isn't searchable](#what-is-and-isnt-searchable)).

**Run time:** compressed backups have to be decompressed from start to finish, so a 4 GB backup can take several minutes. Empty courses take under a second.

### 2. (Optional) See what was indexed

```bash
sqlite3 culinary.sqlite "SELECT course_shortname, course_fullname, backup_date, status FROM backups ORDER BY course_shortname, backup_date;"
```

This lists every course and term in the index. It's useful for spotting backups that failed (`status = error`) and for getting a sense of the catalog.

### 3. Search

Using a term list (recommended):

```bash
python3 mbz_search.py --db culinary.sqlite --out results/desserts_core --terms terms/plated_desserts_core.txt --text
```

Using a typed query:

```bash
python3 mbz_search.py --db culinary.sqlite --out results/haccp --query 'haccp OR "critical control point"' --text
```

| Option | Purpose |
|---|---|
| `--terms FILE` | Text file with one term or phrase per line, combined with OR. Lines starting with `#` are comments. |
| `--query '...'` | A typed search (see [Writing searches](#writing-searches)). Use either this or `--terms`. |
| `--text` | Also saves the extracted plain text of every match. Recommended, especially if Claude will review the results. |
| `--no-export` | Writes the reports only, without copying files. Fast; useful while refining terms. |
| `--limit N` | Maximum number of matching unique files or items (default 5000). |

### 4. Refine and repeat

Run with `--no-export`, look at `by_course.csv` and the top rows of `results.csv`, adjust the terms, and run again. When the results look right, run once more without `--no-export` to collect the artifacts.

### 5. Consolidate and de-duplicate

Each search folder already keeps one copy of every identical file. But the same file found by several searches is copied into each of their folders, and revisions of the same material across terms are separate files. `mbz_dedupe.py` merges search folders into one set:

```bash
python3 mbz_dedupe.py --db culinary.sqlite --out results/consolidated \
    results/food_safety_core results/food_safety_broad results/desserts_core results/desserts_broad
```

- **Exact duplicates** (same `contenthash`) are kept once.
- **Near-duplicates** (a deck with a few edited slides, the PDF export of a PowerPoint, a Moodle page re-saved each term) are grouped into a **cluster**. Grouping compares the files' text, not their names. The **most recently used** version becomes the representative in `artifacts/`.
- `clusters.csv` has one row per distinct piece of material: how many versions it has, which searches matched it, which courses used it, and the first and last dates it was used. Start there.
- `versions.csv` lists every version in each cluster, with its similarity to the representative.
- `occurrences.csv` keeps full provenance: every course, backup and activity where any version appeared.
- `--keep-versions` also copies the older versions into `versions/<cluster>/`, for comparing how material changed over time.
- `--threshold` (default 0.7) controls how similar two items must be to count as versions. Raise it (0.85) if unrelated material gets grouped; lower it (0.55) if obvious revisions stay separate. Spot-check `versions.csv` rows with similarity between 0.70 and 0.80 before trusting the default.

Limits: text shorter than about 25 words (short labels, one-line questions) is de-duplicated only when it's an exact match. Legacy `.doc`/`.ppt` text is rough, so an old `.ppt` and its later `.pptx` revision may not group together. Also, the 4 search folders are not deleted, so the consolidated set adds disk space until you remove them.

### 6. Triage by resource type and value

```bash
python3 mbz_triage.py --db culinary.sqlite --consolidated results/consolidated --terms terms/*.txt
```

Each cluster gets a **category** and a **value** rating:

- **Category:** Presentations, Documents, Documents (PDF), Spreadsheets, Interactive (H5P, SCORM), Pages & Books, Assignments, Quiz questions, Forum prompts, Labels & section text, Section & course summaries, or Activity wrappers.
- **Value:**
  - **Low:** activity wrappers, labels, section and course summaries, quiz-settings shells, items with almost no real text, and broad-only matches with fewer than two terms. A wrapper is a File, URL or Folder activity whose real content is the attached file. That file is rated separately, so dropping the wrapper loses nothing.
  - **High:** at least 3 distinct core terms and at least 150 words of real text. Quiz questions need only 2 distinct core terms, since questions are short.
  - **Medium:** everything else.

What it writes (in the consolidated folder):

- `triage.csv`: every cluster, sorted High → Low. Columns include the core terms that matched, word count, courses, and the dates it was first and last used.
- `summary.txt`: counts by value × topic × category.
- `browse/1 High/<topic>/<category>/` and `browse/2 Medium/…`: folders that faculty can open directly. They contain hard links to the artifacts, so they use no extra disk space. Low items are listed only in the CSV unless you add `--include-low`.

The thresholds are adjustable: `--high-terms`, `--high-words` and `--min-words`. Check about 20 High and 20 Low items by hand, then adjust.

### 7. Export quiz questions as QTI 1.2

```bash
python3 mbz_qti_export.py --db culinary.sqlite --consolidated results/consolidated --out results/qti
# include Medium-value questions:   --tiers High Medium
# one bank per topic instead of one per original category:   --group topic
```

- The exporter re-reads each question from the original `questions.xml` in its source backup, so correct answers, scoring, feedback, matching pairs, tolerances and embedded images are kept. Each question is exported once: the cluster's representative copy, and for Moodle 4 backups the latest version of that question.
- Supported types: multiple choice (one answer or several), true/false, short answer, numerical, essay and matching. Cloze, drag-and-drop, select-missing-words, calculated, random and description questions are skipped. Each skip is listed with its reason in `questions.csv`.
- Output:
  - `qti_<topic>.zip`: one package per topic, with one bank per original question category
  - `review_<topic>.html`: every exported question with correct answers marked, for faculty review
  - `questions.csv`: the exported/skipped status of every selected question
- **Canvas:** in a sandbox course, use Settings → Import Course Content → **QTI .zip file**. Test one package there before importing anywhere else. Check one question of each type and one with an image.
- Short-answer questions keep only the answers that were worth full credit, since Canvas short answer has no partial credit. Partial-credit answers are dropped.

### 8. Prepare the review digest

```bash
python3 review_extract.py results/consolidated review/texts.jsonl
python3 review_digest.py --consolidated results/consolidated --texts review/texts.jsonl \
    --terms terms/*.txt --out review/digest.md
```

- `review_extract.py` re-extracts text from the High and Medium items that aren't quiz questions. If LibreOffice is installed, it first converts legacy .ppt/.doc/.xls files so their text comes out cleanly. The run is resumable.
- `review_digest.py` writes one Markdown file listing each item with its rating, type, course sections, core-term density and a slide-title outline, sorted by density within each topic. This is what the reviewer (a person, or Claude) reads to sort items into units. See [docs/AI_ASSISTED_REVIEW.md](docs/AI_ASSISTED_REVIEW.md).

## Understanding the output

Each search writes a folder:

```
results/food_safety_core/
├── results.csv      one row per occurrence of a match (the main report)
├── by_course.csv    match counts per course and backup
├── query.txt        the exact query that was run
├── artifacts/       matching files, copied byte-for-byte from the backup
├── items/           matching pages, labels, books and quiz questions as HTML files
└── text/            (--text) plain text of each match, with where it came from at the top
```

### `results.csv` columns

| Column | Meaning |
|---|---|
| `rank` | Relevance order (1 = strongest match). Every occurrence of the same file shares a rank. |
| `match_type` | `file (pptx)`, `file (pdf)`, `activity`, `question`, `section`, `course_summary`, etc. |
| `course_shortname`, `course_fullname` | The course the match came from |
| `backup_date` | Date of that backup, which tells you roughly which term it's from |
| `section` | Course section or topic heading the item sat under |
| `activity_type`, `activity_title` | For example, `resource` / "Week 3 Readings" or `page` / "Thermometer Calibration" |
| `item_or_filename` | The original file name, or the page or question title |
| `location_in_course` | Moodle component and file area, or the XML path inside the backup |
| `extraction` | How well the text was read (`ok`, `crude`, and so on; see below) |
| `snippet` | Surrounding text, with the matched words shown in `[[double brackets]]` |
| `exported_artifact` | Path to the exported file in this results folder |
| `contenthash` | Moodle's SHA1 fingerprint of the file. Same hash = identical file. |
| `source_backup` | The `.mbz` file the match came from |

**One file, many rows.** If a slide deck was used in eight terms, it appears in eight rows (one per course and backup) but is exported **once**. Sort or filter by `contenthash` to group the copies.

**Mislabeled files.** File types are identified from their contents. If a Word document was uploaded as `scan0001.dat`, it is still indexed, and its export gets the correct extension added (`scan0001 [0ff904aa].dat.docx`).

**Embedded images** in pages and quiz questions (`@@PLUGINFILE@@` references) are listed as separate file rows from the same activity, not inside the HTML export.

## Writing searches

The index uses SQLite full-text search (FTS5).

| You want | Write | Matches |
|---|---|---|
| A word | `haccp` | HACCP, haccp |
| Variants of a word | `sanit*` | sanitize, sanitizer, sanitation, sanitary |
| An exact phrase | `"danger zone"` | danger zone (in that order) |
| Either term | `haccp OR servsafe` | |
| Both terms | `cooling AND log` | both anywhere in the same file or item |
| Words close together | `NEAR(thermometer* calibrat*, 10)` | within 10 words of each other |
| Exclude | `garnish* NOT cocktail*` | |

Notes:

- **Matching ignores case and accents.** `creme anglaise` matches "Crème Anglaise".
- **Words are not stemmed.** `dessert` doesn't match "desserts". Use `dessert*`, or list both forms.
- **Hyphens split words.** `"cross contamination"` matches "cross-contamination".
- **In term files, `*` only works on single words.** `sorbet*` works; `"frozen dessert*"` doesn't, so list "frozen dessert" and "frozen desserts" instead.
- **Watch for prefixes that over-match:** `tart*` also matches "tartare" and "tartar sauce", and `virus*` would match "virus" in an IT-policy document if one is in the archive.
- **Results are ranked by relevance (BM25):** a file that mentions a term many times ranks above one that mentions it once in passing.

## Suggested searches for Culinary

> These lists are built from standard food-service and pastry vocabulary (FDA Food Code, ServSafe-style curriculum, classical pastry terms). **Have Culinary faculty review and extend them.** They'll know Lane-specific course names, textbook terminology, and the jargon instructors actually used.

### Supplied term lists (`terms/`)

| File | Use |
|---|---|
| `food_safety_core.txt` | Specific food safety terms (HACCP, danger zone, TCS, named pathogens, sanitizer methods). Low noise. |
| `food_safety_broad.txt` | Broader terms (thermometer, cooling, hygiene, allergen). Higher recall, but will match many general cooking courses. |
| `plated_desserts_core.txt` | Specific pastry and plating terms (tuile, quenelle, crème anglaise, entremet, sugar work). Low noise. |
| `plated_desserts_broad.txt` | General pastry terms (ganache, mousse, meringue, garnish). Overlaps heavily with any baking course. |

**Suggested order:** run the **core** list first. Use `by_course.csv` to find which courses are dense with the topic, then run the **broad** list to catch material the core list missed in those courses.

**Older terminology matters.** The archive spans about 10 years, so the food safety lists include older terms such as "potentially hazardous food". The Food Code later replaced it with "TCS" (time/temperature control for safety). Faculty may know other terms that changed over that period.

### Targeted queries (typed with `--query`)

Food Safety & Sanitation:

```bash
# Cooling procedures (time limits stated near "cool")
--query 'NEAR(cool* "two hours", 10) OR NEAR(cool* "2 hours", 10) OR NEAR(cool* "six hours", 10) OR NEAR(cool* "6 hours", 10)'

# Thermometer use and calibration
--query 'NEAR(thermometer* calibrat*, 10) OR "ice point" OR "boiling point method"'

# Sanitizer concentration and testing
--query 'NEAR(sanit* ppm, 15) OR NEAR(sanit* concentration, 5) OR "test strip" OR "test strips"'

# Allergen handling specifically (not just recipes that list allergens)
--query 'NEAR(allergen* "cross contact", 15) OR "major food allergens" OR NEAR(allergen* label*, 10)'

# Regulatory and inspection material
--query '"food code" OR "health inspection" OR "food handler card" OR NEAR(inspect* violation*, 10)'

# Quiz and exam questions only: run any query, then filter results.csv on match_type = question
```

Plated Desserts:

```bash
# Plating and presentation of desserts (not savory plating)
--query 'NEAR(plat* dessert*, 8) OR NEAR(dessert* presentation, 8) OR NEAR(dessert* composition, 8)'

# Dessert sauces
--query '"creme anglaise" OR sabayon OR coulis OR NEAR(sauce* dessert*, 10) OR "caramel sauce"'

# Frozen desserts
--query 'sorbet* OR gelato OR granita OR semifreddo OR "frozen dessert" OR "frozen desserts" OR NEAR("ice cream" churn*, 10)'

# Garnish and décor work
--query 'tuile* OR "pulled sugar" OR "spun sugar" OR isomalt OR "tempered chocolate" OR NEAR(chocolate garnish*, 5)'

# Restaurant / à la minute service (the "plated" context)
--query '"a la minute" OR "dessert menu" OR NEAR(dessert* service, 8) OR NEAR(pastry station, 5)'
```

## What is and isn't searchable

File types are identified from the file's contents, not its name or extension.

| `extraction` status | Meaning | Searchable? |
|---|---|---|
| `ok` | Full text read: PDF, Word, PowerPoint (slides and speaker notes), Excel, OpenDocument, H5P, HTML, text, and zip or SCORM packages (searched inside) | Yes |
| `crude` | Legacy `.doc` / `.ppt` / `.xls`, or RTF. The text is rough but keyword search works. | Mostly |
| `no_text_layer` | A PDF with no text, most likely a scan. **OCR candidate.** | No |
| `no_pdf_library` | A PDF found while neither PyMuPDF nor pypdf was installed. Install one and rebuild the index. | No |
| `image` | Photo, diagram or graphic | No (OCR would be needed) |
| `media` | Audio or video | No (transcription would be needed) |
| `too_large` | Over 500 MB, so text wasn't extracted | No |
| `unsupported` / `error: …` | Unknown format, or a corrupt file | No |

Text in activities and the question bank is always indexed: pages, labels, books, lessons, glossaries, activity descriptions, section summaries, course summaries, and each quiz question with its answers.

The coverage table printed at the end of indexing shows how much of the archive is in each status. If `no_text_layer` or `image` is large for Culinary (lots of scanned handouts or recipe photos), adding OCR is the next improvement to make.

## Using Claude with the results

The scripts handle **finding** content and recording **where it came from**. Those steps are deterministic and repeatable, and every result traces back to a specific backup. Claude is useful for the judgment steps:

- **Expanding vocabulary:** suggesting terms and older synonyms the lists missed
- **Judging relevance:** a full lesson on HACCP versus a deck that mentions "danger zone" once
- **Grouping versions:** recognizing that six decks across six terms are revisions of one lesson
- **Mapping to the new course:** organizing what was found against proposed outcomes or weekly topics, and identifying gaps

### Option A: Upload the results (simple, for small result sets)

1. Run the search with `--text`.
2. Upload `results.csv`, `by_course.csv`, and the most relevant files from `text/` (start with the lowest-numbered, highest-ranked ones).
3. Ask Claude to assess, group, and map the material. Have it cite the `contenthash` or file name for every claim, so the original artifact can be found in `artifacts/`.

This works for tens of documents. Beyond that, upload limits and context size become the bottleneck.

### Option B: Claude runs the tools (recommended for the full job)

Most of the value comes from iterating: search, read the top results, notice noise or missed vocabulary, adjust the terms, and search again. An agent with access to the machine holding the index can run that loop itself, reading `text/` files directly and opening only what it needs.

Ways to set this up:

- **Claude Code** on the machine (or a copy of the index) where `culinary.sqlite` lives.
- **The Claude desktop app** with the folder containing the index and scripts connected to a chat, so Claude can run commands there.

Only the **index and results** need to be reachable. The 8 TB archive does not, except when exporting artifacts.

Starter prompt for the agent:

> The folder contains `mbz_index.py`, `mbz_search.py`, `README.md`, term lists in `terms/`, and `culinary.sqlite`, an index of Lane CC Culinary Moodle backups (no student data). Goal: identify existing material that could support two proposed courses, **Food Safety & Sanitation** and **Plated Desserts**.
> 1. Read README.md. Run each core term list with `--no-export --text`; review `by_course.csv` and the top ~30 items in `text/`.
> 2. Refine the searches: drop terms that mostly produce noise, and add terms found in relevant documents. Record every query you run.
> 3. Run the final searches with export.
> 4. Write a report: for each proposed course, the relevant artifacts grouped by topic, each with course shortname, backup date, activity, filename, and contenthash, plus a note on relevance, apparent age, and whether it looks instructor-authored or publisher material. Flag gaps.
> Never state where a file came from unless it appears in results.csv.

### Things to keep in mind

- **Governance:** material Claude reads is sent to Anthropic for processing. With student data removed this is course content, but confirm it fits Lane's AI guidance, especially for publisher-licensed material.
- **Provenance comes from the CSV, not the model.** Spot-check a sample of Claude's citations against `results.csv`.
- **Age and ownership:** older food safety material may not match the current Food Code, and some decks may be publisher content (textbook slides, ServSafe materials) that can't be reused freely. Ask Claude to flag both, but faculty make the final call.

## Limitations and troubleshooting

- **Tested on synthetic backups only.** Run it on two or three real Culinary backups first and spot-check `results.csv` against courses you know. Moodle's backup structure varies between versions, and unusual plugins may store text where the indexer doesn't look.
- **Legacy Office files** (`.doc`, `.ppt`) are read crudely: fine for search, but the text in `text/` will be messy. Open the exported artifact itself to review it.
- **No OCR or transcription** for scans, images, audio or video (see coverage table).
- **Searches are keyword-based, not semantic.** They won't find a document that covers a topic without using any of the listed terms. The broad lists and the Claude-driven refinement loop are the mitigation.
- **Rebuilding:** delete the `.sqlite` file and re-run `mbz_index.py` for a clean index (for example, after installing PyMuPDF).
- **`Query error`:** usually an unbalanced quote or parenthesis in `--query`. In a shell, wrap the whole query in single quotes and use double quotes for phrases.
- **Corrupt backup:** logged as `ERROR` during indexing and recorded in the `backups` table. The run continues.
