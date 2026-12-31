"""Shared schema policies preserve the distinct public lane contracts."""

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas import (
    experiments,
    metrics,
    organisms,
    run_facts,
    run_solutions,
    runs,
    samples,
    source_file_batches,
    source_profiles,
)
from app.schemas.artifacts import ArtifactReceiptRead
from app.schemas.boards import BoardReceiptRead
from app.schemas.common import Digest, Revision
from app.schemas.curation import EditValueRequest
from app.schemas.experiment_design import FactorUpsert, UnitUpsert
from app.schemas.experiment_moves import MoveCommandReceiptRead
from app.schemas.experiment_responses import JobCommandReceiptRead, ResponseUpsert
from app.schemas.experiments import CommandReceiptRead, ExperimentPatch
from app.schemas.metrics import MetricCreate, MetricUpdate
from app.schemas.reports import ReportPublicationReceiptRead
from app.schemas.response_input_discovery import DiscoverySelection
from app.schemas.retained_inputs import RetainedProvenance
from app.schemas.runs import ProcessPhaseCreate, ProcessPhaseUpdate, RunEventCreate, RunUpdate
from app.schemas.samples import AssayResultCreateRequest, SampleCorrectRequest, SampleCreateRequest
from app.schemas.scientific_queries import SeriesQuery

