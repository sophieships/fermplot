# shellcheck shell=sh disable=SC2034 # REPO_GATES_PY is read by the hook that sources this file.
# Sourced by the git hooks: sets REPO_GATES_PY to a Python that has repo-gates at the
# commit .repo-gates.toml pins. Git runs only hooks named after an event, so this file
# never runs on its own.
#
# Git exports GIT_DIR and GIT_INDEX_FILE to hooks. uv fetches the pinned commit with git,
# and with GIT_DIR set it writes to this repository's config (core.bare=true) instead of
# its cache, so uv runs without them and repo-gates then runs with them.
REPO_GATES_SHA=$(sed -n 's/^version *= *"\([0-9a-f]\{40\}\)".*/\1/p' "$CONFIG")
REPO_GATES_PY=$(env -u GIT_DIR -u GIT_INDEX_FILE -u GIT_WORK_TREE uvx -q --from "git+https://github.com/sophieships/repo-gates@$REPO_GATES_SHA" python -c 'import sys; print(sys.executable)' </dev/null) || exit 1
