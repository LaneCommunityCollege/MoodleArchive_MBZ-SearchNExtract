#!/usr/bin/env python3
"""
mbz_search.py - Search the index built by mbz_index.py, report exactly where each
match came from, and export the matching artifacts themselves.

Output folder:
    results.csv     one row per occurrence: course, backup date, section, activity,
                    original filename, match snippet, and the path of the exported artifact
    by_course.csv   match counts per course/backup, to see which courses carry the topic
    artifacts/      each matching file, copied byte-for-byte out of its .mbz
                    (one copy per unique file, even if it appears in many backups)
    items/          matching pages, labels, books, quiz questions, etc. as standalone
                    HTML files with a provenance header
    text/           (with --text) extracted plain text of every match, with provenance
                    header - the easiest input for LLM review

Usage:
    python3 mbz_search.py --db culinary.sqlite --out results/food_safety \
        --query 'haccp OR "danger zone" OR sanitiz* OR "cross contamination" OR servsafe'

    # or keep the vocabulary in a text file, one term or phrase per line:
    python3 mbz_search.py --db culinary.sqlite --out results/plated_desserts --terms plated_desserts.txt

    Add --no-export to produce the CSV reports only.

Query syntax is SQLite FTS5: OR, AND, NOT, "exact phrase", prefix*  , NEAR(a b, 10).
Use prefix* for word variants: 'sanit*' matches sanitize, sanitizer, sanitation.
Matching is case- and accent-insensitive: 'creme anglaise' matches 'Crème Anglaise'.
"""

import argparse
import csv
import html
import re
import shutil
import sqlite3
import sys
import tarfile
import zipfile
from collections import defaultdict
from pathlib import Path


KIND_EXT = {"pdf": ".pdf", "docx": ".docx", "pptx": ".pptx", "xlsx": ".xlsx", "h5p": ".h5p"}


def safe(name: str, limit: int = 80) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (name or "").strip()) or "unnamed"
    return name[:limit].rstrip(". ")


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    n = 2
    while True:
        c = p.with_name(f"{p.stem} ({n}){p.suffix}")
        if not c.exists():
            return c
        n += 1


def terms_to_query(path: Path) -> str:
    parts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        t = line.strip()
        if not t or t.startswith("#"):
            continue
        if t.endswith("*") and " " not in t:
            parts.append(t)
        else:
            parts.append('"' + t.replace('"', "") + '"')
    return " OR ".join(parts)


