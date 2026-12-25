"""Refuse compiled Lean modules that rest on any axiom beyond Lean's standard three.

    python3 audit_proofs.py .build
    python3 audit_proofs.py .build/Bounds.olean .build/Live.olean
    python3 audit_proofs.py --self-test

Runs `lean` in the current directory, so relative LEAN_PATH entries keep their meaning. Modules
that import Mathlib need its packages on LEAN_PATH, for example through `lake env`.
"""

import argparse
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

AUDITOR = Path(__file__).resolve().with_name("ProofAudit.lean")

GOOD = """
theorem standard (p : Prop) : p ∨ ¬p := Classical.em p
private theorem hidden : 2 + 2 = 4 := by decide
def main : IO Unit := pure ()
"""

# Each refused declaration below must be reported by name.
BAD = """
set_option warningAsError false
axiom extra : 1 = 2
private theorem uses_extra : 1 = 2 := extra
theorem indirect : 2 = 1 := uses_extra.symm
theorem unfinished : 1 = 3 := sorry
def data : Nat := sorry
theorem compiled : 10 ∣ 100 := by native_decide
theorem clean : 1 = 1 := rfl
def main : IO Unit := pure ()
"""
# Lean imports this beside GOOD and keeps only one of the two proofs of `standard`.
COPY = """
set_option warningAsError false
theorem standard (p : Prop) : p ∨ ¬p := sorry
"""
REFUSED = {"extra", "uses_extra", "indirect", "unfinished", "data", "compiled"}


def modules_by_root(paths: list[Path]) -> dict[Path, list[Path]]:
    """Group compiled files under the search-path entry that gives each its module name."""
    entries = [
        Path(p).resolve()
        for p in os.environ.get("LEAN_PATH", "").split(os.pathsep)
        if p
    ]
    entries += [p.resolve() for p in paths if p.is_dir()]
    groups: dict[Path, list[Path]] = {}
    for path in (p.resolve() for p in paths):
        files = sorted(path.rglob("*.olean")) if path.is_dir() else [path]
        if not files:
            sys.exit(f"{path}: no compiled modules")
        for file in files:
            if file.suffix != ".olean" or not file.is_file():
                sys.exit(f"{file}: not a compiled module")
            holders = [e for e in entries if e in file.parents]
            root = min(holders, key=lambda e: len(e.parts), default=file.parent)
            group = groups.setdefault(root, [])
            if file not in group:
                group.append(file)
    return groups


def stale(root: Path, files: list[Path]) -> list[str]:
    """Modules whose source, kept beside the build folder, changed after compilation."""
    found = []
    for file in files:
        source = root.parent / file.relative_to(root).with_suffix(".lean")
        if source.is_file() and source.stat().st_mtime > file.stat().st_mtime:
            found.append(source.name)
    return found


def lean_args(root: Path, files: list[Path], others: list[Path]) -> list[str]:
    names = [".".join(f.relative_to(root).with_suffix("").parts) for f in files]
    return ["--run", str(AUDITOR), str(root), *names, "--", *map(str, others)]


def audit(lean: list[str], paths: list[Path]) -> bool:
    groups = modules_by_root(paths)
    passed = True
    for root, files in groups.items():
        others = [r for r in groups if r != root]
        # Separate processes release Lean import environments between batches.
        for start in range(0, len(files), 8):
            batch = files[start : start + 8]
            result = subprocess.run([*lean, *lean_args(root, batch, others)], check=False)
            if result.returncode:
                print(f"FAIL {root}: audit at {batch[0].stem} exited {result.returncode}")
                passed = False
        if old := stale(root, files):
            print(f"FAIL {root}: source newer than compiled module: {', '.join(old)}")
            passed = False
        if root in {p.resolve() for p in paths}:
            built = {f.stem for f in files} | {AUDITOR.stem}
            if missing := sorted(
                s.stem for s in root.parent.glob("*.lean") if s.stem not in built
            ):
                print(f"FAIL {root}: uncompiled sources: {', '.join(missing)}")
                passed = False
    return passed


def self_test(lean: list[str]) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / ".build"
        root.mkdir()
        for name, text in {"Good": GOOD, "Copy": COPY, "Bad": BAD}.items():
            subprocess.run(
                [*lean, "--stdin", "-o", str(root / f"{name}.olean")],
                input=text,
                text=True,
                check=True,
                stdout=subprocess.DEVNULL,
            )
        files = [root / "Good.olean", root / "Copy.olean", root / "Bad.olean"]
        command = [*lean, *lean_args(root, files, [])]
        result = subprocess.run(command, check=False, text=True, capture_output=True)
    print(result.stdout + result.stderr, end="")
    lines = result.stdout.splitlines()
    details = [line.strip() for line in lines if line.startswith("       ")]
    # A refusal is "axiom A: declaration -> ... -> A", or "declares axiom A".
    refused = {
        (d.split(": ", 1)[1].split(" -> ")[0] if " -> " in d else d.split()[-1]).split(
            "."
        )[-1]
        for d in details
    }
    ok = (
        result.returncode == 1
        and any(line.startswith("ok   Good: 2 theorems (1 private") for line in lines)
        and any(line.startswith("FAIL Copy: 1 theorems") for line in lines)
        and any(line.startswith("FAIL Bad: 5 theorems") for line in lines)
        and refused >= REFUSED
        and "clean" not in refused
        and " 2 environments" in lines[-1]
    )
    print("self-test passed" if ok else f"self-test FAILED: refused {sorted(refused)}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "paths", nargs="*", type=Path, help=".olean files or folders of them"
    )
    parser.add_argument("--lean", default="lean", help="command that runs Lean")
    parser.add_argument(
        "--self-test", action="store_true", help="audit known good and bad modules"
    )
    args = parser.parse_args()
    if not args.paths and not args.self_test:
        parser.error("give compiled modules, or --self-test")
    sys.stdout.reconfigure(line_buffering=True)
    lean = shlex.split(args.lean)
    passed = not args.self_test or self_test(lean)
    return 0 if (not args.paths or audit(lean, args.paths)) and passed else 1


if __name__ == "__main__":
    sys.exit(main())
