"""Write the audit outputs: line-tests.json, report.json and report.md."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from scripts.test_audit.matrix import Suite
from scripts.test_audit.signals import SourceFunction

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


def suite_document(suite: Suite, unexecuted: list[SourceFunction]) -> dict[str, Any]:
    """Return the suite summary and the functions no test executed as JSON-ready data."""
    return {
        "tests": len(suite.ids),
        "seconds": float(suite.durations.sum()),
        "lines": len(suite.lines),
        "dropped": suite.dropped,
        "unexecuted_functions": [
            asdict(item)
            for item in sorted(unexecuted, key=lambda f: (-f.statements, f.file, f.line))
        ],
    }


def write_json(path: Path, document: Any) -> None:
    """Write ``document`` as indented JSON."""
    with path.open("w") as handle:
        json.dump(document, handle, indent=1)
        handle.write("\n")


def write_line_tests(path: Path, suite: Suite) -> None:
    """Write ``line-tests.json``: the passing tests whose run phase executed each line."""
    tests = [
        {"id": test_id, "duration": float(duration)}
        for test_id, duration in zip(suite.ids, suite.durations, strict=True)
    ]
    by_file: dict[str, list[tuple[int, int]]] = {}
    for column, (file, line) in enumerate(suite.lines):
        by_file.setdefault(file, []).append((line, column))
    columns = suite.line_matrix.tocsc()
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


def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in rows[:TOP]:
        cells = [str(cell).replace("|", "\\|").replace("\n", "\\n") for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    if len(rows) > TOP:
        lines.append(f"\n{len(rows) - TOP} more in report.json.")
    return lines + [""]


def markdown(document: dict[str, Any]) -> str:
    """Render ``report.json`` content as the short Markdown report."""
    dropped = ", ".join(f"{k} {len(v)}" for k, v in sorted(document["dropped"].items())) or "none"
    unexecuted = document["unexecuted_functions"]
    lines = [
        "# Test audit report",
        "",
        (
            f"{document['tests']} passing tests ({document['seconds']:.1f} s), "
            f"{document['lines']} covered lines. Dropped: {dropped}."
        ),
        "",
        "## Functions no test executed",
        "",
        f"{len(unexecuted)} functions, {sum(f['statements'] for f in unexecuted)} statements.",
        "",
        *_table(
            ["File", "Line", "Function", "Statements"],
            [[f["file"], f["line"], f["qualname"], f["statements"]] for f in unexecuted],
        ),
    ]
    return "\n".join(lines).rstrip() + "\n"
