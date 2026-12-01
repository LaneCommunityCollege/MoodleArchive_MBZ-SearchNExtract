"""Assertions for run_tests.sh. Prints PASS/FAIL per check; exits non-zero on any failure."""
import csv, sys, zipfile
from pathlib import Path
W = Path(sys.argv[1]); R = W / "results"
fails = 0
def check(name, ok, detail=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    fails += 0 if ok else 1
clusters = list(csv.DictReader(open(R/"consolidated/clusters.csv", encoding="utf-8-sig")))
triage = list(csv.DictReader(open(R/"consolidated/triage.csv", encoding="utf-8-sig")))
qcsv = list(csv.DictReader(open(R/"qti/questions.csv", encoding="utf-8-sig")))
# 1. content found by what is inside a file, not its name (scan0001.dat is really a .docx)
check("mislabeled file indexed by content", any("scan0001" in c["representative"] for c in clusters))
# 2. legacy .doc found through crude extraction
check("legacy .doc searchable", any(c["representative"] == "old_sanitation.doc" for c in clusters))
# 3. revised versions grouped, newest kept
cool = [c for c in clusters if c["representative"].startswith("Cooling") and c["representative"].endswith(".docx")]
check("revisions grouped into one cluster", len(cool) == 1 and cool[0]["versions"] == "2", cool)
check("newest version is representative", cool and cool[0]["representative"] == "Cooling Lecture v2.docx")
# 4. identical short wrapper activities merged and rated Low
wr = [t for t in triage if t["category"] == "Activity wrappers"]
check("wrapper activities merged and Low", len(wr) == 1 and wr[0]["value"] == "Low", wr)
# 5. QTI export
exported = [q for q in qcsv if q["status"] == "exported"]
check("8 questions exported, cloze skipped", len(exported) == 8 and any("cloze" in q["status"] for q in qcsv),
      f"{len(exported)} exported")
z = zipfile.ZipFile(R/"qti/qti_food_safety.zip")
xml = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xml") and "manifest" not in n)
check("latest Moodle 4 version exported (20 seconds correct)", "_102</varequal>" in xml)
check("question image packaged", any(n.endswith("thermo.png") for n in z.namelist()))
check("review page written", (R/"qti/review_food_safety.html").exists())
# 6. review digest
check("review digest written", (W/"review/digest.md").stat().st_size > 200)
print("\nALL TESTS PASSED" if not fails else f"\n{fails} CHECK(S) FAILED"); sys.exit(1 if fails else 0)
