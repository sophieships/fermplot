#!/usr/bin/env bash
#
# Fail when a NEXT_PUBLIC_* variable the frontend source reads is not forwarded
# into the production image build.
#
# Next inlines process.env.NEXT_PUBLIC_* at compile time, so a name the build
# does not take as a build arg is compiled in with its source default and no
# deployment can override it - silently, which is what let #491 survive two
# features that depended on those overrides. The forwarding path has two
# hand-kept halves and both are checked, because a name present in one and
# missing from the other fails exactly as silently:
#
#   1. the ARG block in the builder stage of docker/frontend/Dockerfile, which
#      only counts when it sits inside that stage and ahead of `next build` -
#      an ARG in another stage is inert and looks correct;
#   2. PUBLISH_ENV_VARS in the Makefile, the one list the publish-images recipe
#      turns into --build-arg flags for the images the deploy host pulls;
#   3. .env.publish.example, the file an operator copies to supply the values -
#      a name the recipe passes but that file never mentions reaches the build
#      unset, and the publish then refuses on a workstation rather than here.
#
# The recipe passes each name with the bare `--build-arg NAME` form, which takes
# the value from the shell it sourced .env.publish into. buildx says nothing when
# such a name is unset - it just applies the ARG default - so the two lines that
# make that work are asserted below rather than assumed.

set -euo pipefail

# sort and comm have to agree on collation. en_US.UTF-8 and C order '_' against
# letters differently (NEXT_PUBLIC_AUTH_MODE vs NEXT_PUBLIC_AUTHZ), and when the
# two disagree comm walks past a genuinely missing name and exits 0.
export LC_ALL=C

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src_dir="$repo_root/frontend/src"
dockerfile="$repo_root/docker/frontend/Dockerfile"
makefile="$repo_root/Makefile"
publish_env_example="$repo_root/.env.publish.example"

# grep exit 1 means "no matches", which is a result this script has to inspect.
# Exit 2 or worse means the scan itself broke - an unreadable or moved path -
# and must never reach the comparison, where it would read as "nothing missing".
# Plain `x="$(grep ... )"` cannot tell those apart: under set -e both abort the
# script here, with no message and no clue which file was at fault.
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
    # Every call site pipes this into sort, so the exit leaves only that
    # subshell; `set -o pipefail` above is what turns it into a whole-script
    # failure rather than an empty result. Keep the two together.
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

# Next inlines only a literal process.env.NEXT_PUBLIC_X member expression, so
# that is what counts as a read. Matching the bare name instead would make a
# comment or a test's vi.stubEnv demand a build arg for a variable no compiled
# code can see. Bracket access, process.env["NEXT_PUBLIC_X"], is not matched
# here and is not statically inlined either - do not write reads that way.
# -a because grep silently skips a file it reads as binary - one stray NUL byte
# in a .ts file would drop its reads from the scan while grep still exits 0.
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

# The build invocation is the cut-off that makes "declared too late" detectable,
# so its absence has to be an error rather than a cut-off that never fires. Left
# implicit, rewording the RUN line would silently widen the scan to the whole
# stage and let an ARG below the build - which Next never sees - pass as
# declared.
if ! grep -qE '^[[:space:]]*RUN[[:space:]].*next.*[[:space:]]build([[:space:]]|$)' <<<"$builder_all"; then
  echo "check-next-public-args: no 'next build' invocation in the builder stage of ${dockerfile#"$repo_root"/}." >&2
  echo "The build command was reworded; the ARG position check can no longer verify anything." >&2
  exit 1
fi
builder_stage="$(awk '/^[[:space:]]*RUN[[:space:]].*next.*[[:space:]]build([[:space:]]|$)/ { exit } { print }' <<<"$builder_all")"

# Docker allows leading whitespace before an instruction.
declared="$(scan "the builder stage" -oE '^[[:space:]]*ARG[[:space:]]+NEXT_PUBLIC_[A-Z0-9_]+' - <<<"$builder_stage" |
  awk '{print $2}' | sort -u)"

