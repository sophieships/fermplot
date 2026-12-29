"""The bounded gate runs the tests that read a changed fixture."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import frontend_import_graph
import test_changed

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

GOLDEN = "docs/contracts/fixtures/golden/"


@pytest.mark.parametrize(
    ("fixture", "reader"),
    [
        (
            "docs/contracts/fixtures/run-data-bounded-selection.json",
            "test_retained_measurements.py",
        ),
        ("docs/contracts/fixtures/golden/run-data-sources.json", "test_clock_alignment.py"),
        ("backend/tests/fixtures/pilot_fedbatch/expected.toml", "test_pilot_fedbatch.py"),
    ],
)
def test_a_fixture_keeps_its_integration_reader_during_unit_fallback(fixture, reader):
    paths = [fixture, "docs/contracts/workspace-route-permissions.json"]
    _, selected, *_, fallback = test_changed.gate_plan(paths, {}, {})

    assert fallback
    assert f"backend/tests/{reader}" in selected


def test_fixture_documentation_does_not_trigger_a_unit_fallback():
    lanes, *_, fallback = test_changed.gate_plan(
        ["docs/contracts/fixtures/example/README.md"], {}, {}
    )

    assert not fallback
    assert "ci-frontend-test" not in lanes


def test_a_golden_fixture_change_runs_the_frontend_tests_that_read_it(tmp_path, monkeypatch):
    sources = {
        "frontend/src/lib/__tests__/snapshot.ts": "readFileSync('../fixtures/golden/openapi.json')\n",
        "frontend/src/lib/__tests__/vocab.test.ts": "import { load } from './snapshot';\n",
        "frontend/src/lib/__tests__/html.test.ts": "expect(x).toMatchFileSnapshot('fixtures/golden/page.html');\n",
        "frontend/src/lib/__tests__/units.test.ts": "import { units } from '../units';\n",
        "frontend/src/lib/units.ts": "export const units = 1;\n",
    }
    for path, text in sources.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    monkeypatch.setattr(frontend_import_graph, "FRONTEND", tmp_path / "frontend")
    for module in (frontend_import_graph, test_changed):
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    graph = test_changed.frontend_graph()

    lanes, _, frontend_tests, notes, *_ = test_changed.gate_plan(
        [GOLDEN + "openapi.json"], {}, graph
    )
    assert frontend_tests == ["frontend/src/lib/__tests__/vocab.test.ts"]
    assert "test-frontend" in lanes
    assert "check-changed-api" in lanes
    assert notes == []

    _, _, frontend_tests, *_ = test_changed.gate_plan(
        [GOLDEN + "page.html", "frontend/src/lib/units.ts"], {}, graph
    )
    assert frontend_tests == [
        "frontend/src/lib/__tests__/html.test.ts",
        "frontend/src/lib/__tests__/units.test.ts",
    ]

    lanes, _, frontend_tests, *_ = test_changed.gate_plan(
        [GOLDEN + "run-export/run.json"], {}, graph
    )
    assert frontend_tests == []
    assert "test-frontend" not in lanes
    assert "check-changed-api" not in lanes


def test_a_regenerated_openapi_snapshot_runs_the_state_vocabulary_test(
    monkeypatch, use_cached_selection_graphs
):
    calls = []
    monkeypatch.setattr(
        test_changed, "run", lambda command, **kwargs: calls.append((command, kwargs)) or 0
    )

    def unchanged_inputs(_path):
        return '{"paths": {}}', '{"paths": {}}'

    assert test_changed.gate([GOLDEN + "openapi.json"], False, sides=unchanged_inputs) == 0
    command, options = calls[0]
    assert "test-frontend" in command
    assert "check-changed-api" in command
    assert {
        "tests/test_changed_test_file_selection.py",
        "tests/test_check_changed_api.py",
        "tests/test_conformance_selection.py",
        "tests/test_scientific_selection.py",
        "tests/test_test_changed.py",
        "tests/contract_conformance/test_registry.py",
    } <= set(options["env"]["TEST_PATHS"].split())
    assert (
        "src/lib/validation/__tests__/state-vocabularies.test.ts"
        in options["env"]["FRONTEND_TEST_PATHS"].split()
    )
