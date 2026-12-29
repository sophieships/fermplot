"""Contract tests for the impact-selected inner loop (scripts/test_changed.py)."""

import io
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import test_changed

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

GRAPH = {
    "app.core.units": set(),
    "app.db.bulk": {"app.core.units"},
    "app.main": {"app.db.bulk"},
    "tests.test_bulk": {"app.db.bulk"},
    "tests.test_units": {"app.core.units"},
    "tests.test_api": {"app.main"},
    "tests.test_unrelated": set(),
    "tests.conftest": {"app.main", "tests.shared_factories"},
    "tests.shared_factories": set(),
    "tests.bulk_helper": set(),
    "tests.test_bulk_rows": {"tests.bulk_helper"},
}


def test_a_changed_module_selects_every_test_whose_closure_reaches_it():
    tests, fail_open = test_changed.select_backend_tests(["backend/app/core/units.py"], GRAPH)

    assert fail_open is False
    assert tests == [
        "backend/tests/test_api.py",
        "backend/tests/test_bulk.py",
        "backend/tests/test_units.py",
    ]


def test_local_fixture_names_do_not_connect_unrelated_test_files(cached_backend_graph):
    path = "backend/tests/test_delegated_credentials.py"
    selected, fallback = test_changed.select_backend_tests([path], cached_backend_graph())

    assert selected == [path]
    assert not fallback


def test_pytest_plugin_fixtures_reach_tests_without_imports(cached_backend_graph):
    selected, fallback = test_changed.select_backend_tests(
        ["backend/tests/local_io_fixtures.py"], cached_backend_graph()
    )

    assert not fallback
    assert {
        "backend/tests/test_golden_exports.py",
        "backend/tests/test_csv_processor.py",
        "backend/tests/test_ambr_station_upload.py",
    } <= set(selected)


def test_a_module_run_as_a_subprocess_selects_the_test_that_calls_it(cached_backend_graph):
    selected, _ = test_changed.select_backend_tests(
        ["backend/app/db/pilot_catalogue.py"], cached_backend_graph()
    )

    assert "backend/tests/test_response_jobs_operator.py" in selected


def test_a_changed_test_file_selects_itself_and_its_importers(cached_backend_graph):
    selected, fallback = test_changed.select_backend_tests(
        ["backend/tests/test_study_effects_units.py"], cached_backend_graph()
    )

    assert "backend/tests/test_study_effects_units.py" in selected
    assert "backend/tests/test_study_effects_independent_read.py" in selected
    assert not fallback


@pytest.mark.parametrize(
    ("extra", "classified"),
    [
        ("backend/tests/test_delegated_credentials.py", True),
        ("docs/contracts/workspace-route-permissions.json", False),
        ("backend/pyproject.toml", False),
        ("backend/tests/test_removed.py", False),
        ("backend/tests/conftest.py", False),
        ("backend/app/removed.py", False),
    ],
)
def test_a_second_change_keeps_the_selected_integration_test(
    cached_backend_graph, extra, classified
):
    _, selected, _, notes = test_changed.gate_plan(
        ["backend/app/db/alpha_smoke.py", extra], cached_backend_graph(), {}
    )

    assert any("cannot classify" in note for note in notes) is not classified
    assert "backend/tests/test_alpha_smoke.py" in selected


@pytest.mark.parametrize(
    ("path", "whole_frontend_suite"),
    [
        ("docs/contracts/workspace-route-permissions.json", False),
        ("docs/contracts/fixtures/csv-formula-cells.json", True),
        ("docs/contracts/fixtures/artifact-payloads/kpi-v1.json", True),
    ],
)
def test_a_contract_file_that_tests_read_runs_the_whole_unit_suites(path, whole_frontend_suite):
    lanes, *_ = test_changed.gate_plan([path], {}, {})

    assert "ci-backend-unit" in lanes
    assert ("ci-frontend-test" in lanes) == whole_frontend_suite


def test_a_helper_no_conftest_loads_selects_the_tests_that_import_it():
    tests, fail_open = test_changed.select_backend_tests(["backend/tests/bulk_helper.py"], GRAPH)

    assert (tests, fail_open) == (["backend/tests/test_bulk_rows.py"], False)


