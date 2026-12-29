"""Pure contracts of response authoring, admission, plan coverage and process identity."""

import json
import threading
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.response_objective import ResponseObjective
from app.schemas.experiment_responses import RecomputeRequest, ResponseUpsert
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.experiment_responses import canonical_spec_digest
from app.services.pilot_catalogue_plans import plan_admission_refusal
from app.services.response_jobs import job_request_hash
from app.services.scientific_admission import AdmissionRefused, assert_queue_capacity
from app.workers.job_queue import JobClaim, JobRefused
from app.workers.response_control import RESPONSE_KIND
from app.workers.response_publication import ResponseGuard
from tests.study_design_fixtures import design as design

METRIC = uuid4()
UNIT = uuid4()
SPEC = {
    "input": {"metric_id": str(METRIC), "source_kind": "measurements"},
    "calculation": {"method": "max:v1"},
    "output": {"unit_id": str(UNIT)},
}


def test_operator_plan_file_is_bounded_before_json_validation(tmp_path, monkeypatch):
    from app.db import pilot_catalogue

    monkeypatch.setattr(pilot_catalogue, "MAX_CATALOGUE_BYTES", 8)
    path = tmp_path / "plan.json"
    path.write_bytes(b" " * 9)
    with pytest.raises(ValueError, match="pilot plan exceeds 8 bytes"):
        pilot_catalogue._read_plan(path)


def test_new_responses_need_label_position_and_spec_and_cannot_null_required_fields():
    complete = ResponseUpsert(label="Titer", position=1, spec=SPEC)
    assert complete.spec.selection.quality == ("good",)
    with pytest.raises(ValidationError, match="require label, position and spec"):
        ResponseUpsert(label="Titer", position=1)
    with pytest.raises(ValidationError):
        ResponseUpsert(id=uuid4(), spec=None)
    with pytest.raises(ValidationError):
        ResponseUpsert(id=uuid4(), unknown="field")


@pytest.mark.parametrize(
    "value,message",
    [
        ("NaN", "must be decimal strings"),
        ("Infinity", "must be decimal strings"),
        ("1e40", "38 digits"),
        ("1." + "0" * 19, "18 fractional"),
    ],
)
def test_objective_values_are_finite_bounded_decimal_strings(value, message):
    with pytest.raises(ValidationError, match=message):
        ResponseUpsert(id=uuid4(), target_value=value)
    assert ResponseUpsert(id=uuid4(), target_value="7.20").target_value == "7.20"


def test_recompute_selection_is_unique_and_bounded():
    run = uuid4()
    version = uuid4()
    with pytest.raises(ValidationError, match="run_ids must be unique"):
        RecomputeRequest(run_ids=[run, run], spec_version_ids=[version])
    with pytest.raises(ValidationError, match="at most 12 items"):
        RecomputeRequest(run_ids=[run], spec_version_ids=[uuid4() for _ in range(13)])
    with pytest.raises(ValidationError, match="at most 512 items"):
        RecomputeRequest(run_ids=[uuid4() for _ in range(513)], spec_version_ids=[version])
    largest = RecomputeRequest(
        run_ids=[uuid4() for _ in range(512)], spec_version_ids=[uuid4() for _ in range(12)]
    )
    assert len(largest.run_ids) * len(largest.spec_version_ids) == 6144


def test_spec_digest_is_canonical_and_request_hash_pins_plan_and_implementation():
    first = canonical_spec_digest({"b": 1, "a": {"y": 2, "x": 3}})
    assert first == canonical_spec_digest({"a": {"x": 3, "y": 2}, "b": 1})
    assert first == "96b6ecf59e64f1f6373dbf140a3601e112106bb8ac6ef0c5ca1950b57d5c5d70"
    base = dict(
        run_id=uuid4(),
        spec_version_id=uuid4(),
        spec_digest="a" * 64,
        method="max:v1",
        implementation_digest="b" * 64,
        plan_digest="c" * 64,
    )
    assert job_request_hash(**base) == job_request_hash(**base)
    assert job_request_hash(**{**base, "plan_digest": "d" * 64}) != job_request_hash(**base)


def test_plan_coverage_requires_the_metric_and_the_exact_output_identity():
    source = uuid4()
    plan = {
        "metrics": [
            {
                "metric_id": str(METRIC),
                "canonical_unit_id": str(UNIT),
                "absent_unit": "adopt_canonical",
                "source_unit_ids": [str(source)],
            },
        ]
    }

    def refusal(*, metric_id, output_unit_id, output_dimensionless):
        from app.schemas.scientific_specs import ScientificSpecV1

        return plan_admission_refusal(
            plan,
            spec=ScientificSpecV1.model_validate(
                {
                    "input": {"metric_id": metric_id, "source_kind": "measurements"},
                    "calculation": {"method": "max:v1"},
                    "output": {"unit_id": output_unit_id, "dimensionless": output_dimensionless},
                }
            ),
        )

    assert refusal(metric_id=METRIC, output_unit_id=UNIT, output_dimensionless=False) is None
    assert refusal(metric_id=METRIC, output_unit_id=source, output_dimensionless=False) is None
    assert refusal(metric_id=METRIC, output_unit_id=uuid4(), output_dimensionless=False) == (
        "output_conversion_not_approved"
    )
    assert refusal(metric_id=METRIC, output_unit_id=None, output_dimensionless=True) == (
        "output_conversion_not_approved"
    )
    assert refusal(metric_id=uuid4(), output_unit_id=UNIT, output_dimensionless=False) == (
        "metric_not_approved"
    )


def test_pair_limit_refuses_before_any_database_count():
    with pytest.raises(AdmissionRefused) as caught:
        assert_queue_capacity(None, uuid4(), 6145)
    assert caught.value.detail == {
        "code": "selection_too_large",
        "requested": 6145,
        "limit": 6144,
    }


def _claimed() -> JobClaim:
    now = datetime.now(timezone.utc)
    return JobClaim(
        job_id=uuid4(),
        workspace_id=uuid4(),
        kind=RESPONSE_KIND.name,
        token=uuid4(),
        attempt=1,
        claimed_at=now,
        sql_deadline_at=now + timedelta(seconds=300),
        wall_deadline_at=now + timedelta(seconds=600),
        lease_seconds=120,
        payload={},
    )


def _guard(stop: threading.Event, seconds_left: float) -> ResponseGuard:
    return ResponseGuard(
        None, _claimed(), None, stop=stop, wall_deadline_monotonic=monotonic() + seconds_left
    )


def test_guard_refuses_after_stop_or_wall_deadline_without_touching_the_database():
    stop = threading.Event()
    guard = _guard(stop, 60)
    guard.check_active()
    stop.set()
    with pytest.raises(JobRefused) as stopped:
        guard.check_active()
    assert stopped.value.code == "worker_stopped"
    with pytest.raises(JobRefused) as expired:
        _guard(threading.Event(), -1).check_active()
    assert expired.value.code == "deadline_exceeded"


def test_response_read_retains_the_actual_typed_spec_objective_and_job_state():
    from app.api.experiment_response_payloads import response_read
    from app.main import app
    from app.models.domain import ExperimentResponseDefinition, ExperimentResponseSpecVersion

    spec = ScientificSpecV1.model_validate_json(json.dumps(SPEC))
    stored = spec.model_dump(mode="json")
    response = response_read(
        ExperimentResponseDefinition(
            id=uuid4(),
            label="Titer",
            position=1,
            objective="maximize",
            is_primary=True,
            analysis_scale="raw",
        ),
        ExperimentResponseSpecVersion(
            id=uuid4(),
            version=1,
            spec=stored,
            spec_digest="a" * 64,
            method="max:v1",
            metric_id=METRIC,
            output_unit_id=UNIT,
            output_dimensionless=False,
            created_at=datetime.now(timezone.utc),
        ),
    )
    assert response.active_spec.spec == spec
    assert response.model_dump(mode="json")["active_spec"]["spec"] == stored
    app.openapi_schema = None
    schemas = app.openapi()["components"]["schemas"]
    assert schemas["SpecVersionV1Read"]["properties"]["spec"]["$ref"] == (
        "#/components/schemas/ScientificSpecV1-Output"
    )
    assert schemas["ResponseDefinitionRead"]["properties"]["objective"]["$ref"].endswith(
        "ResponseObjective"
    )
    assert schemas["ResponseJobRead"]["properties"]["state"]["$ref"].endswith("ResponseJobState")


