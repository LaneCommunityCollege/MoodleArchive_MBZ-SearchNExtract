#!/usr/bin/env python3
"""
review_extract.py - Extract clean text from the High/Medium non-question artifacts in a
consolidated folder (from mbz_dedupe.py + mbz_triage.py), ready for review_digest.py.

Why a second extraction? The index already holds text, but for legacy .ppt/.doc/.xls
files it is "crude" (rough strings). If LibreOffice is installed, this script converts
those files to .pptx/.docx/.xlsx first, so slide titles and paragraphs come out cleanly.
Without LibreOffice it falls back to the same extraction the indexer uses.

Output: one JSON object per line: {"cluster", "file", "kind", "status", "text", "secs"}.
The run is resumable: clusters already in the output file are skipped.

Usage:
    python3 review_extract.py results/consolidated review/texts.jsonl
    python3 review_extract.py results/consolidated review/texts.jsonl --tiers High
    python3 review_extract.py ... --soffice /Applications/LibreOffice.app/Contents/MacOS/soffice
"""

import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mbz_index import clean_html, extract_bytes  # noqa: E402

LEGACY = {".ppt": "pptx", ".pps": "pptx", ".doc": "docx", ".xls": "xlsx"}
MAX_TEXT = 60000


def find_soffice(given):
    for cand in [given, "soffice", "libreoffice",
                 "/Applications/LibreOffice.app/Contents/MacOS/soffice"]:
        if cand and (shutil.which(cand) or Path(cand).exists()):
            return shutil.which(cand) or cand
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("consolidated", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--tiers", nargs="+", default=["High", "Medium"])
    ap.add_argument("--include-questions", action="store_true")
    ap.add_argument("--soffice", help="path to LibreOffice's soffice binary (auto-detected if omitted)")
    args = ap.parse_args()

    rows = [r for r in csv.DictReader(open(args.consolidated / "triage.csv", encoding="utf-8-sig"))
            if r["value"] in args.tiers and (args.include_questions or r["category"] != "Quiz questions")]
    files = {}
    for sub in ("artifacts", "browse"):
        for p in (args.consolidated / sub).rglob("*"):
            m = re.match(r"(C\d{4,}) ", p.name)
            if p.is_file() and m:
                files.setdefault(m.group(1), p)

    soffice = find_soffice(args.soffice)
    print(f"{len(rows)} clusters selected; LibreOffice: {soffice or 'not found (legacy files read crudely)'}")
    done = set()
    if args.out.exists():
        done = {json.loads(line)["cluster"] for line in open(args.out, encoding="utf-8")}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())

    with open(args.out, "a", encoding="utf-8") as fo:
        for i, r in enumerate(rows, 1):
            cid = r["cluster"]
            if cid in done:
                continue
            p = files.get(cid)
            rec = {"cluster": cid, "file": p.name if p else None}
            t0 = time.time()
            try:
                if p is None:
                    raise FileNotFoundError("artifact not found in artifacts/ or browse/")
                data = p.read_bytes()
                ext = p.suffix.lower()
                if ext in (".html", ".htm"):
                    rec.update(kind="html", status="ok", text=clean_html(data.decode("utf-8", "ignore")))
                elif ext in LEGACY and soffice:
                    src = tmp / f"in{ext}"
                    src.write_bytes(data)
                    subprocess.run([soffice, "--headless", "--convert-to", LEGACY[ext], "--outdir", str(tmp), str(src)],
                                   capture_output=True, timeout=180)
                    conv = tmp / f"in.{LEGACY[ext]}"
                    if conv.exists():
                        k, s, t = extract_bytes(conv.read_bytes())
                        rec.update(kind=f"{k}(converted)", status=s, text=t)
                        conv.unlink()
                    else:
                        k, s, t = extract_bytes(data)
                        rec.update(kind=k, status=f"{s}(conversion failed)", text=t)
                    src.unlink(missing_ok=True)
                else:
                    k, s, t = extract_bytes(data)
                    rec.update(kind=k, status=s, text=t)
            except Exception as exc:
                rec.update(kind="?", status=f"error: {exc}", text="")
            rec["text"] = rec.get("text", "")[:MAX_TEXT]
            rec["secs"] = round(time.time() - t0, 1)
            fo.write(json.dumps(rec) + "\n")
            fo.flush()
            print(f"[{i}/{len(rows)}] {cid} {rec['status']} ({rec['secs']}s)", flush=True)
    print("DONE")


if __name__ == "__main__":
    main()
