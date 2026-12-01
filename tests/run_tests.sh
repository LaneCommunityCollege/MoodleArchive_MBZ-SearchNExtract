#!/usr/bin/env bash
# End-to-end test of the whole pipeline on small synthetic Moodle backups.
# Needs the test-only packages: pip install python-docx python-pptx reportlab
# Run from anywhere:  bash tests/run_tests.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(dirname "$HERE")"
WORK="$(mktemp -d)"; echo "Working in $WORK"
mkdir -p "$WORK/backups/a" "$WORK/backups/b" "$WORK/backups/c"
python3 "$HERE/make_fake.py"      "$WORK/backups/a"
python3 "$HERE/make_versions.py"  "$WORK/backups/b"
python3 "$HERE/make_questions.py" "$WORK/backups/c"
cd "$WORK"
python3 "$ROOT/mbz_index.py" backups --db test.sqlite
for t in food_safety_core food_safety_broad plated_desserts_core plated_desserts_broad; do
  python3 "$ROOT/mbz_search.py" --db test.sqlite --out "results/$t" --terms "$ROOT/terms/$t.txt" --text
done
python3 "$ROOT/mbz_dedupe.py" --db test.sqlite --out results/consolidated \
  results/food_safety_core results/food_safety_broad results/plated_desserts_core results/plated_desserts_broad
python3 "$ROOT/mbz_triage.py" --db test.sqlite --consolidated results/consolidated --terms "$ROOT"/terms/*.txt
python3 "$ROOT/mbz_qti_export.py" --db test.sqlite --consolidated results/consolidated --out results/qti \
  --tiers High Medium Low --group topic
python3 "$ROOT/review_extract.py" results/consolidated review/texts.jsonl --tiers High Medium Low
python3 "$ROOT/review_digest.py" --consolidated results/consolidated --texts review/texts.jsonl \
  --terms "$ROOT"/terms/*.txt --out review/digest.md
python3 "$HERE/check_results.py" "$WORK"
