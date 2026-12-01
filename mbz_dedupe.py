#!/usr/bin/env python3
"""
mbz_dedupe.py - Consolidate one or more mbz_search.py result folders into a single,
de-duplicated set of artifacts.

Two kinds of duplicates are handled:
  1. Exact duplicates   - the same file (same SHA1 contenthash) found by several searches
                          or used in many backups. Kept once.
  2. Near-duplicates    - revised versions of the same material across terms: a deck with a
                          few slides changed, a PDF export of a PowerPoint, the same Moodle
                          page re-saved each term. Detected by comparing the extracted TEXT
                          (word 5-gram overlap), not file names. Grouped into one "cluster";
                          the most recently used version is kept as the representative.

Nothing is lost: every version and every course/backup occurrence stays in the CSV reports.

Output folder:
    clusters.csv      one row per cluster (= one distinct piece of material): representative
                      file, how many versions, which searches matched it, courses, date range
    versions.csv      one row per version in each cluster, with similarity to the representative
    occurrences.csv   one row per course/backup where any version appears (full provenance)
    artifacts/        one file per cluster: the representative (latest) version
    versions/         (with --keep-versions) all other versions, one subfolder per cluster

Usage:
    python3 mbz_dedupe.py --db culinary.sqlite --out results/consolidated \\
        results/food_safety_core results/food_safety_broad results/desserts_core results/desserts_broad

Options:
    --threshold 0.7     similarity (0-1) needed to treat two items as versions of each other.
                        Raise it (0.85) if unrelated material is being grouped; lower it (0.55)
                        if obvious revisions are not being grouped.
    --keep-versions     also copy every non-representative version into versions/
"""

import argparse
import csv
import heapq
import html
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mbz_search import KIND_EXT, copy_blobs_from_backup, safe, unique_path  # noqa: E402

SKETCH_K = 256          # bottom-k sketch size for similarity estimates
SHINGLE_N = 5           # words per shingle
MIN_WORDS = 25          # items shorter than this are only de-duplicated exactly

MARKER_RE = re.compile(r"\[(?:Slide \d+(?: notes)?|Page \d+|[^\]\n]{1,200}\.[A-Za-z0-9]{1,5})\]")
WORD_RE = re.compile(r"\w+", re.UNICODE)
PHP_SERIAL_RE = re.compile(r"\b[aO]:\d+:\{[^\n]*?\}(?=\s|$)")   # Moodle settings strings, not content


# --------------------------------------------------------------------------- similarity

def words_of(text: str):
    return WORD_RE.findall(MARKER_RE.sub(" ", PHP_SERIAL_RE.sub(" ", text)).lower())


def sketch_of(words):
    if len(words) < SHINGLE_N:
        return []
    sh = {hash(tuple(words[i:i + SHINGLE_N])) for i in range(len(words) - SHINGLE_N + 1)}
    return heapq.nsmallest(SKETCH_K, sh)


def similarity(a_list, a_set, b_list, b_set):
    """Estimated Jaccard similarity of two documents from their bottom-k sketches."""
    if not (a_set & b_set):
        return 0.0
    union_k = heapq.nsmallest(SKETCH_K, a_set | b_set)
    inter = sum(1 for x in union_k if x in a_set and x in b_set)
    return inter / len(union_k)


