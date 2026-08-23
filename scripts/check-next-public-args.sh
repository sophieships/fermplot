#!/usr/bin/env bash
#
# Fail when a NEXT_PUBLIC_* variable the frontend source reads is not forwarded
# into the production image build.
#
# Next inlines process.env.NEXT_PUBLIC_* at compile time, so a name the build
# does not take as a build arg is compiled in with its source default and no
# deployment can override it - silently, which is what let #491 survive two
# features that depended on those overrides. The forwarding path has two
# hand-kept halves and all of them are checked, because a name present in one
# and missing from another fails exactly as silently:
#
#   1. the ARG block in the builder stage of docker/frontend/Dockerfile, which
#      only counts when it sits inside that stage and ahead of `next build` -
#      an ARG in another stage is inert and looks correct;
#   2. the frontend service's build.args block in docker-compose.prod.yml;
#   3. the --build-arg list in the Makefile's publish-images recipe, which is
#      what the images the deploy host pulls are actually built with.

set -euo pipefail

# sort and comm have to agree on collation. en_US.UTF-8 and C order '_' against
# letters differently (NEXT_PUBLIC_AUTH_MODE vs NEXT_PUBLIC_AUTHZ), and when the
# two disagree comm walks past a genuinely missing name and exits 0.
export LC_ALL=C

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src_dir="$repo_root/frontend/src"
dockerfile="$repo_root/docker/frontend/Dockerfile"
compose="$repo_root/docker-compose.prod.yml"
makefile="$repo_root/Makefile"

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

# Anchored to the services: block. Matching on indentation alone would happily
# read a same-shaped `frontend:` under an x-templates: or anchor block instead,
# and report the decoy's args as forwarded.
frontend_args="$(awk '
  /^services:[[:space:]]*(#.*)?$/ { in_services = 1; next }
  in_services && /^[^[:space:]#]/ { exit }
  !in_services { next }
  /^  frontend:/ { in_service = 1; next }
  in_service && /^  [^[:space:]]/ { exit }
  in_service && /^      args:[[:space:]]*$/ { in_args = 1; next }
  in_args && /^[[:space:]]*$/ { next }
  in_args && /^        [^[:space:]]/ { print; next }
  in_args { in_args = 0 }
' "$compose")"
if [ -z "$frontend_args" ]; then
  echo "check-next-public-args: no frontend build.args block found in ${compose#"$repo_root"/}." >&2
  echo "The service or the block moved; this check can no longer verify anything." >&2
  exit 1
fi
forwarded="$(scan "the frontend build.args block" -oE '^[[:space:]]+NEXT_PUBLIC_[A-Z0-9_]+:' - <<<"$frontend_args" |
  tr -d ' :' | sort -u)"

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
# The pattern is bracketed rather than written as --build-arg because grep reads
# a leading -- as its own option terminator.
published="$(scan "the publish-images recipe" -oE '[-][-]build-arg[[:space:]]+NEXT_PUBLIC_[A-Z0-9_]+' - <<<"$publish_recipe" |
  awk '{print $2}' | sort -u)"

# Each half of the forwarding path names the variable twice - `ENV NAME=$NAME`,
# `NAME: ${NAME:-}`, `--build-arg NAME='$(NAME)'` - and only the left-hand name
# is compared above. A wrong
# name on the right compiles in the wrong value, or an empty one, while every
# name the guard looks at is present and correct: #491's symptom, one token
# over. Dropping the prefix is the likeliest slip, because the lines just above
# the args block do read `AUTH_MODE=${AUTH_MODE:-api_key}` - and it is the slip
# that resolves to empty, so it is checked against any variable name, not only
# NEXT_PUBLIC_ ones. Not covered: a value split across a line continuation,
# where no single line carries both halves.
mispaired="$(awk '
  {
    line = $0
    gsub(/\$\$/, "", line)                                     # compose spells a literal $ as $$
    sub(/^[[:space:]]+/, "", line)
    sub(/^([Ee][Nn][Vv]|[Aa][Rr][Gg])[[:space:]]+/, "", line)  # instructions are case-insensitive, and an
    sub(/^--build-arg[[:space:]]+/, "", line)                  # ARG default expands earlier args, so it wires too
    if (line !~ /^NEXT_PUBLIC_/) next
    sub(/[[:space:]]*\\$/, "", line)
    if (line ~ /^NEXT_PUBLIC_[A-Z0-9_]+[[:space:]]*:/) {       # compose form:  NAME: value
      key = line; sub(/[[:space:]]*:.*$/, "", key)
      val = line; sub(/^[^:]*:[[:space:]]*/, "", val)
      check(key, val)
      next
    }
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
  # $NAME, ${NAME} and the make form $(NAME) all count as a reference.
  function check(key, val,   ref) {
    if (!match(val, /\$[({]?[A-Za-z_][A-Za-z0-9_]*/)) return
    ref = substr(val, RSTART, RLENGTH)
    sub(/^\$[({]?/, "", ref)
    if (key != ref) print key " <- $" ref
  }
' <<<"$builder_stage
$frontend_args
$publish_recipe")"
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
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$forwarded"))" \
  "forwarded as a build arg in ${compose#"$repo_root"/}" || status=1
fail_missing "$(comm -23 <(printf '%s\n' "$used") <(printf '%s\n' "$published"))" \
  "passed as a --build-arg by publish-images in ${makefile#"$repo_root"/}" || status=1
if [ "$status" -ne 0 ]; then
  echo "Add an ARG + ENV in the builder stage, a matching build arg in the compose file, and a --build-arg in the publish-images recipe, then re-run." >&2
  exit 1
fi

echo "check-next-public-args: all $(printf '%s\n' "$used" | wc -l | tr -d ' ') NEXT_PUBLIC_* names read by frontend/src are declared in the builder stage, forwarded by docker-compose.prod.yml, and passed by publish-images."
