# AI-Assisted Review and Instructor Documents

This document covers the last stage of the process: turning the triaged results into something instructors can use. For Culinary, that work was done with Claude (Anthropic's AI model) working directly on the results folder, with ATC review. The same steps can be done by a person, using the digest instead of opening every file.

## What AI did and did not do

| Stage | Done by | Notes |
| --- | --- | --- |
| Writing the scripts | Claude, with the ATC directing and testing | Code is deterministic and is checked by the synthetic test suite (`tests/run_tests.sh`) |
| Indexing, searching, de-duplicating, rating, QTI export | Scripts | No AI judgment involved; results trace back to specific backups |
| Sorting High and Medium items into units | Claude | Based on the digest (slide titles, opening text, term density, course sections), not a full read of every slide |
| Writing the inventory and the instructor guide | Claude, reviewed and edited by the ATC | The ATC set the scope, tone and what to include |
| Course content | Nobody | No course material was generated. Every artifact is original Lane content copied from the backups |

## Governance

- Only scrubbed course content was read. No student data was in the backups at this stage.
- Text the AI reads is sent to Anthropic for processing. Confirm this fits Lane's AI guidance for the program before starting, especially for publisher-licensed materials.
- Both instructor documents carry a disclaimer that the groupings and recommendations are AI-assisted and must be checked by faculty.

## Method used for Culinary

1. **Prepare:** run `review_extract.py` and `review_digest.py` on the consolidated folder (332 High/Medium non-question clusters for Culinary).
2. **Select:** items with meaningful core-term density, or from the subject's core course, were read in detail. Items that matched only one generic term (for example syllabi from other courses, lab score sheets, regional cuisine lectures that mention "sanitation" once) were left out of the inventory. That brought 332 clusters down to 120 listed items.
3. **Map to units:** items were grouped into units that fit a typical course outline for each topic. For Culinary that meant 11 food safety units, following the ServSafe chapter sequence the existing course used, and 7 plated dessert units.
4. **Note currency issues:** for example older textbook editions, outdated regulatory facts (allergen counts) and terminology changes. Some of these needed a web check of the current state, such as the current ServSafe edition. Cite those sources in the document.
5. **Verify:** every cluster ID, course and term range in the draft was checked by script against `triage.csv` before release. The first draft had errors (an item count of "about 150" when the true figure was 120, several term ranges too narrow, and a file-size example that was wrong), which is why this step is not optional.
6. **Write for the audience:** a detailed inventory for curriculum work, and a shorter guide for instructors that explains the process without technical detail.

## Documents produced

### 1. Curriculum inventory (for faculty curriculum work)

- **Overview:** what exists for each topic, in two or three paragraphs, and how to read the tables.
- **One section per proposed course**, opening with a lead paragraph naming the source courses, then one table per unit with the columns **ID | Item | Course & terms | Notes**. Notes cover currency, format and anything to check.
- **Gaps and recommendations:** thin areas, outdated content, licensing questions and suggested next steps.
- **Method and caveats**, then sources.

### 2. Instructor guide (handoff)

- A disclaimer at the top (wording below).
- **What we found:** the overview, plus a table of the textbooks and editions found in the archive.
- **What's in the shared folder:** a folder table, file naming, how to judge an item's age from course terms.
- **Opening the files:** download before opening, embedded video and narration, older formats.
- **How the archive was searched:** plain-language steps, with a keyword-examples table.
- **Where AI was and wasn't used:** a table like the one above.
- **Quiz questions:** why they were handled separately, what was and wasn't converted, how to review them.
- **What to check, and next steps.**

Disclaimer used:

> **Please read first:** this guide and the companion inventory were prepared with Claude, an AI model made by Anthropic. The grouping of materials, ratings and recommendations are Claude's suggestions, not decisions. Please check each item's accuracy, currency and fit before using it in a course.

Writing notes from the Culinary review:

- Instructors are the authors of most of this material, so there is no need for notes on who authored what. Licensing notes for publisher or certification-body materials are still useful.
- Keep the language plain and specific. Avoid stock phrases and inflated wording.
- Describe dates as course terms (Sp14 = Spring 2014), not backup dates.

## Reusable prompts

**Unit mapping** (give the assistant `digest.md`, `triage.csv` and the proposed course descriptions):

> You are helping [program] faculty find existing material for a proposed course, [course name], described as: [description or outline]. `digest.md` lists every candidate item from our archived Moodle courses, with ID, rating, type, course sections, term density and an outline. Group the relevant items into the units a course like this would normally have. For each unit, give a table with ID, item, course and terms, and a short note on currency or fit. Leave out items that only mention the topic in passing, and say how many you left out and why. Use only IDs, courses and terms that appear in `digest.md` or `triage.csv`. Flag gaps where a unit has little or only old material.

**Verification** (run on the draft before sharing):

> Check every cluster ID in this draft against `triage.csv`: that it exists, and that the course and term range stated matches the `courses` column. List every mismatch and every count that does not match the data.

**Instructor guide:**

> Write a handoff guide for [program] instructors who will receive the shared folder. Explain what was found, how the materials are organized, how to open them, how the search was done (plain language), where AI was and wasn't used, why quiz questions were exported separately, and what they should check. Start with a disclaimer that the recommendations come from an AI model and need checking. Keep it non-technical and avoid stock phrasing.

## Running the review with an agent

An AI assistant that can run commands where the results live (for example Claude Code, or the Claude desktop app with the folder connected) can do steps 1–5 above itself. It runs the extraction, reads the digest, opens borderline files and re-runs searches with new terms. This works better than uploading files to a chat, because the review is iterative. Only the consolidated folder and index need to be reachable; the backups are needed only for re-exports.

During the Culinary run, long commands on the connected computer stopped when the computer slept or the connection dropped. Run long steps with a keep-awake command and keep every step resumable, as these scripts are.
