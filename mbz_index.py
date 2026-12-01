#!/usr/bin/env python3
"""
mbz_index.py - Build a full-text index of Moodle .mbz backups by reading
INSIDE every file, not just file names.

Each .mbz is read directly (no unpacking) in a single streaming pass:
  * Course metadata ............ moodle_backup.xml
  * File provenance ............ files.xml  (course, section, activity, component, original filename)
  * Activity / section text .... pages, labels, books, lessons, glossaries, assignment
                                 and forum intros, section summaries, course summary
  * Question bank text ......... questions.xml, one indexed item per question
  * Text inside stored files ... format is detected from the file's bytes, not its name:
        PDF (per page) | DOCX | PPTX (slides + speaker notes) | XLSX | ODT/ODP/ODS
        H5P (content.json) | HTML / TXT / CSV | RTF | zip / SCORM / IMS packages (recursive)
        legacy DOC / PPT / XLS (crude string extraction - still keyword-searchable)

Identical files (same SHA1 contenthash) are extracted once, no matter how many
backups contain them. Re-running skips backups already indexed (resumable).

Usage:
    python3 mbz_index.py /path/to/backups --db culinary.sqlite
    python3 mbz_index.py /path/to/backups --db culinary.sqlite --pattern "*CA*" --pattern "*CULN*"

Dependencies: Python 3.9+ standard library.
Optional, for PDFs (strongly recommended):  pip install pymupdf   (or: pip install pypdf)
"""

import argparse
import fnmatch
import html
import io
import json
import re
import sqlite3
import sys
import tarfile
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

MAX_BLOB_BYTES = 500 * 1024 * 1024   # files larger than this are recorded but not text-extracted
MAX_TEXT_CHARS = 3_000_000           # cap on stored text per item
MAX_ZIP_DEPTH = 2                    # recursion into zips inside zips

SCHEMA = """
CREATE TABLE IF NOT EXISTS backups(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE, size INTEGER, mtime REAL,
  course_fullname TEXT, course_shortname TEXT, backup_date TEXT, moodle_release TEXT,
  status TEXT, error TEXT, indexed_at TEXT);
CREATE TABLE IF NOT EXISTS blobs(
  contenthash TEXT PRIMARY KEY, kind TEXT, size INTEGER, status TEXT, chars INTEGER);
CREATE TABLE IF NOT EXISTS file_refs(
  backup_id INTEGER, contenthash TEXT, filename TEXT, filepath TEXT,
  component TEXT, filearea TEXT, contextid TEXT, itemid TEXT, mimetype TEXT,
  filesize INTEGER, modname TEXT, activity_title TEXT, section TEXT);
CREATE INDEX IF NOT EXISTS ix_refs_hash ON file_refs(contenthash);
CREATE INDEX IF NOT EXISTS ix_refs_backup ON file_refs(backup_id);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, backup_id INTEGER, item_type TEXT, modname TEXT,
  title TEXT, section TEXT, xml_path TEXT, html TEXT);
CREATE INDEX IF NOT EXISTS ix_items_backup ON items(backup_id);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
  body, src UNINDEXED, key UNINDEXED,
  tokenize = 'unicode61 remove_diacritics 2');
"""

# --------------------------------------------------------------------------- text helpers

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"[ \t\r\f\v]+")
NL_RE = re.compile(r"\n\s*\n+")
HEX40_RE = re.compile(r"[0-9a-f]{40}")
NUMERICISH_RE = re.compile(r"[\d\s.,:;$%/+\-]*")
BASE64ISH_RE = re.compile(r"[A-Za-z0-9+/=_\-]{60,}")
LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)

NOISE_TAGS = {
    "modulename", "contenttype", "qtype", "stamp", "version", "idnumber", "configdata",
    "mimetype", "contenthash", "pathnamehash", "component", "filearea", "filepath",
    "source", "author", "license", "theme", "lang", "calendartype", "format",
    "displayoptions", "parameters", "config", "options", "settings", "printintro",
}
PHP_SERIAL_RE = re.compile(r"^(?:[aOC]:\d+:|[sib]:\d+[:;])")


def clean_html(s: str) -> str:
    s = re.sub(r"(?i)<\s*(br|/p|/div|/li|/h\d|/tr)\b[^>]*>", "\n", s)
    s = TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = WS_RE.sub(" ", s)
    s = NL_RE.sub("\n", s)
    return s.strip()


def cap(text: str) -> str:
    return text[:MAX_TEXT_CHARS]


