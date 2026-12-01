#!/usr/bin/env python3
"""
mbz_triage.py - Sort consolidated results (from mbz_dedupe.py) by resource type and
estimated reuse value, so reviewers start with the material most worth reusing.

For every cluster it works out:
  category     what kind of resource it is: Presentations, Documents, Spreadsheets,
               Interactive (H5P/SCORM), Pages & Books, Assignments, Quiz questions,
               Forum prompts, Labels & section text, Activity wrappers, ...
  topic        which topic(s) it matches, based on which term lists hit it
  core_terms   how many DISTINCT core terms it contains (breadth of coverage)
  words        how much real text it holds (settings strings and titles excluded)
  value        High / Medium / Low (rules below)

Value rules (tunable with the options shown):
  Low     Activity wrappers (a File/URL/Folder activity whose content is the attached file,
          listed separately), labels, section and course summaries, quiz-settings shells,
          or anything with fewer than --min-words of real text, or broad-only matches with
          fewer than 2 distinct terms.
  High    at least --high-terms distinct core terms AND at least --high-words words
          (quiz questions: at least 2 distinct core terms, since questions are short).
  Medium  everything else.

Output (inside the consolidated folder unless --out is given):
    triage.csv                  every cluster with category, topic, scores and value, sorted
                                High -> Low, then by core-term breadth
    summary.txt                 counts by value x category x topic
    browse/1 High/<Category>/   hard links to the artifacts (no extra disk space), so faculty
    browse/2 Medium/<Category>/ can open folders instead of filtering a spreadsheet.
                                Low-value items are only in triage.csv unless --include-low.

Usage:
    python3 mbz_triage.py --db culinary.sqlite --consolidated results/consolidated --terms terms/*.txt
"""

import argparse
import csv
import os
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mbz_dedupe import words_of  # noqa: E402

FILE_CATEGORY = {
    ".ppt": "Presentations", ".pptx": "Presentations", ".pps": "Presentations", ".ppsx": "Presentations",
    ".odp": "Presentations", ".key": "Presentations",
    ".doc": "Documents", ".docx": "Documents", ".odt": "Documents", ".rtf": "Documents",
    ".txt": "Documents", ".htm": "Documents", ".html": "Documents", ".pdf": "Documents (PDF)",
    ".xls": "Spreadsheets", ".xlsx": "Spreadsheets", ".ods": "Spreadsheets", ".csv": "Spreadsheets",
    ".h5p": "Interactive (H5P, SCORM)", ".zip": "Interactive (H5P, SCORM)",
}
KIND_CATEGORY = {"pptx": "Presentations", "docx": "Documents", "pdf": "Documents (PDF)",
                 "xlsx": "Spreadsheets", "h5p": "Interactive (H5P, SCORM)",
                 "scorm_or_ims": "Interactive (H5P, SCORM)", "opendocument": "Documents",
                 "html": "Documents", "text": "Documents", "rtf": "Documents", "zip": "Other files"}
MOD_CATEGORY = {
    "page": "Pages & Books", "book": "Pages & Books", "lesson": "Pages & Books",
    "wiki": "Pages & Books", "glossary": "Pages & Books", "imscp": "Pages & Books",
    "assign": "Assignments", "assignment": "Assignments", "workshop": "Assignments",
    "forum": "Forum prompts", "hsuforum": "Forum prompts",
    "quiz": "Quiz settings (shell)", "label": "Labels & section text",
    "resource": "Activity wrappers", "url": "Activity wrappers", "folder": "Activity wrappers",
    "h5pactivity": "Activity wrappers", "hvp": "Interactive (H5P, SCORM)", "scorm": "Activity wrappers",
}
ALWAYS_LOW = {"Activity wrappers", "Labels & section text", "Section & course summaries",
              "Quiz settings (shell)"}


def single_term_query(t: str) -> str:
    return t if (t.endswith("*") and " " not in t) else '"' + t.replace('"', "") + '"'


