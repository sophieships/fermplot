"""Evaluation coverage and exclusions for prepared table filters."""

import csv
import io
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.response_job_status import ResponseFailureCode
from app.schemas.experiment_export import ExperimentExportSource, ExperimentMatrixExport
from app.schemas.prepared_study import (
    MatrixFactorPredicate,
    MatrixResponsePredicate,
    PreparedJob,
    PreparedSelection,
    PreparedStudy,
)
from app.services.experiment_export import matrix_csv, select_frozen_matrix
from app.services.prepared_study import page_matrix, project_matrix
from app.services.scientific_methods import Outcome, ReasonCode
from tests.prepared_study_fixtures import prepared_studies as prepared_studies


def test_table_filter_reports_every_stale_candidate_before_paging(prepared_studies):
    response = prepared_studies.response("Final viability")
    rows = []
    for index in range(1, 25):
        value = 66.4 if index == 21 else 75
        run = prepared_studies.run({response.id: value}, freshness="stale")
        run.cells[0] = run.cells[0].model_copy(update={"freshness_reasons": ["run_changed"]})
        rows.append(run.model_copy(update={"name": f"B{index:02d}"}))
    selection = PreparedSelection(
        limit=5,
        value_filter=MatrixResponsePredicate(
            kind="response", response_id=response.id, operator="lt", value="70"
        ),
    )
    study = prepared_studies.study([response], rows, selection=selection)
    live = page_matrix(project_matrix(study))
    assert live.rows == [] and live.resolved_run_ids == [] and live.filtered_runs == 0
    coverage = live.model_dump(mode="json")["filter_coverage"]
    assert (coverage["evaluated_runs"], coverage["not_evaluable_runs"]) == (0, 24)
    assert [entry["run_name"] for entry in coverage["exclusions"]] == [
        f"B{index:02d}" for index in range(1, 25)
    ]
    assert all(
        entry["reason"]["freshness_reasons"] == ["run_changed"] for entry in coverage["exclusions"]
    )
    frozen = select_frozen_matrix(study, selection)
    assert frozen.model_dump(mode="json")["filter_coverage"] == coverage
    manifest = ExperimentMatrixExport(
        source=ExperimentExportSource(
            kind="current",
            experiment_id=study.experiment_id,
            record_revision=study.record_revision,
            context_revision=study.context_revision,
            completion_snapshot_id=None,
        ),
        matrix=frozen,
        completion=None,
    )
    metadata, *excluded = csv.DictReader(io.StringIO(matrix_csv(manifest).decode()))
    assert (
        metadata["filtered_runs"],
        metadata["evaluated_runs"],
        metadata["not_evaluable_runs"],
    ) == (
        "0",
        "0",
        "24",
    )
    assert len(excluded) == 24
    assert excluded[20]["row_kind"] == "filter_exclusion" and excluded[20]["run_name"] == "B21"
    assert json.loads(excluded[20]["filter_exclusion_reason"])["freshness_reasons"] == [
        "run_changed"
    ]

    b21 = study.rows[20]
    b21.cells[0] = b21.cells[0].model_copy(update={"freshness": "current", "freshness_reasons": []})
    live = page_matrix(project_matrix(study))
    assert [row.name for row in live.rows] == ["B21"]
    assert live.filtered_runs == 1
    coverage = live.model_dump(mode="json")["filter_coverage"]
    assert (coverage["evaluated_runs"], coverage["not_evaluable_runs"]) == (1, 23)
    assert "B21" not in [entry["run_name"] for entry in coverage["exclusions"]]


def test_table_factor_filter_distinguishes_missing_versions_from_failed_comparisons(
    prepared_studies,
):
    factor = uuid4()
    missing = prepared_studies.run({}, planned=False).model_copy(update={"name": "Missing dose"})
    lower = prepared_studies.run({}, levels={factor: "1"})
    higher = prepared_studies.run({}, levels={factor: "2"}).model_copy(update={"name": "High dose"})
    version = lower.unit.conditions[0].factor_version_id
    higher.unit.conditions[0] = higher.unit.conditions[0].model_copy(
        update={"factor_version_id": version}
    )
    selection = PreparedSelection(
        condition_kind="planned",
        value_filter=MatrixFactorPredicate(
            kind="factor", factor_version_id=version, operator="gt", value="1"
        ),
    )
    study = prepared_studies.study([], [missing, lower, higher], selection=selection)
    result = page_matrix(project_matrix(study))

    assert result.filtered_runs == 1
    assert [row.name for row in result.rows] == ["High dose"]
    assert result.model_dump(mode="json")["filter_coverage"] == {
        "evaluated_runs": 2,
        "not_evaluable_runs": 1,
        "exclusions": [
            {
                "run_id": str(missing.id),
                "run_name": "Missing dose",
                "reason": {"kind": "factor", "factor_version_id": str(version)},
            }
        ],
    }


