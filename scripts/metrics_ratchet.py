#!/usr/bin/env python3
"""Measure the architecture metrics and refuse a pull request that lets one regress.

    measure [--out FILE]        print (or write) the current metrics as JSON
    check [--baseline FILE]     fail when any metric is worse than the baseline or any
                                ignore list has grown
    tighten [--baseline FILE]   rewrite the baseline with every metric that improved;
                                a value never moves away from its target
    record KEY=VALUE ...        store a metric measured outside CI (mutation scores);
                                a lower value than the baseline is refused

Every metric is lower-is-better except the mutation scores. The baseline lives in
scripts/metrics-baseline.json; the CI job runs `check` on every pull request and push to
main. Tools: grimp and vulture from the backend lint group, jscpd, madge and knip from the
frontend dev dependencies.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
BASELINE = ROOT / "scripts" / "metrics-baseline.json"
BIN = FRONTEND / "node_modules" / ".bin"
FILE_CAP = 20_000
HIGHER_IS_BETTER = {"backend.mutation_score", "frontend.mutation_score"}
RECORDED = HIGHER_IS_BETTER
TARGETS: dict[str, float | None] = {
    "backend.import_cycles": 0,
    "backend.modules_in_cycles": 0,
    "frontend.import_cycles": 0,
    "backend.clone_tokens": None,
    "frontend.clone_tokens": None,
    "backend.vulture_findings": 0,
    "frontend.knip_findings": 0,
    "repo.over_cap_files": 0,
    "backend.mutation_score": None,
    "frontend.mutation_score": None,
}


def run(cmd: list[str], cwd: Path, ok_codes: tuple[int, ...] = (0,)) -> str:
    """Run a tool and return its stdout; a non-listed exit code is an error."""
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode not in ok_codes:
        raise SystemExit(f"{cmd[0]} failed ({proc.returncode}) in {cwd}:\n{proc.stderr[-4000:]}")
    return proc.stdout


def backend_cycles() -> tuple[int, int]:
    """Count the strongly connected components with more than one module under app."""
    script = (
        "import grimp, json, sys\n"
        "g = grimp.build_graph('app', include_external_packages=False)\n"
        "index = {}; low = {}; stack = []; on = set(); out = []; n = [0]\n"
        "sys.setrecursionlimit(100000)\n"
        "def strong(v):\n"
        "    index[v] = low[v] = n[0]; n[0] += 1; stack.append(v); on.add(v)\n"
        "    for w in g.find_modules_directly_imported_by(v):\n"
        "        if w not in index: strong(w); low[v] = min(low[v], low[w])\n"
        "        elif w in on: low[v] = min(low[v], index[w])\n"
        "    if low[v] == index[v]:\n"
        "        comp = []\n"
        "        while True:\n"
        "            w = stack.pop(); on.discard(w); comp.append(w)\n"
        "            if w == v: break\n"
        "        if len(comp) > 1: out.append(comp)\n"
        "for m in sorted(g.modules):\n"
        "    if m not in index: strong(m)\n"
        "print(json.dumps([len(out), sum(len(c) for c in out)]))\n"
    )
    cycles, modules = json.loads(run(["uv", "run", "--no-sync", "python", "-c", script], BACKEND))
    return cycles, modules


def frontend_cycles() -> int:
    """Count the circular import chains madge finds under frontend/src."""
    out = run(
        [
            str(BIN / "madge"),
            "--extensions",
            "ts,tsx",
            "--ts-config",
            "tsconfig.json",
            "--circular",
            "--json",
            "src",
        ],
        FRONTEND,
        ok_codes=(0, 1),
    )
    return len(json.loads(out))


def clone_tokens(fmt: str, paths: list[str], ignore: str) -> tuple[int, float]:
    """Return jscpd's duplicated token count and percentage for one language set."""
    with tempfile.TemporaryDirectory() as tmp:
        run(
            [
                str(BIN / "jscpd"),
                "--mode",
                "strict",
                "--min-tokens",
                "50",
                "--min-lines",
                "5",
                "--format",
                fmt,
                "--reporters",
                "json",
                "--output",
                tmp,
                "--ignore",
                ignore,
                *paths,
            ],
            ROOT,
        )
        total = json.loads((Path(tmp) / "jscpd-report.json").read_text())["statistics"]["total"]
    return total["duplicatedTokens"], total["percentageTokens"]


