"""Write the audit outputs: report.md, report.json, line-tests.json and candidates.json."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from scripts.test_audit.matrix import Suite
from scripts.test_audit.redundancy import (
    Cluster,
    Cover,
    clusters,
    greedy_cover,
    ranked_candidates,
    unique_unit_counts,
)
from scripts.test_audit.signals import SourceFunction, WeakTest

TOP = 50
LONGEST_SHOWN_ID = 300
_ENCODER = json.JSONEncoder()


def shorten_strings(value: Any) -> Any:
    """Return ``value`` with every string longer than ``LONGEST_SHOWN_ID`` abbreviated.

    Parametrised node ids can embed megabytes of input; the report shows their ends and length.
    """
    if isinstance(value, str) and len(value) > LONGEST_SHOWN_ID:
        return f"{value[:200]}...[{len(value)} chars]...{value[-60:]}"
    if isinstance(value, dict):
        return {shorten_strings(key): shorten_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [shorten_strings(item) for item in value]
    return value


def analyse_suite(suite: Suite, threshold: float) -> dict[str, Any]:
    """Return the redundancy analysis of one suite as JSON-ready data."""
    cover = greedy_cover(suite)
    found = clusters(suite, threshold)
    return _suite_document(suite, cover, found, threshold)


def _suite_document(
    suite: Suite, cover: Cover, found: list[Cluster], threshold: float
) -> dict[str, Any]:
    ids, durations = suite.ids, suite.durations
    kept = set(cover.keep)
    unique = unique_unit_counts(suite)
    no_units = np.flatnonzero(suite.no_units)
    return {
        "tests": len(ids),
        "units": len(suite.units),
        "seconds": float(durations.sum()),
        "core": int(suite.core.sum()),
        "protected": int(suite.protected.sum()),
        "dropped": suite.dropped,
        "no_units": [ids[row] for row in no_units],
        "similarity_threshold": threshold,
        "cover": {
            "keep": [ids[row] for row in cover.keep],
            "remove": [ids[row] for row in cover.remove],
            "remove_seconds": float(durations[cover.remove].sum()) if cover.remove else 0.0,
            "gains": {ids[row]: gain for row, gain in cover.gains.items()},
        },
        "unique_units": sorted(
            (
                {"id": ids[row], "unique": int(unique[row]), "duration": float(durations[row])}
                for row in np.flatnonzero(unique)
            ),
            key=lambda item: (-item["unique"], item["id"]),
        ),
        "candidates": [
            {"id": ids[row], "duration": float(durations[row]), "cluster": cluster}
            for row, cluster in ranked_candidates(suite, cover, found)
        ],
        "clusters": [
            {
                "size": len(cluster.members),
                "min_similarity": round(cluster.min_similarity, 4),
                "mean_similarity": round(cluster.mean_similarity, 4),
                "members": [
                    {"id": ids[row], "duration": float(durations[row]), "kept": row in kept}
                    for row in cluster.members
                ],
            }
            for cluster in found
        ],
    }


def static_document(
    backend: dict[str, list[WeakTest]], frontend: list[str] | None
) -> dict[str, Any]:
    """Return the static test signals as JSON-ready data."""
    document: dict[str, Any] = {
        kind: [asdict(finding) for finding in findings] for kind, findings in backend.items()
    }
    if frontend is not None:
        document["frontend_no_assertion"] = frontend
    return document


def production_document(
    unexecuted: list[SourceFunction], duplicates: list[list[SourceFunction]]
) -> dict[str, Any]:
    """Return the production-code signals as JSON-ready data."""
    return {
        "unexecuted_functions": [
            asdict(item)
            for item in sorted(unexecuted, key=lambda f: (-f.statements, f.file, f.line))
        ],
        "duplicate_functions": [[asdict(item) for item in group] for group in duplicates],
    }


def write_json(path: Path, document: Any) -> None:
    """Write ``document`` as indented JSON."""
    with path.open("w") as handle:
        json.dump(document, handle, indent=1)
        handle.write("\n")


def write_line_tests(path: Path, suite: Suite) -> None:
    """Write ``line-tests.json``: the passing tests whose run phase executed each line."""
    tests = [
        {"id": test_id, "duration": float(duration), "core": bool(core)}
        for test_id, duration, core in zip(suite.ids, suite.durations, suite.core, strict=True)
    ]
    by_file: dict[str, list[tuple[int, int]]] = {}
    for column, (file, line) in enumerate(suite.lines):
        by_file.setdefault(file, []).append((line, column))
    columns = suite.line_matrix.tocsc() if suite.line_matrix is not None else None
    with path.open("w") as handle:
        handle.write('{"tests": ')
        json.dump(tests, handle)
        handle.write(', "lines": {')
        for file_index, (file, entries) in enumerate(sorted(by_file.items())):
            handle.write(("," if file_index else "") + _ENCODER.encode(file) + ": {")
            for entry_index, (line, column) in enumerate(entries):
                rows = columns.indices[columns.indptr[column] : columns.indptr[column + 1]]
                handle.write(
                    f'{"," if entry_index else ""}"{line}": [{",".join(map(str, np.sort(rows)))}]'
                )
            handle.write("}")
        handle.write("}}\n")


def candidates_document(suites: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Return ``candidates.json``: cover, removal candidates and clusters of every suite."""
    return {
        "remove": [c["id"] for s in suites.values() for c in s["candidates"]],
        "keep": [test_id for s in suites.values() for test_id in s["cover"]["keep"]],
        "clusters": [
            [member["id"] for member in cluster["members"]]
            for s in suites.values()
            for cluster in s["clusters"]
        ],
    }


