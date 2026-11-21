import json

from scripts.test_audit.__main__ import main
from scripts.test_audit.report import shorten_strings
from tests.audit_coverage_fixtures import write_coverage, write_junit


def test_report_command_writes_every_output(tmp_path):
    root = tmp_path / "backend"
    (root / "app").mkdir(parents=True)
    (root / "app" / "x.py").write_text(
        "def f(a):\n    b = a\n    return b\n\n\ndef g():\n    return 2\n"
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text("def test_one():\n    assert True\n")
    coverage = tmp_path / ".coverage"
    write_coverage(
        coverage,
        root,
        {
            "tests/test_x.py::test_one|run": {"app/x.py": [(-1, 2), (2, 3), (3, -1)]},
            "tests/test_x.py::test_two|run": {"app/x.py": [(-1, 2), (2, 3), (3, -1)]},
            "tests/core/test_y.py::test_core|run": {"app/x.py": [(-1, 2)]},
        },
    )
    junit = tmp_path / "junit.xml"
    write_junit(
        junit,
        [
            ("tests.test_x", "test_one", 0.2, "passed"),
            ("tests.test_x", "test_two", 0.3, "passed"),
            ("tests.core.test_y", "test_core", 0.1, "passed"),
        ],
    )
    core = tmp_path / "core.txt"
    core.write_text("tests/core/test_y.py::test_core\n")
    frontend = tmp_path / "frontend.jsonl"
    frontend.write_text(
        json.dumps(
            {
                "id": "src/a.test.ts::a",
                "state": "pass",
                "duration_ms": 3,
                "assertions": 0,
                "units": ["src/a.ts:s:1"],
            }
        )
        + "\n"
    )
    out = tmp_path / "out"

    status = main(
        [
            "report",
            "--coverage",
            str(coverage),
            "--junit",
            str(junit),
            "--core-tests",
            str(core),
            "--frontend",
            str(frontend),
            "--source-root",
            str(root),
            "--out",
            str(out),
        ]
    )

    assert status == 0
    candidates = json.loads((out / "candidates.json").read_text())
    assert candidates["keep"] == [
        "tests/core/test_y.py::test_core",
        "tests/test_x.py::test_one",
        "src/a.test.ts::a",
    ]
    assert candidates["remove"] == ["tests/test_x.py::test_two"]
    assert candidates["clusters"] == [["tests/test_x.py::test_one", "tests/test_x.py::test_two"]]
    line_tests = json.loads((out / "line-tests.json").read_text())
    ids = [test["id"] for test in line_tests["tests"]]
    assert [test["core"] for test in line_tests["tests"]] == [True, False, False]
    assert {ids[i] for i in line_tests["lines"]["app/x.py"]["3"]} == {
        "tests/test_x.py::test_one",
        "tests/test_x.py::test_two",
    }
    document = json.loads((out / "report.json").read_text())
    assert [f["qualname"] for f in document["production"]["unexecuted_functions"]] == ["g"]
    assert document["static"]["frontend_no_assertion"] == ["src/a.test.ts::a"]
    assert "Set cover" in (out / "report.md").read_text()


def test_report_abbreviates_huge_parametrised_ids_and_keeps_short_ones():
    huge = "tests/test_x.py::test_bound[" + "x" * 5000 + "-bytes]"

    shown = shorten_strings({"ids": [huge, "tests/test_x.py::test_one"]})

    assert shown["ids"][1] == "tests/test_x.py::test_one"
    assert len(shown["ids"][0]) < 400
    assert shown["ids"][0].startswith("tests/test_x.py::test_bound[xxx")
    assert shown["ids"][0].endswith("x-bytes]")
    assert str(len(huge)) in shown["ids"][0]