def copy_blobs_from_backup(mbz: Path, wanted: dict) -> set:
    """Copy files/xx/<hash> members out of one .mbz. wanted: hash -> destination Path."""
    done = set()
    def norm(n): return n[2:] if n.startswith("./") else n
    if zipfile.is_zipfile(mbz):
        with zipfile.ZipFile(mbz) as z:
            for info in z.infolist():
                h = norm(info.filename).rsplit("/", 1)[-1]
                if h in wanted and h not in done and norm(info.filename).startswith("files/"):
                    with z.open(info) as src, open(wanted[h], "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    done.add(h)
    else:
        with tarfile.open(mbz, "r|*") as t:
            for m in t:
                if not m.isfile():
                    continue
                name = norm(m.name)
                h = name.rsplit("/", 1)[-1]
                if name.startswith("files/") and h in wanted and h not in done:
                    with t.extractfile(m) as src, open(wanted[h], "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    done.add(h)
                    if len(done) == len(wanted):
                        break
    return done


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True, help="Output folder for this search")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--query", help="FTS5 query string")
    g.add_argument("--terms", type=Path, help="Text file, one term or phrase per line (OR-ed together)")
    ap.add_argument("--limit", type=int, default=5000, help="Max matching items/files (default 5000)")
    ap.add_argument("--no-export", action="store_true", help="Reports only; do not copy artifacts")
    ap.add_argument("--text", action="store_true",
                    help="Also write each match's extracted text to text/ (for LLM review)")
    args = ap.parse_args()

    query = args.query or terms_to_query(args.terms)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(args.db)

    try:
        hits = db.execute(
            "SELECT src, key, bm25(fts), snippet(fts, 0, '[[', ']]', ' … ', 18), rowid "
            "FROM fts WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?", (query, args.limit)).fetchall()
    except sqlite3.OperationalError as exc:
        sys.exit(f"Query error: {exc}\nQuery was: {query}")

    print(f"Query: {query}\n{len(hits)} matching unique files/items")
    backups = {r[0]: r[1:] for r in db.execute(
        "SELECT id, path, course_shortname, course_fullname, backup_date FROM backups")}

    rows = []
    blob_dest, blob_source = {}, defaultdict(dict)   # hash -> path ; mbz -> {hash: path}
    art_dir, item_dir = out / "artifacts", out / "items"

    for rank, (src, key, score, snip, fts_rowid) in enumerate(hits, 1):
        snip = re.sub(r"\s+", " ", snip)
        if src == "blob":
            refs = db.execute(
                "SELECT r.backup_id, r.filename, r.filepath, r.component, r.filearea, r.modname, "
                "r.activity_title, r.section, b.kind, b.status, b.size "
                "FROM file_refs r JOIN blobs b ON b.contenthash = r.contenthash "
                "WHERE r.contenthash=? ORDER BY r.backup_id", (key,)).fetchall()
            if not refs:
                continue
            if args.text:
                first = refs[0]
                tdir = out / "text"
                tdir.mkdir(parents=True, exist_ok=True)
                body = db.execute("SELECT body FROM fts WHERE rowid=?", (fts_rowid,)).fetchone()[0]
                where = "\n".join(f"#   {backups[r[0]][1]} ({backups[r[0]][3]}) | {r[7]} | {r[5]}: {r[6]} | {r[1]}"
                                   for r in refs)
                (tdir / f"{rank:04d}_{safe(Path(first[1]).stem, 60)} [{key[:8]}].txt").write_text(
                    f"# File: {first[1]}  (contenthash {key}, extraction: {first[9]})\n"
                    f"# Appears in:\n{where}\n\n{body}", encoding="utf-8")
            if not args.no_export:
                first = refs[0]
                suffix = Path(first[1]).suffix
                real = KIND_EXT.get(first[8])
                if real and suffix.lower() != real:
                    suffix += real   # name hid the real format, e.g. scan0001.dat -> scan0001.dat.docx
                dest = unique_path(art_dir / f"{safe(Path(first[1]).stem)} [{key[:8]}]{suffix}")
                blob_dest[key] = dest
                blob_source[backups[first[0]][0]][key] = dest
            for (bid, fname, fpath, comp, area, modname, title, section, kind, status, size) in refs:
                path, short, full, bdate = backups[bid]
                rows.append({
                    "rank": rank, "match_type": f"file ({kind})", "course_shortname": short,
                    "course_fullname": full, "backup_date": bdate, "section": section,
                    "activity_type": modname, "activity_title": title, "item_or_filename": fname,
                    "location_in_course": f"{comp}/{area}{fpath}", "extraction": status,
                    "size_bytes": size, "snippet": snip, "contenthash": key,
                    "exported_artifact": "", "source_backup": path})
        else:
            r = db.execute("SELECT backup_id, item_type, modname, title, section, xml_path, html "
                           "FROM items WHERE id=?", (int(key),)).fetchone()
            if not r:
                continue
            bid, itype, modname, title, section, xml_path, body = r
            path, short, full, bdate = backups[bid]
            if args.text:
                tdir = out / "text"
                tdir.mkdir(parents=True, exist_ok=True)
                plain = db.execute("SELECT body FROM fts WHERE rowid=?", (fts_rowid,)).fetchone()[0]
                (tdir / f"{rank:04d}_{safe(itype)}_{safe(title, 60)}.txt").write_text(
                    f"# {itype} / {modname}: {title}\n# Course: {full} ({short}) | backup {bdate} | "
                    f"section: {section}\n# Source: {Path(path).name} : {xml_path}\n\n{plain}",
                    encoding="utf-8")
            exported = ""
            if not args.no_export:
                d = item_dir / safe(f"{short or full} {bdate}")
                d.mkdir(parents=True, exist_ok=True)
                fp = unique_path(d / f"{safe(itype)}_{safe(modname)}_{safe(title, 60)}.html")
                fp.write_text(
                    "<!doctype html><meta charset='utf-8'>"
                    f"<title>{html.escape(title or itype)}</title>"
                    "<div style='font:13px sans-serif;background:#f3f3f3;padding:8px;margin-bottom:12px'>"
                    f"<b>Course:</b> {html.escape(full)} ({html.escape(short)})<br>"
                    f"<b>Backup date:</b> {html.escape(bdate or '')}<br>"
                    f"<b>Section:</b> {html.escape(section or '')}<br>"
                    f"<b>Type:</b> {html.escape(itype)} / {html.escape(modname or '')}<br>"
                    f"<b>Title:</b> {html.escape(title or '')}<br>"
                    f"<b>Source:</b> {html.escape(Path(path).name)} : {html.escape(xml_path)}<br>"
                    "<i>Embedded images/files (@@PLUGINFILE@@) are listed separately in results.csv.</i>"
                    f"</div>{body}", encoding="utf-8")
                exported = str(fp.relative_to(out))
            rows.append({
                "rank": rank, "match_type": itype, "course_shortname": short, "course_fullname": full,
                "backup_date": bdate, "section": section, "activity_type": modname,
                "activity_title": title, "item_or_filename": title, "location_in_course": xml_path,
                "extraction": "ok", "size_bytes": len(body or ""), "snippet": snip, "contenthash": "",
                "exported_artifact": exported, "source_backup": path})

    # Copy file artifacts: one streaming pass per backup that holds a needed file.
    if blob_source:
        art_dir.mkdir(parents=True, exist_ok=True)
        for mbz, wanted in blob_source.items():
            print(f"Exporting {len(wanted)} file(s) from {Path(mbz).name}")
            missing = set(wanted) - copy_blobs_from_backup(Path(mbz), wanted)
            for h in missing:
                print(f"  WARNING: {h} not found in {Path(mbz).name}")
                blob_dest.pop(h, None)
        for row in rows:
            if row["contenthash"] in blob_dest:
                row["exported_artifact"] = str(blob_dest[row["contenthash"]].relative_to(out))

    fields = ["rank", "match_type", "course_shortname", "course_fullname", "backup_date", "section",
              "activity_type", "activity_title", "item_or_filename", "location_in_course", "extraction",
              "size_bytes", "snippet", "exported_artifact", "contenthash", "source_backup"]
    with open(out / "results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    by_course = defaultdict(lambda: [0, 0])
    for row in rows:
        k = (row["course_shortname"], row["course_fullname"], row["backup_date"], Path(row["source_backup"]).name)
        by_course[k][0 if row["match_type"].startswith("file") else 1] += 1
    with open(out / "by_course.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["course_shortname", "course_fullname", "backup_date", "backup_file",
                    "matching_files", "matching_pages_questions_etc"])
        for k, (nf, ni) in sorted(by_course.items(), key=lambda kv: -sum(kv[1])):
            w.writerow([*k, nf, ni])

    (out / "query.txt").write_text(query + "\n", encoding="utf-8")
    print(f"{len(rows)} occurrences across {len(by_course)} backup(s). Reports written to {out}/")


if __name__ == "__main__":
    main()
