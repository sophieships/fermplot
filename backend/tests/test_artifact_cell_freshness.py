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
    complete_materialization,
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
    )
    complete_materialization(study, refreshed)


def _bump_evaluator(monkeypatch):
    monkeypatch.setattr(
        scientific_methods,
        "IMPLEMENTATION_DIGEST",
        scientific_methods.version_digest("evaluator", scientific_methods.EVALUATOR_VERSION + 1),
    )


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


def _payload(study, artifact_id):
    return _detail(study, artifact_id)["head_materialization"]["payload"]


def _shown_runs(study, artifact_id):
    return [row["id"] for row in _payload(study, artifact_id)["matrix"]["rows"]]


def test_a_method_release_stales_every_kind_and_a_rebuild_still_shows_stale_cells(
    artifact_study, tmp_path, monkeypatch
):
    study = artifact_study
    kpi_id = _created_artifact(study, _kpi_spec(study))
    table_id = _created_artifact(study, _table_spec(study))
    filtered_id = _created_artifact(study, _filtered_table(study, **_at_least(study, "1")))
    assert {cell["freshness"] for cell in _matrix_cells(study).values()} == {"current"}
    assert _freshness(study, kpi_id)["data_state"] == "fresh"
    assert len(_shown_runs(study, filtered_id)) == 2

    _bump_evaluator(monkeypatch)

    for cell in _matrix_cells(study).values():
        assert (cell["freshness"], cell["freshness_reasons"]) == ("stale", ["method_changed"])
    freshness = _freshness(study, kpi_id)
    assert (freshness["data_state"], freshness["reasons"]) == ("stale", ["method_changed"])

    _refresh(study, table_id)
    _refresh(study, filtered_id)

    rows = _payload(study, table_id)["matrix"]["rows"]
    assert {row["cells"][0]["freshness"] for row in rows} == {"stale"}
    assert _shown_runs(study, filtered_id) == []
    for artifact_id in (table_id, filtered_id):
        freshness = _freshness(study, artifact_id)
        assert (freshness["data_state"], freshness["reasons"]) == ("stale", ["method_changed"])

    compute_responses(study, tmp_path, study.run_ids)

    freshness = _freshness(study, filtered_id)
    assert freshness["data_state"] == "stale"
    assert "result_changed" in freshness["reasons"]


def test_a_first_result_for_an_empty_cell_stales_every_view_of_it_until_rebuilt(
    series_study, tmp_path
):
    study = author_response(series_study, tmp_path)
    computed, empty = study.run_ids
    compute_responses(study, tmp_path, [computed])
    table_id = _created_artifact(study, _table_spec(study))
    kpi_id = _created_artifact(study, _kpi_spec(study, statistic="eligible_count"))
    filtered_id = _created_artifact(study, _filtered_table(study, **_at_least(study, "5")))
    page = {"sort_response_id": str(study.response_id), "direction": "desc", "limit": 1}
    paged_id = _created_artifact(study, _filtered_table(study, **page))
    artifact_ids = (table_id, kpi_id, filtered_id, paged_id)

    assert _matrix_cells(study)[str(empty)]["freshness"] == "uncomputed"
    assert _payload(study, kpi_id)["value"] == 1
    assert _shown_runs(study, paged_id) == [str(computed)]
    matrix = _payload(study, filtered_id)["matrix"]
    coverage = matrix["filter_coverage"]
    assert matrix["rows"] == [] and matrix["filtered_runs"] == 0
    assert (coverage["evaluated_runs"], coverage["not_evaluable_runs"]) == (1, 1)
    assert [entry["run_id"] for entry in coverage["exclusions"]] == [str(empty)]
    assert coverage["exclusions"][0]["reason"]["freshness"] == "uncomputed"
    for artifact_id in artifact_ids:
        assert _freshness(study, artifact_id)["data_state"] == "fresh"

    compute_responses(study, tmp_path, [empty])

    for artifact_id in artifact_ids:
        freshness = _freshness(study, artifact_id)
        assert (freshness["data_state"], freshness["reasons"]) == ("stale", ["result_changed"])
        _refresh(study, artifact_id)
        assert _freshness(study, artifact_id)["data_state"] == "fresh"

    value = _matrix_cells(study)[str(empty)]["scalar"]["value"]
    shown = {row["id"]: row["cells"][0] for row in _payload(study, table_id)["matrix"]["rows"]}
    assert value is not None and shown[str(empty)]["scalar"]["value"] == value
    assert _payload(study, kpi_id)["value"] == 2
    assert _shown_runs(study, filtered_id) == _shown_runs(study, paged_id) == [str(empty)]