def _members(cluster: dict[str, Any], shown: int = 3) -> str:
    names = [m["id"] + ("*" if m["kept"] else "") for m in cluster["members"][:shown]]
    rest = len(cluster["members"]) - shown
    return ", ".join(names) + (f", +{rest} more" if rest > 0 else "")


def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in rows[:TOP]:
        cells = [str(cell).replace("|", "\\|").replace("\n", "\\n") for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    if len(rows) > TOP:
        lines.append(f"\n{len(rows) - TOP} more in report.json.")
    return lines + [""]


def _suite_markdown(name: str, suite: dict[str, Any]) -> list[str]:
    cover = suite["cover"]
    dropped = ", ".join(f"{k} {len(v)}" for k, v in sorted(suite["dropped"].items())) or "none"
    lines = [
        f"## {name.capitalize()} suite",
        "",
        (
            f"{suite['tests']} passing tests ({suite['seconds']:.1f} s), {suite['units']} units, "
            f"{suite['protected']} protected ({suite['core']} core). Dropped: {dropped}."
        ),
        "",
        "### Set cover",
        "",
        (
            f"The cover keeps {len(cover['keep'])} tests. {len(cover['remove'])} tests "
            f"({cover['remove_seconds']:.1f} s) add no unit the cover lacks."
        ),
        "",
        "### Removal candidates",
        "",
        *_table(
            ["Test", "Seconds", "Cluster"],
            [
                [c["id"], f"{c['duration']:.3f}", c["cluster"] if c["cluster"] >= 0 else ""]
                for c in suite["candidates"]
            ],
        ),
        f"### Clusters (IDF-weighted Jaccard >= {suite['similarity_threshold']})",
        "",
        f"{len(suite['clusters'])} clusters. `*` marks a member the cover keeps.",
        "",
        *_table(
            ["#", "Size", "Min", "Mean", "Kept", "Members"],
            [
                [
                    index,
                    c["size"],
                    c["min_similarity"],
                    c["mean_similarity"],
                    sum(m["kept"] for m in c["members"]),
                    _members(c),
                ]
                for index, c in enumerate(suite["clusters"])
            ],
        ),
        "### Unique units",
        "",
        f"{len(suite['unique_units'])} tests execute a unit no other test executes.",
        "",
        *_table(
            ["Test", "Unique units", "Seconds"],
            [[u["id"], u["unique"], f"{u['duration']:.3f}"] for u in suite["unique_units"]],
        ),
        "### Tests that execute no measured unit",
        "",
        f"{len(suite['no_units'])} tests (protected).",
        "",
        *_table(["Test"], [[test_id] for test_id in suite["no_units"]]),
    ]
    return lines


def markdown(document: dict[str, Any]) -> str:
    """Render ``report.json`` content as the short Markdown report."""
    lines = ["# Test audit report", "", f"Wall time: {document['wall_seconds']:.1f} s.", ""]
    for name, suite in document["suites"].items():
        lines += _suite_markdown(name, suite)
    static = document["static"]
    lines += ["## Static test signals", ""]
    titles = {
        "no_assertion": "No visible assertion",
        "mock_only": "Only mock assertions",
        "skipped": "Unconditional skip or xfail",
    }
    for kind, title in titles.items():
        findings = static.get(kind, [])
        lines += [f"### {title}", "", f"{len(findings)} tests.", ""]
        rows = [[f["test"], f["line"], f["kind"]] for f in findings]
        lines += _table(["Test", "Line", "Kind"], rows)
    if "frontend_no_assertion" in static:
        findings = static["frontend_no_assertion"]
        lines += ["### Frontend tests with no expect call", "", f"{len(findings)} tests.", ""]
        lines += _table(["Test"], [[test_id] for test_id in findings])
    production = document["production"]
    unexecuted = production["unexecuted_functions"]
    lines += [
        "## Production signals",
        "",
        "### Functions no test executed",
        "",
        f"{len(unexecuted)} functions, {sum(f['statements'] for f in unexecuted)} statements.",
        "",
        *_table(
            ["File", "Line", "Function", "Statements"],
            [[f["file"], f["line"], f["qualname"], f["statements"]] for f in unexecuted],
        ),
    ]
    duplicates = production["duplicate_functions"]
    lines += [
        "### Duplicate function bodies",
        "",
        f"{len(duplicates)} groups.",
        "",
        *_table(
            ["Statements", "Functions"],
            [
                [
                    group[0]["statements"],
                    ", ".join(f"{f['file']}:{f['line']} {f['qualname']}" for f in group),
                ]
                for group in duplicates
            ],
        ),
    ]
    return "\n".join(lines).rstrip() + "\n"