def _prepared_fixture():
    from app.models.domain import ExperimentResponseResult
    from app.schemas.prepared_study import PreparedResponse, PreparedSpec
    from app.schemas.scientific_specs import ScientificSpecV1
    from app.services.prepared_cells import RetainedProjection
    from app.services.response_input_digests import ResponseInputDigests
    from app.services.retained_execution import RESOLVER_IMPLEMENTATION_DIGEST
    from app.services.scientific_methods import IMPLEMENTATION_DIGEST

    response_id, version_id, run_id, plan_id = (uuid4() for _ in range(4))
    spec = PreparedSpec(
        id=version_id,
        response_id=response_id,
        version=1,
        spec_digest="a" * 64,
        spec=ScientificSpecV1.model_validate(SPEC),
    )
    response = PreparedResponse(
        id=response_id,
        label="Yield",
        position=1,
        objective=ResponseObjective.MAXIMIZE,
        target_value=None,
        range_low=None,
        range_high=None,
        is_primary=True,
        spec_version_id=version_id,
    )
    pointer = ExperimentResponseResult(
        id=uuid4(),
        workspace_id=uuid4(),
        experiment_id=uuid4(),
        response_id=response_id,
        run_id=run_id,
        spec_version_id=version_id,
        spec_version=1,
        analysis_run_id=uuid4(),
        analysis_result_id=uuid4(),
        input_manifest_id=uuid4(),
        method="max:v1",
        implementation_digest=IMPLEMENTATION_DIGEST,
        run_data_revision=7,
        catalogue_epoch=3,
        plan_registration_id=plan_id,
        plan_digest="b" * 64,
    )
    stored = RetainedProjection(
        pointer=pointer,
        scalar={
            "run_id": str(run_id),
            "method": "max:v1",
            "outcome": "value",
            "value": 13.5,
            "accounting": {
                "quality_excluded": 2,
                "missing_value": 1,
                "untimed": 0,
                "outside_window": 0,
                "non_finite": 0,
                "included": 4,
            },
            "reason": None,
            "origin_ids": ["origin-4"],
            "evaluator_version": 1,
            "implementation_digest": IMPLEMENTATION_DIGEST,
        },
        evidence={
            "output": {"unit_id": str(UNIT), "dimensionless": False},
            "output_unit": {
                "id": str(UNIT),
                "symbol": "frozen g/L",
                "base_unit_id": None,
                "factor_numerator": 1,
                "factor_denominator": 1,
                "offset_numerator": None,
                "offset_denominator": None,
            },
            "metric_id": str(METRIC),
            "metric_name": "Frozen titer",
            "acquisition": {
                "id": str(uuid4()),
                "source_kind": "timeseries",
                "instrument_label": "Recorded probe",
                "channel_label": "A",
                "technical_replicate_label": "Technical 1",
            },
            "window": {"kind": "all"},
            "selected_count": 8,
            "resolver_exclusions": {"observation_withheld": 1},
        },
        manifest_run_id=str(run_id),
        manifest_revision="7",
        manifest_epoch="3",
        manifest_plan="b" * 64,
        manifest_resolver=RESOLVER_IMPLEMENTATION_DIGEST,
        input_digests=ResponseInputDigests("d" * 64, "e" * 64),
    )
    return response, spec, stored


def test_resolver_change_stales_retained_science_without_changing_its_outcome():
    from dataclasses import replace

    from app.services.prepared_cells import prepared_cell

    response, spec, stored = _prepared_fixture()
    stale = prepared_cell(
        response,
        spec,
        spec,
        7,
        stored.input_digests,
        replace(stored, manifest_resolver="0" * 64),
        None,
    )
    assert stale.freshness == "stale"
    assert stale.freshness_reasons == ["resolver_changed"]
    assert stale.scalar.value == 13.5


def test_response_dependency_identity_covers_every_numerical_generation():
    from app.services.response_dependencies import current_response_dependencies

    response, spec, stored = _prepared_fixture()
    dependencies = current_response_dependencies(
        workspace_id=stored.pointer.workspace_id,
        experiment_id=stored.pointer.experiment_id,
        run_id=stored.pointer.run_id,
        response_id=response.id,
        spec_version_id=spec.id,
        spec_digest=spec.spec_digest,
        method=spec.spec.calculation.method,
        run_data_revision=7,
        catalogue_epoch=3,
        plan_registration_id=stored.pointer.plan_registration_id,
        plan_digest=stored.pointer.plan_digest,
    )
    for field, value in {
        "run_data_revision": "8",
        "catalogue_epoch": "4",
        "spec_version_id": uuid4(),
        "spec_digest": "0" * 64,
        "method": "min:v1",
        "plan_registration_id": uuid4(),
        "plan_digest": "0" * 64,
        "evaluator_implementation_digest": "0" * 64,
        "resolver_implementation_digest": "0" * 64,
    }.items():
        assert dependencies.model_copy(update={field: value}).digest != dependencies.digest


@pytest.mark.parametrize(
    "job_state,outcome,reason",
    [
        ("running", "value", None),
        ("running", "missing", "no_eligible_observations"),
        ("running", "incompatible", "output_unit_incompatible"),
        ("running", "ambiguous", "acquisition_ambiguous"),
        ("failed", "value", None),
    ],
)
def test_prepared_outcomes_and_refresh_jobs_are_independent(job_state, outcome, reason):
    from dataclasses import replace

    from app.core.response_job_status import ResponseFailureCode
    from app.schemas.prepared_study import PreparedJob
    from app.services.prepared_cells import prepared_cell
    from app.services.prepared_matrix_values import current_value

    response, spec, stored = _prepared_fixture()
    stored = replace(
        stored,
        scalar={
            **stored.scalar,
            "outcome": outcome,
            "value": 13.5 if outcome == "value" else None,
            "reason": reason,
        },
    )
    failure = ResponseFailureCode.LEASE_EXPIRED if job_state == "failed" else None
    job = PreparedJob(
        id=uuid4(),
        spec_version_id=spec.id,
        state=job_state,
        failure_code=failure,
        control_revision="9007199254740993",
        created_at=datetime.now(timezone.utc),
    )
    args = (response, spec, spec, 7, stored.input_digests, stored, job)
    current = prepared_cell(*args)
    assert current.freshness == "current"
    assert current.scalar.outcome == outcome
    assert current.latest_job == job
    assert current_value(current) == (13.5 if outcome == "value" else None)
    changed_digests = replace(stored.input_digests, catalogue="0" * 64, approval=None)
    stale = prepared_cell(response, spec, spec, 8, changed_digests, stored, job)
    assert stale.freshness == "stale"
    assert stale.freshness_reasons == ["run_changed", "catalogue_changed", "plan_changed"]
    assert stale.scalar == current.scalar and stale.latest_job == job
    assert current_value(stale) is None
    assert stale.evidence.output_unit.symbol == "frozen g/L"
    assert stale.evidence.acquisition.instrument_label == "Recorded probe"


def test_prepared_context_edits_preserve_execution_but_spec_and_implementation_stale_it():
    from app.services.prepared_cells import prepared_cell

    response, spec, stored = _prepared_fixture()
    changed = response.model_copy(
        update={"label": "Renamed", "objective": ResponseObjective.MINIMIZE}
    )
    current = prepared_cell(changed, spec, spec, 7, stored.input_digests, stored, None)
    assert current.freshness == "current"
    assert current.analysis_run_id == stored.pointer.analysis_run_id
    new_spec = spec.model_copy(update={"id": uuid4(), "version": 2})
    stored.pointer.implementation_digest = "c" * 64
    stored.scalar["implementation_digest"] = "c" * 64
    stale = prepared_cell(changed, new_spec, spec, 7, stored.input_digests, stored, None)
    assert stale.freshness == "stale"
    assert stale.freshness_reasons == ["spec_changed", "method_changed"]
    assert stale.spec_version_id == spec.id


@pytest.mark.parametrize(
    "change",
    [
        {"value": float("nan")},
        {"value": True},
        {"run_id": str(uuid4())},
        {"outcome": "missing", "value": 13.5, "reason": "no_eligible_observations"},
        {"unexpected": "payload"},
        {"accounting": {"included": -1}},
    ],
)
def test_unusable_prepared_payload_is_unavailable_without_inventing_missing_science(change):
    from dataclasses import replace

    from app.services.prepared_cells import prepared_cell

    response, spec, stored = _prepared_fixture()
    broken = replace(stored, scalar={**stored.scalar, **change})
    cell = prepared_cell(response, spec, spec, 7, stored.input_digests, broken, None)
    assert cell.freshness == "unavailable"
    assert cell.scalar is None and cell.unavailable_reason == "retained_payload_unavailable"
    assert cell.analysis_result_id == stored.pointer.analysis_result_id
    empty = prepared_cell(response, spec, None, 7, None, None, None)
    assert empty.freshness == "uncomputed" and empty.analysis_result_id is None


def test_prepared_current_value_order_nulls_last_uuid_ties_and_explicit_selection():
    from uuid import UUID

    from app.schemas.prepared_study import PreparedRun, PreparedSelection
    from app.services.prepared_cells import prepared_cell
    from app.services.prepared_matrix_values import order_runs

    response, spec, stored = _prepared_fixture()
    current = prepared_cell(response, spec, spec, 7, stored.input_digests, stored, None)
    rows = [
        PreparedRun(
            id=UUID(int=index),
            name=str(index),
            data_revision="7",
            archived=False,
            membership="home",
            reference_label=None,
            reference_removed_at=None,
            unit=None,
            cells=[current if index != 1 else current.model_copy(update={"freshness": "stale"})],
        )
        for index in (3, 1, 2)
    ]
    for direction in ("asc", "desc"):
        ordered = order_runs(
            rows, PreparedSelection(sort_response_id=response.id, direction=direction)
        )
        assert [row.id.int for row in ordered] == [2, 3, 1]
    assert order_runs(rows, PreparedSelection(run_ids=[row.id for row in rows])) == rows