class UnionFind:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+", type=Path, help="mbz_search.py result folders to consolidate")
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--threshold", type=float, default=0.7)
    ap.add_argument("--keep-versions", action="store_true")
    args = ap.parse_args()

    db = sqlite3.connect(args.db)
    out = args.out
    if out.exists() and any(out.iterdir()):
        sys.exit(f"Output folder {out} is not empty - choose a new folder.")
    out.mkdir(parents=True, exist_ok=True)

    backups = {r[0]: {"path": r[1], "short": r[2] or "", "full": r[3] or "", "date": r[4] or ""}
               for r in db.execute("SELECT id, path, course_shortname, course_fullname, backup_date FROM backups")}

    # ---- 1. Re-run each folder's saved query to get exact hit identities + which search found them
    hits = {}            # (src, key) -> {"rowid": fts rowid, "searches": set()}
    existing_files = {}  # hash8 -> existing exported artifact path (to copy instead of re-extracting)
    for folder in args.results:
        qfile = folder / "query.txt"
        if not qfile.exists():
            sys.exit(f"{folder} has no query.txt - is it an mbz_search.py result folder?")
        query = qfile.read_text(encoding="utf-8").strip()
        rows = db.execute("SELECT src, key, rowid FROM fts WHERE fts MATCH ?", (query,)).fetchall()
        for src, key, rowid in rows:
            hits.setdefault((src, key), {"rowid": rowid, "searches": set()})["searches"].add(folder.name)
        adir = folder / "artifacts"
        if adir.is_dir():
            for f in adir.iterdir():
                m = re.search(r"\[([0-9a-f]{8})\]", f.name)
                if m:
                    existing_files.setdefault(m.group(1), f)
        print(f"{folder.name}: {len(rows)} matches")
    print(f"{len(hits)} unique files/items across all searches (exact duplicates already merged)")

    # ---- 2. Load metadata, text sketches, and provenance for every unique hit
    members = []
    for (src, key), h in hits.items():
        body = db.execute("SELECT body FROM fts WHERE rowid=?", (h["rowid"],)).fetchone()[0] or ""
        words = words_of(body)
        m = {"src": src, "key": key, "searches": h["searches"], "nwords": len(words)}
        if src == "blob":
            refs = db.execute(
                "SELECT r.backup_id, r.filename, r.modname, r.activity_title, r.section, b.kind, b.size, b.status "
                "FROM file_refs r JOIN blobs b ON b.contenthash=r.contenthash WHERE r.contenthash=?",
                (key,)).fetchall()
            if not refs:
                continue
            m.update(kind=refs[0][5], size=refs[0][6], extraction=refs[0][7],
                     name=max((r[1] for r in refs), key=len),
                     occurrences=[{"backup_id": r[0], "filename": r[1], "activity_type": r[2],
                                   "activity_title": r[3], "section": r[4]} for r in refs])
        else:
            r = db.execute("SELECT backup_id, item_type, modname, title, section, xml_path, html FROM items WHERE id=?",
                           (int(key),)).fetchone()
            if not r:
                continue
            m.update(kind=r[1], size=len(r[6] or ""), extraction="ok", name=r[3] or r[1], html=r[6],
                     xml_path=r[5], item_type=r[1],
                     occurrences=[{"backup_id": r[0], "filename": r[3], "activity_type": r[2],
                                   "activity_title": r[3], "section": r[4]}])
        m["last_date"] = max(backups[o["backup_id"]]["date"] for o in m["occurrences"])
        m["first_date"] = min(backups[o["backup_id"]]["date"] for o in m["occurrences"])
        s = sketch_of(words) if len(words) >= MIN_WORDS else []
        m["sk_list"], m["sk_set"] = s, set(s)
        m["exact_key"] = tuple(s) if s else ("short", " ".join(words))
        members.append(m)

    # ---- 3. Near-duplicate clustering
    n = len(members)
    uf = UnionFind(n)
    print(f"Comparing {n} items for duplicates (near-duplicate threshold {args.threshold}) ...")
    # Pass 1: identical text, including short items (the same page, label or question re-saved each term)
    by_sig = defaultdict(list)
    for i in range(n):
        if members[i]["nwords"]:
            by_sig[members[i]["exact_key"]].append(i)
    for group in by_sig.values():
        for j in group[1:]:
            uf.union(group[0], j)
    # Pass 2: similar text - compare one representative per identical-text group (long items only)
    reps = [g[0] for g in by_sig.values() if members[g[0]]["sk_list"]]
    reps.sort(key=lambda i: members[i]["nwords"])
    for ai in range(len(reps)):
        a = members[reps[ai]]
        for bi in range(ai + 1, len(reps)):
            b = members[reps[bi]]
            if b["nwords"] > 3 * a["nwords"]:   # sorted by length: remaining items are all much longer
                break
            if similarity(a["sk_list"], a["sk_set"], b["sk_list"], b["sk_set"]) >= args.threshold:
                uf.union(reps[ai], reps[bi])

    clusters = defaultdict(list)
    for i in range(n):
        clusters[uf.find(i)].append(i)

    # Representative = most recently used version; ties -> more text
    cluster_list = []
    for idxs in clusters.values():
        rep = max(idxs, key=lambda i: (members[i]["last_date"], members[i]["nwords"]))
        cluster_list.append((rep, idxs))
    cluster_list.sort(key=lambda c: (-len(set().union(*(members[i]["searches"] for i in c[1]))),
                                     members[c[0]]["name"].lower()))

    # ---- 4. Write artifacts + reports
    art_dir, ver_dir = out / "artifacts", out / "versions"
    art_dir.mkdir()
    need_export = defaultdict(dict)   # backup path -> {hash: dest}

    def place(m, dest_dir, prefix):
        dest_dir.mkdir(parents=True, exist_ok=True)
        if m["src"] == "blob":
            suffix = Path(m["name"]).suffix
            real = KIND_EXT.get(m["kind"])
            if real and suffix.lower() != real:
                suffix += real
            dest = unique_path(dest_dir / f"{prefix} {safe(Path(m['name']).stem, 70)} [{m['key'][:8]}]{suffix}")
            src_file = existing_files.get(m["key"][:8])
            if src_file and src_file.exists():
                shutil.copy2(src_file, dest)
            else:
                need_export[backups[m["occurrences"][0]["backup_id"]]["path"]][m["key"]] = dest
        else:
            b = backups[m["occurrences"][0]["backup_id"]]
            dest = unique_path(dest_dir / f"{prefix} {safe(m['item_type'])}_{safe(m['name'], 60)}.html")
            dest.write_text(
                "<!doctype html><meta charset='utf-8'>"
                f"<title>{html.escape(m['name'])}</title>"
                "<div style='font:13px sans-serif;background:#f3f3f3;padding:8px;margin-bottom:12px'>"
                f"<b>Course:</b> {html.escape(b['full'])} ({html.escape(b['short'])})<br>"
                f"<b>Backup date:</b> {html.escape(b['date'])}<br>"
                f"<b>Section:</b> {html.escape(m['occurrences'][0]['section'] or '')}<br>"
                f"<b>Type:</b> {html.escape(m['item_type'])}<br>"
                f"<b>Source:</b> {html.escape(Path(b['path']).name)} : {html.escape(m['xml_path'])}</div>"
                f"{m['html']}", encoding="utf-8")
        return dest

    c_rows, v_rows, o_rows = [], [], []
    for num, (rep, idxs) in enumerate(cluster_list, 1):
        cid = f"C{num:04d}"
        r = members[rep]
        rep_path = place(r, art_dir, cid)
        r["exported"] = rep_path
        all_searches = sorted(set().union(*(members[i]["searches"] for i in idxs)))
        courses = sorted({backups[o["backup_id"]]["short"] for i in idxs for o in members[i]["occurrences"]})
        first = min(members[i]["first_date"] for i in idxs)
        last = max(members[i]["last_date"] for i in idxs)
        occ0 = max(r["occurrences"], key=lambda o: backups[o["backup_id"]]["date"])
        c_rows.append({
            "cluster": cid, "representative": r["name"], "type": r["kind"], "versions": len(idxs),
            "occurrences": sum(len(members[i]["occurrences"]) for i in idxs),
            "searches_matched": "; ".join(all_searches), "courses": "; ".join(courses),
            "first_used": first, "last_used": last,
            "latest_course": backups[occ0["backup_id"]]["short"], "latest_section": occ0["section"],
            "latest_activity": occ0["activity_title"], "extraction": r["extraction"],
            "words": r["nwords"], "artifact": str(rep_path.relative_to(out))})
        for i in sorted(idxs, key=lambda i: members[i]["last_date"], reverse=True):
            m = members[i]
            sim = 1.0 if i == rep else (similarity(r["sk_list"], r["sk_set"], m["sk_list"], m["sk_set"])
                                        if r["sk_list"] and m["sk_list"] else "")
            if i != rep and args.keep_versions:
                m["exported"] = place(m, ver_dir / cid, cid)
            v_rows.append({
                "cluster": cid, "is_representative": "yes" if i == rep else "",
                "name": m["name"], "type": m["kind"], "similarity_to_rep": f"{sim:.2f}" if sim != "" else "",
                "first_used": m["first_date"], "last_used": m["last_date"],
                "occurrences": len(m["occurrences"]), "searches_matched": "; ".join(sorted(m["searches"])),
                "words": m["nwords"], "size_bytes": m["size"], "extraction": m["extraction"],
                "id": m["key"] if m["src"] == "blob" else f"item:{m['key']}",
                "exported": str(m["exported"].relative_to(out)) if m.get("exported") else ""})
            for o in m["occurrences"]:
                b = backups[o["backup_id"]]
                o_rows.append({
                    "cluster": cid, "version_id": m["key"] if m["src"] == "blob" else f"item:{m['key']}",
                    "is_representative": "yes" if i == rep else "", "course_shortname": b["short"],
                    "course_fullname": b["full"], "backup_date": b["date"], "section": o["section"],
                    "activity_type": o["activity_type"], "activity_title": o["activity_title"],
                    "filename_or_title": o["filename"], "source_backup": b["path"]})

    for mbz, wanted in need_export.items():
        print(f"Exporting {len(wanted)} file(s) from {Path(mbz).name}")
        copy_blobs_from_backup(Path(mbz), wanted)

    def write_csv(name, rows):
        if not rows:
            return
        with open(out / name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    write_csv("clusters.csv", c_rows)
    write_csv("versions.csv", v_rows)
    write_csv("occurrences.csv", o_rows)

    multi = sum(1 for c in c_rows if c["versions"] > 1)
    size = sum(f.stat().st_size for f in art_dir.iterdir())
    print(f"\n{len(members)} unique files/items -> {len(c_rows)} distinct clusters "
          f"({multi} clusters have multiple versions)")
    print(f"artifacts/ holds {len(c_rows)} representative files, {size / 1e9:.2f} GB")
    print(f"Reports written to {out}/  (start with clusters.csv)")


if __name__ == "__main__":
    main()
