#!/usr/bin/env python3
"""
mbz_qti_export.py - Export the quiz questions selected by mbz_triage.py as QTI 1.2
question banks (zip packages) for import into Canvas or another LMS.

Questions are re-read from the ORIGINAL questions.xml in each source backup, so answers,
correct/incorrect scoring, per-answer feedback, matching pairs, numerical tolerances and
embedded images come through intact. Only one copy of each question is exported (the
cluster representative chosen by mbz_dedupe.py).

Supported Moodle question types -> QTI / Canvas types:
    multichoice (one answer)    -> multiple_choice_question
    multichoice (many answers)  -> multiple_answers_question
    truefalse                   -> true_false_question
    shortanswer                 -> short_answer_question   (answers scored 100% only)
    numerical                   -> numerical_question      (with tolerance)
    essay                       -> essay_question
    match                       -> matching_question
Skipped and listed in questions.csv with the reason: cloze (multianswer), drag-and-drop,
gapselect, calculated, random, description, and other plugin types.

Output folder:
    qti_<topic>.zip           one QTI package per topic. Each original question bank category
                              becomes its own bank inside the package (--group topic merges them).
    review_<topic>.html       readable version with correct answers marked, for faculty review
    questions.csv             every selected question: exported or skipped (with reason),
                              bank, type, source course, backup date, cluster ID

Usage:
    python3 mbz_qti_export.py --db culinary.sqlite --consolidated results/consolidated \
        --out results/qti
    # include Medium-value questions too:
    python3 mbz_qti_export.py ... --tiers High Medium
"""

import argparse
import csv
import html
import re
import sqlite3
import sys
import tarfile
import urllib.parse
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mbz_index import clean_html, element_text  # noqa: E402

PLUGINFILE_RE = re.compile(r"@@PLUGINFILE@@/([^\"'?#\s>]+)")


def ftext(el, tag, default=""):
    v = el.findtext(tag)
    return default if v is None or v == "$@NULL@$" else v


def ffloat(s, default=0.0):
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- read backups

def read_backup(mbz: Path, wanted_hashes: set):
    """One streaming pass: return (questions.xml bytes, {hash: bytes}) for the wanted image blobs."""
    qxml, blobs = None, {}
    def norm(n): return n[2:] if n.startswith("./") else n
    if zipfile.is_zipfile(mbz):
        with zipfile.ZipFile(mbz) as z:
            for info in z.infolist():
                name = norm(info.filename)
                h = name.rsplit("/", 1)[-1]
                if name == "questions.xml":
                    qxml = z.read(info)
                elif name.startswith("files/") and h in wanted_hashes:
                    blobs[h] = z.read(info)
    else:
        with tarfile.open(mbz, "r|*") as t:
            for m in t:
                if not m.isfile():
                    continue
                name = norm(m.name)
                h = name.rsplit("/", 1)[-1]
                if name == "questions.xml":
                    qxml = t.extractfile(m).read()
                elif name.startswith("files/") and h in wanted_hashes:
                    blobs[h] = t.extractfile(m).read()
                if qxml is not None and len(blobs) == len(wanted_hashes):
                    break
    return qxml, blobs


def find_question(root, name, category, body):
    """Locate the <question> element for an indexed item: match name + category, then text."""
    candidates = []
    for cat in root.iter("question_category"):
        if (cat.findtext("name") or "").strip() != category:
            continue
        for q in cat.iter("question"):
            if (q.findtext("name") or "").strip() == name:
                candidates.append(q)
    if not candidates:
        candidates = [q for q in root.iter("question") if (q.findtext("name") or "").strip() == name]
    # Moodle 4 keeps every edit as a version, oldest first: prefer the latest matching one
    for q in reversed(candidates):
        if element_text(q)[0] == body:
            return q
    return candidates[-1] if candidates else None


# --------------------------------------------------------------------------- parse Moodle question