def test_shared_fixtures_and_non_python_inputs_fail_open():
    for path in (
        "backend/tests/conftest.py",
        "backend/tests/factories/run_discovery.py",
        "backend/tests/shared_factories.py",
        "backend/pyproject.toml",
        "backend/uv.lock",
        "backend/alembic/versions/0001_pre_user_baseline.py",
        "backend/sample-data/sandbox_manifest.jsonl",
    ):
        tests, fail_open = test_changed.select_backend_tests([path], GRAPH)
        assert (tests, fail_open) == ([], True), path


def test_real_graph_maps_the_bulk_helper_to_its_direct_test(cached_backend_graph):
    tests, fail_open = test_changed.select_backend_tests(
        ["backend/app/db/bulk.py"], cached_backend_graph()
    )

    assert fail_open is False
    assert "backend/tests/test_bulk.py" in tests
    assert "backend/tests/test_ci_changed.py" not in tests


FRONTEND_GRAPH = {
    "frontend/src/lib/units.ts": set(),
    "frontend/src/lib/format.ts": {"frontend/src/lib/units.ts"},
    "frontend/src/lib/__tests__/units.test.ts": {"frontend/src/lib/units.ts"},
    "frontend/src/features/x/__tests__/panel.test.tsx": {"frontend/src/lib/format.ts"},
    "frontend/src/features/y/__tests__/other.test.tsx": set(),
}


def test_frontend_source_change_selects_transitive_importers():
    tests, fail_open = test_changed.select_frontend_tests(
        ["frontend/src/lib/units.ts"], FRONTEND_GRAPH
    )

    assert fail_open is False
    assert tests == [
        "frontend/src/features/x/__tests__/panel.test.tsx",
        "frontend/src/lib/__tests__/units.test.ts",
    ]


def test_frontend_global_inputs_and_assets_fail_open():
    for path in (
        "frontend/vite.config.ts",
        "frontend/index.html",
        "frontend/package.json",
        "frontend/src/index.css",
    ):
        assert test_changed.select_frontend_tests([path], FRONTEND_GRAPH) == ([], True), path


def test_the_vitest_setup_files_run_the_whole_frontend_suite():
    # The dom setup imports the node setup, and two node tests import the dom setup.
    graph = test_changed.frontend_graph()
    for path in test_changed.FRONTEND_GLOBAL_INPUTS:
        assert path in graph
        assert test_changed.select_frontend_tests([path], graph) == ([], True)


def test_application_changes_reach_tests_through_shared_helpers():
    graph = {
        "app.services.selector": set(),
        "tests.selector_fixtures": {"app.services.selector"},
        "tests.test_selected": {"tests.selector_fixtures"},
    }

    tests, fail_open = test_changed.select_backend_tests(
        ["backend/app/services/selector.py"], graph
    )

    assert (tests, fail_open) == (["backend/tests/test_selected.py"], False)


