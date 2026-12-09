"""Load per-test line coverage from a coverage.py file recorded with ``--cov-context=test``."""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from coverage.numbits import numbits_to_nums

RUN_SUFFIX = "|run"
_ARC_DTYPE = np.dtype([("c", np.int64), ("f", np.int64), ("a", np.int64), ("b", np.int64)])


@dataclass
class Suite:
    """The passing backend tests and the source lines each one's run phase executed.

    Attributes:
        ids: test ids, sorted; row ``i`` of ``line_matrix`` is ``ids[i]``.
        durations: seconds per test.
        lines: ``(file, line)`` labels of ``line_matrix`` columns.
        line_matrix: boolean CSR matrix of the source lines each test executed.
        executed: every line any context executed, by file.
        dropped: tests left out, by reason.
    """

    ids: list[str]
    durations: np.ndarray
    lines: list[tuple[str, int]]
    line_matrix: sp.csr_matrix
    executed: dict[str, set[int]] = field(default_factory=dict)
    dropped: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class JunitCase:
    """A junit test case outcome: ``passed``, ``failed``, ``error`` or ``skipped``."""

    classname: str
    name: str
    duration: float
    outcome: str


def junit_key(nodeid: str) -> tuple[str, str]:
    """Return the ``(classname, name)`` pair pytest's junit report gives ``nodeid``."""
    head, bracket, params = nodeid.partition("[")
    path, *rest = head.split("::")
    if rest:
        rest[-1] += bracket + params
    module = path.removesuffix(".py").replace("/", ".")
    return ".".join([module, *rest[:-1]]), rest[-1] if rest else ""


def nodeid_from_junit(classname: str, name: str, root: Path) -> str:
    """Rebuild a pytest node id from a junit case, resolving the module against ``root``."""
    parts = classname.split(".")
    for split in range(len(parts), 0, -1):
        module = "/".join(parts[:split]) + ".py"
        if (root / module).is_file():
            return "::".join([module, *parts[split:], name])
    return "::".join(["/".join(parts) + ".py", name])


def read_junit(paths: Iterable[Path]) -> list[JunitCase]:
    """Return every test case in the junit XML files at ``paths``."""
    cases = []
    for path in paths:
        for _, element in ElementTree.iterparse(path):
            if element.tag != "testcase":
                continue
            outcome = "passed"
            for child in element:
                if child.tag in ("failure", "error", "skipped"):
                    outcome = {"failure": "failed"}.get(child.tag, child.tag)
                    if outcome != "skipped":
                        break
            cases.append(
                JunitCase(
                    classname=element.get("classname", ""),
                    name=element.get("name", ""),
                    duration=float(element.get("time") or 0.0),
                    outcome=outcome,
                )
            )
            element.clear()
    return cases


def relative_path(path: str, root: Path) -> str:
    """Return ``path`` relative to the backend directory ``root``."""
    try:
        return Path(path).relative_to(root.resolve()).as_posix()
    except ValueError:
        _, separator, tail = path.rpartition("/backend/")
        return tail if separator else path


def _boolean_csr(rows: np.ndarray, cols: np.ndarray, shape: tuple[int, int]) -> sp.csr_matrix:
    data = np.ones(len(rows), dtype=np.bool_)
    matrix = sp.csr_matrix((data, (rows, cols)), shape=shape, dtype=np.bool_)
    matrix.sum_duplicates()
    matrix.sort_indices()
    return matrix


def _select_tests(
    run_contexts: dict[int, str], cases: list[JunitCase], have_junit: bool, root: Path
) -> tuple[dict[str, float], dict[int, str], dict[str, list[str]]]:
    by_key: dict[tuple[str, str], JunitCase] = {}
    for case in cases:
        seen = by_key.get((case.classname, case.name))
        if seen is None or seen.outcome == "passed":
            by_key[case.classname, case.name] = case
    durations: dict[str, float] = {}
    kept: dict[int, str] = {}
    dropped: dict[str, list[str]] = {}
    for context_id, nodeid in run_contexts.items():
        case = by_key.pop(junit_key(nodeid), None)
        if not have_junit:
            outcome, duration = "passed", 0.0
        elif case is None:
            outcome, duration = "missing_from_junit", 0.0
        else:
            outcome, duration = case.outcome, case.duration
        if outcome != "passed":
            dropped.setdefault(outcome, []).append(nodeid)
            continue
        kept[context_id] = nodeid
        durations[nodeid] = duration
    for case in by_key.values():
        nodeid = nodeid_from_junit(case.classname, case.name, root)
        if case.outcome == "passed":
            durations.setdefault(nodeid, case.duration)
        else:
            dropped.setdefault(case.outcome, []).append(nodeid)
    for ids in dropped.values():
        ids.sort()
    return durations, kept, dropped


def _line_rows(connection: sqlite3.Connection) -> np.ndarray:
    arcs = np.fromiter(
        connection.execute("SELECT context_id, file_id, fromno, tono FROM arc"), dtype=_ARC_DTYPE
    ).view(np.recarray)
    contexts = arcs.field("c")
    files = arcs.field("f")
    starts = arcs.field("a")
    ends = arcs.field("b")
    bit_rows = []
    for context_id, file_id, numbits in connection.execute(
        "SELECT context_id, file_id, numbits FROM line_bits"
    ):
        bit_rows.extend((context_id, file_id, line) for line in numbits_to_nums(numbits))
    return np.concatenate(
        [
            np.stack([contexts, files, starts], axis=1)[starts > 0],
            np.stack([contexts, files, ends], axis=1)[ends > 0],
            np.array(bit_rows, dtype=np.int64).reshape(-1, 3),
        ]
    )


def backend_suite(
    coverage_path: Path, junit_paths: Sequence[Path] = (), root: Path = Path()
) -> Suite:
    """Build the suite from a coverage.py data file and junit reports."""
    connection = sqlite3.connect(f"file:{coverage_path}?mode=ro", uri=True)
    try:
        files = {
            fid: relative_path(path, root)
            for fid, path in connection.execute("SELECT id, path FROM file")
        }
        contexts = dict(connection.execute("SELECT id, context FROM context"))
        line_rows = _line_rows(connection)
    finally:
        connection.close()
    run_contexts = {
        cid: text.removesuffix(RUN_SUFFIX)
        for cid, text in contexts.items()
        if text.endswith(RUN_SUFFIX)
    }
    durations, kept, dropped = _select_tests(
        run_contexts, read_junit(junit_paths), bool(junit_paths), root
    )
    ids = sorted(durations)
    row_of = {test_id: row for row, test_id in enumerate(ids)}
    context_row = np.full(max(contexts, default=0) + 1, -1, dtype=np.int64)
    for context_id, nodeid in kept.items():
        context_row[context_id] = row_of[nodeid]

    line_keys = (line_rows[:, 1] << 21) | line_rows[:, 2]
    executed: dict[str, set[int]] = {}
    for key in np.unique(line_keys):
        executed.setdefault(files[int(key >> 21)], set()).add(int(key & 0x1FFFFF))
    test_rows = context_row[line_rows[:, 0]]
    mask = test_rows >= 0
    unique_lines, columns = np.unique(line_keys[mask], return_inverse=True)
    lines = [(files[int(k >> 21)], int(k & 0x1FFFFF)) for k in unique_lines]
    return Suite(
        ids=ids,
        durations=np.array([durations[test_id] for test_id in ids], dtype=np.float64),
        lines=lines,
        line_matrix=_boolean_csr(test_rows[mask], columns, (len(ids), len(lines))),
        executed=executed,
        dropped=dropped,
    )