def parse_question(q):
    """Return a normalized dict, or (None, reason)."""
    qtype = ftext(q, "qtype")
    d = {"id": q.get("id"), "name": ftext(q, "name").strip(), "qtype": qtype,
         "text": ftext(q, "questiontext"), "general_fb": ftext(q, "generalfeedback"),
         "points": ffloat(ftext(q, "defaultmark", "1"), 1.0) or 1.0, "answers": [], "pairs": []}
    plug = q.find(f"plugin_qtype_{qtype}_question")
    answers = []
    if plug is not None:
        for a in plug.iter("answer"):
            if a.find("answertext") is None:
                continue
            answers.append({"id": a.get("id"), "text": ftext(a, "answertext"),
                            "fraction": ffloat(ftext(a, "fraction", "0")),
                            "feedback": ftext(a, "feedback")})
    d["answers"] = answers

    if qtype == "multichoice":
        single = ffloat(ftext(plug.find(".//multichoice"), "single", "1"), 1) if plug is not None and plug.find(".//multichoice") is not None else 1
        if not answers:
            return None, "no answers found"
        d["type"] = "multiple_choice_question" if single else "multiple_answers_question"
        if not any(a["fraction"] > 0 for a in answers):
            return None, "no correct answer marked"
    elif qtype == "truefalse":
        if len(answers) < 2:
            return None, "true/false answers missing"
        d["type"] = "true_false_question"
    elif qtype == "shortanswer":
        d["answers"] = [a for a in answers if a["fraction"] >= 0.999 and a["text"].strip()]
        if not d["answers"]:
            return None, "no fully-correct short answer"
        d["type"] = "short_answer_question"
    elif qtype == "numerical":
        tol = {}
        for rec in q.iter("numerical_record"):
            tol[rec.findtext("answer")] = ffloat(rec.findtext("tolerance"), 0.0)
        nums = []
        for a in answers:
            if a["fraction"] >= 0.999 and a["text"].strip() not in ("*", ""):
                try:
                    nums.append({**a, "value": float(a["text"]), "tolerance": tol.get(a["id"], 0.0)})
                except ValueError:
                    pass
        if not nums:
            return None, "no numeric correct answer"
        d["answers"], d["type"] = nums, "numerical_question"
    elif qtype == "essay":
        d["type"] = "essay_question"
    elif qtype == "match":
        for m in q.iter("match"):
            left, right = ftext(m, "questiontext"), ftext(m, "answertext")
            if right.strip():
                d["pairs"].append({"id": m.get("id"), "left": left, "right": right})
        if not any(p["left"].strip() for p in d["pairs"]):
            return None, "no matching pairs"
        d["type"] = "matching_question"
    else:
        reasons = {"multianswer": "cloze (embedded answers) - rebuild manually",
                   "random": "random-question placeholder", "description": "description (not a question)",
                   "ddwtos": "drag-and-drop", "ddimageortext": "drag-and-drop", "ddmarker": "drag-and-drop",
                   "gapselect": "select missing words", "calculated": "calculated",
                   "calculatedsimple": "calculated", "calculatedmulti": "calculated",
                   "randomsamatch": "random short-answer matching"}
        return None, f"unsupported type: {reasons.get(qtype, qtype)}"
    return d, ""


# --------------------------------------------------------------------------- QTI 1.2 builder

def sub(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, tag, {k.rstrip("_"): str(v) for k, v in attrs.items()})
    if text is not None:
        el.text = text
    return el


def mattext(parent, content):
    m = sub(parent, "material")
    sub(m, "mattext", content, texttype="text/html")


def meta(item, qtype, points, answer_ids=""):
    md = sub(sub(item, "itemmetadata"), "qtimetadata")
    for k, v in (("question_type", qtype), ("points_possible", f"{points:g}"),
                 ("original_answer_ids", answer_ids)):
        f = sub(md, "qtimetadatafield")
        sub(f, "fieldlabel", k)
        sub(f, "fieldentry", v)


