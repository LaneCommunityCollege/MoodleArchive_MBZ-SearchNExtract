#!/usr/bin/env bash
# Example end-to-end run. Copy this file, edit the CONFIG block, then: bash my_run.sh
# Every step can also be run on its own; see README.md and docs/REPLICATION_GUIDE.md.
set -euo pipefail

# ---------------- CONFIG ----------------
BACKUPS="ca_courses"            # folder of (already scrubbed) .mbz backups, scanned recursively
PATTERNS=()                     # optional file-name filters, e.g. (--pattern "*ca_1*" --pattern "*ca_2*")
DB="culinary.sqlite"            # index file to create/update
TERMS_DIR="terms"               # holds <topic>_core.txt and <topic>_broad.txt files
RESULTS="results"               # output root
QTI_TIERS=(High Medium)         # which rated quiz questions to export
QTI_GROUP="topic"               # "topic" = one bank per topic; "category" = one per original Moodle category
# ----------------------------------------

HERE="$(cd "$(dirname "$0")" && pwd)"
python3 -c "import sqlite3; sqlite3.connect(':memory:').execute('create virtual table t using fts5(x)')" \
  || { echo "This Python's SQLite lacks FTS5"; exit 1; }

echo "== 1. Index"
caffeinate -i true 2>/dev/null && KEEPAWAKE="caffeinate -i" || KEEPAWAKE=""
$KEEPAWAKE python3 "$HERE/mbz_index.py" "$BACKUPS" --db "$DB" ${PATTERNS[@]+"${PATTERNS[@]}"}

echo "== 2. Search (one run per term file)"
FOLDERS=()
for f in "$TERMS_DIR"/*_core.txt "$TERMS_DIR"/*_broad.txt; do
  name="$(basename "$f" .txt)"
  python3 "$HERE/mbz_search.py" --db "$DB" --out "$RESULTS/$name" --terms "$f" --text
  FOLDERS+=("$RESULTS/$name")
done

echo "== 3. Consolidate duplicates"
rm -rf "$RESULTS/consolidated"
python3 "$HERE/mbz_dedupe.py" --db "$DB" --out "$RESULTS/consolidated" "${FOLDERS[@]}"

echo "== 4. Triage by type and value"
python3 "$HERE/mbz_triage.py" --db "$DB" --consolidated "$RESULTS/consolidated" --terms "$TERMS_DIR"/*.txt

echo "== 5. Export quiz questions (QTI 1.2)"
python3 "$HERE/mbz_qti_export.py" --db "$DB" --consolidated "$RESULTS/consolidated" \
  --out "$RESULTS/consolidated/qti" --tiers "${QTI_TIERS[@]}" --group "$QTI_GROUP"

echo "== 6. Prepare the review digest (optional AI-assisted or manual review)"
python3 "$HERE/review_extract.py" "$RESULTS/consolidated" "$RESULTS/review/texts.jsonl"
python3 "$HERE/review_digest.py" --consolidated "$RESULTS/consolidated" --texts "$RESULTS/review/texts.jsonl" \
  --terms "$TERMS_DIR"/*.txt --out "$RESULTS/review/digest.md"

echo "Done. Start with $RESULTS/consolidated/summary.txt and $RESULTS/review/digest.md"