def test_prepared_selections_and_revision_wire_types_are_closed_and_bounded():
    from app.schemas.prepared_study import PreparedRun, PreparedSelection

    assert PreparedSelection().limit == 50
    assert PreparedSelection(limit=200, response_ids=[uuid4() for _ in range(12)])
    for payload in (
        {"limit": 201},
        {"limit": True},
        {"unknown": 1},
        {"response_ids": [uuid4() for _ in range(13)]},
        {"run_ids": [uuid4()] * 2},
        {"reference_run_ids": [uuid4() for _ in range(13)]},
    ):
        with pytest.raises(ValidationError):
            PreparedSelection(**payload)
    with pytest.raises(ValidationError):
        PreparedRun(
            id=uuid4(),
            name="Run",
            data_revision=9007199254740993,
            archived=False,
            membership="home",
            reference_label=None,
            reference_removed_at=None,
            unit=None,
            cells=[],
        )


def test_discovery_selection_is_closed_bounded_and_preserves_explicit_order():
    from app.schemas.response_input_discovery import DiscoverySelection

    identities = [uuid4(), uuid4()]
    assert DiscoverySelection(ids=identities).ids == identities
    assert DiscoverySelection().limit == 50
    assert DiscoverySelection(limit=200).limit == 200
    for payload in (
        {"ids": []},
        {"ids": identities, "offset": 1},
        {"ids": [identities[0]] * 2},
        {"ids": [uuid4() for _ in range(201)]},
        {"limit": True},
        {"limit": 201},
        {"unexpected": "input"},
    ):
        with pytest.raises(ValidationError):
            DiscoverySelection(**payload)


def test_discovery_models_preserve_recorded_absence_without_eligibility_inference():
    from app.schemas.response_input_discovery import (
        ResponseAcquisition,
        ResponseEvent,
        ResponsePhase,
    )

    acquisition = ResponseAcquisition(
        id=uuid4(),
        run_id=uuid4(),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
        instrument_label=None,
        channel_label="Original channel",
        technical_replicate_label=None,
    )
    assert acquisition.model_dump()["native_origin"] == {
        "schema_version": 1,
        "kind": "absolute_utc",
    }
    with pytest.raises(ValidationError):
        ResponseAcquisition(**{**acquisition.model_dump(), "eligible": True})
    event = ResponseEvent(
        id=uuid4(),
        event_type="feed",
        event_kind="unassigned",
        event_ts_utc=None,
        time_source="manual",
    )
    phase = ResponsePhase(
        id=uuid4(),
        phase_type="feed",
        start_event_id=event.id,
        end_event_id=None,
        start_ts_utc=None,
        end_ts_utc=None,
        start_time_hours=None,
        end_time_hours=None,
    )
    assert phase.start_event_id == event.id and phase.start_time_hours is None
    assert phase.end_ts_utc is None and event.event_ts_utc is None
    with pytest.raises(ValidationError):
        ResponsePhase(**{**phase.model_dump(), "start_time_hours": float("inf")})


def _summary_fixture():
    from app.schemas.prepared_study import (
        PreparedRun,
        PreparedSelection,
        PreparedStudy,
        PreparedTotals,
        PreparedUnit,
    )
    from app.services.prepared_cells import prepared_cell

    response, spec, stored = _prepared_fixture()
    cell = prepared_cell(
        response,
        spec,
        spec,
        7,
        stored.input_digests,
        stored,
        None,
    )

    def row(value, role="treatment", block="A", **changes):
        run_id = uuid4()
        unit = PreparedUnit(
            id=uuid4(),
            label=None,
            position=1,
            sample_role=role,
            design_role="factorial",
            block_label=block,
            replicate_group="declared group",
            replicate_kind="grouped",
            placement=None,
        )
        run_cell = cell.model_copy(
            update={
                "analysis_run_id": uuid4(),
                "analysis_result_id": uuid4(),
                "input_manifest_id": uuid4(),
                "scalar": cell.scalar.model_copy(update={"run_id": run_id, "value": value}),
            }
        )
        return PreparedRun(
            id=run_id,
            name=f"Run {value}",
            data_revision="7",
            archived=False,
            membership="home",
            reference_label=None,
            reference_removed_at=None,
            unit=unit,
            cells=[run_cell],
        ).model_copy(update=changes)

    rows = [
        row(2.0, "control"),
        row(4.0),
        row(6.0),
        row(100.0, "control", "B"),
        row(200.0, "treatment", "B"),
        row(10.0, block=None),
    ]

    def study(selected=rows, definition=response, **changes):
        return PreparedStudy(
            experiment_id=uuid4(),
            experiment_name="Block trial",
            record_revision="9",
            context_revision="8",
            catalogue_epoch="3",
            active_plan_id=stored.pointer.plan_registration_id,
            active_plan_digest=stored.pointer.plan_digest,
            selection=PreparedSelection(),
            resolved_run_ids=[item.id for item in selected],
            cohort_complete=True,
            over_capacity=False,
            totals=PreparedTotals(
                home_runs=sum(item.membership == "home" for item in selected),
                references=sum(item.membership == "reference" for item in selected),
                runs=len(selected),
                active_responses=1,
                unexecuted_units=3,
                groups=[],
            ),
            responses=[definition],
            specs=[spec],
            rows=selected,
        ).model_copy(update=changes)

    return study, row, response, rows


def test_frozen_matrix_selection_preserves_evidence_and_scope_before_paging():
    from fastapi import HTTPException

    from app.schemas.prepared_study import PreparedSelection
    from app.services.experiment_export import select_frozen_matrix

    study, row, definition, rows = _summary_fixture()
    reference = row(999.0, membership="reference", reference_label="Frozen reference", unit=None)
    frozen = study(rows + [reference])
    original = frozen.model_dump_json()
    selection = PreparedSelection(
        run_ids=[rows[2].id, reference.id, rows[0].id],
        reference_run_ids=[reference.id],
        response_ids=[definition.id],
        sort_response_id=definition.id,
        direction="desc",
        limit=1,
    )
    selected = select_frozen_matrix(frozen, selection)
    assert selected.resolved_run_ids == [reference.id, rows[2].id, rows[0].id]
    assert selected.rows == [reference]
    assert selected.totals.runs == 3 and selected.totals.references == 1
    assert (
        selected.totals.home_runs
        == sum(g.count for g in selected.totals.groups if g.membership == "home")
        == 2
    )
    assert selected.totals.unexecuted_units == 3
    assert select_frozen_matrix(frozen, PreparedSelection()).totals.references == 0
    for bad in (
        PreparedSelection(run_ids=[reference.id]),
        PreparedSelection(reference_run_ids=[rows[0].id]),
        PreparedSelection(response_ids=[uuid4()]),
    ):
        with pytest.raises(HTTPException) as refused:
            select_frozen_matrix(frozen, bad)
        assert refused.value.status_code == 404
    assert frozen.model_dump_json() == original


def test_frozen_matrix_defaults_and_sort_scope_match_the_live_matrix_rules():
    from app.kernel.refusals import Refusal
    from app.schemas.prepared_study import PreparedSelection
    from app.services.experiment_export import select_frozen_matrix

    study, _, definition, rows = _summary_fixture()
    definitions = [
        definition.model_copy(update={"id": uuid4(), "position": index}) for index in range(1, 6)
    ]
    cells = [rows[0].cells[0].model_copy(update={"response_id": item.id}) for item in definitions]
    frozen = study([rows[0].model_copy(update={"cells": cells})], responses=definitions)
    default = select_frozen_matrix(frozen, PreparedSelection())
    assert [item.id for item in default.responses] == [item.id for item in definitions[:4]]
    assert [cell.response_id for cell in default.rows[0].cells] == [
        item.id for item in definitions[:4]
    ]
    assert default.totals.active_responses == 1
    chosen = select_frozen_matrix(
        frozen, PreparedSelection(response_ids=[definitions[3].id, definitions[1].id])
    )
    assert [item.id for item in chosen.responses] == [definitions[3].id, definitions[1].id]
    assert [cell.response_id for cell in chosen.rows[0].cells] == [
        definitions[3].id,
        definitions[1].id,
    ]
    with pytest.raises(Refusal) as refused:
        select_frozen_matrix(
            frozen,
            PreparedSelection(response_ids=[definitions[0].id], sort_response_id=definitions[1].id),
        )
    assert refused.value.status == 422
    assert refused.value.detail == {
        "code": "matrix_sort_response_not_selected",
        "message": "Select the response you want to sort by.",
    }


