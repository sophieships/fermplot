#!/usr/bin/env bash
#
# Fail when a NEXT_PUBLIC_* variable the frontend source reads has no matching
# ARG in docker/frontend/Dockerfile.
#
# Next inlines process.env.NEXT_PUBLIC_* at compile time, so a name the image
# build does not take as a build arg is baked in with its source default and no
# deployment can override it - silently, which is what made #491 survive two
# features that depended on those overrides. Deriving the list from a grep
# rather than from a hand-kept list is what keeps a newly added variable from
# being missed.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src_dir="$repo_root/frontend/src"
dockerfile="$repo_root/docker/frontend/Dockerfile"

used="$(grep -rhoE 'NEXT_PUBLIC_[A-Z0-9_]+' "$src_dir" | sort -u)"
if [ -z "$used" ]; then
  echo "check-next-public-args: found no NEXT_PUBLIC_* references under $src_dir." >&2
  echo "That is almost certainly a broken scan rather than a clean result; check the path." >&2
  exit 1
fi

declared="$(grep -oE '^ARG[[:space:]]+NEXT_PUBLIC_[A-Z0-9_]+' "$dockerfile" | awk '{print $2}' | sort -u)"

missing="$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$declared"))"
if [ -n "$missing" ]; then
  echo "check-next-public-args: read by frontend/src but not declared as an ARG in ${dockerfile#"$repo_root"/}:" >&2
  printf '  %s\n' $missing >&2
  echo "Add an ARG + ENV for each in the builder stage and a matching build arg in docker-compose.prod.yml." >&2
  exit 1
fi

echo "check-next-public-args: all $(printf '%s\n' "$used" | wc -l | tr -d ' ') NEXT_PUBLIC_* names read by frontend/src are declared as build args."
