"""A table or KPI artifact is as fresh as the response cells it shows."""

from uuid import uuid4

import pytest

from app.services import scientific_methods
from tests.artifact_fixtures import (
    _created_artifact,
    _detail,
    _kpi_spec,
    _table_query,
    _table_spec,
    author_response,
    compute_responses,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = pytest.mark.integration


def _matrix_cells(study):
    matrix = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    return {row["id"]: row["cells"][0] for row in matrix.json()["rows"]}


def _freshness(study, artifact_id):
    return _detail(study, artifact_id)["artifact"]["freshness"]


def _refresh(study, artifact_id):
    refreshed = study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text


def _bump_evaluator(monkeypatch):
    monkeypatch.setattr(
        scientific_methods,
        "IMPLEMENTATION_DIGEST",
        scientific_methods.version_digest("evaluator", scientific_methods.EVALUATOR_VERSION + 1),
    )


def test_a_kpi_is_stale_exactly_when_its_matrix_cells_are(artifact_study, monkeypatch):
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    assert {cell["freshness"] for cell in _matrix_cells(artifact_study).values()} == {"current"}
    assert _freshness(artifact_study, kpi_id)["data_state"] == "fresh"

    _bump_evaluator(monkeypatch)

    for cell in _matrix_cells(artifact_study).values():
        assert cell["freshness"] == "stale"
        assert cell["freshness_reasons"] == ["method_changed"]
    freshness = _freshness(artifact_study, kpi_id)
    assert freshness["data_state"] == "stale"
    assert freshness["reasons"] == ["method_changed"]


def test_a_stale_cell_does_not_block_a_rebuild_that_shows_it_as_stale(artifact_study, monkeypatch):
    table_id = _created_artifact(artifact_study, _table_spec(artifact_study))
    _bump_evaluator(monkeypatch)

    _refresh(artifact_study, table_id)

    detail = _detail(artifact_study, table_id)
    cells = [row["cells"][0] for row in detail["head_materialization"]["payload"]["matrix"]["rows"]]
    assert {cell["freshness"] for cell in cells} == {"stale"}
    assert detail["artifact"]["freshness"]["reasons"] == ["method_changed"]


def test_a_first_result_for_an_empty_cell_makes_the_table_stale_until_it_is_rebuilt(
    series_study, tmp_path
):
    study = author_response(series_study, tmp_path)
    computed, empty = study.run_ids
    compute_responses(study, tmp_path, [computed])
    table_id = _created_artifact(study, _table_spec(study))
    before = _detail(study, table_id)
    assert before["artifact"]["freshness"]["data_state"] == "fresh"
    assert _matrix_cells(study)[str(empty)]["freshness"] == "uncomputed"

    compute_responses(study, tmp_path, [empty])

    freshness = _freshness(study, table_id)
    assert freshness["data_state"] == "stale"
    assert freshness["reasons"] == ["result_changed"]

    _refresh(study, table_id)

    after = _detail(study, table_id)
    assert after["head_materialization"]["id"] != before["head_materialization"]["id"]
    assert after["artifact"]["freshness"]["data_state"] == "fresh"
    shown = {
        row["id"]: row["cells"][0]
        for row in after["head_materialization"]["payload"]["matrix"]["rows"]
    }
    value = _matrix_cells(study)[str(empty)]["scalar"]["value"]
    assert value is not None
    assert shown[str(empty)]["scalar"]["value"] == value


def test_a_kpi_over_an_empty_cell_is_stale_once_that_cell_has_a_result(series_study, tmp_path):
    study = author_response(series_study, tmp_path)
    computed, empty = study.run_ids
    compute_responses(study, tmp_path, [computed])
    kpi_id = _created_artifact(study, _kpi_spec(study, statistic="eligible_count"))
    before = _detail(study, kpi_id)
    assert before["head_materialization"]["payload"]["value"] == 1
    assert before["artifact"]["freshness"]["data_state"] == "fresh"

    compute_responses(study, tmp_path, [empty])

    assert _freshness(study, kpi_id)["reasons"] == ["result_changed"]
    _refresh(study, kpi_id)
    after = _detail(study, kpi_id)
    assert after["head_materialization"]["payload"]["value"] == 2
    assert after["artifact"]["freshness"]["data_state"] == "fresh"


def _filtered_table(study, **controls):
    return {
        "kind": "response_table:v1",
        "title": "Response table",
        "query": _table_query(study, **controls),
    }


def _at_least(study, threshold):
    return {
        "value_filter": {
            "kind": "response",
            "response_id": str(study.response_id),
            "operator": "gte",
            "value": threshold,
        }
    }


def _shown_runs(study, artifact_id):
    payload = _detail(study, artifact_id)["head_materialization"]["payload"]
    return [row["id"] for row in payload["matrix"]["rows"]]


def test_a_first_result_that_passes_the_filter_makes_the_filtered_table_stale(
    series_study, tmp_path
):
    study = author_response(series_study, tmp_path)
    below, empty = study.run_ids
    compute_responses(study, tmp_path, [below])
    table_id = _created_artifact(study, _filtered_table(study, **_at_least(study, "5")))
    matrix = _detail(study, table_id)["head_materialization"]["payload"]["matrix"]
    assert matrix["rows"] == []
    coverage = matrix["filter_coverage"]
    assert (
        matrix["filtered_runs"],
        coverage["evaluated_runs"],
        coverage["not_evaluable_runs"],
    ) == (
        0,
        1,
        1,
    )
    assert [entry["run_id"] for entry in coverage["exclusions"]] == [str(empty)]
    assert coverage["exclusions"][0]["reason"]["freshness"] == "uncomputed"
    assert _freshness(study, table_id)["data_state"] == "fresh"

    compute_responses(study, tmp_path, [empty])

    freshness = _freshness(study, table_id)
    assert freshness["data_state"] == "stale"
    assert freshness["reasons"] == ["result_changed"]
    _refresh(study, table_id)
    assert _shown_runs(study, table_id) == [str(empty)]
    assert _freshness(study, table_id)["data_state"] == "fresh"


def test_a_filtered_table_rebuilt_over_stale_cells_is_stale_before_and_after_the_recompute(
    artifact_study, tmp_path, monkeypatch
):
    table_id = _created_artifact(
        artifact_study, _filtered_table(artifact_study, **_at_least(artifact_study, "1"))
    )
    assert len(_shown_runs(artifact_study, table_id)) == 2
    _bump_evaluator(monkeypatch)

    _refresh(artifact_study, table_id)

    assert _shown_runs(artifact_study, table_id) == []
    freshness = _freshness(artifact_study, table_id)
    assert freshness["data_state"] == "stale"
    assert freshness["reasons"] == ["method_changed"]

    compute_responses(artifact_study, tmp_path, artifact_study.run_ids)

    freshness = _freshness(artifact_study, table_id)
    assert freshness["data_state"] == "stale"
    assert "result_changed" in freshness["reasons"]


def test_a_first_result_that_sorts_onto_the_page_makes_the_paged_table_stale(
    series_study, tmp_path
):
    study = author_response(series_study, tmp_path)
    lower, empty = study.run_ids
    compute_responses(study, tmp_path, [lower])
    page = {"sort_response_id": str(study.response_id), "direction": "desc", "limit": 1}
    table_id = _created_artifact(study, _filtered_table(study, **page))
    assert _shown_runs(study, table_id) == [str(lower)]
    assert _freshness(study, table_id)["data_state"] == "fresh"

    compute_responses(study, tmp_path, [empty])

    assert _freshness(study, table_id)["reasons"] == ["result_changed"]
    _refresh(study, table_id)
    assert _shown_runs(study, table_id) == [str(empty)]
