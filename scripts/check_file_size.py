#!/usr/bin/env python3
"""Refuse files that grow past the size cap.

A file fails when its new size is over CAP bytes and it is new, or it was at or
under the cap before, or it grew. A file already over the cap that shrinks or
stays the same passes, so the cap ratchets the repo down without a flag day.

Modes:
  --staged              compare the index against HEAD (pre-commit hook)
  --range BASE HEAD     compare files changed between merge-base(BASE, HEAD) and HEAD (CI)

Paths whose git attributes say binary, -diff, linguist-generated or
linguist-vendored are skipped. Mark generated outputs and lockfiles in
.gitattributes rather than exempting them here.
"""

from __future__ import annotations

import subprocess
import sys

CAP = 20_000  # bytes; about 5,000 tokens at the measured 4.0 to 4.5 bytes per token
SKIP_ATTRS = {("binary", "set"), ("diff", "unset"), ("linguist-generated", "set"),
              ("linguist-generated", "true"), ("linguist-vendored", "set"),
              ("linguist-vendored", "true")}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def blob_size(rev: str, path: str) -> int | None:
    proc = subprocess.run(["git", "cat-file", "-s", f"{rev}:{path}"], capture_output=True, text=True)
    return int(proc.stdout) if proc.returncode == 0 else None


def skipped(paths: list[str]) -> set[str]:
    if not paths:
        return set()
    out = git("check-attr", "binary", "diff", "linguist-generated", "linguist-vendored", "--", *paths)
    skip: set[str] = set()
    for line in out.splitlines():
        path, attr, value = line.rsplit(": ", 2)
        if (attr, value) in SKIP_ATTRS:
            skip.add(path)
    return skip


def changed(before_rev: str, after_rev: str | None) -> list[str]:
    args = ["diff", "--name-only", "--diff-filter=AM", before_rev]
    if after_rev is None:
        args.insert(1, "--cached")
    else:
        args.append(after_rev)
    return [p for p in git(*args).splitlines() if p]


def main(argv: list[str]) -> int:
    if argv[:1] == ["--staged"]:
        before_rev, after_rev = "HEAD", None
        if subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], capture_output=True).returncode:
            before_rev = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # the empty tree, for a first commit
    elif argv[:1] == ["--range"] and len(argv) == 3:
        before_rev = git("merge-base", argv[1], argv[2]).strip()
        after_rev = argv[2]
    else:
        print(__doc__, file=sys.stderr)
        return 2

    paths = changed(before_rev, after_rev)
    skip = skipped(paths)
    failures: list[tuple[str, int | None, int]] = []
    for path in paths:
        if path in skip:
            continue
        after = blob_size(after_rev, path) if after_rev else blob_size("", path)
        if after is None or after <= CAP:
            continue
        before = blob_size(before_rev, path)
        if before is None or before <= CAP or after > before:
            failures.append((path, before, after))

    if not failures:
        return 0

    print(f"File size cap: {CAP:,} bytes (about {CAP // 4:,} tokens). These files are over it and grew:\n")
    for path, before, after in failures:
        was = "new" if before is None else f"was {before:,}"
        print(f"  {path}: {after:,} bytes ({was})")
    print(
        "\nSplit before committing. Move one responsibility to a new module and name the"
        "\nboundary after what moves (a type and its functions, one screen, one command)."
        "\nMigrate the callers in the same commit; do not leave a re-export shim. Split a test"
        "\nfile by behaviour, one file per feature under test. A file over the cap may shrink"
        "\nbut not grow. A generated file gets `linguist-generated` in .gitattributes instead"
        "\nof a split. Do not use --no-verify: CI runs this same check on the pull request."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
