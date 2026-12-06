"""Turn a merge-train probe's test files into GitHub step outputs.

Each file is relative to where the failing job ran its runner: ``backend/`` for pytest,
``frontend/`` for Vitest, ``frontend/e2e/`` or ``frontend/`` for Playwright. A file this
tree does not have is dropped: the pull request under test cannot fail it. A probe whose
files all dropped runs no lane. The unit and integration lanes deselect the ``synth`` and
``scale`` markers, so a named file that carries one also runs that marker's whole lane.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path, PurePosixPath


def probe_outputs(files: object, root: Path) -> list[str]:
    """Return the ``name=value`` output lines for the probe of ``files`` under ``root``."""
    if not isinstance(files, list) or not all(isinstance(f, str) and f for f in files):
        raise ValueError("test_files must be a JSON array of paths")
    for f in files:
        path = PurePosixPath(f)
        if path.is_absolute() or ".." in path.parts or f.startswith("-") or "\n" in f:
            raise ValueError(f"test_files: refusing {f!r}")

    def under(directory: str, suffixes: tuple[str, ...]) -> list[str]:
        return [f for f in files if f.endswith(suffixes) and (root / directory / f).is_file()]

    backend = under("backend", (".py",))
    frontend = under("frontend", (".test.ts", ".test.tsx", ".test.mjs"))
    browser = under("frontend/e2e", (".spec.ts",)) + under("frontend", (".spec.ts",))
    for f in sorted(set(files) - set(backend + frontend + browser)):
        print(f"probe: {f} is not in this tree; no lane runs it", file=sys.stderr)
    sources = [(root / "backend" / f).read_text(errors="replace") for f in backend]
    lanes = (
        (["test-unit", "test-integration"] if backend else [])
        + (["test-synth"] if any("pytest.mark.synth" in text for text in sources) else [])
        + (["ci-scale"] if any("pytest.mark.scale" in text for text in sources) else [])
        + (["test-frontend"] if frontend else [])
    )
    return [
        "probe=true",
        "lanes=" + " ".join(lanes),
        "backend=" + " ".join(map(shlex.quote, backend)),
        "frontend=" + " ".join(map(shlex.quote, frontend)),
        "browser=" + ("true" if browser else ""),
    ]


def main() -> int:
    """Print the outputs for the ``TEST_FILES`` environment variable."""
    try:
        lines = probe_outputs(json.loads(os.environ["TEST_FILES"]), Path.cwd())
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
