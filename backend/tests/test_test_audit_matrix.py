from scripts.test_audit.matrix import backend_suite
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

    suite = backend_suite(coverage, [junit], root)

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
    lines_of = {
        test_id: {suite.lines[col] for col in suite.line_matrix[row].indices}
        for row, test_id in enumerate(suite.ids)
    }
    assert lines_of["tests/test_a.py::test_ok"] == {("app/x.py", 1), ("app/x.py", 2)}
    assert lines_of["tests/test_a.py::TestK::test_p[a::1]"] == {("app/x.py", 1), ("app/x.py", 3)}
    assert lines_of["tests/test_a.py::test_docs_only"] == set()
    assert not any(file == "app/fixture.py" for file, _ in suite.lines)
    assert suite.executed["app/fixture.py"] == {1}
    assert suite.executed["app/x.py"] == {1, 2, 3, 9}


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

    suite = backend_suite(coverage, [junit], root)

    assert suite.ids == ["tests/test_a.py::test_steady"]
    assert suite.dropped == {"failed": ["tests/test_a.py::test_flaky"]}