# A recipe runs to the next line that starts in column 1, so that is where the
# scan stops. Anchoring on the target line rather than on `--build-arg` keeps a
# renamed or deleted target from reading as "nothing missing".
publish_recipe="$(awk '
  /^publish-images:/ { in_target = 1; next }
  in_target && /^[^[:space:]#]/ { exit }
  in_target
' "$makefile")"
if [ -z "$publish_recipe" ]; then
  echo "check-next-public-args: no publish-images recipe found in ${makefile#"$repo_root"/}." >&2
  echo "The target was renamed or removed; this check can no longer verify anything." >&2
  exit 1
fi
# The recipe's flags are generated from PUBLISH_ENV_VARS, so that assignment is the
# list to compare - the expanded flags are not in the file text, and a second
# hand-written list is the drift this check exists to catch. The assignment continues
# across backslashes.
publish_vars="$(awk '
  /^PUBLISH_ENV_VARS[[:space:]]*:?=/ { collecting = 1 }
  collecting {
    line = $0
    sub(/#.*/, "", line)          # make drops the comment, and with it any line
    print line                    # continuation the comment swallowed, so the
    if (line !~ /\\$/) exit       # assignment ends exactly where make ends it
  }
' "$makefile")"
if [ -z "$publish_vars" ]; then
  echo "check-next-public-args: no PUBLISH_ENV_VARS assignment in ${makefile#"$repo_root"/}." >&2
  echo "The list was renamed or removed; this check can no longer verify anything." >&2
  exit 1
fi
published="$(scan "PUBLISH_ENV_VARS" -oE 'NEXT_PUBLIC_[A-Z0-9_]+' - <<<"$publish_vars" | sort -u)"

# Comment lines are dropped before anything looks at the build: they never run, and a
# commented-out `--build-arg` line reads exactly like a live one. The spelling varies
# (`#`, `@#`, `@ #`), and the recipe's own explanatory comments mention the flag too.
publish_code="$(grep -v '^[[:space:]]*@\?[[:space:]]*#' <<<"$publish_recipe")"

# The pre-flight command is what turns a name missing from the env file into a
# refusal, and the unset is what makes it a question about the file rather than
# about whatever the operator shell exports. Delete either and a publish goes back
# to compiling in source defaults without a word.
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

# Recipe lines are joined into the logical command they form, so what follows is
# asserted about the shell that actually runs buildx: a `set -a; . .env.publish` on
# some other recipe line would export nothing into this one.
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

# Values, not names: the recipe passes `--build-arg NAME` and takes NAME from the
# shell it sourced .env.publish into, so a name absent from the example file is a
# name the operator never learns to set.
supplied="$(scan "${publish_env_example#"$repo_root"/}" -oE '^NEXT_PUBLIC_[A-Z0-9_]+=' "$publish_env_example" |
  tr -d '=' | sort -u)"

# The builder stage names each variable twice - `ARG NAME` then `ENV NAME=$NAME` -
# and only the left-hand name is compared above. A wrong name on the right
# compiles in the wrong value, or an empty one, while every name the guard looks
# at is present and correct: #491's symptom, one token over. Dropping the prefix
# is the likeliest slip, and it is the slip that resolves to empty, so the pairing
# is checked against any variable name, not only NEXT_PUBLIC_ ones. The recipe
# needs no such check: `--build-arg NAME` has no right-hand side to get wrong.
# Not covered: a value split across a line continuation, where no single line
# carries both halves.
mispaired="$(awk '
  {
    line = $0
    sub(/^[[:space:]]+/, "", line)
    sub(/^([Ee][Nn][Vv]|[Aa][Rr][Gg])[[:space:]]+/, "", line)  # instructions are case-insensitive, and an
    if (line !~ /^NEXT_PUBLIC_/) next                          # ARG default expands earlier args, so it wires too
    sub(/[[:space:]]*\\$/, "", line)
    n = split(line, f, /[[:space:]]+/)
    if (n == 2 && f[1] ~ /^NEXT_PUBLIC_[A-Z0-9_]+$/) {         # legacy form:  ENV NAME VALUE
      check(f[1], f[2])
      next
    }
    for (i = 1; i <= n; i++)                                   # every NAME=VALUE pair, not just the first
      if (f[i] ~ /^NEXT_PUBLIC_[A-Z0-9_]+=/) {
        key = f[i]; sub(/=.*$/, "", key)
        val = f[i]; sub(/^[^=]*=/, "", val)
        check(key, val)
      }
  }
  # One build arg carries one name. A literal value is fine; a value built from
  # some other variable is not - compose that on the reader side, not here.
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

# Both gaps are reported before exiting: a name is usually missing from both
# files at once, and stopping at the first would cost a second round trip.
status=0
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$declared"))" \
  "declared as a builder-stage ARG in ${dockerfile#"$repo_root"/}" || status=1
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$published"))" \
  "listed in PUBLISH_ENV_VARS in ${makefile#"$repo_root"/}" || status=1
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$supplied"))" \
  "given a value to copy in ${publish_env_example#"$repo_root"/}" || status=1
if [ "$status" -ne 0 ]; then
  echo "Add an ARG + ENV in the builder stage, the name to PUBLISH_ENV_VARS, and a line in .env.publish.example, then re-run." >&2
  exit 1
fi

echo "check-next-public-args: all $(printf '%s\n' "$used" | wc -l | tr -d ' ') NEXT_PUBLIC_* names read by frontend/src are declared in the builder stage, listed in PUBLISH_ENV_VARS, and present in .env.publish.example."
