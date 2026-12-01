# Run Log: Culinary Arts, November 2026

A record of the first use of these tools. Use it as a reference for what to expect from a full run.

## Request

The Culinary program asked for existing material to support two proposed courses: **Food Safety & Sanitation** and **Plated Desserts**. The source was about ten years of Culinary Moodle course backups from the offline archive (Moodle 3 through 4.5). The backups ranged from empty course shells to single courses of 3–4 GB.

## Environment

| Stage | Machine | Python | Notes |
| --- | --- | --- | --- |
| Indexing, search, dedupe, triage, QTI | ATC Mac | Homebrew Python 3.14 in a venv (`pip install pymupdf`) | `pip` outside a venv failed with PEP 668 "externally-managed-environment" |
| Review extraction | Linux VM on the same Mac (Claude desktop app) | Python 3.10 with pypdf and LibreOffice | LibreOffice converted 99 legacy .ppt, 28 .doc and 2 .xls files to clean text |

The backups were in `SearchAcrossArchives/ca_courses/`, next to the scripts.

## Commands

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install pymupdf
caffeinate -i python3 mbz_index.py ca_courses --db culinary.sqlite
for t in food_safety_core food_safety_broad plated_desserts_core plated_desserts_broad; do
  python3 mbz_search.py --db culinary.sqlite --out results/${t/plated_desserts/desserts} --terms terms/$t.txt --text
done
python3 mbz_dedupe.py --db culinary.sqlite --out results/consolidated \
  results/food_safety_core results/food_safety_broad results/desserts_core results/desserts_broad
python3 mbz_triage.py --db culinary.sqlite --consolidated results/consolidated --terms terms/*.txt
python3 mbz_qti_export.py --db culinary.sqlite --consolidated results/consolidated \
  --out results/qti --tiers High Medium --group topic
```

The `qti/` output folder was then placed inside the consolidated folder for sharing. The review extraction was run on the consolidated folder (the steps that `review_extract.py` now performs).

## Results

**Coverage (unique files in the index):**

| Status | Kind | Files | Size |
| --- | --- | --- | --- |
| ok | pptx | 152 | 5,878 MB |
| ok | docx | 207 | 8.5 MB |
| ok | pdf | 133 | 182 MB |
| ok | xlsx | 48 | 2.8 MB |
| ok | text, zip, OpenDocument, html | 6 | 6 MB |
| crude | legacy Office (.ppt/.doc/.xls) | 344 | 759 MB |
| no_text_layer | pdf (likely scanned) | 26 | 47 MB |
| image | image | 113 | 213 MB |
| media | audio/video | 43 | 8,337 MB |

**Search matches (unique files/items):** food safety core 2,858; food safety broad 2,466; plated desserts core 1,218; plated desserts broad 2,959.

**Consolidation:** 7,592 unique files/items became 3,388 clusters, 787 of which had more than one version. The representative artifacts totaled 4.32 GB.

**Triage:**

| Value | Total | Of which quiz questions |
| --- | --- | --- |
| High | 328 | 233 (166 food safety, 67 plated desserts) |
| Medium | 862 | 625 (407 food safety, 218 plated desserts) |
| Low | 2,198 | 1,246 |

**Review:** 332 High/Medium non-question clusters (about 2.7 GB) were reviewed, and 120 were listed in the inventory: 11 food safety units and 7 plated dessert units.

## Findings (summary)

- **Food safety:** CA 175 Food Service Sanitation and Safety already existed as a complete online course (Spring 2014–Fall 2021, ServSafe-based). It survives in three versions, keyed to the ServSafe Coursebook 5th–7th editions; the current academic edition is the 8th.
- **Plated desserts:** the components are well covered (CA 163C, CA 163, CA 121, CA 294), and the Spring 2026 CA 163C decks are the newest. Plating and composition is the main gap: three decks, last used in Spring 2021.

## Documents delivered

- *Culinary Curriculum Inventory: Food Safety & Plated Desserts*: unit-by-unit tables.
- *Culinary Archive Review: Guide for Instructors*: handoff guide with an AI disclaimer.
- The shared folder: `browse/`, `qti/`, `triage.csv`, `occurrences.csv`. `artifacts/` was left out because it duplicates `browse/` plus Low items.

## Issues met and how they were resolved

| Issue | Resolution |
| --- | --- |
| `pip install` blocked on macOS | Virtual environment |
| Searches failed with `FileNotFoundError` | Term files had downloaded to the wrong folder; moved them into `terms/` |
| Stemming broke prefix searches (`sanit*` missed "sanitizer") | Index switched to an unstemmed tokenizer before the real run |
| Thousands of near-empty "wrapper" activities (for example a File activity whose only text was its title plus a settings string) rated as relevant, and not merged | Settings strings filtered; identical short items merged; wrappers, labels and section text always rated Low (`mbz_triage.py`) |
| Moodle 4 question versions: the first export took an old version of an edited question | Exporter prefers the latest matching version (covered by the test suite) |
| QTI elements out of the conventional order | Reordered to itemmetadata, presentation, resprocessing, itemfeedback |
| Long review extraction stopped when the computer's connection dropped | Script made resumable and run in short chunks |
| Kaltura video resources (`kalvidres`) appeared as "Other activities" | Left as is (rated Low). Add to `MOD_CATEGORY` in future runs |

## Open follow-ups at handoff

- Test-import a QTI package into a Canvas sandbox, including a question with an image.
- Confirm ServSafe instructor or academic licensing before reusing CA 175 handouts and slides.
- Faculty review of the inventory: keep, update or drop each item.
- Plan a new plating and composition unit.
- Optional: OCR for the 26 scanned PDFs; check the Kaltura library for plating demonstrations.
