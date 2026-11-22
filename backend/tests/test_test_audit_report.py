import json

from scripts.test_audit.__main__ import main
from scripts.test_audit.report import shorten_strings
from tests.audit_coverage_fixtures import write_coverage, write_junit


def test_report_command_writes_line_tests_and_unexecuted_functions(tmp_path):
    root = tmp_path / "backend"
    (root / "app").mkdir(parents=True)
    (root / "app" / "x.py").write_text(
        "def f(a):\n    b = a\n    return b\n\n\ndef g():\n    return 2\n"
    )
    coverage = tmp_path / ".coverage"
    write_coverage(
        coverage,
        root,
        {
            "tests/test_x.py::test_one|run": {"app/x.py": [(-1, 2), (2, 3), (3, -1)]},
            "tests/test_x.py::test_two|run": {"app/x.py": [(-1, 2)]},
            "tests/test_x.py::test_broken|run": {"app/x.py": [(-1, 2), (2, 3)]},
        },
    )
    junit = tmp_path / "junit.xml"
    write_junit(
        junit,
        [
            ("tests.test_x", "test_one", 0.2, "passed"),
            ("tests.test_x", "test_two", 0.3, "passed"),
            ("tests.test_x", "test_broken", 0.1, "failed"),
        ],
    )
    out = tmp_path / "out"

    status = main(
        [
            "report",
            "--coverage",
            str(coverage),
            "--junit",
            str(junit),
            "--source-root",
            str(root),
            "--out",
            str(out),
        ]
    )

    assert status == 0
    line_tests = json.loads((out / "line-tests.json").read_text())
    ids = [test["id"] for test in line_tests["tests"]]
    assert ids == ["tests/test_x.py::test_one", "tests/test_x.py::test_two"]
    assert {ids[i] for i in line_tests["lines"]["app/x.py"]["2"]} == set(ids)
    assert {ids[i] for i in line_tests["lines"]["app/x.py"]["3"]} == {"tests/test_x.py::test_one"}
    document = json.loads((out / "report.json").read_text())
    assert [f["qualname"] for f in document["unexecuted_functions"]] == ["g"]
    assert document["dropped"] == {"failed": ["tests/test_x.py::test_broken"]}
    assert "| app/x.py | 6 | g | 1 |" in (out / "report.md").read_text()


def test_report_abbreviates_huge_parametrised_ids_and_keeps_short_ones():
    huge = "tests/test_x.py::test_bound[" + "x" * 5000 + "-bytes]"

    shown = shorten_strings({"ids": [huge, "tests/test_x.py::test_one"]})

    assert shown["ids"][1] == "tests/test_x.py::test_one"
    assert len(shown["ids"][0]) < 400
    assert shown["ids"][0].startswith("tests/test_x.py::test_bound[xxx")
    assert shown["ids"][0].endswith("x-bytes]")
    assert str(len(huge)) in shown["ids"][0]
