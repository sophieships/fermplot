#!/usr/bin/env bash
# Fails when a NEXT_PUBLIC_* name frontend/src reads is missing from the builder-stage ARGs
# in docker/frontend/Dockerfile, PUBLISH_ENV_VARS in make/publish.mk, or .env.publish.example.
# Next inlines these at compile time, so a name missing from any one of the three is compiled
# in with the source default and nothing reports it (#491).

set -euo pipefail

# sort and comm must agree on collation: en_US.UTF-8 and C order '_' against letters
# differently, and comm then walks past a missing name and exits 0.
export LC_ALL=C

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src_dir="$repo_root/frontend/src"
dockerfile="$repo_root/docker/frontend/Dockerfile"
publish_mk="$repo_root/make/publish.mk"
publish_env_example="$repo_root/.env.publish.example"

# grep exit 1 is "no matches" and is inspected; exit 2 or worse is a broken scan and must
# not reach the comparison as "nothing missing". `x=$(grep ...)` under set -e cannot tell them apart.
scan() {
  local label="$1"
  shift
  local out status
  set +e
  out="$(grep "$@")"
  status=$?
  set -e
  if [ "$status" -gt 1 ]; then
    echo "check-next-public-args: cannot scan ${label} (grep exit ${status})." >&2
    # Call sites pipe this into sort, so the exit leaves only that subshell;
    # `set -o pipefail` above turns it into a whole-script failure.
    exit 1
  fi
  printf '%s' "$out"
}

fail_missing() {
  local names="$1" where="$2"
  [ -n "$names" ] || return 0
  echo "check-next-public-args: read by frontend/src but not ${where}:" >&2
  printf '%s\n' "$names" | sed 's/^/  /' >&2
  return 1
}

# Next inlines only a literal process.env.NEXT_PUBLIC_X member expression, so only that counts
# as a read; bracket access is not inlined either, so do not write reads that way.
# -a: grep silently skips a file it reads as binary (one stray NUL byte) while exiting 0.
used="$(scan "$src_dir" -rhoaE 'process\.env\.NEXT_PUBLIC_[A-Z0-9_]+' "$src_dir" |
  sed 's/^process\.env\.//' | sort -u)"
if [ -z "$used" ]; then
  echo "check-next-public-args: found no process.env.NEXT_PUBLIC_* reads under ${src_dir}." >&2
  echo "That is a broken scan rather than a clean result; check the path." >&2
  exit 1
fi

builder_all="$(awk '
  /^FROM[[:space:]]+.*[[:space:]][Aa][Ss][[:space:]]+builder[[:space:]]*$/ { in_builder = 1; next }
  in_builder && /^FROM[[:space:]]/ { exit }
  in_builder
' "$dockerfile")"
if [ -z "$builder_all" ]; then
  echo "check-next-public-args: no builder stage found in ${dockerfile#"$repo_root"/}." >&2
  echo "The stage was renamed or removed; this check can no longer verify anything." >&2
  exit 1
fi

# The `next build` line is the cut-off that makes "declared too late" detectable; without it
# the scan widens to the whole stage and an ARG below the build passes as declared.
if ! grep -qE '^[[:space:]]*RUN[[:space:]].*next.*[[:space:]]build([[:space:]]|$)' <<<"$builder_all"; then
  echo "check-next-public-args: no 'next build' invocation in the builder stage of ${dockerfile#"$repo_root"/}." >&2
  echo "The build command was reworded; the ARG position check can no longer verify anything." >&2
  exit 1
fi
builder_stage="$(awk '/^[[:space:]]*RUN[[:space:]].*next.*[[:space:]]build([[:space:]]|$)/ { exit } { print }' <<<"$builder_all")"

# Docker allows leading whitespace before an instruction.
declared="$(scan "the builder stage" -oE '^[[:space:]]*ARG[[:space:]]+NEXT_PUBLIC_[A-Z0-9_]+' - <<<"$builder_stage" |
  awk '{print $2}' | sort -u)"