def test_matrix_csv_preserves_numbers_frozen_labels_and_explicit_selection(monkeypatch):
    import csv
    import io
    import json

    from fastapi import HTTPException

    from app.schemas.experiment_export import ExperimentExportSource, ExperimentMatrixExport
    from app.services import experiment_export

    study, row, definition, _ = _summary_fixture()
    run = row(-7.25, name="=external()")
    frozen = study([run], definition.model_copy(update={"label": "+external()"}))
    manifest = ExperimentMatrixExport(
        source=ExperimentExportSource(
            kind="current",
            experiment_id=frozen.experiment_id,
            record_revision="9",
            context_revision="8",
        ),
        matrix=frozen,
    )
    exported = list(csv.DictReader(io.StringIO(experiment_export.matrix_csv(manifest).decode())))
    assert len(exported) == 2
    metadata, cell = exported
    assert metadata["row_kind"] == "selection"
    assert json.loads(metadata["resolved_run_ids"]) == [str(run.id)]
    assert json.loads(metadata["totals"])["unexecuted_units"] == 3
    assert json.loads(metadata["specifications"])[0]["id"] == str(definition.spec_version_id)
    assert cell["run_name"] == "'=external()" and cell["response_label"] == "'+external()"
    assert cell["value"] == "-7.25" and cell["freshness"] == "current"
    assert cell["analysis_result_id"] == str(run.cells[0].analysis_result_id)
    assert json.loads(cell["output_unit"])["symbol"] == "frozen g/L"
    assert json.loads(cell["acquisition"])["channel_label"] == "A"
    assert json.loads(cell["scalar_accounting"])["accounting"]["included"] == 4
    monkeypatch.setattr(experiment_export, "MANIFEST_BYTES", 100)
    with pytest.raises(HTTPException) as refused:
        experiment_export.matrix_csv(manifest)
    assert refused.value.status_code == 413


def test_summary_preserves_blocks_roles_and_complete_dense_ranks_before_paging():
    from app.schemas.prepared_study import PreparedSelection
    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, row, _, rows = _summary_fixture()
    rows.append(row(6.0))
    prepared = study()
    full = summarize_study(prepared, SummaryOptions())
    summary = full.responses[0]
    a, b, unblocked = summary.blocks
    assert (a.block_label, a.statistics.run_count, a.statistics.mean) == ("A", 4, 4.5)
    assert (a.roles[0].statistics.mean, a.roles[1].statistics.mean) == (16 / 3, 2.0)
    assert (b.block_label, b.statistics.mean, unblocked.block_label, unblocked.statistics.mean) == (
        "B",
        150.0,
        None,
        10.0,
    )
    assert [item.value for item in summary.members] == [200, 100, 10, 6, 6, 4, 2]
    assert [item.rank for item in summary.members] == [1, 2, 3, 4, 4, 5, 6]
    assert [item.tied for item in summary.members] == [
        False,
        False,
        False,
        True,
        True,
        False,
        False,
    ]
    assert [item.run_id for item in summary.members[3:5]] == sorted([rows[2].id, rows[-1].id])
    page = summarize_study(
        prepared.model_copy(
            update={
                "selection": PreparedSelection(offset=3, limit=2),
            }
        ),
        SummaryOptions(),
    ).responses[0]
    assert page.blocks == summary.blocks and page.eligible_count == 7
    assert page.members == summary.members[3:5]
    assert full.totals.unexecuted_units == 3
    assert {run.replicate_kind for run in full.runs} == {"grouped"}


def test_summary_marks_ties_across_the_member_page_boundary():
    from app.schemas.prepared_study import PreparedSelection
    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, row, _, _ = _summary_fixture()
    rows = [row(float(value)) for value in range(100, 51, -1)] + [row(1.0), row(1.0)]
    prepared = study(rows)
    first = summarize_study(prepared, SummaryOptions()).responses[0].members
    second = (
        summarize_study(
            prepared.model_copy(
                update={
                    "selection": PreparedSelection(offset=50, limit=50),
                }
            ),
            SummaryOptions(),
        )
        .responses[0]
        .members
    )
    assert len(first) == 50 and len(second) == 1
    assert (first[-1].value, first[-1].rank, first[-1].tied) == (1.0, 50, True)
    assert (second[0].value, second[0].rank, second[0].tied) == (1.0, 50, True)
    assert (first[0].value, first[0].rank, first[0].tied) == (100.0, 1, False)
    assert (first[-2].value, first[-2].rank, first[-2].tied) == (52.0, 49, False)


def test_summary_exclusion_accounting_is_disjoint_and_keeps_empty_blocks_visible():
    from app.schemas.study_summary import SummaryOptions
    from app.services.scientific_methods import Outcome, ReasonCode
    from app.services.study_summary import summarize_study

    study, row, _, rows = _summary_fixture()
    excluded = [
        row(1.0, membership="reference", archived=True, reference_label="Comparator"),
        row(1.0, archived=True),
        row(1.0, unit=None),
        row(1.0, role="blank"),
        row(1.0, role="unclassified"),
    ]
    for freshness in ("stale", "uncomputed", "unavailable"):
        run = row(1.0, block="No current values")
        excluded.append(
            run.model_copy(
                update={
                    "cells": [
                        run.cells[0].model_copy(
                            update={
                                "freshness": freshness,
                            }
                        )
                    ]
                }
            )
        )
    for outcome, reason in (
        (Outcome.MISSING, ReasonCode.NO_ELIGIBLE_OBSERVATIONS),
        (Outcome.INCOMPATIBLE, ReasonCode.OUTPUT_UNIT_INCOMPATIBLE),
        (Outcome.AMBIGUOUS, ReasonCode.ACQUISITION_AMBIGUOUS),
    ):
        run = row(1.0)
        scalar = run.cells[0].scalar.model_copy(
            update={"outcome": outcome, "reason": reason, "value": None}
        )
        excluded.append(
            run.model_copy(update={"cells": [run.cells[0].model_copy(update={"scalar": scalar})]})
        )
    result = summarize_study(
        study(rows + excluded),
        SummaryOptions(
            factor_id=uuid4(),
            condition_kind="recorded",
        ),
    ).responses[0]
    assert {point.run_id for point in result.plot.points} == {run.id for run in rows}
    assert all(point.primary is None for point in result.plot.points)
    assert result.candidate_count == 17 and result.eligible_count == 6
    assert result.exclusions == {
        reason: 1
        for reason in (
            "reference",
            "archived",
            "unplanned",
            "blank",
            "unclassified",
            "stale",
            "uncomputed",
            "unavailable",
            "missing",
            "incompatible",
            "ambiguous",
        )
    }
    assert result.eligible_count + sum(result.exclusions.values()) == result.candidate_count
    empty = next(block for block in result.blocks if block.block_label == "No current values")
    assert empty.candidate_count == 3 and empty.statistics.run_count == 0
    assert empty.statistics.mean is None and sum(empty.exclusions.values()) == 3


def test_summary_target_ties_exact_range_boundaries_and_descriptive_have_explicit_meaning():
    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, row, definition, _ = _summary_fixture()
    rows = [row(1.0), row(2.0), row(3.0)]
    target = definition.model_copy(
        update={"objective": ResponseObjective.TARGET, "target_value": "2.000000000000000001"}
    )
    result = summarize_study(study(rows, target), SummaryOptions()).responses[0]
    assert [member.value for member in result.members] == [2, 3, 1]
    assert [member.rank for member in result.members] == [1, 2, 3]
    exact = target.model_copy(update={"target_value": "2"})
    tied = summarize_study(study(rows, exact), SummaryOptions()).responses[0]
    assert [member.rank for member in tied.members] == [1, 2, 2]
    minimize = definition.model_copy(update={"objective": ResponseObjective.MINIMIZE})
    minimum = summarize_study(study(rows, minimize), SummaryOptions()).responses[0]
    assert [member.value for member in minimum.members] == [1, 2, 3]
    ranged = definition.model_copy(
        update={"objective": ResponseObjective.WITHIN_RANGE, "range_low": "1", "range_high": "2"}
    )
    result = summarize_study(study(rows, ranged), SummaryOptions()).responses[0]
    assert result.blocks[0].range_counts.model_dump() == {"below": 0, "within": 2, "above": 1}
    assert all(member.rank is None and member.score is None for member in result.members)
    descriptive = definition.model_copy(update={"objective": ResponseObjective.DESCRIPTIVE})
    result = summarize_study(study(rows, descriptive), SummaryOptions()).responses[0]
    assert result.blocks[0].range_counts is None
    assert all(member.rank is None and not member.tied for member in result.members)