def outcomes(rp):
    sub(sub(rp, "outcomes"), "decvar", maxvalue="100", minvalue="0", varname="SCORE", vartype="Decimal")


def feedback_blocks(item, d, ident_prefix):
    if clean_html(d["general_fb"]):
        fb = sub(item, "itemfeedback", ident="general_fb")
        mattext(sub(fb, "flow_mat"), d["general_fb"])
    for a in d["answers"]:
        if clean_html(a.get("feedback", "")):
            fb = sub(item, "itemfeedback", ident=f"{ident_prefix}{a['id']}_fb")
            mattext(sub(fb, "flow_mat"), a["feedback"])


def build_item(section, d, ident):
    item = sub(section, "item", ident=ident, title=d["name"][:250] or "Question")
    t = d["type"]
    pres = sub(item, "presentation")
    mattext(pres, d["text"])
    rp_needed = True

    if t in ("multiple_choice_question", "true_false_question", "multiple_answers_question"):
        ids = [f"{ident}_{a['id']}" for a in d["answers"]]
        meta(item, t, d["points"], ",".join(ids))
        card = "Multiple" if t == "multiple_answers_question" else "Single"
        rc = sub(sub(pres, "response_lid", ident="response1", rcardinality=card), "render_choice")
        for a, aid in zip(d["answers"], ids):
            mattext(sub(rc, "response_label", ident=aid), a["text"])
        rp = sub(item, "resprocessing")
        outcomes(rp)
        if clean_html(d["general_fb"]):
            c = sub(rp, "respcondition", continue_="Yes")
            sub(sub(c, "conditionvar"), "other")
            sub(c, "displayfeedback", feedbacktype="Response", linkrefid="general_fb")
        for a, aid in zip(d["answers"], ids):
            if clean_html(a.get("feedback", "")):
                c = sub(rp, "respcondition", continue_="Yes")
                sub(sub(c, "conditionvar"), "varequal", aid, respident="response1")
                sub(c, "displayfeedback", feedbacktype="Response", linkrefid=f"{ident}_{a['id']}_fb")
        if t == "multiple_answers_question":
            c = sub(rp, "respcondition", continue_="No")
            andv = sub(sub(c, "conditionvar"), "and")
            for a, aid in zip(d["answers"], ids):
                if a["fraction"] > 0:
                    sub(andv, "varequal", aid, respident="response1")
                else:
                    sub(sub(andv, "not"), "varequal", aid, respident="response1")
            sub(c, "setvar", "100", action="Set", varname="SCORE")
        else:
            best = max(d["answers"], key=lambda a: a["fraction"])
            c = sub(rp, "respcondition", continue_="No")
            sub(sub(c, "conditionvar"), "varequal", f"{ident}_{best['id']}", respident="response1")
            sub(c, "setvar", "100", action="Set", varname="SCORE")
        feedback_blocks(item, d, f"{ident}_")
        rp_needed = False

    elif t == "short_answer_question":
        meta(item, t, d["points"])
        rs = sub(pres, "response_str", ident="response1", rcardinality="Single")
        sub(sub(rs, "render_fib"), "response_label", ident="answer1", rshuffle="No")
        rp = sub(item, "resprocessing")
        outcomes(rp)
        for a in d["answers"]:
            c = sub(rp, "respcondition", continue_="No")
            sub(sub(c, "conditionvar"), "varequal", clean_html(a["text"]), respident="response1")
            sub(c, "setvar", "100", action="Set", varname="SCORE")

    elif t == "numerical_question":
        meta(item, t, d["points"])
        rs = sub(pres, "response_str", ident="response1", rcardinality="Single")
        sub(sub(rs, "render_fib", fibtype="Decimal"), "response_label", ident="answer1")
        rp = sub(item, "resprocessing")
        outcomes(rp)
        for a in d["answers"]:
            c = sub(rp, "respcondition", continue_="No")
            orv = sub(sub(c, "conditionvar"), "or")
            sub(orv, "varequal", f"{a['value']:g}", respident="response1")
            andv = sub(orv, "and")
            sub(andv, "vargte", f"{a['value'] - a['tolerance']:g}", respident="response1")
            sub(andv, "varlte", f"{a['value'] + a['tolerance']:g}", respident="response1")
            sub(c, "setvar", "100", action="Set", varname="SCORE")

    elif t == "essay_question":
        meta(item, t, d["points"])
        rs = sub(pres, "response_str", ident="response1", rcardinality="Single")
        sub(sub(rs, "render_fib"), "response_label", ident="answer1", rshuffle="No")
        rp = sub(item, "resprocessing")
        outcomes(rp)
        c = sub(rp, "respcondition", continue_="No")
        sub(sub(c, "conditionvar"), "other")

    elif t == "matching_question":
        rights = []
        for p in d["pairs"]:
            r = clean_html(p["right"])
            if r not in rights:
                rights.append(r)
        right_ids = {r: f"{ident}_r{i}" for i, r in enumerate(rights, 1)}
        lefts = [p for p in d["pairs"] if clean_html(p["left"])]
        meta(item, t, d["points"], ",".join(f"{ident}_m{p['id']}" for p in lefts))
        for p in lefts:
            lid = sub(pres, "response_lid", ident=f"response_{ident}_m{p['id']}")
            mattext(lid, p["left"])
            rc = sub(lid, "render_choice")
            for r in rights:
                lab = sub(rc, "response_label", ident=right_ids[r])
                sub(sub(lab, "material"), "mattext", r)
        rp = sub(item, "resprocessing")
        outcomes(rp)
        share = 100 / len(lefts)
        for p in lefts:
            c = sub(rp, "respcondition")
            sub(sub(c, "conditionvar"), "varequal", right_ids[clean_html(p["right"])],
                respident=f"response_{ident}_m{p['id']}")
            sub(c, "setvar", f"{share:.4f}", action="Add", varname="SCORE")

    if rp_needed:
        feedback_blocks(item, d, f"{ident}_")
    md = item.find("itemmetadata")          # QTI order: itemmetadata, presentation, resprocessing, feedback
    if md is not None:
        item.remove(md)
        item.insert(0, md)