IDENTITY = UUID("00000000-0000-4000-8000-000000000001")
PHASE = {"phase_type": "production", "start_time_hours": 0}
SAMPLE = {"sample_code": "S-1", "sample_time_hours": 0}
ASSAY = {"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 1}
EDIT = {
    "point": {"data_source_id": str(IDENTITY), "column_name": "pH", "row_index": 0},
    "measurement_type_id": str(IDENTITY),
    "unit": None,
    "reason": "typo",
    "value_numeric": 1,
    "change_reason": "correction",
}
SERIES = {"kind": "series", "series_representation": "acquisition-v1", "run_ids": [str(IDENTITY)]}
NUMBER_FIELDS = [
    (ProcessPhaseCreate, PHASE, "start_time_hours"),
    (ProcessPhaseCreate, PHASE, "end_time_hours"),
    (ProcessPhaseUpdate, {"change_reason": "correction"}, "start_time_hours"),
    (ProcessPhaseUpdate, {"change_reason": "correction"}, "end_time_hours"),
    (SampleCreateRequest, SAMPLE, "sample_time_hours"),
    (AssayResultCreateRequest, ASSAY, "value_numeric"),
    (AssayResultCreateRequest, ASSAY, "dilution_factor"),
    (MetricCreate, {"display_name": "M"}, "wavelength"),
    (MetricCreate, {"display_name": "M"}, "validation_min"),
    (MetricCreate, {"display_name": "M"}, "validation_max"),
    (MetricUpdate, {}, "wavelength"),
    (MetricUpdate, {}, "validation_min"),
    (MetricUpdate, {}, "validation_max"),
    (EditValueRequest, EDIT, "value_numeric"),
    (SeriesQuery, SERIES, "start_hours"),
    (SeriesQuery, SERIES, "end_hours"),
]
TIMESTAMP_FIELDS = [
    (ProcessPhaseCreate, PHASE, "start_ts_utc"),
    (ProcessPhaseCreate, PHASE, "end_ts_utc"),
    (ProcessPhaseUpdate, {"change_reason": "correction"}, "start_ts_utc"),
    (ProcessPhaseUpdate, {"change_reason": "correction"}, "end_ts_utc"),
    (SampleCreateRequest, SAMPLE, "sample_ts_utc"),
    (SampleCorrectRequest, {"reason": "Checked collection log"}, "sample_ts_utc"),
    (RunEventCreate, {"event_type": "note"}, "event_ts_utc"),
    (RunUpdate, {"change_reason": "correction"}, "origin_ts_utc"),
]


def _field_id(case):
    return f"{case[0].__name__}.{case[2]}"


@pytest.mark.parametrize("model,body,field", NUMBER_FIELDS, ids=map(_field_id, NUMBER_FIELDS))
def test_body_numbers_take_json_numbers_only(model, body, field):
    for value in (2, 2.5):
        assert getattr(model.model_validate({**body, field: value}), field) == value
    for value in (True, False, "2.5"):
        with pytest.raises(ValidationError, match="float_type"):
            model.model_validate({**body, field: value})


@pytest.mark.parametrize("model,body,field", TIMESTAMP_FIELDS, ids=map(_field_id, TIMESTAMP_FIELDS))
def test_body_timestamps_take_iso_strings_only(model, body, field):
    parsed = model.model_validate({**body, field: "2026-01-01T06:00:00+00:00"})
    assert getattr(parsed, field) == datetime(2026, 1, 1, 6, tzinfo=UTC)
    for value in (30, 0.0, True, "30", "0.0", "1700000000"):
        with pytest.raises(ValidationError, match="ISO 8601 string"):
            model.model_validate({**body, field: value})


@pytest.mark.parametrize("model,body,field", TIMESTAMP_FIELDS, ids=map(_field_id, TIMESTAMP_FIELDS))
def test_body_instants_require_an_offset_and_normalize_to_utc(model, body, field):
    with pytest.raises(ValidationError, match=f"{field} must include a UTC offset") as refused:
        model.model_validate({**body, field: "2026-03-08T04:00:00"})
    assert refused.value.errors()[0]["loc"] == (field,)

    parsed = model.model_validate({**body, field: "2026-03-08T04:00:00-08:00"})
    assert parsed.model_dump(mode="json")[field] == "2026-03-08T12:00:00Z"


@pytest.mark.parametrize(
    "model,body,fields",
    [
        (
            MetricUpdate,
            {"description": None},
            ("display_name", "is_timeseries", "alternative_names"),
        ),
        (RunUpdate, {"description": None, "change_reason": "correction"}, ("name", "status")),
        (ProcessPhaseUpdate, {"description": None, "change_reason": "correction"}, ("phase_type",)),
        (
            ExperimentPatch,
            {"description": None, "change_reason": "cleanup"},
            ("name", "experiment_type"),
        ),
        (FactorUpsert, {"id": IDENTITY}, ("name", "kind", "position", "dimensionless")),
        (
            UnitUpsert,
            {"id": IDENTITY},
            ("position", "sample_role", "design_role", "replicate_kind"),
        ),
        (
            ResponseUpsert,
            {"id": IDENTITY},
            ("label", "position", "objective", "is_primary", "spec"),
        ),
    ],
)
def test_update_fields_allow_omission_and_refuse_explicit_null(model, body, fields):
    update = model.model_validate(body).model_dump(mode="json", exclude_unset=True)
    for field in fields:
        assert field not in update
        with pytest.raises(ValidationError):
            model.model_validate({**body, field: None})


@pytest.mark.parametrize(
    "write,read",
    [
        (MetricCreate, metrics.MetricListItem),
        (MetricUpdate, metrics.MetricListItem),
        (RunUpdate, runs.RunDetail),
        (RunUpdate, runs.RunListItem),
        (RunEventCreate, runs.ClassifiedRunEventRead),
        (run_facts.RunEventUpdate, runs.ClassifiedRunEventRead),
        (experiments.ExperimentCreate, experiments.ExperimentRead),
        (ExperimentPatch, experiments.ExperimentRead),
        (organisms.OrganismCreate, organisms.OrganismRead),
        (organisms.OrganismUpdate, organisms.OrganismRead),
        (run_solutions.AdditionDeclare, run_solutions.RunSolutionAdditionRead),
        (SampleCreateRequest, samples.SampleRead),
        (source_profiles.SourceProfileCreate, source_profiles.SourceProfileSummary),
        (source_file_batches.BatchRow, source_file_batches.BatchFileRead),
    ],
)
def test_shared_field_types_can_read_empty_text_accepted_on_write(write, read):
    for name in write.model_fields.keys() & read.model_fields.keys():
        request = TypeAdapter(write.model_fields[name].rebuild_annotation())
        try:
            value = request.validate_python("")
        except ValidationError:
            continue
        TypeAdapter(read.model_fields[name].rebuild_annotation()).validate_python(value)


def test_nullable_update_fields_still_clear_with_explicit_null():
    assert MetricUpdate(description=None).model_dump(exclude_unset=True) == {"description": None}
    assert ProcessPhaseUpdate(description=None, change_reason="correction").model_dump(
        mode="json", exclude_unset=True
    ) == {
        "description": None,
        "change_reason": "correction",
    }


def test_discovery_selection_refuses_invalid_input_and_mutation():
    with pytest.raises(ValidationError, match="int_type"):
        DiscoverySelection(limit="4")
    with pytest.raises(ValidationError, match="extra_forbidden"):
        DiscoverySelection.model_validate({"unexpected": True})
    with pytest.raises(ValidationError, match="frozen_instance"):
        DiscoverySelection().__setattr__("limit", 2)
    selected = DiscoverySelection.model_validate_json(json.dumps({"ids": [str(IDENTITY)]}))
    assert selected.ids == [IDENTITY]


def test_revision_and_digest_validation_preserve_domain_narrowing():
    revision = TypeAdapter(Revision)
    for value in ("0", "1", "9" * 19, "9" * 20):
        assert revision.validate_python(value) == value
    for value in ("01", "-1", "1.0", 1):
        with pytest.raises(ValidationError):
            revision.validate_python(value)
    digest = TypeAdapter(Digest)
    assert digest.validate_python("abcdef0123456789" * 4) == "abcdef0123456789" * 4
    for value in ("A" * 64, "0" * 63, "0" * 65, "g" * 64):
        with pytest.raises(ValidationError):
            digest.validate_python(value)


def test_retained_schema_version_still_rejects_boolean_and_float_versions():
    payload = {"category": "source", "identity": str(IDENTITY), "facts": {}}
    assert RetainedProvenance.model_validate_json(json.dumps(payload)).schema_version == 1
    for version in (True, 1.0, "1"):
        with pytest.raises(ValidationError, match="schema_version must be an integer"):
            RetainedProvenance.model_validate_json(
                json.dumps({**payload, "schema_version": version})
            )


@pytest.mark.parametrize(
    "model,kind,result_fields,closed",
    [
        (
            CommandReceiptRead,
            "experiment",
            {"record_revision": "0", "context_revision": "1"},
            False,
        ),
        (MoveCommandReceiptRead, "experiment_move", {"experiments": []}, False),
        (JobCommandReceiptRead, "response_job", {}, False),
        (ArtifactReceiptRead, "artifact", {"record_revision": "0"}, True),
        (BoardReceiptRead, "board", {"record_revision": "0"}, True),
        (ReportPublicationReceiptRead, "report_publication", {"record_revision": "0"}, True),
    ],
)
def test_named_receipts_keep_result_types_and_lane_configuration(
    model, kind, result_fields, closed
):
    payload = {
        "receipt_id": str(IDENTITY),
        "operation": "create",
        "idempotency_key": "key",
        "status_code": 201,
        "committed_at": "2026-09-09T00:00:00Z",
        "result": {"kind": kind, "id": str(IDENTITY), **result_fields},
    }
    receipt = model.model_validate_json(json.dumps(payload))
    assert model.model_validate_json(receipt.model_dump_json()) == receipt
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps({**payload, "result": {"kind": kind}}))
    if closed:
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate_json(json.dumps({**payload, "unexpected": True}))
        with pytest.raises(ValidationError, match="frozen_instance"):
            receipt.status_code = 200
    else:
        assert model.model_validate_json(json.dumps({**payload, "unexpected": True})) == receipt
        receipt.status_code = 200
        assert receipt.status_code == 200
    if model is JobCommandReceiptRead:
        assert receipt.result.record_revision is None
        assert receipt.result.context_revision is None
        assert receipt.result.control_revision is None
