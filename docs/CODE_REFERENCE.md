# Code Reference

Script-by-script reference for maintainers. For how to run the tools, see [README.md](../README.md); for adapting them to a new program, see [REPLICATION_GUIDE.md](REPLICATION_GUIDE.md).

All scripts are single-file Python 3.9+ programs using the standard library, plus PyMuPDF or pypdf for PDFs. Keep them in one folder, because they import from each other:

```
mbz_index.py      <- mbz_qti_export.py, review_extract.py   (clean_html, element_text, extract_bytes)
mbz_search.py     <- mbz_dedupe.py                          (copy_blobs_from_backup, safe, unique_path, KIND_EXT)
mbz_dedupe.py     <- mbz_triage.py                          (words_of)
```

Every script prints full usage with `--help`.

---

## mbz_index.py: build the index

**Purpose:** read each `.mbz` in one streaming pass, without unpacking it to disk, and store text and provenance in SQLite.

**Usage:** `mbz_index.py SOURCE [SOURCE ...] --db FILE [--pattern GLOB ...]`

| Option | Meaning |
| --- | --- |
| `SOURCE` | Folders (scanned recursively for `*.mbz`) or individual `.mbz` files |
| `--db` | SQLite file to create or update |
| `--pattern` | Case-insensitive glob on the backup file name; repeatable; a backup is kept if any pattern matches |

**How it works**

1. `iter_members()` opens the backup as a zip (older format) or a streaming tar.gz (`tarfile` mode `r|*`), so even 4 GB backups are read sequentially with low memory use.
2. Members under `files/xx/<sha1>` are file contents. Each new SHA1 (`contenthash`) is passed to `extract_bytes()`, which identifies the format from the file's **bytes** (PDF, OOXML, OpenDocument, H5P, zip/SCORM, OLE legacy Office, RTF, images, media, text) and returns `(kind, status, text)`. A hash already in the `blobs` table is skipped, so a file reused across many backups is extracted once.
3. XML members that carry course structure and content are kept in memory: `moodle_backup.xml`, `files.xml`, `questions.xml`, `course/course.xml`, `course/contentbank.xml`, each `sections/section_N/section.xml` and each activity's main XML (`activities/<mod>_<id>/<mod>.xml`).
4. After the pass, it builds a context map (Moodle `contextid` → activity type, title, section), writes one `items` row per activity, section, course summary and quiz question, and one `file_refs` row per file reference in `files.xml`.
5. Each backup is committed as a single transaction. A backup whose size and modification time are unchanged and whose status is `done` is skipped on the next run.

**Constants**

| Name | Default | Effect |
| --- | --- | --- |
| `MAX_BLOB_BYTES` | 500 MB | Larger files are recorded (`too_large`) but not text-extracted |
| `MAX_TEXT_CHARS` | 3,000,000 | Cap on stored text per item |
| `MAX_ZIP_DEPTH` | 2 | Recursion into zips inside zips |
| `NOISE_TAGS` | set of XML tag names | Fields never indexed as text (format flags, hashes, settings) |
| `PHP_SERIAL_RE` | regex | Skips Moodle's serialized PHP settings strings such as `a:1:{s:10:"printintro";i:1;}` |
| `WANTED_XML`, `ACTIVITY_MAIN_RE`, `SECTION_RE` | | Which XML files are read for text |

**Extraction status values** (`blobs.status`): `ok`, `crude` (legacy Office / RTF string extraction), `no_text_layer` (likely scanned PDF), `no_pdf_library`, `image`, `media`, `too_large`, `too_deep`, `no_text`, `unsupported`, `error: <ExceptionName>`.

**Database schema**

```sql
backups(id, path UNIQUE, size, mtime, course_fullname, course_shortname, backup_date,
        moodle_release, status, error, indexed_at)
blobs(contenthash PRIMARY KEY, kind, size, status, chars)            -- one row per unique file
file_refs(backup_id, contenthash, filename, filepath, component, filearea, contextid,
          itemid, mimetype, filesize, modname, activity_title, section) -- one row per file use
items(id, backup_id, item_type, modname, title, section, xml_path, html) -- activities, sections,
                                                                    -- course summaries, questions
fts USING fts5(body, src UNINDEXED, key UNINDEXED,
               tokenize = 'unicode61 remove_diacritics 2')
    -- src = 'blob' (key = contenthash) or 'item' (key = items.id)
```