def test_fixture_consumers_reach_lazy_imports_without_selecting_unrelated_tests(
    tmp_path, monkeypatch
):
    package = tmp_path / "backend" / "tests"
    package.mkdir(parents=True)
    (package / "conftest.py").write_text(
        "import pytest\n"
        "@pytest.fixture\ndef client():\n    from app import endpoint\n    return endpoint\n"
        "@pytest.fixture\ndef api_client(client):\n    return client\n"
        "@pytest.fixture(autouse=True)\ndef reset():\n    from app import reset\n"
        "@pytest.fixture\ndef isolated():\n    def build(client=None): return 1\n    return build\n"
    )
    (package / "helper.py").write_text(
        "import pytest\n@pytest.fixture\ndef session(client):\n    return client\n"
        "@pytest.fixture\ndef outer(inner):\n    return inner\n"
    )
    child = package / "nested"
    child.mkdir()
    (child / "conftest.py").write_text(
        "import pytest\n@pytest.fixture\ndef inner():\n    from app import nested_endpoint\n    return nested_endpoint\n"
    )
    (child / "test_child.py").write_text(
        "from tests.helper import outer\ndef test_read(outer): pass\n"
    )
    bodies = {
        "direct": "from app import nested_endpoint\ndef test_read(): pass\n",
        "argument": "def test_read(api_client): pass\n",
        "marked": "import pytest\n@pytest.mark.usefixtures('api_client')\nclass TestAPI:\n    def test_read(self): pass\n",
        "helper": "from .helper import session\ndef test_read(session): pass\n",
        "dynamic": "def test_read(request, fixture_name): request.getfixturevalue(fixture_name)\n",
        "unrelated": "def test_value(isolated): pass\n",
    }
    for name, body in bodies.items():
        (package / f"test_{name}.py").write_text(body)
    monkeypatch.setattr(sys.modules["backend_import_graph"], "BACKEND", package.parent)
    monkeypatch.setattr(test_changed, "REPO_ROOT", tmp_path)
    graph = test_changed.backend_graph()

    selected, fail_open = test_changed.select_backend_tests(["backend/app/endpoint.py"], graph)
    assert not fail_open
    assert selected == [
        "backend/tests/nested/test_child.py",
        *[
            f"backend/tests/test_{name}.py"
            for name in sorted(bodies)
            if name not in {"unrelated", "direct"}
        ],
    ]
    selected, fail_open = test_changed.select_backend_tests(
        ["backend/app/nested_endpoint.py"], graph
    )
    assert not fail_open
    assert {"backend/tests/nested/test_child.py", "backend/tests/test_direct.py"} <= set(selected)
    selected, fail_open = test_changed.select_backend_tests(["backend/app/reset.py"], graph)
    assert not fail_open
    assert len(selected) == len(bodies) + 1


def test_an_unmapped_application_change_runs_the_owning_lane():
    tests, fail_open = test_changed.select_backend_tests(
        ["backend/app/services/unmapped.py", "backend/app/core/units.py"], GRAPH
    )

    assert fail_open
    assert tests == [
        "backend/tests/test_api.py",
        "backend/tests/test_bulk.py",
        "backend/tests/test_units.py",
    ]


def test_each_lane_mints_its_own_scientific_regression_invocation(monkeypatch, tmp_path):
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "inherited-from-the-parent-make")
    probe = [
        sys.executable,
        "-c",
        "import os, sys; sys.exit('SCIENTIFIC_REGRESSION_INVOCATION' in os.environ)",
    ]

    assert test_changed.run(probe, cwd=tmp_path) == 0
    assert test_changed.run(probe, cwd=tmp_path, env=dict(os.environ)) == 0


@pytest.fixture
def _cli(monkeypatch, capsys, use_cached_selection_graphs):
    def invoke(*flags, paths):
        monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(paths) + "\n"))
        returncode = test_changed.main(["--paths-from-stdin", *flags])
        stdout, stderr = capsys.readouterr()
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    return invoke


@pytest.mark.parametrize("path", ["Makefile", "make/gates.mk", ".github/workflows/ci.yml"])
def test_a_gate_definition_change_takes_the_bounded_gate_with_its_own_tests(_cli, path):
    assert _cli("--mode", paths=[path]).stdout.strip() == "mode=fast"

    plan = _cli("--gate", "--dry-run", paths=[path]).stderr

    assert "bounded gate" in plan
    assert "test-tooling" in plan.split()
    assert "ci-pr: selected" not in plan


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/auth/authentication.py",
        "backend/app/db/app_role.py",
        "backend/tests/conftest.py",
        "backend/uv.lock",
        "frontend/bun.lock",
        "docker-compose.base.yml",
        "backend/app/workers/job_threads.py",
        "backend/app/services/scientific_methods.py",
        "brand-new-toolchain.toml",
    ],
)
def test_ordinary_changes_take_the_bounded_gate(_cli, path):
    assert _cli("--mode", paths=[path]).stdout.strip() == "mode=fast"


def test_the_inner_loop_runs_the_bounded_gate_for_a_sensitive_diff(_cli):
    plan = _cli("--dry-run", paths=["backend/alembic/versions/0040_example.py"]).stderr

    assert "bounded gate" in plan
    assert "full lanes" not in plan


