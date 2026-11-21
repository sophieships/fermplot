from scripts.test_audit.matrix import backend_suite, frontend_suite, read_core
from tests.audit_coverage_fixtures import write_coverage, write_junit


def test_backend_suite_reads_run_phase_arcs_and_drops_failed_tests(tmp_path):
    root = tmp_path / "backend"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_a.py").write_text("")
    coverage = tmp_path / ".coverage"
    write_coverage(
        coverage,
        root,
        {
            "tests/test_a.py::test_ok|setup": {"app/fixture.py": [(-1, 1), (1, -1)]},
            "tests/test_a.py::test_ok|run": {"app/x.py": [(-1, 1), (1, 2), (2, -1)]},
            "tests/test_a.py::TestK::test_p[a::1]|run": {"app/x.py": [(-1, 1), (1, 3)]},
            "tests/test_a.py::test_broken|run": {"app/x.py": [(-1, 1), (1, 9)]},
            "tests/test_a.py::test_later|run": {"app/x.py": [(-1, 1)]},
        },
    )
    junit = tmp_path / "junit.xml"
    write_junit(
        junit,
        [
            ("tests.test_a", "test_ok", 0.5, "passed"),
            ("tests.test_a.TestK", "test_p[a::1]", 0.25, "passed"),
            ("tests.test_a", "test_broken", 1.0, "failed"),
            ("tests.test_a", "test_later", 0.0, "skipped"),
            ("tests.test_a", "test_docs_only", 0.1, "passed"),
        ],
    )
    core = tmp_path / "core.txt"
    core.write_text("tests/test_a.py::test_ok\n\n3 tests collected in 0.1s\n")

    suite = backend_suite(coverage, [junit], read_core(core), root)

    assert suite.ids == [
        "tests/test_a.py::TestK::test_p[a::1]",
        "tests/test_a.py::test_docs_only",
        "tests/test_a.py::test_ok",
    ]
    assert suite.durations.tolist() == [0.25, 0.1, 0.5]
    assert suite.dropped == {
        "failed": ["tests/test_a.py::test_broken"],
        "skipped": ["tests/test_a.py::test_later"],
    }
    units_of = {
        test_id: sorted(suite.units[col] for col in suite.matrix[row].indices)
        for row, test_id in enumerate(suite.ids)
    }
    assert units_of["tests/test_a.py::test_ok"] == [
        "app/x.py:-1->1",
        "app/x.py:1->2",
        "app/x.py:2->-1",
    ]
    assert units_of["tests/test_a.py::test_docs_only"] == []
    assert not any(unit.startswith("app/fixture.py") for unit in suite.units)
    assert suite.core.tolist() == [False, False, True]
    assert suite.protected.tolist() == [False, True, True]
    assert suite.executed["app/fixture.py"] == {1}
    assert suite.executed["app/x.py"] == {1, 2, 3, 9}
    lines_of_ok = {suite.lines[col] for col in suite.line_matrix[2].indices}
    assert lines_of_ok == {("app/x.py", 1), ("app/x.py", 2)}


def test_protected_directories_are_protected(tmp_path):
    root = tmp_path / "backend"
    coverage = tmp_path / ".coverage"
    write_coverage(
        coverage,
        root,
        {
            "tests/test_scientific_regression.py::test_case[preview-1]|run": {
                "app/x.py": [(-1, 1)]
            },
            "tests/contract_conformance/test_c.py::test_route|run": {"app/x.py": [(-1, 1)]},
            "tests/test_plain.py::test_plain|run": {"app/x.py": [(-1, 1)]},
        },
    )

    suite = backend_suite(coverage, root=root)

    protected = {test_id for test_id, flag in zip(suite.ids, suite.protected, strict=True) if flag}
    assert protected == {
        "tests/test_scientific_regression.py::test_case[preview-1]",
        "tests/contract_conformance/test_c.py::test_route",
    }


def test_frontend_suite_keeps_passing_tests_only():
    suite = frontend_suite(
        [
            {
                "id": "a::one",
                "state": "pass",
                "duration_ms": 20,
                "units": ["src/a.ts:s:1", "src/a.ts:b:2:0"],
            },
            {"id": "a::two", "state": "fail", "duration_ms": 5, "units": ["src/a.ts:s:9"]},
            {"id": "a::three", "state": "pass", "duration_ms": 5, "units": []},
        ]
    )

    assert suite.ids == ["a::one", "a::three"]
    assert suite.units == ["src/a.ts:b:2:0", "src/a.ts:s:1"]
    assert suite.durations.tolist() == [0.02, 0.005]
    assert suite.dropped == {"fail": ["a::two"]}
    assert suite.protected.tolist() == [False, True]


def test_a_test_that_failed_in_any_of_its_runs_is_dropped(tmp_path):
    root = tmp_path / "backend"
    coverage = tmp_path / ".coverage"
    write_coverage(
        coverage,
        root,
        {
            "tests/test_a.py::test_flaky|run": {"app/x.py": [(-1, 1), (1, 2)]},
            "tests/test_a.py::test_steady|run": {"app/x.py": [(-1, 1)]},
        },
    )
    junit = tmp_path / "junit.xml"
    write_junit(
        junit,
        [
            ("tests.test_a", "test_flaky", 0.1, "failed"),
            ("tests.test_a", "test_flaky", 0.1, "passed"),
            ("tests.test_a", "test_steady", 0.1, "passed"),
        ],
    )

    suite = backend_suite(coverage, [junit], root=root)

    assert suite.ids == ["tests/test_a.py::test_steady"]
    assert suite.dropped == {"failed": ["tests/test_a.py::test_flaky"]}


def test_frontend_tests_sharing_an_id_are_protected():
    suite = frontend_suite(
        [
            {"id": "a::same", "state": "pass", "duration_ms": 1, "units": ["src/a.ts:s:1"]},
            {"id": "a::same", "state": "pass", "duration_ms": 1, "units": ["src/a.ts:s:2"]},
            {"id": "a::other", "state": "pass", "duration_ms": 1, "units": ["src/a.ts:s:1"]},
        ]
    )

    protected = {test_id for test_id, flag in zip(suite.ids, suite.protected, strict=True) if flag}
    assert protected == {"a::same", "a::same #2"}