The tokenizer is deliberately **not** stemmed. Porter stemming made prefix queries unreliable (`sanitiz*` missed "sanitizer" because the stored token was "sanit"). Use prefix terms (`sanit*`) for word variants.

**Useful queries**

```bash
sqlite3 index.sqlite "SELECT course_shortname, backup_date, status FROM backups ORDER BY 1;"
sqlite3 index.sqlite "SELECT status, kind, COUNT(*) FROM blobs GROUP BY 1,2 ORDER BY 3 DESC;"
sqlite3 index.sqlite "SELECT DISTINCT r.filename, k.course_shortname FROM blobs b
  JOIN file_refs r ON r.contenthash=b.contenthash JOIN backups k ON k.id=r.backup_id
  WHERE b.status='no_text_layer';"   -- scanned PDFs (OCR candidates)
```

---

## mbz_search.py: search and export

**Usage:** `mbz_search.py --db FILE --out FOLDER (--query Q | --terms FILE) [--limit N] [--no-export] [--text]`

| Option | Meaning |
| --- | --- |
| `--query` | SQLite FTS5 query (`OR`, `AND`, `NOT`, `"phrase"`, `prefix*`, `NEAR(a b, 10)`) |
| `--terms` | One term per line, combined with OR. A single word ending in `*` stays a prefix term; everything else is quoted as a phrase. `#` lines are comments |
| `--limit` | Maximum unique files/items returned (default 5000), ranked by BM25 |
| `--no-export` | Write the CSV reports only |
| `--text` | Also write each match's extracted text to `text/` |

**Outputs:** `results.csv` (one row per occurrence), `by_course.csv`, `query.txt` (the exact query, which `mbz_dedupe.py` re-runs), `artifacts/` (one copy per unique file, named `<stem> [<hash8>]<ext>`, with the real extension appended when the name hides the format), `items/` (pages, questions etc. as HTML with a provenance header), `text/`.

Exports stream each needed backup once (`copy_blobs_from_backup()`).

**`results.csv` columns:** `rank, match_type, course_shortname, course_fullname, backup_date, section, activity_type, activity_title, item_or_filename, location_in_course, extraction, size_bytes, snippet, exported_artifact, contenthash, source_backup`.

---

## mbz_dedupe.py: combine duplicates

**Usage:** `mbz_dedupe.py RESULT_FOLDER [...] --db FILE --out FOLDER [--threshold 0.7] [--keep-versions]`

**How it works**

1. Re-runs each folder's `query.txt` against the index to get exact hit identities and which searches found each one. The same index must be used.
2. Exact duplicates are already one row each (keyed by `contenthash`).
3. Texts are normalized (slide/page markers and settings strings removed, lowercased words). Items with 25 or more words (`MIN_WORDS`) get a bottom-k sketch (`SKETCH_K` = 256) of 5-word shingles (`SHINGLE_N`).
4. Pass 1 groups items with identical normalized text, including short ones. Pass 2 compares one representative per group, sorted by length and skipping pairs whose lengths differ more than threefold, and joins pairs whose estimated Jaccard similarity is at least `--threshold`. Groups are merged with union-find.
5. The representative of each cluster is the version with the latest backup date (ties: more text).

**Outputs:** `clusters.csv`, `versions.csv` (with `similarity_to_rep`), `occurrences.csv`, `artifacts/C####...` (representatives; copied from existing search folders where possible, otherwise extracted from the backups), and `versions/` with `--keep-versions`. Cluster IDs (`C0001`…) are assigned per run, so **they change if dedupe is re-run**. Re-run triage and QTI export after any dedupe re-run.

---

## mbz_triage.py: rate and categorize

**Usage:** `mbz_triage.py --db FILE --consolidated FOLDER --terms FILES... [--out FOLDER] [--min-words 40] [--high-words 150] [--high-terms 3] [--include-low]`

**How it works**

