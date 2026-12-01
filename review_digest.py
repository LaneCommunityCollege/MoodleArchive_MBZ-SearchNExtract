#!/usr/bin/env python3
"""
review_digest.py - Turn the extracted text from review_extract.py into a compact,
readable digest for the unit-mapping review (by a person or by an AI assistant).

For every High/Medium non-question cluster it lists, grouped by topic and sorted by
how densely the item uses that topic's CORE terms:
    ID | rating | type | title | course sections | term density | notices found
    followed by an outline: slide titles for presentations, the opening text otherwise.

Reading this digest is far cheaper than opening hundreds of files, and it is enough to
sort most items into units. Open the actual files for anything borderline.

Usage:
    python3 review_extract.py results/consolidated review/texts.jsonl
    python3 review_digest.py --consolidated results/consolidated --texts review/texts.jsonl \
        --terms terms/*.txt --out review/digest.md

Options:
    --min-density 0     only list items at or above this many core-term hits per 1,000 words
    --outline-chars 500 length of the outline printed for each item
"""

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

NOTICE_RE = re.compile(r"(©|copyright|reproducible for instructional use|all rights reserved)", re.I)


def norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def load_terms(paths):
    topics = defaultdict(lambda: {"core": [], "broad": []})
    for p in paths:
        m = re.match(r"(.+?)_(core|broad)$", p.stem)
        if not m:
            sys.exit(f"Term file {p.name} must be named <topic>_core.txt or <topic>_broad.txt")
        for line in p.read_text(encoding="utf-8").splitlines():
            t = line.strip()
            if t and not t.startswith("#"):
                topics[m.group(1)][m.group(2)].append(norm(t))
    return topics


def term_pattern(t: str):
    if t.endswith("*"):
        return re.compile(r"\b" + re.escape(t[:-1]) + r"\w*")
    return re.compile(r"\b" + re.escape(t) + r"\b")


def term_codes(courses: str) -> str:
    """'CA 101 F21 (Instructor 12345); CA 101 Su21 (...)' -> 'CA 101 F21, CA 101 Su21'"""
    out = []
    for c in courses.split("; "):
        m = re.match(r"(.+?\b(?:F|W|Sp|Su)\d\d)\b", c)
        v = (m.group(1) if m else c.split(" (")[0]).strip()
        if v not in out:
            out.append(v)
    return ", ".join(out)


def outline(text: str, limit: int) -> str:
    slides = re.findall(r"\[Slide \d+\] ([^\n]{0,60})", text)
    seen = []
    for s in slides:
        s = s.strip()
        if s and s not in seen:
            seen.append(s)
    body = " / ".join(seen) if seen else re.sub(r"\s+", " ", text)
    return body[:limit]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--consolidated", required=True, type=Path)
    ap.add_argument("--texts", required=True, type=Path, help="JSONL written by review_extract.py")
    ap.add_argument("--terms", required=True, nargs="+", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--min-density", type=float, default=0.0)
    ap.add_argument("--outline-chars", type=int, default=500)
    args = ap.parse_args()

    triage = {r["cluster"]: r for r in csv.DictReader(open(args.consolidated / "triage.csv", encoding="utf-8-sig"))}
    texts = {}
    for line in open(args.texts, encoding="utf-8"):
        rec = json.loads(line)
        texts[rec["cluster"]] = rec
    topics = load_terms(args.terms)
    patterns = {t: [term_pattern(x) for x in v["core"]] for t, v in topics.items()}

    rows = defaultdict(list)
    for cid, rec in texts.items():
        tri = triage.get(cid)
        if not tri:
            continue
        topic = tri["best_topic"]
        if topic not in patterns:
            continue
        tx = norm(rec.get("text", ""))
        words = max(len(tx.split()), 1)
        hits = sum(len(p.findall(tx)) for p in patterns[topic])
        density = round(1000 * hits / words, 1)
        if density < args.min_density:
            continue
        rows[topic].append({
            "id": cid, "value": tri["value"], "category": tri["category"], "title": tri["representative"],
            "courses": term_codes(tri["courses"]), "density": density, "hits": hits, "words": words,
            "notice": "yes" if NOTICE_RE.search(rec.get("text", "")) else "",
            "status": rec.get("status", ""), "outline": outline(rec.get("text", ""), args.outline_chars)})

    lines = ["# Review digest", "",
             "Sorted by core-term density (hits per 1,000 words). 'notice' = the text contains a "
             "copyright or permission notice.", ""]
    for topic, items in sorted(rows.items()):
        items.sort(key=lambda r: -r["density"])
        lines += [f"## {topic} ({len(items)} items)", ""]
        for r in items:
            lines.append(f"### {r['id']} | {r['value']} | {r['category']} | {r['title']}")
            lines.append(f"- Courses: {r['courses']}")
            lines.append(f"- Density: {r['density']} ({r['hits']} hits / {r['words']} words) | "
                         f"extraction: {r['status']} | notice: {r['notice'] or 'none found'}")
            lines.append(f"- Outline: {r['outline']}")
            lines.append("")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {args.out}: " + ", ".join(f"{t} {len(v)}" for t, v in sorted(rows.items())))


if __name__ == "__main__":
    main()
