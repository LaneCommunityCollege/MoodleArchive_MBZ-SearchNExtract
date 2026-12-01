# Search Terms Guide

The keyword lists decide what the search finds. This guide covers how to build, test and refine them for a new subject.

## File format and naming

- One file per topic and level: `terms/<topic>_core.txt` and `terms/<topic>_broad.txt`. Topic names are lowercase with underscores (`medication_safety`). The name becomes folder names, QTI file names and question bank titles (`Medication Safety`).
- One term or phrase per line. Lines starting with `#` are comments.
- A **single word ending in `*`** is a prefix term: `sanit*` matches sanitize, sanitizer, sanitation, sanitary.
- Every other line is matched as an **exact phrase**. `frozen dessert` does not match "frozen desserts", so list both forms.
- `*` inside a phrase does nothing. Write `frozen dessert` and `frozen desserts`, not `frozen dessert*`.
- Matching ignores case and accents (`creme brulee` matches "Crème Brûlée"). Hyphens split words (`cross contamination` matches "cross-contamination").
- Words are **not** stemmed: `dessert` does not match "desserts".
- Keep only active lists in `terms/`. The scripts read `terms/*.txt`, and any extra file becomes an extra topic.

## Core and broad lists

| List | Purpose | Typical size | Example (food safety) |
| --- | --- | --- | --- |
| **Core** | Terms specific enough that a match almost always means the topic is being taught | 40–70 terms | HACCP, danger zone, TCS, ServSafe, three compartment sink, salmonella |
| **Broad** | General terms that catch more material but also appear in unrelated courses | 15–30 terms | thermometer*, cooling, allergen*, hygiene, receiving |

Triage leans on the core list: High needs several distinct core terms. Broad-only matches end up Medium or Low. Run the core list first, look at `by_course.csv` to see which courses carry the topic, then use the broad list to fill gaps.

## Where to find terms

1. **Course outlines and outcomes** (CCOGs, syllabi) for the proposed course and its predecessors.
2. **Textbook tables of contents and glossaries**, including editions the program used in the past.
3. **Certification and regulatory vocabulary** for the field (for Culinary: ServSafe, FDA Food Code).
4. **Older terminology.** A ten-year archive uses older words. Culinary kept "potentially hazardous food" alongside its replacement, "TCS".
5. **Faculty.** A 15-minute review by an instructor in the subject routinely adds terms an outsider would miss.
6. **The results themselves.** Read the top matches and add the specific vocabulary they use.

## Pitfalls

- **Prefixes that over-match:** `tart*` also matches "tartare" and "tartar sauce"; `virus*` matches IT documents; `cell*` matches "cellar" and "cellular". Prefer the exact words, or a longer prefix.
- **Short acronyms:** they can collide with unrelated words or course codes. Check the results for any acronym shorter than four letters.
- **Words used everywhere in the program:** "temperature" or "plate" in a culinary archive, or "patient" in a nursing archive. Keep them out of core lists.
- **Very generic broad terms** (like `sanit*` for Culinary) match syllabi and score sheets in nearly every course. That is acceptable in a broad list, because triage rates those items low, but expect noise.

## Testing a list

```bash
python3 mbz_search.py --db program.sqlite --out results/test_core --terms terms/<topic>_core.txt --no-export
```

1. Open `by_course.csv`. Do the expected courses appear near the top?
2. Read the first 30 rows of `results.csv` (they are ranked) and the `snippet` column. Each matched term is shown in `[[double brackets]]`.
3. To see which terms produce noise, test a single term: `--query 'cell*'`.
4. Add, remove and re-run. Searches are fast because they query the index, not the backups.

## Targeted queries

For narrow needs, `--query` accepts FTS5 syntax:

```bash
--query 'NEAR(thermometer* calibrat*, 10)'              # words close together
--query 'NEAR(plat* dessert*, 8) OR "plated dessert"'   # combine with phrases
--query 'sanit* NOT syllabus'                           # exclude a word
```

These are not used by triage, which works from the term files. They are best used to answer specific questions or to test ideas before adding terms to a list.

## Template

```
# <Topic> - CORE (specific terms, low noise)
# One term or phrase per line. A trailing * matches word variants (single words only).
<specific concept 1>
<specific concept 2>
<named standard, certification or framework>
<older name for the same concept>
<distinctive technique>*

# <Topic> - BROAD (more matches, more noise)
<general concept>
<general concept>*
```

The Culinary lists in `terms/` are complete working examples.