@pytest.mark.parametrize(
    "changes",
    [
        ["backend/alembic/versions/0040_example.py"],
        ["backend/alembic/versions/0040_example.py", "Makefile"],
        ["backend/app/core/data_generation.py"],
    ],
    ids=["migration", "migration-and-gate", "stored-data-format"],
)
def test_storage_changes_run_full_integration_and_check_doc_style(_cli, changes):
    paths = [*changes, "docs/architecture.md"]

    assert _cli("--mode", paths=paths).stdout.strip() == "mode=full"

    result = _cli("--gate", "--dry-run", paths=paths)

    assert result.returncode == 0
    targets = set(result.stderr.split())
    assert {"ci-integration", "ci-doc-style", "lint-fake-db-doubles", "test-tooling"} <= targets
    assert "test-tooling-tree" not in targets
    for lanes in ("integration", "rest", "backend"):
        filtered = _cli("--gate", "--dry-run", "--lanes", lanes, paths=paths)
        assert filtered.returncode == 0
        assert filtered.stderr == result.stderr


@pytest.mark.parametrize("lanes", ["integration", "rest", "backend"])
def test_a_split_gate_job_refuses_a_diff_it_cannot_resolve(monkeypatch, capsys, lanes):
    monkeypatch.setattr(test_changed, "github_paths", lambda: None)
    monkeypatch.setattr(test_changed, "run", lambda *_, **__: pytest.fail("ran lanes"))

    assert test_changed.main(["--github", "--gate", "--lanes", lanes]) == 1
    assert "diff unresolvable" in capsys.readouterr().err


def test_a_tested_root_script_takes_the_bounded_gate_and_runs_its_own_tests(_cli):
    paths = ["scripts/check-worker-compose.py"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--dry-run", paths=paths).stderr
    assert "test-tooling" in plan.split()
    assert "ci-integration" not in plan


def test_an_ordinary_change_runs_the_bounded_gate_with_the_core_set(_cli):
    paths = ["backend/app/services/boards.py", "frontend/src/components/ui/button.tsx"]
    assert _cli("--mode", paths=paths).stdout.strip() == "mode=fast"

    plan = _cli("--gate", "--dry-run", paths=paths).stderr
    assert "bounded gate" in plan
    for lane in (
        "ci-backend-docstyle",
        "ci-backend-unit",
        "test-integration",
        "ci-frontend-static",
    ):
        assert lane in plan.split()


def _wide_graph(width):
    return {
        "app.core.units": set(),
        **{f"tests.test_case_{i}": {"app.core.units"} for i in range(width)},
    }


def test_a_selection_within_the_cap_runs_with_the_core_set():
    lanes, selected, _, notes = test_changed.gate_plan(
        ["backend/app/core/units.py"], _wide_graph(30), {}
    )

    assert len(selected) == 30
    assert {"ci-backend-unit", "test-integration"} <= set(lanes)
    assert notes == []


LAYOUT_SKELETON_TESTS = {
    "backend/tests/test_layout_skeleton.py",
    "backend/tests/test_layout_skeleton_non_ascii.py",
    "backend/tests/test_layout_skeleton_times.py",
    "backend/tests/test_layout_skeleton_workbook.py",
    "backend/tests/test_layout_skeleton_workbook_times.py",
}


def test_tooling_tests_do_not_push_a_scripts_diffs_product_tests_over_the_cap():
    paths = [
        "scripts/backend_import_graph.py",
        "scripts/ops/deploy.sh",
        "scripts/layout_skeleton/skeleton_times.py",
        "scripts/check_session_commits.py",
    ]
    assert len(test_changed.script_tests(paths)) > test_changed.BACKEND_SELECTION_CAP

    lanes, selected, _, notes = test_changed.gate_plan(paths, {}, {})

    assert LAYOUT_SKELETON_TESTS <= set(selected)
    assert {"test-unit", "test-tooling"} <= set(lanes)
    assert notes == []


def test_a_scripts_diff_over_the_cap_runs_every_product_unit_test(monkeypatch):
    monkeypatch.setattr(test_changed, "BACKEND_SELECTION_CAP", 2)

    lanes, selected, _, notes = test_changed.gate_plan(
        ["scripts/layout_skeleton/skeleton_times.py"], {}, {}
    )

    assert "ci-backend-unit" in lanes
    assert selected == []
    assert any("exceed the cap" in note for note in notes)


@pytest.mark.parametrize("module", ["database", "engines"])
@pytest.mark.parametrize("width", [1, 31], ids=["bounded", "over-cap"])
def test_a_database_session_change_always_runs_the_timeout_and_timezone_tests(module, width):
    graph = {
        f"app.db.{module}": set(),
        **{f"tests.test_case_{i}": {f"app.db.{module}"} for i in range(width)},
    }

    _, selected, _, notes = test_changed.gate_plan([f"backend/app/db/{module}.py"], graph, {})

    assert any("exceed the cap" in note for note in notes) == (
        width > test_changed.BACKEND_SELECTION_CAP
    )
    assert {
        "backend/tests/test_run_data_snapshot_race.py",
        "backend/tests/test_database_timezone.py",
    } <= set(selected)


def test_a_scientific_dependency_change_selects_reference_files_over_the_cap():
    graph = _wide_graph(31) | {"app.services.scientific_methods": {"app.core.units"}}

    _, selected, _, notes = test_changed.gate_plan(["backend/app/core/units.py"], graph, {})

    assert any("exceed the cap" in note for note in notes)
    assert {
        "backend/tests/test_study_effects_nist.py",
        "backend/tests/test_published_closure_arithmetic.py",
    } <= set(selected)


def test_a_board_endpoint_change_leaves_reference_files_to_the_import_graph(cached_backend_graph):
    _, selected, *_ = test_changed.gate_plan(
        ["backend/app/api/endpoints/boards.py"], cached_backend_graph(), {}
    )

    assert {
        "backend/tests/test_study_effects_nist.py",
        "backend/tests/test_published_closure_arithmetic.py",
    }.isdisjoint(selected)


WORKSPACE_ISOLATION_AND_LINEAGE_TESTS = (
    "tests/test_workspace_invariants.py",
    "tests/test_workspace_read_scoping.py",
    "tests/test_workspace_write_scoping.py",
    "tests/test_workspace_authorization.py",
)


@pytest.mark.parametrize("flags", [[], ["--gate"]], ids=["test-changed", "ci-pr"])
def test_a_change_the_selection_cannot_classify_still_runs_workspace_isolation_and_lineage(
    monkeypatch, use_cached_selection_graphs, flags
):
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append(kwargs) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO("backend/tests/conftest.py\n"))
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    assert test_changed.main(["--paths-from-stdin", *flags]) == 0

    assert set(WORKSPACE_ISOLATION_AND_LINEAGE_TESTS) <= set(calls[0]["env"]["TEST_PATHS"].split())