def useful_field(tag: str, t: str) -> bool:
    if len(t) < 3 or t == "$@NULL@$" or tag in NOISE_TAGS or PHP_SERIAL_RE.match(t):
        return False
    if NUMERICISH_RE.fullmatch(t) or HEX40_RE.fullmatch(t):
        return False
    if " " not in t and BASE64ISH_RE.fullmatch(t):
        return False
    return bool(LETTER_RE.search(t))


def element_text(el):
    """Return (plain_text, html_rendering) for all useful text under an XML element."""
    plain, rich = [], []
    for sub in el.iter():
        t = (sub.text or "").strip()
        if not useful_field(sub.tag, t):
            continue
        c = clean_html(t)
        if not c:
            continue
        plain.append(c)
        body = t if "<" in t and ">" in t else html.escape(t)
        rich.append(f'<div class="field" data-field="{html.escape(sub.tag)}">{body}</div>')
    return "\n".join(plain), "\n".join(rich)


# --------------------------------------------------------------------------- content sniffing

def ooxml_strip(xml_bytes: bytes) -> str:
    s = xml_bytes.decode("utf-8", "ignore")
    s = re.sub(r"</(?:w:p|a:p|si|text:p|text:h|table:table-row)>", "\n", s)
    s = re.sub(r"<(?:w:tab|text:tab|w:br|a:br)\b[^>]*/>", " ", s)
    s = TAG_RE.sub("", s)
    s = html.unescape(s)
    s = WS_RE.sub(" ", s)
    return NL_RE.sub("\n", s).strip()


def natural_key(name: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def h5p_strings(obj, out):
    skip = {"path", "mime", "library", "subContentId", "contentType", "metadata",
            "copyright", "license", "codec", "id", "type"}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in skip and not isinstance(v, (dict, list)):
                continue
            h5p_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            h5p_strings(v, out)
    elif isinstance(obj, str):
        c = clean_html(obj)
        if len(c) >= 3 and LETTER_RE.search(c):
            out.append(c)


def crude_strings(data: bytes) -> str:
    """Pull readable runs out of binary legacy Office files (8-bit and UTF-16LE)."""
    runs = []
    for m in re.finditer(rb"(?:[\x20-\x7e\xa0-\xff][\x00]){5,}", data):
        runs.append(m.group().decode("utf-16-le", "ignore"))
    for m in re.finditer(rb"[\x20-\x7e\xa0-\xff\t]{6,}", data):
        runs.append(m.group().decode("cp1252", "ignore"))
    keep = [r.strip() for r in runs if " " in r.strip() and LETTER_RE.search(r)]
    return "\n".join(keep)


def pdf_text(data: bytes):
    try:
        try:
            import pymupdf as fitz  # newer package name
        except ImportError:
            import fitz
        doc = fitz.open(stream=data, filetype="pdf")
        pages = [f"[Page {i + 1}] {p.get_text()}" for i, p in enumerate(doc)]
        text = "\n".join(pages)
    except ImportError:
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(f"[Page {i + 1}] {p.extract_text() or ''}"
                             for i, p in enumerate(reader.pages))
        except ImportError:
            return "no_pdf_library", ""
    stripped = re.sub(r"\[Page \d+\]", "", text).strip()
    if len(stripped) < 40:
        return "no_text_layer", ""      # likely scanned - OCR candidate
    return "ok", text


def looks_like_text(data: bytes):
    head = data[:16384]
    if b"\x00" in head:
        return None
    for enc in ("utf-8", "cp1252"):
        try:
            s = head.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return None
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in s)
    if not s or printable / len(s) < 0.95:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "ignore")


