#!/usr/bin/env python3
"""Fail when a scientific-regression response changes and no implementation version moves.

A baseline is a JSON file in ``backend/tests/fixtures/scientific_regression`` that holds
``responses``. A response is compared when both sides record it with the same inputs:
the case's ``sources`` section and the response's ``spec``. A case or response whose
inputs changed is skipped like a new one, because a different input is a different
question and no stored result is stale. With the same inputs, a different resolved input
(everything in the response except ``result``) points at ``RESOLVER_VERSION``, and a
different ``result`` over the same resolved input points at ``EVALUATOR_VERSION``. Stored
results stay fresh unless one of the two moves, so the check fails when neither does.
The ``ingestion``, ``catalogue`` and ``reads`` sections are not compared: neither version
describes them.

The base is the merge base with ``--base-ref`` and the head is the working tree. A hosted
pull-request run compares the merge base of ``PR_BASE_SHA`` and ``PR_HEAD_SHA`` with
``PR_HEAD_SHA``, so a bump that main made is never counted as the pull request's.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINES = "backend/tests/fixtures/scientific_regression"
VERSIONS = {
    "EVALUATOR_VERSION": "backend/app/services/scientific_methods.py",
    "RESOLVER_VERSION": "backend/app/services/retained_execution.py",
}


@dataclass(frozen=True)
class Tree:
    """One side of the comparison: a commit, or the working tree when ``ref`` is None."""

    root: Path
    ref: str | None

    def _git(self, *arguments: str) -> str | None:
        result = subprocess.run(
            ["git", "-c", "core.quotepath=off", *arguments],
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        return result.stdout if result.returncode == 0 else None

    def read(self, path: str) -> str | None:
        """Return the text of ``path`` on this side, or None when it is absent."""
        if self.ref is not None:
            return self._git("show", f"{self.ref}:{path}")
        file = self.root / path
        return file.read_text() if file.is_file() else None

    def baseline_paths(self) -> list[str]:
        """Return the JSON files in the baseline directory on this side."""
        if self.ref is None:
            names = [path.name for path in (self.root / BASELINES).glob("*.json")]
        else:
            listed = self._git("ls-tree", "--name-only", self.ref, f"{BASELINES}/") or ""
            names = [PurePosixPath(line).name for line in listed.splitlines()]
        return sorted(f"{BASELINES}/{name}" for name in names if name.endswith(".json"))

    def cases(self) -> dict[str, dict]:
        """Map each case key to its baseline record."""
        found: dict[str, dict] = {}
        for path in self.baseline_paths():
            try:
                record = json.loads(self.read(path) or "null")
            except json.JSONDecodeError as error:
                raise SystemExit(
                    f"scientific versions: {path} at {self.ref or 'the working tree'} "
                    f"is not JSON: {error}"
                ) from error
            if isinstance(record, dict) and isinstance(record.get("responses"), dict):
                found[PurePosixPath(path).stem] = record
        return found

    def version(self, name: str) -> int | str | None:
        """Return the literal a version constant is assigned on this side, or None."""
        source = self.read(VERSIONS[name])
        if source is None:
            return None
        for node in ast.parse(source).body:
            targets = node.targets if isinstance(node, ast.Assign) else (
                [node.target] if isinstance(node, ast.AnnAssign) else []
            )
            if any(isinstance(target, ast.Name) and target.id == name for target in targets):
                return node.value.value if isinstance(node.value, ast.Constant) else None
        return None


def sides(root: Path, base_ref: str, environ: dict[str, str]) -> tuple[Tree, Tree]:
    """Return the base and head sides for a local run or a hosted pull-request run."""
    head = None
    if environ.get("EVENT_NAME") == "pull_request":
        base_ref, head = environ.get("PR_BASE_SHA", ""), environ.get("PR_HEAD_SHA", "")
        if not base_ref or not head:
            raise SystemExit(
                "scientific versions: a pull-request run needs PR_BASE_SHA and PR_HEAD_SHA"
            )
    merge_base = subprocess.run(
        ["git", "merge-base", base_ref, head or "HEAD"],
        cwd=root, capture_output=True, text=True, check=False,
    )
    if merge_base.returncode != 0:
        raise SystemExit(
            f"scientific versions: no merge base with {base_ref}: {merge_base.stderr.strip()}"
        )
    return Tree(root, merge_base.stdout.strip()), Tree(root, head or None)


def _resolved(response: dict) -> dict:
    return {key: value for key, value in response.items() if key != "result"}


def changed_responses(base: Tree, head: Tree) -> dict[str, str]:
    """Map each ``<case>/<response>`` that changed over equal inputs to the constant to bump."""
    after = head.cases()
    changed: dict[str, str] = {}
    for case, before in base.cases().items():
        if case not in after or after[case].get("sources") != before.get("sources"):
            continue
        for key, old in before["responses"].items():
            new = after[case]["responses"].get(key)
            if new is None or new == old or new.get("spec") != old.get("spec"):
                continue
            # The prepared-input digest covers every observation the evaluator was given,
            # so a result that moves over an unchanged resolved input is the evaluator's doing.
            changed[f"{case}/{key}"] = (
                "EVALUATOR_VERSION" if _resolved(old) == _resolved(new) else "RESOLVER_VERSION"
            )
    return changed


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)

    base, head = sides(args.root, args.base_ref, dict(os.environ))
    for name, path in VERSIONS.items():
        if head.version(name) is None:
            print(f"scientific versions: cannot read {name} in {path}", file=sys.stderr)
            return 1
    moved = [name for name in VERSIONS if base.version(name) != head.version(name)]
    changed = changed_responses(base, head)
    if not changed or moved:
        print(
            f"scientific versions: {len(changed)} changed responses against {base.ref[:12]}"
            + (f"; {', '.join(moved)} moved" if moved else "")
        )
        return 0
    print(
        f"scientific versions: {len(changed)} responses changed against {base.ref[:12]} and "
        "neither EVALUATOR_VERSION nor RESOLVER_VERSION moved, so stored results would "
        "stay fresh. Bump the version named for each response:",
        file=sys.stderr,
    )
    for name, constant in sorted(changed.items()):
        reason = (
            "only its result changed" if constant == "EVALUATOR_VERSION"
            else "its resolved input changed"
        )
        print(f"  {name}: {reason}; bump {constant} ({VERSIONS[constant]})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
