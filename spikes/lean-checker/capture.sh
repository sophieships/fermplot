#!/bin/bash
# Keep the database harness and its generated files in a fresh application tree.
set -euo pipefail
: "${CAPTURES:?Set CAPTURES to a new output directory}"
checker="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$checker/../.." && pwd)"
mkdir -p "$(dirname "$CAPTURES")"
mkdir "$CAPTURES"
export FERM_OUT="$(cd "$CAPTURES" && pwd)"
sandbox="$(mktemp -d "${TMPDIR:-/tmp}/checker-app.XXXXXXXX")"
trap 'rm -rf -- "$sandbox"' EXIT
git -C "$root" archive HEAD | tar -xf - -C "$sandbox"
cd "$sandbox"
for file in test_live.py source.py; do
    test ! -e "backend/tests/$file"
    cp "$checker/$file" backend/tests/
done
unset TEST_DATABASE_URL TEST_MIGRATION_DATABASE_URL
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 RAYON_NUM_THREADS=1
export UV_CONCURRENT_INSTALLS=1 UV_CONCURRENT_BUILDS=1 UV_CONCURRENT_DOWNLOADS=2
make -s backend-env
make -s test-integration CI_ENV_READY=1 CI_INTEGRATION_WORKERS=1 TEST_PATHS='tests/test_live.py -x --tb=short'
python3 - <<'PY'
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

root = Path(os.environ["FERM_OUT"])
counts = Counter()
for path in root.glob("*.json"):
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != path.with_suffix(".sha256").read_text():
        raise ValueError(f"Capture digest mismatch for {path.stem}")
    counts[json.loads(payload)["result"]["result"]["tolerance"]["status"]] += 1
if counts != {"pass": 20, "violation": 9, "budget_exhausted": 18}:
    raise ValueError(f"Unexpected API outcomes {counts}")
print("Checked 47 API captures", dict(counts))
PY
