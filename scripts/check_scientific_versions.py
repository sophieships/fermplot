#!/usr/bin/env python3
"""Fail when a scientific-regression response changes and no implementation version advances.

A baseline is a JSON file in ``backend/tests/fixtures/scientific_regression`` that holds
``responses``. A response is compared when both sides record it with the same inputs:
the case's ``sources`` section and the response's ``spec``. A case or response whose
inputs changed is skipped like a new one, because a different input is a different
question and no stored result is stale. With the same inputs, a different resolved input
(everything in the response except ``result``) points at ``RESOLVER_VERSION``, and a
different ``result`` over the same resolved input points at ``EVALUATOR_VERSION``. Stored
results stay fresh unless one of the two changes, and a lower version can match results
stored before, so the check fails unless one of them advances.
For balance responses (specification schema 2), resolved input changes require
``BALANCE_RESOLVER_VERSION`` and result changes require the version of the recorded
method in ``BALANCE_METHODS``.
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
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINES = "backend/tests/fixtures/scientific_regression"
VERSIONS = {
    "EVALUATOR_VERSION": "backend/app/services/scientific_methods.py",
    "RESOLVER_VERSION": "backend/app/services/retained_execution.py",
}
BALANCE_RESOLVER = "BALANCE_RESOLVER_VERSION"
BALANCE_VERSIONS = {
    BALANCE_RESOLVER: "backend/app/services/balance/retained/resolve.py",
    "BALANCE_METHODS": "backend/app/services/balance/evaluator/methods.py",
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

    def _assignment(self, path: str, name: str) -> ast.expr | None:
        source = self.read(path)
        if source is None:
            return None
        for node in ast.parse(source).body:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            else:
                continue
            if any(isinstance(target, ast.Name) and target.id == name for target in targets):
                return node.value
        return None

    def version(self, path: str, name: str) -> int | None:
        """Return the literal integer assigned to a version constant, or None."""
        value = self._assignment(path, name)
        if isinstance(value, ast.Constant) and type(value.value) is int:
            return value.value
        return None

    def balance_method_versions(self) -> dict[str, int]:
        """Return each balance method's version from its registry entry."""
        path = BALANCE_VERSIONS["BALANCE_METHODS"]
        registry = self._assignment(path, "BALANCE_METHODS")
        if registry is None:
            return {}
        if not isinstance(registry, ast.Dict):
            raise SystemExit(f"scientific versions: cannot read BALANCE_METHODS in {path}")
        versions = {}
        for key, definition in zip(registry.keys, registry.values, strict=True):
            method = key.value if isinstance(key, ast.Constant) else None
            if isinstance(definition, ast.Call):
                version = next(
                    (kw.value for kw in definition.keywords if kw.arg == "version"),
                    definition.args[0] if definition.args else None,
                )
                if isinstance(method, str) and isinstance(version, ast.Constant) and (
                    type(version.value) is int
                ):
                    versions[method] = version.value
                    continue
            raise SystemExit(f"scientific versions: cannot read {method!r} version in {path}")
        return versions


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


def changed_responses(base: Tree, head: Tree) -> Iterator[tuple[str, dict, dict]]:
    """Yield baseline responses that changed over equal source data and specs."""
    after = head.cases()
    for case, before in base.cases().items():
        if case not in after or after[case].get("sources") != before.get("sources"):
            continue
        for key, old in before["responses"].items():
            new = after[case]["responses"].get(key)
            if new is None or new == old or new.get("spec") != old.get("spec"):
                continue
            yield f"{case}/{key}", old, new


def _balance_changes(old: dict, new: dict) -> Iterator[tuple[str, str, str]]:
    if _resolved(old) != _resolved(new):
        yield "its resolved input changed", BALANCE_RESOLVER, BALANCE_VERSIONS[BALANCE_RESOLVER]
    if old["result"] != new["result"]:
        method = new["spec"]["calculation"]["method"]
        yield "its result changed", method, BALANCE_VERSIONS["BALANCE_METHODS"]


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)

    base, head = sides(args.root, args.base_ref, dict(os.environ))
    if base.ref is None:
        raise SystemExit(f"scientific versions: no comparison commit for {args.base_ref}")
    advanced = set()
    for name, path in VERSIONS.items():
        version = head.version(path, name)
        if version is None:
            print(f"scientific versions: cannot read {name} in {path}", file=sys.stderr)
            return 1
        old_version = base.version(path, name)
        if old_version is not None and version > old_version:
            advanced.add(name)

    resolver_path = BALANCE_VERSIONS[BALANCE_RESOLVER]
    old_resolver = base.version(resolver_path, BALANCE_RESOLVER)
    new_resolver = head.version(resolver_path, BALANCE_RESOLVER)
    if type(new_resolver) is not int:
        print(f"scientific versions: cannot read {BALANCE_RESOLVER} in {resolver_path}", file=sys.stderr)
        return 1
    old_methods = base.balance_method_versions()
    new_methods = head.balance_method_versions()
    if not new_methods:
        print(f"scientific versions: cannot read BALANCE_METHODS in {BALANCE_VERSIONS['BALANCE_METHODS']}", file=sys.stderr)
        return 1

    balance_bumps = {
        method for method, version in new_methods.items()
        if method in old_methods and version > old_methods[method]
    }
    if type(old_resolver) is int and new_resolver > old_resolver:
        balance_bumps.add(BALANCE_RESOLVER)

    v1_count = balance_count = 0
    missing = []
    for name, old, new in changed_responses(base, head):
        if (new.get("spec") or {}).get("schema_version") == 2:
            balance_count += 1
            for reason, version, path in _balance_changes(old, new):
                if version not in balance_bumps:
                    missing.append((name, reason, version, path))
        else:
            v1_count += 1
            if not advanced:
                resolved_changed = _resolved(old) != _resolved(new)
                version = "RESOLVER_VERSION" if resolved_changed else "EVALUATOR_VERSION"
                reason = "its resolved input changed" if resolved_changed else "only its result changed"
                missing.append((name, reason, version, VERSIONS[version]))

    print(
        f"scientific versions: {v1_count} changed v1 responses, "
        f"{balance_count} changed balance responses against {base.ref[:12]}"
    )
    for name, reason, version, path in sorted(missing):
        print(f"  {name}: {reason}; bump {version} ({path})", file=sys.stderr)
    return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
