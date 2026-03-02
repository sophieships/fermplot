#!/usr/bin/env bash
# Keep AGENTS.md in lockstep with CLAUDE.md for deterministic agent guidance.
set -euo pipefail

PROJECT_ROOT="$(git rev-parse --show-toplevel)"
CLAUDE_FILE="$PROJECT_ROOT/CLAUDE.md"
AGENTS_FILE="$PROJECT_ROOT/AGENTS.md"

if [ ! -f "$CLAUDE_FILE" ]; then
    echo "CLAUDE.md not found at repo root."
    exit 1
fi

if [ -f "$AGENTS_FILE" ] && cmp -s "$CLAUDE_FILE" "$AGENTS_FILE"; then
    exit 0
fi

cp "$CLAUDE_FILE" "$AGENTS_FILE"

if git rev-parse --is-inside-work-tree > /dev/null 2>&1; then
    if ! git add "$AGENTS_FILE" > /dev/null 2>&1; then
        echo "Warning: Failed to stage AGENTS.md" >&2
    fi
fi