def test_summary_factor_source_has_no_recorded_to_planned_fallback():
    from app.schemas.prepared_study import PreparedCondition
    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, _, _, rows = _summary_fixture()
    factor, version, second = uuid4(), uuid4(), uuid4()
    for index, run in enumerate(rows[:2]):
        feed = PreparedCondition(
            id=uuid4(),
            factor_id=factor,
            factor_version_id=version,
            factor_name="Feed",
            kind="planned",
            unit_id=None,
            dimensionless=True,
            value_numeric="1.00",
            value_categorical=None,
            provenance=None,
            reason=None,
        )
        shift = feed.model_copy(
            update={
                "id": uuid4(),
                "factor_id": second,
                "factor_name": "Shift",
                "value_numeric": None,
                "value_categorical": "on",
            }
        )
        conditions = [feed, shift]
        if index == 0:
            conditions.append(
                feed.model_copy(
                    update={
                        "id": uuid4(),
                        "kind": "recorded",
                        "binding_id": uuid4(),
                        "value_numeric": "2.00",
                        "provenance": "Log",
                    }
                )
            )
        rows[index] = run.model_copy(
            update={"unit": run.unit.model_copy(update={"conditions": conditions})}
        )
    prepared = study(rows[:2])
    planned = summarize_study(
        prepared,
        SummaryOptions(factor_id=factor, condition_kind="planned", second_factor_id=second),
    ).responses[0]
    recorded = summarize_study(
        prepared,
        SummaryOptions(factor_id=factor, condition_kind="recorded", second_factor_id=second),
    ).responses[0]
    assert len(planned.plot.points) == len(recorded.plot.points) == 2
    assert all(point.primary.value_numeric == "1.00" for point in planned.plot.points)
    assert all(point.secondary.value_categorical == "on" for point in planned.plot.points)
    by_run = {point.run_id: point for point in recorded.plot.points}
    assert by_run[rows[0].id].primary.value_numeric == "2.00"
    assert by_run[rows[1].id].primary is None
    assert all(point.secondary is None for point in recorded.plot.points)
    assert planned.factor.groups[0].statistics.run_count == 2
    assert planned.factor.groups[0].statistics.mean == 3
    assert recorded.factor.missing_condition_count == 1
    assert recorded.factor.groups[0].value_numeric == "2.00"
    assert recorded.factor.groups[0].statistics.mean == 2
    assert [member.analysis_run_id for member in planned.members] == [
        member.analysis_run_id for member in recorded.members
    ]
    with pytest.raises(ValidationError, match="supplied together"):
        SummaryOptions(factor_id=factor)
    with pytest.raises(ValidationError, match="distinct primary"):
        SummaryOptions(second_factor_id=second)
    with pytest.raises(ValidationError, match="distinct primary"):
        SummaryOptions(factor_id=factor, condition_kind="planned", second_factor_id=factor)


def test_summary_plot_is_complete_pinned_and_independent_of_member_page_and_rank():
    from app.schemas.prepared_study import PreparedSelection
    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, row, definition, _ = _summary_fixture()
    rows = [row(float(index)) for index in range(61)]
    options = SummaryOptions(factor_id=uuid4(), condition_kind="planned")
    prepared = study(rows, selection=PreparedSelection(limit=10, offset=50))
    result = summarize_study(prepared, options).responses[0]
    assert len(result.members) == 10
    assert len(result.plot.points) == result.eligible_count == 61
    assert [point.run_id for point in result.plot.points] == sorted(run.id for run in rows)
    by_run = {run.id: run.cells[0] for run in rows}
    for point in result.plot.points:
        cell = by_run[point.run_id]
        assert (
            point.value,
            point.analysis_run_id,
            point.analysis_result_id,
            point.input_manifest_id,
        ) == (
            cell.scalar.value,
            cell.analysis_run_id,
            cell.analysis_result_id,
            cell.input_manifest_id,
        )
    alternate = prepared.model_copy(
        update={
            "rows": list(reversed(rows)),
            "selection": PreparedSelection(limit=1),
            "responses": [definition.model_copy(update={"objective": ResponseObjective.MINIMIZE})],
        }
    )
    assert summarize_study(alternate, options).responses[0].plot == result.plot


def test_summary_plot_keeps_block_level_means_versions_and_authored_limits():
    from app.schemas.prepared_study import PreparedCondition
    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, row, definition, _ = _summary_fixture()
    factor, version, other_version, second = uuid4(), uuid4(), uuid4(), uuid4()
    rows = []
    for block, level, value, consumed_version in (
        ("A", "2", 2, version),
        ("A", "2.00", 4, version),
        ("A", "10", 8, version),
        ("B", "2", 10, version),
        ("B", "2", 14, version),
        ("A", "2", 100, other_version),
    ):
        run = row(value, block=block)
        conditions = [
            PreparedCondition(
                id=uuid4(),
                factor_id=factor,
                factor_version_id=consumed_version,
                factor_name="Feed",
                kind="planned",
                value_numeric=level,
                value_categorical=None,
                unit_id=None,
                dimensionless=True,
                provenance=None,
                reason=None,
            ),
            PreparedCondition(
                id=uuid4(),
                factor_id=second,
                factor_version_id=second,
                factor_name="Shift",
                kind="planned",
                value_numeric=None,
                value_categorical="on" if value % 4 else "off",
                unit_id=None,
                dimensionless=True,
                provenance=None,
                reason=None,
            ),
        ]
        rows.append(
            run.model_copy(
                update={
                    "unit": run.unit.model_copy(update={"conditions": conditions}),
                }
            )
        )
    definition = definition.model_copy(
        update={
            "objective": ResponseObjective.WITHIN_RANGE,
            "range_low": "2",
            "range_high": "4",
        }
    )
    result = summarize_study(
        study(rows, definition),
        SummaryOptions(
            factor_id=factor,
            condition_kind="planned",
            second_factor_id=second,
        ),
    ).responses[0]
    groups = {
        (g.block_label, g.factor_version_id, float(g.value_numeric)): g.statistics
        for g in result.factor.groups
    }
    assert {key: (stats.run_count, stats.mean) for key, stats in groups.items()} == {
        ("A", version, 2): (2, 3),
        ("A", version, 10): (1, 8),
        ("B", version, 2): (2, 12),
        ("A", other_version, 2): (1, 100),
    }
    assert {point.primary.factor_version_id for point in result.plot.points} == {
        version,
        other_version,
    }
    assert {point.secondary.value_categorical for point in result.plot.points} == {"on", "off"}
    assert (result.response.range_low, result.response.range_high) == ("2", "4")
    assert result.blocks[0].range_counts.model_dump() == {"below": 0, "within": 2, "above": 2}
    assert result.blocks[1].range_counts.model_dump() == {"below": 0, "within": 0, "above": 2}


def test_summary_plot_budget_and_historical_field_presence(monkeypatch):
    import json

    from fastapi import HTTPException

    from app.schemas.study_summary import PreparedSummary, SummaryOptions
    from app.services import study_summary

    study, _, _, _ = _summary_fixture()
    prepared = study()
    plain = study_summary.summarize_study(prepared, SummaryOptions())
    assert plain.responses[0].plot is None
    historical = plain.model_dump(mode="json")
    historical["options"].pop("second_factor_id", None)
    historical["responses"][0].pop("plot")
    encoded = json.dumps(historical, separators=(",", ":"))
    assert PreparedSummary.model_validate_json(encoded).model_dump_json() == encoded
    options = SummaryOptions(factor_id=uuid4(), condition_kind="planned")
    plotted = study_summary.summarize_study(prepared, options)
    baseline = plotted.model_dump(mode="json")
    baseline["responses"][0]["plot"] = None
    monkeypatch.setattr(study_summary, "PREPARED_BYTES", len(json.dumps(baseline).encode()))
    with pytest.raises(HTTPException) as refused:
        study_summary.summarize_study(prepared, options)
    assert refused.value.status_code == 413
    assert refused.value.detail == {"code": "prepared_payload_too_large"}


def test_summary_plot_leaves_factor_free_kpi_payload_and_pins_unchanged(monkeypatch):
    from app.core.digests import ARTIFACT_V1, canonical_bytes
    from app.schemas.artifacts import KpiSpec
    from app.schemas.scientific_queries import TableQuery
    from app.schemas.study_summary import ResponseSummary
    from app.services import artifact_kinds

    study, _, definition, _ = _summary_fixture()
    prepared = study()
    workspace = uuid4()
    monkeypatch.setattr(
        artifact_kinds, "active_workspace", lambda actor: SimpleNamespace(id=workspace)
    )
    monkeypatch.setattr(
        artifact_kinds,
        "build_prepared_study_and_cohort",
        lambda *args, **kwargs: (prepared, prepared),
    )
    monkeypatch.setattr(
        artifact_kinds,
        "_cohort_revisions",
        lambda *args: {run.id: int(run.data_revision) for run in prepared.rows},
    )
    spec = KpiSpec(
        kind="kpi:v1",
        title="Mean",
        statistic="mean",
        block_label="A",
        response_id=definition.id,
        query=TableQuery(kind="table", experiment_id=prepared.experiment_id),
    )
    live = artifact_kinds._prepare_kpi(None, None, spec)
    assert live[0]["value"] == 4.0 and live[0]["eligible_count"] == 3
    assert [item["run_id"] for item in live[0]["contributors"]] == [
        str(run.id) for run in prepared.rows[:3]
    ]
    summary, response = artifact_kinds._summary_for(prepared, definition.id)
    historical = summary.model_dump(mode="json")
    historical.pop("plot")
    retained = ResponseSummary.model_validate_json(json.dumps(historical))
    monkeypatch.setattr(artifact_kinds, "_summary_for", lambda *args: (retained, response))
    frozen = artifact_kinds._prepare_kpi(None, None, spec)
    assert canonical_bytes(frozen[0], ARTIFACT_V1) == canonical_bytes(live[0], ARTIFACT_V1)
    assert frozen[1:] == live[1:]