- Topic names come from term file names: `<topic>_core.txt` and `<topic>_broad.txt`. Each term is run as its own FTS query to find which clusters contain it.
- **Category:** for files, from the file extension (`FILE_CATEGORY`) and then the detected kind (`KIND_CATEGORY`). For Moodle items, from the activity module (`MOD_CATEGORY`); quiz questions, sections and course summaries have fixed categories. Unknown modules appear as `Other activities (<modname>)`.
- **Value:**
  - **Low:** categories in `ALWAYS_LOW` (wrappers, labels, section and course summaries, quiz shells), fewer than `--min-words` real words (10 for questions), or no core terms and fewer than 2 broad terms.
  - **High:** at least `--high-terms` distinct core terms and at least `--high-words` words. Questions need 2 or more core terms.
  - **Medium:** everything else.
- **Real words** exclude settings strings and, for short items, the item's own title.

**Outputs:** `triage.csv`, `summary.txt`, `browse/1 High|2 Medium[|3 Low]/<topic>/<category>/`. Browse entries are hard links where the file system allows, otherwise copies.

**Extension point:** `MOD_CATEGORY`. Add any plugin seen as "Other activities (x)", such as `kalvidres` (Kaltura video resource), `questionnaire` or `choice`.

---

## mbz_qti_export.py: quiz questions to QTI 1.2

**Usage:** `mbz_qti_export.py --db FILE --consolidated FOLDER --out FOLDER [--tiers High Medium Low] [--group category|topic]`

**How it works**

1. Selects `Quiz questions` rows from `triage.csv` in the chosen tiers and takes each cluster's representative item.
2. For each source backup, makes one streaming pass to read `questions.xml` and the question image files (`file_refs` rows with `component = 'question'`).
3. `find_question()` matches the indexed item by name and category, then by text, **preferring the latest version** (Moodle 4 stores every edit as a version, oldest first).
4. `parse_question()` normalizes the Moodle XML. `build_item()` writes Canvas-flavoured QTI 1.2: `itemmetadata` (`question_type`, `points_possible`), `presentation`, `resprocessing`, `itemfeedback`.
5. `@@PLUGINFILE@@` image links are rewritten to `$IMS-CC-FILEBASE$/Quiz Files/<ident>/<file>` and the images are packaged under `web_resources/Quiz Files/`.

| Moodle type | QTI / Canvas type |
| --- | --- |
| multichoice (single) | `multiple_choice_question` |
| multichoice (multiple) | `multiple_answers_question` |
| truefalse | `true_false_question` |
| shortanswer | `short_answer_question` (100% answers only) |
| numerical | `numerical_question` (with tolerance) |
| essay | `essay_question` |
| match | `matching_question` (distractor answers kept) |
| multianswer, ddwtos, ddimageortext, ddmarker, gapselect, calculated*, random, randomsamatch, description | skipped, reason recorded |

**Outputs:** `qti_<topic>.zip` (`imsmanifest.xml`, one assessment XML per bank, `web_resources/`), `review_<topic>.html`, `questions.csv` (`status, topic, bank, qtype, qti_type, name, category, course, backup_date, cluster, value, core_terms_matched, has_images, backup`).

---

## review_extract.py and review_digest.py: review preparation

`review_extract.py CONSOLIDATED OUT.jsonl [--tiers High Medium] [--include-questions] [--soffice PATH]`
re-extracts text from the selected artifacts. Legacy Office files are converted with LibreOffice when it is available. The run is resumable. Each JSONL line is `{"cluster", "file", "kind", "status", "text" (up to 60,000 characters), "secs"}`.

`review_digest.py --consolidated FOLDER --texts FILE --terms FILES... --out digest.md [--min-density 0] [--outline-chars 500]`
writes, per topic and sorted by core-term hits per 1,000 words, each item's ID, rating, category, title, course sections, density, whether the text contains a copyright or permission notice, and an outline (slide titles, or the opening text).

---

## tests/

`tests/run_tests.sh` builds synthetic backups (`make_fake.py`, `make_versions.py`, `make_questions.py`), runs the whole pipeline in a temporary folder and checks the results (`check_results.py`):

- a mislabeled file found by its contents, and a legacy `.doc` found by rough extraction;
- revisions grouped with the newest kept, and duplicate wrappers merged and rated Low;
- QTI export, including a skipped cloze question, the latest Moodle 4 version and a packaged image;
- digest creation.

It needs `python-docx`, `python-pptx` and `reportlab`. Run it after any code change.