def extract_zip(data: bytes, depth: int):
    z = zipfile.ZipFile(io.BytesIO(data))
    names = set(z.namelist())

    if "word/document.xml" in names:
        parts = [n for n in names if re.fullmatch(r"word/(document|footnotes|endnotes|header\d*|footer\d*)\.xml", n)]
        parts.sort(key=lambda n: (n != "word/document.xml", n))
        return "docx", "ok", "\n".join(ooxml_strip(z.read(n)) for n in parts)

    if "ppt/presentation.xml" in names:
        out = []
        slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=natural_key)
        for n in slides:
            num = re.search(r"(\d+)\.xml$", n).group(1)
            out.append(f"[Slide {num}] " + ooxml_strip(z.read(n)))
            note = f"ppt/notesSlides/notesSlide{num}.xml"
            if note in names:
                out.append(f"[Slide {num} notes] " + ooxml_strip(z.read(note)))
        return "pptx", "ok", "\n".join(out)

    if "xl/workbook.xml" in names:
        out = []
        if "xl/sharedStrings.xml" in names:
            out.append(ooxml_strip(z.read("xl/sharedStrings.xml")))
        for n in sorted(names, key=natural_key):
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n):
                inline = re.findall(rb"<is>(.*?)</is>", z.read(n), re.S)
                out.extend(ooxml_strip(i) for i in inline)
        return "xlsx", "ok", "\n".join(out)

    if "h5p.json" in names:
        out = []
        try:
            meta = json.loads(z.read("h5p.json"))
            out.append(str(meta.get("title", "")))
            if "content/content.json" in names:
                h5p_strings(json.loads(z.read("content/content.json")), out)
        except (ValueError, KeyError):
            return "h5p", "error", ""
        return "h5p", "ok", "\n".join(o for o in out if o)

    if "content.xml" in names and "mimetype" in names:
        return "opendocument", "ok", ooxml_strip(z.read("content.xml"))

    # Generic zip / SCORM / IMS content package: recurse into members.
    kind = "scorm_or_ims" if "imsmanifest.xml" in names else "zip"
    if depth >= MAX_ZIP_DEPTH:
        return kind, "too_deep", ""
    out = []
    for info in z.infolist():
        if info.is_dir() or info.file_size == 0 or info.file_size > MAX_BLOB_BYTES:
            continue
        _, st, txt = extract_bytes(z.read(info), depth + 1)
        if txt:
            out.append(f"[{info.filename}] {txt}")
    return kind, "ok" if out else "no_text", "\n".join(out)


