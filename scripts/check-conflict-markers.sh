#!/usr/bin/env bash
# Fails when a tracked file holds a merge-conflict marker line, the diff3 base line included.

set -euo pipefail

if git grep -n -E '^(<<<<<<< |\|\|\|\|\|\|\| |>>>>>>> )' -- . ':!*.lock' ':!scripts/check-conflict-markers.sh'; then
  echo 'committed merge-conflict markers' >&2
  exit 1
fi