@pytest.mark.parametrize(
    ("path", "workers"),
    [("backend/app/core/units.py", "5"), ("frontend/src/lib/breadcrumbs.ts", "3")],
    ids=["no-frontend-lane", "frontend-lane"],
)
def test_integration_takes_the_frontend_workers_only_when_no_frontend_lane_runs(
    monkeypatch, use_cached_selection_graphs, path, workers
):
    monkeypatch.setenv("CI_INTEGRATION_WORKERS", "3")
    monkeypatch.setenv("CI_VITEST_WORKERS", "2")
    calls = []
    monkeypatch.setattr(test_changed, "run", lambda command, **kwargs: calls.append(kwargs) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(path + "\n"))
    monkeypatch.setattr(sys, "stderr", io.StringIO())

    assert test_changed.main(["--paths-from-stdin", "--gate"]) == 0

    assert calls[0]["env"]["CI_INTEGRATION_WORKERS"] == workers


def _wide_frontend_graph(width):
    return {
        "frontend/src/lib/units.ts": set(),
        **{
            f"frontend/src/lib/__tests__/case-{i}.test.ts": {"frontend/src/lib/units.ts"}
            for i in range(width)
        },
    }


def test_a_frontend_selection_within_the_cap_runs_its_tests():
    lanes, _, frontend_tests, notes = test_changed.gate_plan(
        ["frontend/src/lib/units.ts"], {}, _wide_frontend_graph(25)
    )

    assert len(frontend_tests) == 25
    assert {"ci-frontend-static", "test-frontend"} <= set(lanes)
    assert notes == []