@pytest.mark.integration
@pytest.mark.core
@pytest.mark.parametrize("owner", ["nobody", "other_experiment", "foreign_workspace"])
def test_summary_second_factor_visibility_is_scoped_before_preparation(design, owner):
    from fastapi import HTTPException
    from sqlalchemy.orm import Session

    from app.models.domain import Experiment, FactorDefinition
    from app.schemas.prepared_study import PreparedSelection
    from app.schemas.study_summary import SummaryOptions
    from app.services import study_summary
    from app.services.experiment_refusals import ExperimentRefused

    engine, ids = design
    secondary = uuid4()
    with Session(engine) as db:
        if owner != "nobody":
            workspace, experiment = ids["workspace"], ids["other_experiment"]
            if owner == "foreign_workspace":
                workspace, experiment = ids["foreign_workspace"], uuid4()
                db.add(Experiment(id=experiment, workspace_id=workspace, name="Foreign study"))
                db.flush()
            db.add(
                FactorDefinition(
                    id=secondary,
                    workspace_id=workspace,
                    experiment_id=experiment,
                    name="Feed",
                    kind="numeric",
                    position=1,
                )
            )
            db.commit()

        def read(second_factor_id):
            return study_summary.read_study_summary(
                db,
                ids["workspace"],
                ids["experiment"],
                PreparedSelection(sort_response_id=uuid4()),
                SummaryOptions(
                    factor_id=ids["factor"],
                    condition_kind="planned",
                    second_factor_id=second_factor_id,
                ),
            )

        # Preparation refuses the unknown sort response, so the 404 shows it never ran.
        with pytest.raises(ExperimentRefused) as unprepared:
            read(None)
        with pytest.raises(HTTPException) as hidden:
            read(secondary)
    assert unprepared.value.code == "matrix_sort_response_not_selected"
    assert hidden.value.status_code == 404


def test_summary_refuses_incomplete_pages_and_keeps_large_finite_statistics_finite():
    from fastapi import HTTPException

    from app.schemas.study_summary import SummaryOptions
    from app.services.study_summary import summarize_study

    study, row, _, _ = _summary_fixture()
    prepared = study([row(1.7e308), row(1.7e308)])
    summary = summarize_study(prepared, SummaryOptions()).responses[0]
    assert summary.blocks[0].statistics.mean == 1.7e308
    assert summary.blocks[0].statistics.median == 1.7e308
    with pytest.raises(HTTPException) as caught:
        summarize_study(prepared.model_copy(update={"rows": prepared.rows[:1]}), SummaryOptions())
    assert caught.value.detail == {"code": "prepared_cohort_incomplete"}


def test_completion_freezes_closed_full_matrix_and_requires_each_incomplete_selected_state():
    from pydantic import TypeAdapter, ValidationError

    from app.schemas.experiment_lifecycle import (
        CompletionEffectsOutcome,
        CompletionPreparedManifest,
        CompletionResponseManifest,
    )
    from app.services.completion_responses import (
        completion_incomplete_reasons,
        completion_scalar_pins,
    )

    study, row, _, rows = _summary_fixture()
    matrix = study()
    matrix = matrix.model_copy(
        update={"totals": matrix.totals.model_copy(update={"unexecuted_units": 0})}
    )
    assert completion_incomplete_reasons(matrix) == []
    manifest = CompletionPreparedManifest(
        matrix=matrix,
        acknowledge_incomplete=False,
        incomplete_reasons=[],
        effects=[
            CompletionEffectsOutcome(response_id=response.id, refusal="effects_unavailable")
            for response in matrix.responses
        ],
    )
    assert (
        TypeAdapter(CompletionResponseManifest).validate_json(manifest.model_dump_json())
        == manifest
    )
    pins = completion_scalar_pins(matrix, uuid4(), matrix.experiment_id, uuid4())
    assert len(pins) == len(rows)
    assert {(pin.run_id, pin.analysis_run_id) for pin in pins} == {
        (run.id, run.cells[0].analysis_run_id) for run in rows
    }
    for freshness, reason in (
        ("stale", "stale_response"),
        ("uncomputed", "uncomputed_response"),
        ("unavailable", "unavailable_response"),
    ):
        reference = row(1.0, membership="reference", reference_label="Comparator", archived=True)
        reference = reference.model_copy(
            update={
                "cells": [
                    reference.cells[0].model_copy(
                        update={
                            "freshness": freshness,
                        }
                    )
                ]
            }
        )
        assert completion_incomplete_reasons(matrix.model_copy(update={"rows": [reference]})) == [
            reason
        ]
    from app.services.scientific_methods import Outcome, ReasonCode

    nonvalue = rows[0].model_copy(
        update={
            "cells": [
                rows[0]
                .cells[0]
                .model_copy(
                    update={
                        "scalar": rows[0]
                        .cells[0]
                        .scalar.model_copy(
                            update={
                                "outcome": Outcome.MISSING,
                                "value": None,
                                "reason": ReasonCode.NO_ELIGIBLE_OBSERVATIONS,
                            }
                        ),
                    }
                )
            ]
        }
    )
    assert completion_incomplete_reasons(matrix.model_copy(update={"rows": [nonvalue]})) == [
        "non_value_response"
    ]
    missing = matrix.model_copy(
        update={
            "responses": [],
            "rows": [],
            "totals": matrix.totals.model_copy(update={"unexecuted_units": 1}),
        }
    )
    assert completion_incomplete_reasons(missing) == ["no_response_definitions", "unexecuted_units"]
    legacy = {"schema_version": 1, "availability": "responses_unavailable", "responses": []}
    assert TypeAdapter(CompletionResponseManifest).validate_python(legacy).model_dump() == legacy
    with pytest.raises(ValidationError):
        TypeAdapter(CompletionResponseManifest).validate_python({**legacy, "unrecognized": True})


def test_the_snapshot_records_the_window_the_evaluation_actually_applied():
    """Provenance names the applied window, so a bounded result cannot read as unbounded.

    An interval window was recorded as an unbounded window, so a scalar computed over
    8-48 h was indistinguishable in its own provenance from one computed over the whole
    run even though the accounting reported the excluded observations.
    """
    from app.schemas.retained_inputs import RetainedWindow
    from app.services.retained_snapshot import resolve_window

    def _resolved(window):
        payload = {**SPEC, "selection": {"window": window}}
        spec = ScientificSpecV1.model_validate(payload)
        return resolve_window(None, None, None, spec.selection.window)

    assert _resolved({"kind": "all"}).model_dump() == {
        "kind": "all",
        "instance_id": None,
        "start_hours": None,
        "end_hours": None,
        "event_hours": None,
        "reason": None,
        "evidence": {},
    }
    assert _resolved({"kind": "interval", "start_hours": 8, "end_hours": 48}).model_dump() == {
        "kind": "interval",
        "instance_id": None,
        "start_hours": 8.0,
        "end_hours": 48.0,
        "event_hours": None,
        "reason": None,
        "evidence": {},
    }
    phase = RetainedWindow(kind="phase", instance_id=METRIC, start_hours=1, end_hours=2)
    event = RetainedWindow(kind="event", instance_id=METRIC, event_hours=2)
    assert (phase.instance_id, phase.start_hours, phase.end_hours) == (METRIC, 1, 2)
    assert (event.instance_id, event.event_hours) == (METRIC, 2)
    for invalid in (
        {"kind": "all", "start_hours": 8.0},
        {"kind": "interval"},
        {"kind": "interval", "start_hours": 48.0, "end_hours": 8.0},
        {"kind": "interval", "start_hours": 8.0, "end_hours": 48.0, "instance_id": METRIC},
    ):
        with pytest.raises(ValidationError):
            RetainedWindow(**invalid)


@pytest.mark.parametrize(
    ("component", "reason"),
    [
        ("evaluator", "method_changed"),
        ("resolver", "resolver_changed"),
    ],
)
def test_a_version_bump_invalidates_dependencies_and_freshness(monkeypatch, component, reason):
    from app.services import prepared_cells as prepared_study
    from app.services import retained_execution, scientific_methods
    from app.services.response_dependencies import current_response_dependencies

    response, spec, stored = _prepared_fixture()
    arguments = dict(
        workspace_id=stored.pointer.workspace_id,
        experiment_id=stored.pointer.experiment_id,
        run_id=stored.pointer.run_id,
        response_id=response.id,
        spec_version_id=spec.id,
        spec_digest=spec.spec_digest,
        method=spec.spec.calculation.method,
        run_data_revision=7,
        catalogue_epoch=3,
        plan_registration_id=stored.pointer.plan_registration_id,
        plan_digest=stored.pointer.plan_digest,
    )
    before = current_response_dependencies(**arguments)
    fresh = prepared_study.prepared_cell(
        response,
        spec,
        spec,
        7,
        stored.input_digests,
        stored,
        None,
    )
    assert fresh.freshness_reasons == []
    if component == "evaluator":
        bumped = scientific_methods.version_digest(
            "evaluator", scientific_methods.EVALUATOR_VERSION + 1
        )
        monkeypatch.setattr(scientific_methods, "IMPLEMENTATION_DIGEST", bumped)
    else:
        bumped = scientific_methods.version_digest(
            "resolver", retained_execution.RESOLVER_VERSION + 1
        )
        monkeypatch.setattr(retained_execution, "RESOLVER_IMPLEMENTATION_DIGEST", bumped)
    assert current_response_dependencies(**arguments).digest != before.digest
    cell = prepared_study.prepared_cell(
        response,
        spec,
        spec,
        7,
        stored.input_digests,
        stored,
        None,
    )
    assert cell.freshness == "stale" and cell.freshness_reasons == [reason]