def vulture_findings() -> int:
    """Count vulture's findings at 60% confidence or more under backend/app.

    Click commands are reached only through their decorator, so vulture would count each as unused.
    """
    whitelist = BACKEND / "vulture_whitelist.py"
    cmd = ["uv", "run", "--no-sync", "vulture", "app", "--min-confidence", "60"]
    cmd += ["--ignore-decorators", "@cli.command"]
    if whitelist.exists():
        cmd.append(str(whitelist))
    return len([line for line in run(cmd, BACKEND, ok_codes=(0, 3)).splitlines() if line.strip()])


def knip_findings() -> int:
    """Count every issue knip reports for the frontend."""
    out = run(
        [str(BIN / "knip"), "--no-config-hints", "--reporter", "json"], FRONTEND, ok_codes=(0, 1)
    )
    report = json.loads(out)
    count = len(report.get("files", []))
    for issue in report.get("issues", []):
        for key, value in issue.items():
            if isinstance(value, (list, dict)):
                count += len(value)
    return count


def over_cap_files() -> int:
    """Count tracked files over the size cap that the file-size check does not skip."""
    paths = [p for p in run(["git", "ls-files"], ROOT).splitlines() if p]
    attrs = run(
        [
            "git",
            "check-attr",
            "binary",
            "diff",
            "linguist-generated",
            "linguist-vendored",
            "size-cap",
            "--",
            *paths,
        ],
        ROOT,
    )
    skipped = set()
    for line in attrs.splitlines():
        path, attr, value = line.rsplit(": ", 2)
        if (attr, value) in {
            ("binary", "set"),
            ("diff", "unset"),
            ("linguist-generated", "set"),
            ("linguist-generated", "true"),
            ("linguist-vendored", "set"),
            ("linguist-vendored", "true"),
            ("size-cap", "unset"),
        }:
            skipped.add(path)
    return sum(
        1
        for p in paths
        if p not in skipped and (ROOT / p).is_file() and (ROOT / p).stat().st_size > FILE_CAP
    )


def split_file_coupling(groups: dict[str, list[str]], commits: int = 400) -> dict[str, float]:
    """Per split group, the share of commits touching it that touch more than one of its files."""
    log = run(["git", "log", "--no-merges", f"-{commits}", "--name-only", "--format=%x00"], ROOT)
    touched = [set(c.strip().splitlines()) for c in log.split("\x00") if c.strip()]
    result = {}
    for name, files in groups.items():
        members = set(files)
        hits = [len(c & members) for c in touched if c & members]
        result[name] = round(sum(1 for h in hits if h > 1) / len(hits), 3) if hits else 0.0
    return result


def ignore_lists() -> dict[str, int]:
    """Count the entries of every ignore list the metrics tools read."""
    counts: dict[str, int] = {}
    whitelist = BACKEND / "vulture_whitelist.py"
    counts["vulture_whitelist"] = (
        sum(
            1
            for line in whitelist.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        )
        if whitelist.exists()
        else 0
    )
    knip = FRONTEND / "knip.json"
    if knip.exists():
        config = json.loads(knip.read_text())
        counts["knip_ignores"] = sum(
            len(config.get(key, []))
            for key in ("ignore", "ignoreDependencies", "ignoreBinaries", "ignoreUnresolved")
        )
    else:
        counts["knip_ignores"] = 0
    importlinter = BACKEND / ".importlinter"
    counts["importlinter_ignores"] = (
        len(re.findall(r"^\s+\S+\s*->\s*\S+", importlinter.read_text(), re.M))
        if importlinter.exists()
        else 0
    )
    depcruise = FRONTEND / ".dependency-cruiser.cjs"
    counts["depcruise_ignores"] = (
        depcruise.read_text().count("pathNot") if depcruise.exists() else 0
    )
    return counts


def measure(baseline: dict | None) -> dict:
    """Measure every metric; split groups come from the baseline."""
    cycles, in_cycles = backend_cycles()
    be_tokens, be_pct = clone_tokens(
        "python",
        ["backend/app", "backend/scripts", "backend/alembic/versions", "backend/tests"],
        "**/__pycache__/**,**/alembic/baseline/**",
    )
    fe_tokens, fe_pct = clone_tokens(
        "typescript,tsx", ["frontend/src", "frontend/scripts"], "**/node_modules/**,**/.next/**"
    )
    metrics = {
        "backend.import_cycles": cycles,
        "backend.modules_in_cycles": in_cycles,
        "frontend.import_cycles": frontend_cycles(),
        "backend.clone_tokens": be_tokens,
        "frontend.clone_tokens": fe_tokens,
        "backend.vulture_findings": vulture_findings(),
        "frontend.knip_findings": knip_findings(),
        "repo.over_cap_files": over_cap_files(),
    }
    groups = (baseline or {}).get("split_groups", {})
    return {
        "commit": run(["git", "rev-parse", "HEAD"], ROOT).strip(),
        "metrics": metrics,
        "detail": {"backend.clone_percent": be_pct, "frontend.clone_percent": fe_pct},
        "split_groups": groups,
        "split_file_coupling": split_file_coupling(groups),
        "ignore_lists": ignore_lists(),
    }


