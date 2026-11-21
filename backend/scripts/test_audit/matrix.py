"""Load per-test coverage into a tests x units matrix for one suite.

The backend suite comes from a coverage.py SQLite file recorded with pytest-cov
``--cov-context=test`` and branch coverage; a unit is one arc. The frontend suite comes from
the JSONL file the Vitest audit run writes; a unit is an istanbul statement, branch path or
function id.
"""

from __future__ import annotations

from collections import Counter

import json
import sqlite3
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from coverage.numbits import numbits_to_nums

PROTECTED_PREFIXES = (
    "tests/test_scientific_regression",
    "tests/test_analysis_scoring.py",
    "tests/test_synth_analysis_scoring.py",
    "tests/contract_conformance/",
)
RUN_SUFFIX = "|run"
_LINE_OFFSET = 1 << 20
_ARC_DTYPE = np.dtype([("c", np.int64), ("f", np.int64), ("a", np.int64), ("b", np.int64)])


@dataclass
class Suite:
    """One test suite as a sparse tests x units matrix with per-test metadata.

    Attributes:
        name: ``backend`` or ``frontend``.
        ids: test ids, sorted; row ``i`` of every matrix is ``ids[i]``.
        durations: seconds per test.
        core: tests the ``core`` list names.
        protected: tests that are never removal candidates.
        units: unit labels; column ``j`` of ``matrix`` is ``units[j]``.
        matrix: boolean CSR matrix of the units each test's run phase executed.
        lines: ``(file, line)`` labels of ``line_matrix`` columns (backend only).
        line_matrix: boolean CSR matrix of the source lines each test executed.
        executed: every line any context executed, by file (backend only).
        dropped: tests left out of the matrix, by reason.
    """

    name: str
    ids: list[str]
    durations: np.ndarray
    core: np.ndarray
    protected: np.ndarray
    units: list[str]
    matrix: sp.csr_matrix
    lines: list[tuple[str, int]] = field(default_factory=list)
    line_matrix: sp.csr_matrix | None = None
    executed: dict[str, set[int]] = field(default_factory=dict)
    dropped: dict[str, list[str]] = field(default_factory=dict)

    @property
    def no_units(self) -> np.ndarray:
        """Return a mask of tests that executed no measured unit."""
        return np.diff(self.matrix.indptr) == 0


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


def read_core(path: Path | None) -> set[str]:
    """Return the node ids in a ``pytest --collect-only -q`` listing."""
    if path is None:
        return set()
    return {line.strip() for line in path.read_text().split("\n") if "::" in line}


def relative_path(path: str, root: Path) -> str:
    """Return ``path`` relative to the backend directory ``root``."""
    try:
        return Path(path).relative_to(root.resolve()).as_posix()
    except ValueError:
        _, separator, tail = path.rpartition("/backend/")
        return tail if separator else path


def is_protected_id(test_id: str, core: set[str]) -> bool:
    """Return whether a backend test id is protected by the core list or its directory."""
    return test_id in core or test_id.startswith(PROTECTED_PREFIXES)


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


def _read_rows(connection: sqlite3.Connection) -> tuple[np.ndarray, np.ndarray]:
    arcs = np.fromiter(
        connection.execute("SELECT context_id, file_id, fromno, tono FROM arc"), dtype=_ARC_DTYPE
    )
    bit_rows = []
    for context_id, file_id, numbits in connection.execute(
        "SELECT context_id, file_id, numbits FROM line_bits"
    ):
        bit_rows.extend((context_id, file_id, line) for line in numbits_to_nums(numbits))
    line_rows = [
        np.stack([arcs["c"], arcs["f"], arcs["a"]], axis=1)[arcs["a"] > 0],
        np.stack([arcs["c"], arcs["f"], arcs["b"]], axis=1)[arcs["b"] > 0],
        np.array(bit_rows, dtype=np.int64).reshape(-1, 3),
    ]
    return arcs, np.concatenate(line_rows)