def test_an_unbounded_frontend_selection_runs_the_whole_frontend_unit_suite():
    lanes, _, frontend_tests, notes = test_changed.gate_plan(
        ["frontend/src/lib/units.ts"], {}, _wide_frontend_graph(26)
    )

    assert frontend_tests == []
    assert {"ci-frontend-static", "ci-frontend-test"} <= set(lanes)
    assert "test-frontend" not in lanes
    assert len(notes) == 1


@pytest.mark.parametrize("path", ["frontend/package.json", "frontend/src/index.css"])
def test_an_unclassifiable_frontend_change_runs_the_whole_frontend_unit_suite(path):
    lanes, _, frontend_tests, notes = test_changed.gate_plan([path], {}, FRONTEND_GRAPH)

    assert frontend_tests == []
    assert {"ci-frontend-static", "ci-frontend-test"} <= set(lanes)
    assert "test-frontend" not in lanes
    assert notes


@pytest.mark.parametrize(
    "path",
    ["docker/frontend/Dockerfile", "docker/frontend/nginx.conf"],
)
def test_a_frontend_build_input_outside_frontend_runs_the_frontend_static_checks(path):
    lanes, _, frontend_tests, notes = test_changed.gate_plan([path], {}, {})

    assert "ci-frontend-static" in lanes
    assert frontend_tests == []
    assert notes == []


def test_an_ordinary_backend_change_runs_its_selected_tests():
    lanes, selected, *_ = test_changed.gate_plan(["backend/app/core/units.py"], GRAPH, {})

    assert "ci-frontend-static" not in lanes
    assert selected == [
        "backend/tests/test_api.py",
        "backend/tests/test_bulk.py",
        "backend/tests/test_units.py",
    ]


@pytest.mark.parametrize("path", ["backend/uv.lock", "backend/pyproject.toml"])
def test_a_backend_dependency_change_audits_dependencies_in_the_gate(path):
    assert "ci-security" in test_changed.gate_plan([path], GRAPH, FRONTEND_GRAPH)[0]


@pytest.mark.parametrize("path", ["frontend/bun.lock", "frontend/package.json"])
def test_a_frontend_dependency_change_skips_the_backend_audit(path):
    assert "ci-security" not in test_changed.gate_plan([path], GRAPH, FRONTEND_GRAPH)[0]


def test_an_ordinary_change_does_not_audit_dependencies():
    assert "ci-security" not in test_changed.gate_plan(["backend/app/core/units.py"], GRAPH, {})[0]


@pytest.mark.parametrize(
    ("other_paths", "expected", "unit_lane"),
    [
        ([], [], "test-unit"),
        (
            ["backend/tests/bulk_helper.py"],
            ["backend/tests/test_bulk_rows.py"],
            "ci-backend-unit",
        ),
    ],
)
def test_an_unknown_path_keeps_the_bounded_selection_and_says_so(other_paths, expected, unit_lane):
    lanes, selected, _, notes = test_changed.gate_plan(
        ["brand-new-toolchain.toml", *other_paths], GRAPH, {}
    )

    assert selected == expected
    assert {unit_lane, "test-tooling", "test-integration", "ci-frontend-static"} <= set(lanes)
    assert "ci-frontend-test" not in lanes
    assert any("brand-new-toolchain.toml" in note for note in notes)


def test_a_product_change_alone_skips_synthetic_data_tests(cached_backend_graph):
    graph = cached_backend_graph()
    product = "backend/app/db/corpus/loader.py"

    tests, _ = test_changed.select_backend_tests([product], graph)
    assert not any(test.startswith(test_changed.SYNTH_TESTS) for test in tests)

    tests, _ = test_changed.select_backend_tests(
        [product, "backend/scripts/synth_data/simulator.py"], graph
    )
    assert "backend/tests/test_synth_data.py" in tests

    tests, _ = test_changed.select_backend_tests(["backend/tests/test_synth_cho.py"], graph)
    assert tests == ["backend/tests/test_synth_cho.py"]


def test_proposer_change_does_not_select_product_only_synthetic_tests(cached_backend_graph):
    paths = ["backend/scripts/proposer_score.py", "backend/app/db/corpus/loader.py"]
    tests, _ = test_changed.select_backend_tests(paths, cached_backend_graph())

    assert [test for test in tests if test.startswith(test_changed.SYNTH_TESTS)] == [
        "backend/tests/test_synth_proposer.py"
    ]