def worse(key: str, current: float, base: float) -> bool:
    """Whether a value moved away from its target."""
    return current < base if key in HIGHER_IS_BETTER else current > base


def check(current: dict, baseline: dict) -> list[str]:
    """Return one line per regression."""
    failures = []
    for key, base in baseline["metrics"].items():
        if key in RECORDED or base is None:
            continue
        value = current["metrics"].get(key)
        if value is None:
            failures.append(f"{key}: not measured")
        elif worse(key, value, base):
            failures.append(
                f"{key}: {value} is worse than the baseline {base} (target {TARGETS.get(key)})"
            )
    for name, base in baseline.get("split_file_coupling", {}).items():
        value = current["split_file_coupling"].get(name, 0.0)
        if value > base:
            failures.append(
                f"split group {name}: co-change coupling {value} is above the baseline {base}"
            )
    for name, base in baseline.get("ignore_lists", {}).items():
        value = current["ignore_lists"].get(name, 0)
        if value > base:
            failures.append(
                f"ignore list {name}: {value} entries, baseline {base}; an ignore list never grows"
            )
    return failures


def tighten(current: dict, baseline: dict) -> dict:
    """Move every baseline value to the current one where the current one is better."""
    out = json.loads(json.dumps(baseline))
    for key, value in current["metrics"].items():
        base = out["metrics"].get(key)
        if base is None or not worse(key, value, base):
            out["metrics"][key] = value
    out["split_file_coupling"] = {
        name: min(value, baseline.get("split_file_coupling", {}).get(name, value))
        for name, value in current["split_file_coupling"].items()
    }
    out["ignore_lists"] = {
        name: min(value, baseline.get("ignore_lists", {}).get(name, value))
        for name, value in current["ignore_lists"].items()
    }
    out["detail"] = current["detail"]
    out["commit"] = current["commit"]
    return out


def main(argv: list[str]) -> int:
    """Dispatch the subcommand."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("measure", "check", "tighten"):
        p = sub.add_parser(name)
        p.add_argument("--baseline", type=Path, default=BASELINE)
        if name == "measure":
            p.add_argument("--out", type=Path)
    rec = sub.add_parser("record")
    rec.add_argument("--baseline", type=Path, default=BASELINE)
    rec.add_argument("pairs", nargs="+", metavar="KEY=VALUE")
    args = parser.parse_args(argv)

    baseline = json.loads(args.baseline.read_text()) if args.baseline.exists() else None
    if args.command == "record":
        if baseline is None:
            raise SystemExit("record needs an existing baseline")
        for pair in args.pairs:
            key, _, raw = pair.partition("=")
            value = float(raw)
            if key not in RECORDED:
                raise SystemExit(
                    f"{key} is measured by CI, not recorded; recorded keys: {sorted(RECORDED)}"
                )
            base = baseline["metrics"].get(key)
            if base is not None and worse(key, value, base):
                raise SystemExit(
                    f"{key}: {value} is worse than the baseline {base}; "
                    "the threshold only moves toward the target"
                )
            baseline["metrics"][key] = value
        args.baseline.write_text(json.dumps(baseline, indent=1) + "\n")
        return 0

    current = measure(baseline)
    if args.command == "measure":
        text = json.dumps(current, indent=1) + "\n"
        if args.out:
            args.out.write_text(text)
        else:
            sys.stdout.write(text)
        return 0
    if baseline is None:
        raise SystemExit(f"no baseline at {args.baseline}; run `measure --out` first")
    if args.command == "check":
        failures = check(current, baseline)
        for key, value in current["metrics"].items():
            base = baseline["metrics"].get(key)
            print(f"{key}: {value} (baseline {base}, target {TARGETS.get(key)})")
        for name, value in current["ignore_lists"].items():
            print(f"ignore list {name}: {value}")
        if failures:
            print("\nmetrics_ratchet: regression\n  " + "\n  ".join(failures), file=sys.stderr)
            return 1
        print("metrics_ratchet: no metric regressed")
        return 0
    args.baseline.write_text(json.dumps(tighten(current, baseline), indent=1) + "\n")
    print(f"baseline tightened at {current['commit'][:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