def backend_suite(
    coverage_path: Path,
    junit_paths: Sequence[Path] = (),
    core: set[str] | None = None,
    root: Path = Path(),
) -> Suite:
    """Build the backend suite from a coverage.py data file and junit reports."""
    core = core or set()
    connection = sqlite3.connect(f"file:{coverage_path}?mode=ro", uri=True)
    try:
        files = {
            fid: relative_path(path, root)
            for fid, path in connection.execute("SELECT id, path FROM file")
        }
        contexts = dict(connection.execute("SELECT id, context FROM context"))
        arcs, line_rows = _read_rows(connection)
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

    arc_rows = context_row[arcs["c"]]
    mask = arc_rows >= 0
    unit_keys = (
        (arcs["f"][mask] << 42)
        | ((arcs["a"][mask] + _LINE_OFFSET) << 21)
        | (arcs["b"][mask] + _LINE_OFFSET)
    )
    unique_units, unit_cols = np.unique(unit_keys, return_inverse=True)
    units = [
        f"{files[int(k >> 42)]}:{int((k >> 21) & 0x1FFFFF) - _LINE_OFFSET}"
        f"->{int(k & 0x1FFFFF) - _LINE_OFFSET}"
        for k in unique_units
    ]
    matrix = _boolean_csr(arc_rows[mask], unit_cols, (len(ids), len(units)))

    line_keys_all = (line_rows[:, 1] << 21) | line_rows[:, 2]
    executed: dict[str, set[int]] = {}
    for key in np.unique(line_keys_all):
        executed.setdefault(files[int(key >> 21)], set()).add(int(key & 0x1FFFFF))
    line_test_rows = context_row[line_rows[:, 0]]
    line_mask = line_test_rows >= 0
    unique_lines, line_cols = np.unique(line_keys_all[line_mask], return_inverse=True)
    lines = [(files[int(k >> 21)], int(k & 0x1FFFFF)) for k in unique_lines]
    line_matrix = _boolean_csr(line_test_rows[line_mask], line_cols, (len(ids), len(lines)))

    core_mask = np.array([test_id in core for test_id in ids], dtype=bool)
    protected = np.array([is_protected_id(test_id, core) for test_id in ids], dtype=bool)
    protected |= np.diff(matrix.indptr) == 0
    return Suite(
        name="backend",
        ids=ids,
        durations=np.array([durations[test_id] for test_id in ids], dtype=np.float64),
        core=core_mask,
        protected=protected,
        units=units,
        matrix=matrix,
        lines=lines,
        line_matrix=line_matrix,
        executed=executed,
        dropped=dropped,
    )


def read_frontend(paths: Iterable[Path]) -> list[dict]:
    """Return the records of the frontend per-test coverage JSONL files."""
    records = []
    for path in paths:
        with path.open() as handle:
            records.extend(json.loads(line) for line in handle if line.strip())
    return records


def frontend_suite(records: Sequence[dict]) -> Suite:
    """Build the frontend suite from per-test coverage records; only passing tests count."""
    dropped: dict[str, list[str]] = {}
    passing: dict[str, dict] = {}
    repeated = {
        test_id for test_id, count in Counter(r["id"] for r in records).items() if count > 1
    }
    for record in records:
        if record.get("state") != "pass":
            dropped.setdefault(str(record.get("state")), []).append(record["id"])
            continue
        test_id, copy = record["id"], 2
        while test_id in passing:
            test_id, copy = f"{record['id']} #{copy}", copy + 1
        passing[test_id] = record
    ids = sorted(passing)
    units = sorted({unit for record in passing.values() for unit in record.get("units", [])})
    column = {unit: index for index, unit in enumerate(units)}
    rows = [row for row, t in enumerate(ids) for _ in passing[t].get("units", [])]
    cols = [column[unit] for t in ids for unit in passing[t].get("units", [])]
    matrix = _boolean_csr(
        np.array(rows, dtype=np.int64), np.array(cols, dtype=np.int64), (len(ids), len(units))
    )
    for ids_dropped in dropped.values():
        ids_dropped.sort()
    return Suite(
        name="frontend",
        ids=ids,
        durations=np.array(
            [float(passing[t].get("duration_ms") or 0.0) / 1000 for t in ids], dtype=np.float64
        ),
        core=np.zeros(len(ids), dtype=bool),
        protected=(np.diff(matrix.indptr) == 0)
        | np.array([passing[t]["id"] in repeated for t in ids], dtype=bool),
        units=units,
        matrix=matrix,
        dropped=dropped,
    )