@pytest.mark.parametrize(
    ("source", "test"),
    [
        ("tests/synth_layout_fixtures.py", "test_synth_layout_profiles.py"),
        ("tests/workbook_fixtures.py", "test_synth_layouts.py"),
        ("scripts/proposer_score.py", "test_synth_proposer.py"),
    ],
)
def test_proposer_inputs_keep_direct_tests_beside_the_whole_unit_suite(
    cached_backend_graph, source, test
):
    paths = [f"backend/{source}", "backend/uv.lock"]
    lanes, selected, *_ = test_changed.gate_plan(paths, cached_backend_graph(), {})

    assert {"ci-backend-unit", "test-unit"} <= set(lanes)
    assert test_changed.classify_paths(paths)[0].synth
    assert f"backend/tests/{test}" in selected
    assert "backend/tests/test_synth_data.py" not in selected


@pytest.mark.parametrize(
    ("path", "test", "hosted_unit_paths"),
    [
        ("backend/tests/synth_layout_fixtures.py", "tests/test_synth_layout_profiles.py", None),
        (
            "backend/app/services/growth_window.py",
            "tests/test_synth_analysis_scoring.py",
            "tests/test_synth_analysis_scoring.py",
        ),
    ],
    ids=["synth-job-selected", "synth-job-not-selected"],
)
def test_the_hosted_gate_leaves_synthetic_unit_tests_to_the_synth_job_that_runs_them(
    monkeypatch, use_cached_selection_graphs, path, test, hosted_unit_paths
):
    calls = {}
    monkeypatch.setattr(test_changed, "github_paths", lambda: [path])
    for lane_filter in ("all", "rest", "integration"):
        monkeypatch.setattr(
            test_changed,
            "run",
            lambda command, *, cwd, env, name=lane_filter: (
                calls.update({name: (command[2:], env)}) or 0
            ),
        )
        assert test_changed.main(["--github", "--gate", "--lanes", lane_filter]) == 0

    local_lanes, local = calls["all"]
    assert {"ci-backend-unit", "test-unit"} <= set(local_lanes)
    assert test in local["UNIT_TEST_PATHS"].split()

    lanes, hosted = calls["rest"]
    assert "ci-backend-unit" not in lanes
    assert ("test-unit" in lanes) == (hosted_unit_paths is not None)
    assert hosted["UNIT_TEST_PATHS"] == (hosted_unit_paths or "")

    lanes, integration = calls["integration"]
    assert lanes == ["test-integration"]
    assert test in integration["TEST_PATHS"].split()


def test_a_generator_change_selects_the_analysis_scoring_with_the_other_synthetic_tests(
    cached_backend_graph,
):
    tests, _ = test_changed.select_backend_tests(
        ["backend/scripts/synth_data/simulator.py"], cached_backend_graph()
    )

    assert {
        "backend/tests/test_synth_data.py",
        "backend/tests/test_synth_analysis_scoring.py",
    } <= set(tests)


@pytest.mark.parametrize(
    "component, guard",
    [
        ("metric-panel-chart", "metric-panel-option"),
        ("run-time-series-chart", "run-time-series-option"),
    ],
)
def test_focused_chart_change_executes_its_side_effect_importer(
    monkeypatch, cached_frontend_graph, use_cached_selection_graphs, component, guard
):
    source = f"frontend/src/components/charts/{component}.tsx"
    guard_test = f"src/components/charts/__tests__/{guard}.test.ts"
    selected, fail_open = test_changed.select_frontend_tests([source], cached_frontend_graph())
    assert not fail_open
    assert f"frontend/{guard_test}" in selected

    monkeypatch.setattr(sys, "stdin", io.StringIO(source + "\n"))
    calls = []
    monkeypatch.setattr(
        test_changed, "run", lambda command, **kwargs: calls.append((command, kwargs)) or 0
    )

    assert test_changed.main(["--paths-from-stdin"]) == 0
    command, options = calls[0]
    assert "ci-frontend-test" in command or (
        "test-frontend" in command and guard_test in options["env"]["FRONTEND_TEST_PATHS"].split()
    )