def test_table_response_filter_retains_missing_input_and_unavailable_evidence(prepared_studies):
    response = prepared_studies.response()
    selection = PreparedSelection(
        value_filter=MatrixResponsePredicate(
            kind="response", response_id=response.id, operator="gt", value="10"
        )
    )
    missing = prepared_studies.run({response.id: None}).model_copy(update={"name": "Missing input"})
    unavailable = prepared_studies.run({response.id: 2}, freshness="unavailable").model_copy(
        update={"name": "Unreadable result"}
    )
    below = prepared_studies.run({response.id: 3})
    cell = missing.cells[0]
    scalar = cell.scalar.model_copy(
        update={
            "outcome": Outcome.INCOMPATIBLE,
            "reason": ReasonCode.PHASE_BINDING_MISSING,
        }
    )
    missing.cells[0] = cell.model_copy(update={"scalar": scalar})
    unavailable.cells[0] = unavailable.cells[0].model_copy(
        update={
            "freshness": "unavailable",
            "unavailable_reason": "retained_payload_unavailable",
            "scalar": None,
            "evidence": None,
        }
    )
    study = prepared_studies.study([response], [missing, unavailable, below], selection=selection)
    result = page_matrix(project_matrix(study))
    assert result.filtered_runs == 0
    coverage = result.model_dump(mode="json")["filter_coverage"]
    assert (coverage["evaluated_runs"], coverage["not_evaluable_runs"]) == (1, 2)
    reasons = {item["run_name"]: item["reason"] for item in coverage["exclusions"]}
    assert reasons["Missing input"]["outcome_reason"] == "phase_binding_missing"
    assert reasons["Unreadable result"]["unavailable_reason"] == "retained_payload_unavailable"


def test_table_filter_preserves_a_stale_result_and_its_failed_refresh_reason(prepared_studies):
    response = prepared_studies.response()
    run = prepared_studies.run({response.id: 4}, freshness="stale")
    run.cells[0] = run.cells[0].model_copy(
        update={
            "freshness_reasons": ["run_changed"],
            "latest_job": PreparedJob(
                id=uuid4(),
                spec_version_id=response.spec_version_id,
                state="failed",
                failure_code=ResponseFailureCode.STORAGE_REFUSED,
                control_revision="2",
                created_at=datetime(2026, 9, 5, tzinfo=UTC),
            ),
        }
    )
    selection = PreparedSelection(
        value_filter=MatrixResponsePredicate(
            kind="response", response_id=response.id, operator="gt", value="1"
        )
    )
    study = prepared_studies.study([response], [run], selection=selection)
    result = page_matrix(project_matrix(study))
    reason = result.model_dump(mode="json")["filter_coverage"]["exclusions"][0]["reason"]
    assert reason["freshness_reasons"] == ["run_changed"]
    assert reason["failure_code"] == "storage_refused"


def test_unfiltered_live_and_frozen_projections_clear_inherited_filter_coverage(prepared_studies):
    response = prepared_studies.response()
    run = prepared_studies.run({response.id: 4}, freshness="stale")
    selection = PreparedSelection(
        value_filter=MatrixResponsePredicate(
            kind="response", response_id=response.id, operator="gt", value="1"
        )
    )
    study = prepared_studies.study([response], [run], selection=selection)
    coverage = project_matrix(study).filter_coverage
    assert coverage is not None and coverage.not_evaluable_runs == 1

    unfiltered = PreparedSelection()
    inherited = study.model_copy(update={"filter_coverage": coverage})
    live = project_matrix(inherited.model_copy(update={"selection": unfiltered}))
    frozen = select_frozen_matrix(inherited, unfiltered)
    for result in (live, frozen):
        assert [row.id for row in result.rows] == [run.id]
        assert result.model_dump(mode="json").get("filter_coverage") is None
    assert inherited.filter_coverage == coverage


def test_prepared_matrix_refuses_a_count_that_disagrees_with_its_exclusions(prepared_studies):
    study = prepared_studies.study([], [])
    old_payload = study.model_dump_json()
    assert PreparedStudy.model_validate_json(old_payload).model_dump_json() == old_payload
    payload = json.loads(old_payload)
    payload["filter_coverage"] = {"evaluated_runs": 0, "not_evaluable_runs": 1, "exclusions": []}

    with pytest.raises(ValidationError, match="Not-evaluable run count must match the exclusions"):
        PreparedStudy.model_validate_json(json.dumps(payload))