def load_terms(paths):
    """{topic: {'core': [terms], 'broad': [terms]}} from files named <topic>_core.txt / <topic>_broad.txt"""
    topics = defaultdict(lambda: {"core": [], "broad": []})
    for p in paths:
        m = re.match(r"(.+?)_(core|broad)$", p.stem)
        if not m:
            sys.exit(f"Term file {p.name} must be named <topic>_core.txt or <topic>_broad.txt")
        for line in p.read_text(encoding="utf-8").splitlines():
            t = line.strip()
            if t and not t.startswith("#"):
                topics[m.group(1)][m.group(2)].append(t)
    return topics


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--consolidated", required=True, type=Path, help="mbz_dedupe.py output folder")
    ap.add_argument("--terms", required=True, nargs="+", type=Path, help="term files, e.g. terms/*.txt")
    ap.add_argument("--out", type=Path, help="output folder (default: the consolidated folder)")
    ap.add_argument("--min-words", type=int, default=40)
    ap.add_argument("--high-words", type=int, default=150)
    ap.add_argument("--high-terms", type=int, default=3)
    ap.add_argument("--include-low", action="store_true", help="also link Low items into browse/")
    args = ap.parse_args()

    con = args.consolidated
    out = args.out or con
    db = sqlite3.connect(args.db)
    clusters = list(csv.DictReader(open(con / "clusters.csv", encoding="utf-8-sig")))
    versions = list(csv.DictReader(open(con / "versions.csv", encoding="utf-8-sig")))

    # cluster -> member ids;  member id -> fts rowid
    members = defaultdict(list)
    for v in versions:
        members[v["cluster"]].append(v["id"])
    rowid_of = {}
    for rowid, src, key in db.execute("SELECT rowid, src, key FROM fts"):
        rowid_of[key if src == "blob" else f"item:{key}"] = rowid

    # term -> set of fts rowids containing it
    topics = load_terms(args.terms)
    print("Scoring terms:", ", ".join(f"{t} ({len(v['core'])} core / {len(v['broad'])} broad)"
                                      for t, v in topics.items()))
    hits = {}
    for topic, lv in topics.items():
        for level, terms in lv.items():
            for t in terms:
                try:
                    rows = db.execute("SELECT rowid FROM fts WHERE fts MATCH ?", (single_term_query(t),))
                    hits[(topic, level, t)] = {r[0] for r in rows}
                except sqlite3.OperationalError:
                    print(f"  skipped unparseable term: {t!r}")

    rows_out = []
    for c in clusters:
        cid = c["cluster"]
        ids = members[cid]
        rep_id = next((v["id"] for v in versions if v["cluster"] == cid and v["is_representative"] == "yes"), ids[0])
        rep_rowid = rowid_of.get(rep_id)
        cluster_rowids = {rowid_of[i] for i in ids if i in rowid_of}

        # category
        if rep_id.startswith("item:"):
            item = db.execute("SELECT item_type, modname FROM items WHERE id=?", (int(rep_id[5:]),)).fetchone()
            itype, modname = item if item else ("", "")
            if itype == "question":
                category = "Quiz questions"
            elif itype in ("section", "course_summary"):
                category = "Section & course summaries"
            else:
                category = MOD_CATEGORY.get(modname, f"Other activities ({modname})")
        else:
            ext = Path(c["representative"]).suffix.lower()
            category = FILE_CATEGORY.get(ext) or KIND_CATEGORY.get(c["type"], "Other files")

        # real words in the representative (settings strings removed, title excluded)
        body = db.execute("SELECT body FROM fts WHERE rowid=?", (rep_rowid,)).fetchone()[0] if rep_rowid else ""
        words = words_of(body)
        title_words = set(words_of(c["representative"]))
        real_words = len([w for w in words if w not in title_words]) if len(words) < 60 else len(words)

        # distinct terms matched by ANY version in the cluster
        per_topic = {}
        for topic in topics:
            core = sorted(t for (tp, lv, t), s in hits.items() if tp == topic and lv == "core" and s & cluster_rowids)
            broad = sorted(t for (tp, lv, t), s in hits.items() if tp == topic and lv == "broad" and s & cluster_rowids)
            if core or broad:
                per_topic[topic] = (core, broad)
        if not per_topic:
            continue
        best_topic = max(per_topic, key=lambda t: (len(per_topic[t][0]), len(per_topic[t][1])))
        core_n = len(per_topic[best_topic][0])
        broad_n = len(per_topic[best_topic][1])

        # value
        if category in ALWAYS_LOW or real_words < (10 if category == "Quiz questions" else args.min_words):
            value = "Low"
        elif core_n == 0 and broad_n < 2:
            value = "Low"
        elif category == "Quiz questions":
            value = "High" if core_n >= 2 else "Medium"
        elif core_n >= args.high_terms and real_words >= args.high_words:
            value = "High"
        else:
            value = "Medium"

        rows_out.append({
            "value": value, "category": category, "topic": "; ".join(sorted(per_topic)),
            "best_topic": best_topic, "core_terms": core_n, "broad_terms": broad_n, "words": real_words,
            "cluster": cid, "representative": c["representative"], "versions": c["versions"],
            "courses": c["courses"], "first_used": c["first_used"], "last_used": c["last_used"],
            "latest_course": c["latest_course"], "latest_section": c["latest_section"],
            "latest_activity": c["latest_activity"], "extraction": c["extraction"],
            "core_terms_matched": "; ".join(per_topic[best_topic][0]),
            "broad_terms_matched": "; ".join(per_topic[best_topic][1][:15]),
            "artifact": c["artifact"]})

    order = {"High": 0, "Medium": 1, "Low": 2}
    rows_out.sort(key=lambda r: (order[r["value"]], r["category"], -r["core_terms"], -r["words"]))

    out.mkdir(parents=True, exist_ok=True)
    with open(out / "triage.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)

    # browse/ folders of hard links (fall back to copies across volumes)
    browse = out / "browse"
    if browse.exists():
        shutil.rmtree(browse)
    linked = 0
    for r in rows_out:
        if r["value"] == "Low" and not args.include_low:
            continue
        src = con / r["artifact"]
        if not src.exists():
            continue
        tier = {"High": "1 High", "Medium": "2 Medium", "Low": "3 Low"}[r["value"]]
        d = browse / tier / r["best_topic"] / r["category"]
        d.mkdir(parents=True, exist_ok=True)
        dest = d / src.name
        try:
            os.link(src, dest)
        except OSError:
            shutil.copy2(src, dest)
        linked += 1

    # summary
    lines = []
    tally = Counter((r["value"], r["best_topic"], r["category"]) for r in rows_out)
    for value in ("High", "Medium", "Low"):
        n = sum(v for (val, _, _), v in tally.items() if val == value)
        lines.append(f"{value}: {n} clusters")
        for (val, topic, cat), cnt in sorted(tally.items(), key=lambda kv: (kv[0][1], -kv[1])):
            if val == value:
                lines.append(f"    {topic:<20} {cat:<30} {cnt:>6}")
    summary = "\n".join(lines)
    (out / "summary.txt").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    print(f"\ntriage.csv written; {linked} artifacts linked into {browse}/")


if __name__ == "__main__":
    main()