def _table_study(count=60, **controls):
    from uuid import UUID

    from app.schemas.prepared_study import (
        PreparedCondition,
        PreparedRun,
        PreparedSelection,
        PreparedStudy,
        PreparedTotals,
        PreparedUnit,
    )
    from app.services.prepared_cells import prepared_cell

    response, spec, stored = _prepared_fixture()
    cell = prepared_cell(response, spec, spec, 7, stored.input_digests, stored, None)
    conditions = [
        PreparedCondition(
            id=UUID(int=1000 + index),
            factor_id=UUID(int=100),
            factor_version_id=UUID(int=101),
            factor_name="Temperature",
            kind="planned",
            value_numeric=str(index % 3),
            value_categorical=None,
            unit_id=None,
            dimensionless=True,
            provenance=None,
            reason=None,
        )
        for index in range(count)
    ]
    rows = [
        PreparedRun(
            id=UUID(int=index + 1),
            name=f"Run {index + 1:03d}",
            data_revision="7",
            archived=False,
            membership="home",
            reference_label=None,
            reference_removed_at=None,
            unit=PreparedUnit(
                id=UUID(int=2000 + index),
                label=None,
                position=index,
                sample_role="treatment",
                design_role="factorial",
                block_label="A",
                replicate_group=None,
                replicate_kind="independent",
                placement=None,
                conditions=[condition],
            ),
            cells=[
                cell.model_copy(
                    update={"scalar": cell.scalar.model_copy(update={"value": float(index)})}
                )
            ],
        )
        for index, condition in enumerate(conditions)
    ]
    return PreparedStudy(
        experiment_id=uuid4(),
        experiment_name="Table",
        record_revision="1",
        context_revision="1",
        catalogue_epoch="3",
        active_plan_id=None,
        active_plan_digest=None,
        selection=PreparedSelection(**controls),
        resolved_run_ids=[row.id for row in rows],
        cohort_complete=True,
        over_capacity=False,
        totals=PreparedTotals(
            home_runs=count,
            references=0,
            runs=count,
            active_responses=1,
            unexecuted_units=2,
            groups=[],
        ),
        responses=[response],
        specs=[spec],
        rows=rows,
    )


def test_table_controls_preserve_historical_bytes_and_validate_native_queries():
    from uuid import UUID

    from app.schemas.prepared_study import PreparedSelection, PreparedStudy, matrix_query_controls
    from app.schemas.scientific_queries import TableQuery
    from app.services.scientific_queries import _prepared_selection

    original = _table_study(2).model_dump_json()
    assert PreparedStudy.model_validate_json(original).model_dump_json() == original
    assert '"filtered_runs"' not in original
    query = {
        "kind": "table",
        "experiment_id": str(uuid4()),
        "condition_kind": "planned",
        "factor_version_ids": [str(UUID(int=101))],
        "sort": {"kind": "factor", "factor_version_id": str(UUID(int=101)), "direction": "desc"},
    }
    parsed = TableQuery.model_validate(query)
    assert parsed.sort.factor_version_id == UUID(int=101)
    assert _prepared_selection(parsed).sort == parsed.sort
    old = TableQuery(kind="table", experiment_id=uuid4()).model_dump_json()
    assert '"sort":' not in old
    assert TableQuery.model_validate_json(old).model_dump_json() == old
    parsed = matrix_query_controls(
        factor_version_ids="[]",
        condition_kind="recorded",
        sort=None,
        group_by=None,
        value_filter=None,
    )
    assert PreparedSelection(**parsed).factor_version_ids == []
    for payload in (
        {"factor_version_ids": [UUID(int=101)]},
        {"group_by": "treatment"},
        {"sort": {"kind": "run_name", "direction": "asc"}, "direction": "desc"},
        {"sort": {"kind": "run_name", "direction": "asc"}, "sort_response_id": uuid4()},
        {
            "value_filter": {
                "kind": "response",
                "response_id": uuid4(),
                "operator": "eq",
                "value": "NaN",
            }
        },
        {
            "value_filter": {
                "kind": "response",
                "response_id": uuid4(),
                "operator": "eq",
                "value": 1,
            }
        },
    ):
        with pytest.raises(ValidationError):
            PreparedSelection(**payload)


@pytest.mark.parametrize("kind", ["factor", "run_name", "sample_role", "block"])
def test_table_typed_sort_exact_values_nulls_and_uuid_ties(kind):
    from uuid import UUID

    from app.schemas.prepared_study import PreparedSelection
    from app.services.prepared_matrix_values import order_runs

    study = _table_study(4)
    values = ["100000000000000000000000000001", "2", "2", None]
    rows = []
    for row, value in zip(study.rows, values, strict=True):
        condition = row.unit.conditions[0].model_copy(update={"value_numeric": value})
        unit = (
            row.unit.model_copy(
                update={"conditions": [condition] if value else [], "block_label": value}
            )
            if value
            else None
        )
        if kind == "run_name":
            value = ["z", "A", "A", "a"][len(rows)]
        rows.append(row.model_copy(update={"unit": unit, "name": value or "missing"}))
    selector = {"kind": kind, "direction": "desc"}
    if kind == "factor":
        selector["factor_version_id"] = UUID(int=101)
    selection = PreparedSelection(condition_kind="planned", sort=selector)
    ids = [row.id.int for row in order_runs(list(reversed(rows)), selection)]
    assert (
        ids
        == {
            "factor": [1, 2, 3, 4],
            "run_name": [1, 4, 2, 3],
            "sample_role": [1, 2, 3, 4],
            "block": [2, 3, 1, 4],
        }[kind]
    )


def test_table_filter_and_group_complete_cohort_before_page_with_continuation():
    from app.schemas.prepared_study import PreparedSelection
    from app.services.prepared_study import page_matrix, project_matrix

    study = _table_study()
    response_id = study.responses[0].id
    selection = PreparedSelection(
        condition_kind="planned",
        group_by="treatment",
        limit=10,
        offset=10,
        sort={"kind": "response", "response_id": response_id, "direction": "desc"},
        value_filter={
            "kind": "response",
            "response_id": response_id,
            "operator": "gte",
            "value": "30",
        },
    )
    original = study.model_copy(update={"selection": selection})
    complete = project_matrix(original)
    page = page_matrix(complete)
    assert page.totals.runs == 60 and page.totals.unexecuted_units == 2
    assert page.filtered_runs == 30 and len(page.resolved_run_ids) == 30
    assert [row.id.int for row in complete.rows[:10]] == list(range(60, 30, -3))
    assert [row.id.int for row in page.rows] == list(range(59, 29, -3))
    assert page.treatment_groups[0].total_runs == 10
    partial = page_matrix(
        complete.model_copy(
            update={
                "selection": selection.model_copy(update={"offset": 8, "limit": 5}),
            }
        )
    )
    first, second = partial.treatment_groups
    assert (
        first.first_member_index,
        first.visible_runs,
        first.continued_before,
        first.continued_after,
    ) == (8, 2, True, False)
    assert (
        second.first_member_index,
        second.visible_runs,
        second.continued_before,
        second.continued_after,
    ) == (0, 3, False, True)
    assert first.id == complete.treatment_groups[0].id
    assert second.id == complete.treatment_groups[1].id


@pytest.mark.parametrize(
    "difference",
    ["hidden_factor", "block_label", "replicate_group", "version", "missing", "unplanned"],
)
def test_table_group_identity_uses_all_authored_context_and_missing_stays_individual(difference):
    from uuid import UUID

    from app.schemas.prepared_study import PreparedSelection
    from app.services.prepared_study import project_matrix

    study = _table_study(3)
    base = study.rows[0]
    condition = base.unit.conditions[0].model_copy(
        update={"value_numeric": "100000000000000000000000000001"}
    )
    unit = base.unit.model_copy(update={"conditions": [condition]})
    rows = [row.model_copy(update={"unit": unit}) for row in study.rows]
    changed = unit
    if difference == "hidden_factor":
        hidden = condition.model_copy(
            update={
                "factor_id": UUID(int=200),
                "factor_version_id": UUID(int=201),
                "value_numeric": "1",
            }
        )
        rows = [
            row.model_copy(
                update={"unit": unit.model_copy(update={"conditions": [condition, hidden]})}
            )
            for row in rows
        ]
        changed = unit.model_copy(
            update={"conditions": [condition, hidden.model_copy(update={"value_numeric": "2"})]}
        )
    elif difference in {"block_label", "replicate_group"}:
        changed = unit.model_copy(update={difference: "other"})
    elif difference == "version":
        changed = unit.model_copy(
            update={
                "conditions": [condition.model_copy(update={"factor_version_id": UUID(int=102)})]
            }
        )
    elif difference == "missing":
        changed = unit.model_copy(update={"conditions": []})
    else:
        changed = None
    rows[2] = rows[2].model_copy(update={"unit": changed})
    result = project_matrix(
        study.model_copy(
            update={
                "rows": rows,
                "selection": PreparedSelection(
                    condition_kind="planned",
                    factor_version_ids=[UUID(int=101)],
                    group_by="treatment",
                ),
            }
        )
    )
    assert [group.total_runs for group in result.treatment_groups] == [2, 1]
    if difference in {"missing", "unplanned"}:
        rows[1] = rows[1].model_copy(update={"unit": changed})
        result = project_matrix(
            study.model_copy(update={"rows": rows, "selection": result.selection})
        )
        assert [group.total_runs for group in result.treatment_groups] == [1, 1, 1]