# A recipe runs to the next line that starts in column 1. Anchoring on the target line, not on
# `--build-arg`, keeps a renamed or deleted target from reading as "nothing missing".
publish_recipe="$(awk '
  /^publish-images:/ { in_target = 1; next }
  in_target && /^[^[:space:]#]/ { exit }
  in_target
' "$publish_mk")"
if [ -z "$publish_recipe" ]; then
  echo "check-next-public-args: no publish-images recipe found in ${publish_mk#"$repo_root"/}." >&2
  echo "The target was renamed or removed; this check can no longer verify anything." >&2
  exit 1
fi
# The recipe's flags are generated from PUBLISH_ENV_VARS, so that assignment (continued
# across backslashes) is the list to compare; the expanded flags are not in the file text.
publish_vars="$(awk '
  /^PUBLISH_ENV_VARS[[:space:]]*:?=/ { collecting = 1 }
  collecting {
    line = $0
    sub(/#.*/, "", line)          # make drops a comment and any continuation it swallowed
    print line
    if (line !~ /\\$/) exit
  }
' "$publish_mk")"
if [ -z "$publish_vars" ]; then
  echo "check-next-public-args: no PUBLISH_ENV_VARS assignment in ${publish_mk#"$repo_root"/}." >&2
  echo "The list was renamed or removed; this check can no longer verify anything." >&2
  exit 1
fi
published="$(scan "PUBLISH_ENV_VARS" -oE 'NEXT_PUBLIC_[A-Z0-9_]+' - <<<"$publish_vars" | sort -u)"

# Comment lines are dropped first: a commented-out `--build-arg` reads like a live one, and
# the spelling varies (`#`, `@#`, `@ #`).
publish_code="$(grep -v '^[[:space:]]*@\?[[:space:]]*#' <<<"$publish_recipe")"

# The pre-flight unset + loop is what turns a name missing from the env file into a refusal;
# without either a publish compiles in source defaults without a word.
preflight="$(awk '
  { cmd = cmd $0 "\n" }
  /\\$/ { next }
  cmd ~ /for v in/ { printf "%s", cmd; exit }
  { cmd = "" }
' <<<"$publish_code")"
for required in 'unset $(PUBLISH_ENV_VARS)' 'for v in $(PUBLISH_ENV_VARS)'; do
  grep -qF "$required" <<<"$preflight" && continue
  echo "check-next-public-args: the publish-images recipe no longer runs \`$required\`." >&2
  echo "Without it a $(basename "$publish_env_example" .example) missing a name publishes the source default instead of refusing." >&2
  exit 1
done

# Recipe lines are joined into their logical command, so this asserts about the shell that
# runs buildx: a `set -a; . .env.publish` on another recipe line exports nothing into it.
frontend_build="$(awk '
  { cmd = cmd $0 "\n" }
  /\\$/ { next }
  cmd ~ /--build-arg/ { printf "%s", cmd; exit }
  { cmd = "" }
' <<<"$publish_code")"
if [ -z "$frontend_build" ]; then
  echo "check-next-public-args: no --build-arg invocation in the publish-images recipe." >&2
  echo "The frontend build was reworded; this check can no longer verify anything." >&2
  exit 1
fi
if ! grep -qF 'foreach v,$(PUBLISH_ENV_VARS),--build-arg $(v)' <<<"$frontend_build"; then
  echo "check-next-public-args: the frontend build no longer turns PUBLISH_ENV_VARS into --build-arg flags." >&2
  echo "Whatever it passes instead is unchecked; restore the generated flags or teach this script the new shape." >&2
  exit 1
fi
if ! grep -qF 'set -a; . "./$(PUBLISH_ENV_FILE)"' <<<"$frontend_build"; then
  echo "check-next-public-args: the frontend build no longer exports the publish env file into its own shell." >&2
  echo "A bare --build-arg NAME then falls back to the ARG default without a word - the failure this script exists to prevent." >&2
  exit 1
fi

# A name absent from the example file is a name the operator never learns to set.
supplied="$(scan "${publish_env_example#"$repo_root"/}" -oE '^NEXT_PUBLIC_[A-Z0-9_]+=' "$publish_env_example" |
  tr -d '=' | sort -u)"

# Only the left-hand name of `ENV NAME=$NAME` is compared above; a wrong right-hand side
# compiles in a different value (#491, one token over). Checked against any variable name,
# since dropping the prefix is the likeliest slip. Not covered: a value split across a continuation.
mispaired="$(awk '
  {
    line = $0
    sub(/^[[:space:]]+/, "", line)
    sub(/^([Ee][Nn][Vv]|[Aa][Rr][Gg])[[:space:]]+/, "", line)  # case-insensitive; an ARG default can wire too
    if (line !~ /^NEXT_PUBLIC_/) next
    sub(/[[:space:]]*\\$/, "", line)
    n = split(line, f, /[[:space:]]+/)
    if (n == 2 && f[1] ~ /^NEXT_PUBLIC_[A-Z0-9_]+$/) {         # legacy form:  ENV NAME VALUE
      check(f[1], f[2])
      next
    }
    for (i = 1; i <= n; i++)
      if (f[i] ~ /^NEXT_PUBLIC_[A-Z0-9_]+=/) {
        key = f[i]; sub(/=.*$/, "", key)
        val = f[i]; sub(/^[^=]*=/, "", val)
        check(key, val)
      }
  }
  # A value built from another variable is rejected: compose that on the reader side.
  function check(key, val,   ref) {
    if (!match(val, /\$\{?[A-Za-z_][A-Za-z0-9_]*/)) return
    ref = substr(val, RSTART, RLENGTH)
    sub(/^\$\{?/, "", ref)
    if (key != ref) print key " <- $" ref
  }
' <<<"$builder_stage")"
if [ -n "$mispaired" ]; then
  echo "check-next-public-args: build arg wired to a different variable than its own name:" >&2
  printf '%s\n' "$mispaired" | sed 's/^/  /' >&2
  echo "The value compiled into the bundle would not be the one that name is set to." >&2
  exit 1
fi

# All three gaps are reported before exiting; a name is usually missing from all at once.
status=0
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$declared"))" \
  "declared as a builder-stage ARG in ${dockerfile#"$repo_root"/}" || status=1
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$published"))" \
  "listed in PUBLISH_ENV_VARS in ${publish_mk#"$repo_root"/}" || status=1
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$supplied"))" \
  "given a value to copy in ${publish_env_example#"$repo_root"/}" || status=1
if [ "$status" -ne 0 ]; then
  echo "Add an ARG + ENV in the builder stage, the name to PUBLISH_ENV_VARS, and a line in .env.publish.example, then re-run." >&2
  exit 1
fi

echo "check-next-public-args: all $(printf '%s\n' "$used" | wc -l | tr -d ' ') NEXT_PUBLIC_* names read by frontend/src are declared in the builder stage, listed in PUBLISH_ENV_VARS, and present in .env.publish.example."