def extract_bytes(data: bytes, depth: int = 0):
    """Identify a file from its bytes and return (kind, status, text)."""
    head = data[:16]
    try:
        if head.startswith(b"%PDF"):
            st, txt = pdf_text(data)
            return "pdf", st, txt
        if head.startswith(b"PK\x03\x04"):
            return extract_zip(data, depth)
        if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            txt = crude_strings(data)
            return "legacy_office", "crude" if txt else "no_text", txt
        if head.startswith(b"{\\rtf"):
            s = data.decode("cp1252", "ignore")
            s = re.sub(r"\\[a-z]+-?\d* ?|[{}]", " ", s)
            return "rtf", "crude", WS_RE.sub(" ", s)
        if (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff") or head.startswith(b"GIF8")
                or (head[:4] == b"RIFF" and head[8:12] == b"WEBP") or head.startswith(b"BM")
                or head[:4] in (b"II*\x00", b"MM\x00*")):
            return "image", "image", ""
        if (head[4:8] == b"ftyp" or head.startswith(b"ID3") or head.startswith(b"OggS")
                or head.startswith(b"\x1aE\xdf\xa3") or head.startswith(b"FLV")
                or (head[:4] == b"RIFF" and head[8:12] in (b"WAVE", b"AVI "))
                or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
            return "media", "media", ""
        if head.startswith(b"<svg") or b"<svg" in data[:512]:
            return "image", "image", ""
        txt = looks_like_text(data)
        if txt is not None:
            low = txt[:4000].lower()
            if "<html" in low or "<body" in low or "<p>" in low or "<div" in low:
                return "html", "ok", clean_html(txt)
            return "text", "ok", txt
        return "unknown", "unsupported", ""
    except Exception as exc:  # corrupt files must never stop the run
        return "unknown", f"error: {type(exc).__name__}", ""


# --------------------------------------------------------------------------- reading .mbz archives

def norm(name: str) -> str:
    return name[2:] if name.startswith("./") else name


def iter_members(path: Path):
    """Yield (name, size, open_fn) for every regular file in a .mbz (tgz or zip)."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if not info.is_dir():
                    yield norm(info.filename), info.file_size, (lambda i=info: z.open(i))
    else:
        with tarfile.open(path, "r|*") as t:   # streaming: one sequential pass
            for m in t:
                if m.isfile():
                    yield norm(m.name), m.size, (lambda m=m: t.extractfile(m))


ACTIVITY_MAIN_RE = re.compile(r"activities/([a-z0-9]+)_\d+/\1\.xml")
SECTION_RE = re.compile(r"sections/section_\d+/section\.xml")
WANTED_XML = {"moodle_backup.xml", "files.xml", "questions.xml",
              "course/course.xml", "course/contentbank.xml"}


def wanted_xml(name: str) -> bool:
    return name in WANTED_XML or bool(ACTIVITY_MAIN_RE.fullmatch(name)) or bool(SECTION_RE.fullmatch(name))


def parse_xml(data):
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return None


# --------------------------------------------------------------------------- indexing one backup

def index_backup(db, path: Path, known_hashes: set):
    st = path.stat()
    row = db.execute("SELECT id, size, mtime, status FROM backups WHERE path=?", (str(path),)).fetchone()
    if row and row[1] == st.st_size and row[2] == st.st_mtime and row[3] == "done":
        return "skipped"
    if row:
        bid = row[0]
        db.execute("DELETE FROM fts WHERE src='item' AND key IN (SELECT CAST(id AS TEXT) FROM items WHERE backup_id=?)", (bid,))
        db.execute("DELETE FROM items WHERE backup_id=?", (bid,))
        db.execute("DELETE FROM file_refs WHERE backup_id=?", (bid,))
        db.execute("UPDATE backups SET size=?, mtime=?, status='running', error=NULL WHERE id=?",
                   (st.st_size, st.st_mtime, bid))
    else:
        bid = db.execute("INSERT INTO backups(path, size, mtime, status) VALUES (?,?,?, 'running')",
                         (str(path), st.st_size, st.st_mtime)).lastrowid

    xml_store, new_blobs = {}, 0
    for name, size, opener in iter_members(path):
        if name.startswith("files/"):
            h = name.rsplit("/", 1)[-1]
            if not HEX40_RE.fullmatch(h) or h in known_hashes or size == 0:
                continue
            f = opener()
            if size > MAX_BLOB_BYTES:
                kind, status, text = extract_bytes(f.read(16))
                status = "too_large" if status not in ("media", "image") else status
                text = ""
            else:
                kind, status, text = extract_bytes(f.read())
            text = cap(text)
            db.execute("INSERT OR REPLACE INTO blobs VALUES (?,?,?,?,?)", (h, kind, size, status, len(text)))
            if text.strip():
                db.execute("INSERT INTO fts(body, src, key) VALUES (?, 'blob', ?)", (text, h))
            known_hashes.add(h)
            new_blobs += 1
        elif wanted_xml(name):
            xml_store[name] = opener().read()

    # ---- course metadata and structure
    mb = parse_xml(xml_store.get("moodle_backup.xml", b""))
    if mb is None:
        raise ValueError("moodle_backup.xml missing or unreadable")
    info = mb.find("information")
    fullname = info.findtext("original_course_fullname", "")
    shortname = info.findtext("original_course_shortname", "")
    release = info.findtext("moodle_release", "")
    bdate = info.findtext("backup_date", "")
    if bdate.isdigit():
        bdate = datetime.fromtimestamp(int(bdate), tz=timezone.utc).strftime("%Y-%m-%d")

    sections = {s.findtext("sectionid"): (s.findtext("title") or "").strip()
                for s in mb.iterfind("information/contents/sections/section")}
    acts = {}
    for a in mb.iterfind("information/contents/activities/activity"):
        acts[a.findtext("moduleid")] = (a.findtext("modulename"), (a.findtext("title") or "").strip(),
                                        sections.get(a.findtext("sectionid"), ""))

    ctx = {}   # contextid -> (modname, title, section)
    course_xml = parse_xml(xml_store.get("course/course.xml", b""))
    if course_xml is not None and course_xml.get("contextid"):
        ctx[course_xml.get("contextid")] = ("course", "(course-level)", "")

    def add_item(item_type, modname, title, section, xml_path, el):
        plain, rich = element_text(el)
        if not plain.strip():
            return
        iid = db.execute("INSERT INTO items(backup_id, item_type, modname, title, section, xml_path, html) "
                         "VALUES (?,?,?,?,?,?,?)",
                         (bid, item_type, modname, title, section, xml_path, cap(rich))).lastrowid
        db.execute("INSERT INTO fts(body, src, key) VALUES (?, 'item', ?)", (cap(plain), str(iid)))

    for name, data in xml_store.items():
        m = ACTIVITY_MAIN_RE.fullmatch(name)
        if not m:
            continue
        root = parse_xml(data)
        if root is None:
            continue
        modname, title, section = acts.get(root.get("moduleid"), (m.group(1), "", ""))
        modname = modname or m.group(1)
        if root.get("contextid"):
            ctx[root.get("contextid")] = (modname, title, section)
        add_item("activity", modname, title, section, name, root)

    for name, data in xml_store.items():
        if SECTION_RE.fullmatch(name):
            root = parse_xml(data)
            if root is not None:
                sec_title = sections.get(root.get("id"), "") or (root.findtext("name") or "")
                add_item("section", "section", sec_title, sec_title, name, root)

    if course_xml is not None:
        add_item("course_summary", "course", fullname, "", "course/course.xml", course_xml)

    qroot = parse_xml(xml_store.get("questions.xml", b""))
    if qroot is not None:
        for cat in qroot.iter("question_category"):
            catname = (cat.findtext("name") or "").strip()
            for q in cat.iter("question"):
                qname = (q.findtext("name") or "").strip()
                add_item("question", q.findtext("qtype") or "question", qname,
                         f"Question bank: {catname}", "questions.xml", q)

    cb_names = {}
    cb = parse_xml(xml_store.get("course/contentbank.xml", b""))
    if cb is not None:
        for c in cb.iter("content"):
            cb_names[c.get("id")] = (c.findtext("name") or "").strip()

    # ---- file provenance
    froot = parse_xml(xml_store.get("files.xml", b""))
    nrefs = 0
    if froot is not None:
        for f in froot.iter("file"):
            fname = f.findtext("filename", "")
            h = f.findtext("contenthash", "")
            if fname == "." or not h or f.findtext("filesize", "0") == "0":
                continue
            comp, area, itemid = f.findtext("component", ""), f.findtext("filearea", ""), f.findtext("itemid", "")
            modname, title, section = ctx.get(f.findtext("contextid", ""), ("", "", ""))
            if comp == "contentbank":
                modname, title = "contentbank", cb_names.get(itemid, title)
            elif comp.startswith("question") or comp == "qtype":
                modname = modname or "question"
            db.execute("INSERT INTO file_refs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (bid, h, fname, f.findtext("filepath", ""), comp, area, f.findtext("contextid", ""),
                        itemid, f.findtext("mimetype", ""), int(f.findtext("filesize", "0") or 0),
                        modname, title, section))
            nrefs += 1

    db.execute("UPDATE backups SET course_fullname=?, course_shortname=?, backup_date=?, moodle_release=?, "
               "status='done', indexed_at=? WHERE id=?",
               (fullname, shortname, bdate, release, datetime.now().isoformat(timespec="seconds"), bid))
    return f"{shortname or fullname!r}: {nrefs} file refs, {new_blobs} new unique files"


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="+", help="Folder(s) to scan recursively for .mbz files, or .mbz files")
    ap.add_argument("--db", required=True, help="SQLite index file to create/update")
    ap.add_argument("--pattern", action="append", default=[],
                    help="Only index backups whose file name matches this glob (repeatable), e.g. '*CA*'")
    args = ap.parse_args()

    paths = []
    for s in args.source:
        p = Path(s).expanduser().resolve()
        paths.extend(sorted(p.rglob("*.mbz")) if p.is_dir() else [p])
    if args.pattern:
        paths = [p for p in paths if any(fnmatch.fnmatch(p.name.lower(), g.lower()) for g in args.pattern)]
    if not paths:
        sys.exit("No .mbz files found.")

    db = sqlite3.connect(args.db)
    db.executescript(SCHEMA)
    known = {r[0] for r in db.execute("SELECT contenthash FROM blobs")}

    print(f"Indexing {len(paths)} backup(s) into {args.db}")
    for i, p in enumerate(paths, 1):
        t0 = time.time()
        try:
            msg = index_backup(db, p, known)
            db.commit()
        except Exception as exc:
            db.rollback()
            db.execute("INSERT INTO backups(path, status, error) VALUES (?, 'error', ?) "
                       "ON CONFLICT(path) DO UPDATE SET status='error', error=excluded.error",
                       (str(p), f"{type(exc).__name__}: {exc}"))
            db.commit()
            known = {r[0] for r in db.execute("SELECT contenthash FROM blobs")}
            msg = f"ERROR {type(exc).__name__}: {exc}"
        print(f"[{i}/{len(paths)}] {p.name} - {msg} ({time.time() - t0:.1f}s)")

    print("\nSearchability coverage (unique files):")
    for status, kind, n, size in db.execute(
            "SELECT status, kind, COUNT(*), SUM(size) FROM blobs GROUP BY status, kind ORDER BY status, COUNT(*) DESC"):
        print(f"  {status:<16} {kind:<15} {n:>7} files  {size / 1e6:>10.1f} MB")
    print("  'ok' = full text indexed | 'crude' = keyword-searchable, rough text | "
          "'no_text_layer' = scanned PDF (OCR candidate) | 'image'/'media' = not text-searchable")
    db.close()


if __name__ == "__main__":
    main()