def test_table_numeric_identity_is_context_independent_and_predicates_keep_source_semantics():
    from decimal import localcontext
    from uuid import UUID

    from app.core.digests import decimal_identity
    from app.schemas.prepared_study import PreparedSelection
    from app.services.prepared_study import project_matrix

    with localcontext() as context:
        context.prec = 3
        assert decimal_identity("100000000000000000000000000001") != decimal_identity(
            "100000000000000000000000000002"
        )
        assert decimal_identity("1.00") == decimal_identity("1")
        assert decimal_identity("-0.00") == decimal_identity("0")
    study = _table_study(3)
    version = UUID(int=101)
    rows = study.rows
    recorded = (
        rows[0].unit.conditions[0].model_copy(update={"kind": "recorded", "value_numeric": "2"})
    )
    rows[0] = rows[0].model_copy(
        update={"unit": rows[0].unit.model_copy(update={"conditions": [recorded]})}
    )
    selection = PreparedSelection(
        condition_kind="recorded",
        value_filter={
            "kind": "factor",
            "factor_version_id": version,
            "operator": "eq",
            "value": "2.00",
        },
    )
    result = project_matrix(study.model_copy(update={"selection": selection}))
    assert result.resolved_run_ids == [rows[0].id]
    assert result.totals.runs == 3 and result.filtered_runs == 1
    rows[0] = rows[0].model_copy(update={"membership": "reference", "unit": None})
    rows[1] = rows[1].model_copy(
        update={"cells": [rows[1].cells[0].model_copy(update={"freshness": "stale"})]}
    )
    result = project_matrix(
        study.model_copy(
            update={
                "selection": PreparedSelection(
                    value_filter={
                        "kind": "response",
                        "response_id": study.responses[0].id,
                        "operator": "gte",
                        "value": "0",
                    }
                )
            }
        )
    )
    assert result.resolved_run_ids == [rows[0].id, rows[2].id]


def test_table_filter_cannot_hide_original_payload_or_capacity(monkeypatch):
    from app.schemas.prepared_study import PreparedSelection
    from app.services import prepared_study
    from app.services.experiment_refusals import ExperimentRefused

    study = _table_study(3)
    study = study.model_copy(
        update={
            "selection": PreparedSelection(
                value_filter={
                    "kind": "response",
                    "response_id": study.responses[0].id,
                    "operator": "gt",
                    "value": "1000",
                }
            )
        }
    )
    with pytest.raises(ExperimentRefused) as over:
        prepared_study.project_matrix(
            study.model_copy(update={"over_capacity": True, "cohort_complete": False})
        )
    assert (over.value.status, over.value.code) == (409, "prepared_cohort_over_capacity")
    monkeypatch.setattr(prepared_study, "PREPARED_BYTES", len(study.model_dump_json().encode()) - 1)
    assert (
        sum(len(row.model_dump_json().encode()) for row in study.rows)
        < prepared_study.PREPARED_BYTES
    )
    with pytest.raises(ExperimentRefused) as large:
        prepared_study.project_matrix(study)
    assert (large.value.status, large.value.code) == (413, "prepared_payload_too_large")


def test_table_frozen_projection_exports_original_counts_and_selection_without_mutation():
    import csv
    import io

    from app.schemas.experiment_export import ExperimentExportSource, ExperimentMatrixExport
    from app.schemas.prepared_study import PreparedSelection
    from app.services.experiment_export import matrix_csv, select_frozen_matrix

    frozen = _table_study()
    original = frozen.model_dump_json()
    selection = PreparedSelection(
        condition_kind="planned",
        group_by="treatment",
        limit=5,
        value_filter={
            "kind": "response",
            "response_id": frozen.responses[0].id,
            "operator": "gte",
            "value": "55",
        },
    )
    result = select_frozen_matrix(frozen, selection)
    assert result.totals.runs == 60 and result.filtered_runs == 5
    assert len(result.resolved_run_ids) == 5 and len(result.factor_columns) == 1
    assert frozen.model_dump_json() == original
    manifest = ExperimentMatrixExport(
        source=ExperimentExportSource(
            kind="current",
            experiment_id=frozen.experiment_id,
            record_revision="1",
            context_revision="1",
            completion_snapshot_id=None,
        ),
        matrix=result,
        completion=None,
    )
    metadata = next(csv.DictReader(io.StringIO(matrix_csv(manifest).decode())))
    assert json.loads(metadata["totals"])["runs"] == 60
    assert metadata["filtered_runs"] == "5"
    assert json.loads(metadata["selection"])["group_by"] == "treatment"


def test_table_retained_artifact_spec_and_presentation_keep_original_hash_inputs():
    from app.core.digests import ARTIFACT_V1, canonical_bytes
    from app.schemas.artifacts import ResponseTableSpec
    from app.services.artifact_kinds import _presentation

    query = {
        "experiment_id": str(uuid4()),
        "response_ids": None,
        "run_ids": None,
        "reference_run_ids": [],
        "limit": 50,
        "offset": 0,
        "kind": "table",
        "sort_response_id": None,
        "direction": "asc",
    }
    original = {
        "kind": "response_table:v1",
        "schema_version": 1,
        "title": "Results",
        "query": query,
    }
    parsed = ResponseTableSpec.model_validate(original)
    assert canonical_bytes(parsed.model_dump(mode="json"), ARTIFACT_V1) == canonical_bytes(
        original, ARTIFACT_V1
    )
    assert _presentation(parsed) == {
        "title": "Results",
        "limit": 50,
        "offset": 0,
        "sort_response_id": None,
        "direction": "asc",
    }
    new = ResponseTableSpec.model_validate(
        {
            **original,
            "query": {
                **query,
                "sort": {"kind": "run_name", "direction": "desc"},
            },
        }
    )
    assert _presentation(new)["sort"] == {"kind": "run_name", "direction": "desc"}


@pytest.mark.integration
def test_table_artifact_pins_the_first_512_candidates_even_when_filter_matches_no_rows(
    guarded_database,
    monkeypatch,
):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from app.db.seeds.runner import seed_development
    from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
    from app.models.domain import Run
    from app.schemas.prepared_study import PreparedSelection
    from app.services import artifact_kinds

    study = _table_study(3)
    study = study.model_copy(
        update={
            "rows": [],
            "resolved_run_ids": [],
            "selection": PreparedSelection(
                value_filter={
                    "kind": "response",
                    "response_id": study.responses[0].id,
                    "operator": "gt",
                    "value": "1000",
                },
            ),
        }
    )

    def cohort(db, workspace_id, experiment_id, selection):
        assert workspace_id == DEVELOPMENT_SANDBOX_ID and experiment_id == study.experiment_id
        assert selection.value_filter is not None
        return select(Run).where(Run.workspace_id == workspace_id), {}

    monkeypatch.setattr(artifact_kinds, "resolve_cohort", cohort)
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            run_ids = [uuid4() for _ in range(600)]
            db.add_all(
                Run(id=run_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Candidate")
                for run_id in run_ids
            )
            db.commit()
            edges = artifact_kinds._prepared_edges(db, DEVELOPMENT_SANDBOX_ID, study, [])
    finally:
        engine.dispose()

    pinned = {edge["run_id"] for edge in edges if "run_id" in edge}
    assert pinned == set(sorted(run_ids)[:512])


@pytest.mark.parametrize(
    "control",
    [
        {"condition_kind": "planned"},
        {"factor_version_ids": [], "condition_kind": "planned"},
        {"group_by": "treatment", "condition_kind": "planned"},
        {"sort": {"kind": "run_name", "direction": "asc"}},
        {
            "value_filter": {
                "kind": "response",
                "response_id": uuid4(),
                "operator": "eq",
                "value": "1",
            }
        },
    ],
)
def test_table_controls_are_refused_by_kpi_summary_specs(control):
    from app.schemas.artifacts import KpiSpec

    query = {"kind": "table", "experiment_id": uuid4()}
    values = {
        "kind": "kpi:v1",
        "title": "Summary",
        "query": query,
        "response_id": uuid4(),
        "statistic": "candidate_count",
    }
    assert KpiSpec.model_validate(values)
    with pytest.raises(ValidationError, match="KPI summaries do not accept matrix controls"):
        KpiSpec.model_validate({**values, "query": {**query, **control}})