def assessment_xml(ident, title, questions):
    root = ET.Element("questestinterop", {
        "xmlns": "http://www.imsglobal.org/xsd/ims_qtiasiv1p2",
        "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
        "xsi:schemaLocation": "http://www.imsglobal.org/xsd/ims_qtiasiv1p2 "
                              "http://www.imsglobal.org/xsd/ims_qtiasiv1p2p1.xsd"})
    a = sub(root, "assessment", ident=ident, title=title)
    md = sub(a, "qtimetadata")
    f = sub(md, "qtimetadatafield")
    sub(f, "fieldlabel", "cc_maxattempts")
    sub(f, "fieldentry", "1")
    section = sub(a, "section", ident="root_section")
    for qident, d in questions:
        build_item(section, d, qident)
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def manifest_xml(pkg_ident, banks, files):
    root = ET.Element("manifest", {
        "identifier": pkg_ident,
        "xmlns": "http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1",
        "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance"})
    md = sub(root, "metadata")
    sub(md, "schema", "IMS Content")
    sub(md, "schemaversion", "1.1.3")
    sub(root, "organizations")
    res = sub(root, "resources")
    for ident in banks:
        r = sub(res, "resource", identifier=ident, type="imsqti_xmlv1p2")
        sub(r, "file", href=f"{ident}/{ident}.xml")
    for i, path in enumerate(sorted(files), 1):
        r = sub(res, "resource", identifier=f"file{i}", type="webcontent", href=path)
        sub(r, "file", href=path)
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True)
    ap.add_argument("--consolidated", required=True, type=Path, help="mbz_dedupe.py folder (with triage.csv)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--tiers", nargs="+", default=["High"], choices=["High", "Medium", "Low"])
    ap.add_argument("--group", choices=["category", "topic"], default="category",
                    help="one bank per original question category (default) or one per topic")
    args = ap.parse_args()

    db = sqlite3.connect(args.db)
    triage = [r for r in csv.DictReader(open(args.consolidated / "triage.csv", encoding="utf-8-sig"))
              if r["category"] == "Quiz questions" and r["value"] in args.tiers]
    reps = {v["cluster"]: v["id"] for v in csv.DictReader(open(args.consolidated / "versions.csv", encoding="utf-8-sig"))
            if v["is_representative"] == "yes"}
    backups = {r[0]: r[1:] for r in db.execute("SELECT id, path, course_shortname, backup_date FROM backups")}
    print(f"{len(triage)} question clusters selected (tiers: {', '.join(args.tiers)})")

    # Collect what to read from each backup
    by_backup = defaultdict(list)
    for r in triage:
        rid = reps.get(r["cluster"], "")
        if not rid.startswith("item:"):
            continue
        item_id = int(rid[5:])
        row = db.execute("SELECT backup_id, title, section FROM items WHERE id=?", (item_id,)).fetchone()
        body = db.execute("SELECT body FROM fts WHERE src='item' AND key=?", (str(item_id),)).fetchone()
        if not row:
            continue
        category = row[2].replace("Question bank: ", "", 1)
        by_backup[row[0]].append({"tri": r, "item_id": item_id, "name": row[1], "category": category,
                                  "body": body[0] if body else ""})

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    exported = defaultdict(lambda: defaultdict(list))   # topic -> bank title -> [(ident, d, info)]
    images = defaultdict(dict)                          # topic -> {zip path: bytes}
    report = []

    for n, (bid, wanted) in enumerate(by_backup.items(), 1):
        path, short, bdate = backups[bid]
        refs = db.execute("SELECT itemid, filearea, filename, contenthash FROM file_refs "
                          "WHERE backup_id=? AND component='question'", (bid,)).fetchall()
        print(f"[{n}/{len(by_backup)}] {Path(path).name}: {len(wanted)} question(s)")
        try:
            qxml, blobs = read_backup(Path(path), {r[3] for r in refs})
        except Exception as exc:
            for w in wanted:
                report.append({**w, "status": f"skipped: backup unreadable ({exc})"})
            continue
        root = ET.fromstring(qxml) if qxml else None
        files_by_item = defaultdict(dict)
        for itemid, area, fname, h in refs:
            files_by_item[itemid][fname] = h

        for w in wanted:
            info = {"course": short, "backup_date": bdate, "backup": Path(path).name}
            q = find_question(root, w["name"], w["category"], w["body"]) if root is not None else None
            if q is None:
                report.append({**w, **info, "status": "skipped: question not found in questions.xml"})
                continue
            d, reason = parse_question(q)
            if d is None:
                report.append({**w, **info, "qtype": ftext(q, "qtype"), "status": f"skipped: {reason}"})
                continue
            topic = w["tri"]["best_topic"]
            ident = f"q{w['item_id']}"

            # Embedded images: rewrite @@PLUGINFILE@@ links and package the files
            owner_ids = [d["id"]] + [a["id"] for a in d["answers"]] + [p["id"] for p in d["pairs"]]
            def relink(s):
                def rep(m):
                    fname = urllib.parse.unquote(m.group(1))
                    for oid in owner_ids:
                        h = files_by_item.get(oid, {}).get(fname)
                        if h and h in blobs:
                            zpath = f"web_resources/Quiz Files/{ident}/{fname}"
                            images[topic][zpath] = blobs[h]
                            return "$IMS-CC-FILEBASE$/" + urllib.parse.quote(f"Quiz Files/{ident}/{fname}")
                    return m.group(0)
                return PLUGINFILE_RE.sub(rep, s or "")
            d["text"], d["general_fb"] = relink(d["text"]), relink(d["general_fb"])
            for a in d["answers"]:
                a["text"], a["feedback"] = relink(a["text"]), relink(a["feedback"])
            for p in d["pairs"]:
                p["left"] = relink(p["left"])

            bank = w["category"] if args.group == "category" else topic.replace("_", " ").title()
            exported[topic][bank].append((ident, d, info))
            report.append({**w, **info, "qtype": d["qtype"], "status": "exported", "bank": bank,
                           "qti_type": d["type"],
                           "has_images": "yes" if "$IMS-CC-FILEBASE$" in d["text"] else ""})

    # Write one package + one review page per topic
    for topic, banks in exported.items():
        bank_idents, zpath = [], out / f"qti_{topic}.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for i, (bank, qs) in enumerate(sorted(banks.items()), 1):
                ident = f"{topic}_bank{i:03d}"
                title = f"{topic.replace('_', ' ').title()} - {bank}"[:250]
                z.writestr(f"{ident}/{ident}.xml", assessment_xml(ident, title, [(q, d) for q, d, _ in qs]))
                bank_idents.append(ident)
            for p, data in images[topic].items():
                z.writestr(p, data)
            z.writestr("imsmanifest.xml", manifest_xml(f"{topic}_qti_export", bank_idents, images[topic]))

        page = [f"<!doctype html><meta charset='utf-8'><title>{topic} questions</title>"
                "<style>body{font:14px sans-serif;max-width:900px;margin:auto}"
                ".q{border:1px solid #ccc;padding:10px;margin:10px 0}.ok{color:#080;font-weight:bold}"
                ".src{color:#666;font-size:12px}</style>",
                f"<h1>{html.escape(topic.replace('_', ' ').title())} - exported questions</h1>"]
        for bank, qs in sorted(banks.items()):
            page.append(f"<h2>{html.escape(bank)} ({len(qs)})</h2>")
            for ident, d, info in qs:
                page.append(f"<div class='q'><div class='src'>{ident} | {html.escape(d['qtype'])} | "
                            f"{html.escape(info['course'])} | {info['backup_date']}</div>"
                            f"<b>{html.escape(d['name'])}</b><div>{clean_html(d['text'])}</div><ul>")
                for a in d["answers"]:
                    mark = " <span class='ok'>✓ correct</span>" if a.get("fraction", 0) > 0 else ""
                    page.append(f"<li>{html.escape(clean_html(a['text']))}{mark}</li>")
                for p in d["pairs"]:
                    if clean_html(p["left"]):
                        page.append(f"<li>{html.escape(clean_html(p['left']))} → "
                                    f"<b>{html.escape(clean_html(p['right']))}</b></li>")
                page.append("</ul></div>")
        (out / f"review_{topic}.html").write_text("\n".join(page), encoding="utf-8")
        n = sum(len(v) for v in banks.values())
        print(f"{zpath.name}: {n} questions in {len(banks)} bank(s), {len(images[topic])} image(s)")

    with open(out / "questions.csv", "w", newline="", encoding="utf-8-sig") as f:
        cols = ["status", "topic", "bank", "qtype", "qti_type", "name", "category", "course", "backup_date",
                "cluster", "value", "core_terms_matched", "has_images", "backup"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in report:
            w.writerow({**r, "topic": r["tri"]["best_topic"], "cluster": r["tri"]["cluster"],
                        "value": r["tri"]["value"], "core_terms_matched": r["tri"]["core_terms_matched"]})
    ok = sum(1 for r in report if r["status"] == "exported")
    print(f"\n{ok} exported, {len(report) - ok} skipped (reasons in questions.csv)")


if __name__ == "__main__":
    main()
