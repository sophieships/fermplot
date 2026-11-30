"""Exact retained encoding, bounded extraction and atomic scalar publication contracts."""

import csv
import io
import json
import math
import shutil
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from itertools import count
from time import monotonic
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import delete, event, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.db import transaction_budget as budget_module
from app.db.database import scientific_read_session
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AssayResult,
    AuditLog,
    Experiment,
    ExperimentCompletionScalarPin,
    ExperimentCompletionSnapshot,
    ExperimentDesignUnit,
    ExperimentResponseResult,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementType,
    ProcessPhase,
    ResponseJob,
    Run,
    RunEvent,
    Sample,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    Unit,
    UnitAlias,
    User,
)
from app.schemas.analysis_results import AnalysisResultRead
from app.schemas.prepared_study import PreparedSelection
from app.schemas.retained_inputs import RetainedNumber, RetainedObservation, RetainedProvenance
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import ManualObservationOrigin
from app.schemas.study_summary import SummaryOptions
from app.services import channel_cells, completion_responses, prepared_study, retained_channels
from app.services import retained_execution as execution
from app.services.acquisitions import create_manual_acquisition
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.retained_storage import (
    RetainedStorageError,
    retained_file_exclusion,
    storage_transaction,
)
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_temporal_boundaries import declare_run_origin
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import (
    scientific_catalog_fingerprint,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import record_assay_unit_evidence
from app.services.study_summary import read_study_summary
from app.services.unit_resolution import load_unit_resolver
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.planning_fixtures import _transition
from tests.response_fixtures import _etag, _put_responses, _recompute, _versions
from tests.retained_execution_fixtures import (
    SyntheticAttemptGuard,
    prepare,
    publish,
    shifted_column,
)
from tests.retained_execution_fixtures import (
    scalar_fixture as scalar_fixture,
)
from tests.retained_replay import _chunk_records, replay_retained_scalar
from tests.scientific_read_fixtures import establish_scientific_read_fixture


@pytest.mark.parametrize(
    "value", [None, -0.0, 0.0, 1.2345678901234567, math.nan, math.inf, -math.inf]
)
def test_retained_binary64_round_trip_is_exact(value):
    encoded = RetainedNumber.encode(value)
    restored = RetainedNumber.model_validate_json(
        canonical_bytes(encoded.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    ).decode()
    if value is None:
        assert restored is None
    elif math.isnan(value):
        assert math.isnan(restored)
    else:
        assert restored.hex() == value.hex()
    assert b"NaN" not in canonical_bytes(encoded.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    assert b"Infinity" not in canonical_bytes(encoded.model_dump(mode="json"), ASCII_COMPACT_FINITE)


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "finite", "hexadecimal": "0x1.0p+0"},
        {"kind": "null", "hexadecimal": "0x0.0p+0"},
        {"kind": "finite", "hexadecimal": "inf"},
        {"kind": "null", "extra": 1},
    ],
)
def test_retained_encoding_rejects_noncanonical_or_unclosed_values(payload):
    with pytest.raises(ValidationError):
        RetainedNumber.model_validate(payload)


def test_retained_version_refuses_boolean():
    with pytest.raises(ValidationError):
        RetainedProvenance(schema_version=True, category="source", identity=uuid4(), facts={})


def test_resolver_exclusions_publish_as_canonical_analysis_warnings():
    warnings = execution.resolver_exclusion_warnings(
        {"observation_withheld": 2, "source_unit_assumed": 0, "evidence_unresolved": 1}
    )

    read = AnalysisResultRead(
        id=uuid4(),
        analysis_run_id=uuid4(),
        result_type="scientific_scalar",
        warnings=warnings,
        created_at=datetime.now(timezone.utc),
    )
    assert read.warnings == [
        {
            "code": "resolver_exclusion",
            "message": "1 selected record excluded by the resolver: evidence_unresolved",
            "detail": {"reason": "evidence_unresolved", "count": 1},
        },
        {
            "code": "resolver_exclusion",
            "message": "2 selected records excluded by the resolver: observation_withheld",
            "detail": {"reason": "observation_withheld", "count": 2},
        },
    ]
    assert execution.resolver_exclusion_warnings({}) == []


@pytest.mark.integration
def test_complete_snapshot_replays_after_canonical_generation_and_catalogue_change(scalar_fixture):
    fixture = scalar_fixture
    prepared, guard = prepare(fixture)
    assert guard.closed and guard.checks >= 4
    assert prepared.context.selected_count == 4
    assert prepared.context.result.value == 2
    assert prepared.context.result.accounting.included == 2
    assert prepared.context.result.accounting.quality_excluded == 1
    assert prepared.context.result.accounting.missing_value == 1
    published = publish(fixture, prepared, guard)
    assert published.generation_matches and guard.fenced
    restored_root = fixture.root.parent / (fixture.root.name + "-restored")
    shutil.copytree(fixture.root, restored_root)
    with Session(fixture.engine) as db:
        db.execute(delete(MeasurementChannel).where(MeasurementChannel.run_id == fixture.run_id))
        db.execute(delete(Measurement).where(Measurement.run_id == fixture.run_id))
        db.get(Run, fixture.run_id).data_revision += 1
        db.get(MeasurementType, fixture.spec.input.metric_id).name = "Changed current catalogue"
        db.commit()
        assert db.query(AnalysisRun).count() == 1
        assert db.query(AuditLog).filter(AuditLog.target_id == str(fixture.run_id)).count() == 1
        reservation = db.get(ScientificStorageReservation, prepared.context.reservation_id)
        assert reservation.state == "published" and reservation.remaining_bytes == 0
    statements = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement.lower())

    event.listen(fixture.engine, "before_cursor_execute", record)
    try:
        replayed = replay_retained_scalar(
            fixture.engine,
            fixture.actor,
            published.execution_id,
            storage_root=restored_root,
            checkpoint=lambda: None,
        )
    finally:
        event.remove(fixture.engine, "before_cursor_execute", record)
    assert replayed == prepared.context.result
    assert not any(
        "from measurements" in sql
        or "from measurement_channels" in sql
        or "from units" in sql
        or "from measurement_types" in sql
        or "from run_events" in sql
        or "from process_phases" in sql
        for sql in statements
    )


@pytest.mark.integration
@pytest.mark.parametrize("failure", ["cancel", "source", "audit", "authority", "catalogue"])
def test_publication_failure_never_leaves_partial_history(scalar_fixture, monkeypatch, failure):
    fixture = scalar_fixture
    prepared, guard = prepare(fixture)
    if failure == "cancel":
        guard.cancelled = True
    elif failure == "source":
        fixture.source_path.write_bytes(b"changed bytes")
    elif failure == "audit":

        def reject_audit(*args, **kwargs):
            raise RuntimeError("synthetic audit failure")

        monkeypatch.setattr(execution, "log_event", reject_audit)
    elif failure == "authority":
        with Session(fixture.engine) as db:
            db.get(User, fixture.actor.id).is_active = False
            db.commit()
    elif failure == "catalogue":
        with Session(fixture.engine) as db:
            db.get(MeasurementType, fixture.spec.input.metric_id).name = "changed"
            db.commit()
    with pytest.raises((RuntimeError, HTTPException, RetainedStorageError)):
        publish(fixture, prepared, guard)
    with Session(fixture.engine) as db:
        assert db.query(AnalysisRun).count() == 0
        reservation = db.get(ScientificStorageReservation, prepared.context.reservation_id)
        assert reservation.state == "active"
        assert (
            db.get(ScientificStorageBudget, fixture.actor.active_workspace.id).accounted_bytes > 0
        )


@pytest.mark.integration
def test_publication_context_cannot_cross_sessions_or_transactions(scalar_fixture):
    fixture = scalar_fixture
    prepared, guard = prepare(fixture)
    with retained_file_exclusion(
        fixture.root, tuple(fixture.root / item.storage_key for item in prepared.file_proofs)
    ):
        with Session(fixture.engine) as first, first.begin():
            publication = execution.begin_retained_publication(
                first, fixture.actor, prepared, storage_root=fixture.root
            )
            with Session(fixture.engine) as other, other.begin():
                with pytest.raises(ValueError, match="another or inactive"):
                    execution.publish_retained_scalar(
                        other, publication, guard, audit=AuditContext.test(fixture.actor)
                    )
            first.rollback()
            with pytest.raises(ValueError, match="another or inactive"):
                execution.publish_retained_scalar(
                    first, publication, guard, audit=AuditContext.test(fixture.actor)
                )


@pytest.mark.integration
def test_cancelled_snapshot_closes_its_actual_backend_and_keeps_unknown_charge(scalar_fixture):
    fixture = scalar_fixture
    guard = SyntheticAttemptGuard()
    guard.cancelled = True
    with pytest.raises(RuntimeError, match="cancelled"):
        prepare(fixture, guard)
    assert guard.closed and guard.connection.closed
    with Session(fixture.engine) as db:
        reservation = db.query(ScientificStorageReservation).filter_by(purpose="scalar").one()
        assert reservation.state == "active"
        assert reservation.remaining_bytes == reservation.byte_ceiling


@pytest.mark.integration
@pytest.mark.parametrize("damage", ["chunk", "source"])
def test_replay_authenticates_all_files_even_for_an_unresolved_result(scalar_fixture, damage):
    fixture = scalar_fixture
    payload = fixture.spec.model_dump(mode="json")
    payload["input"]["acquisition_selection"] = {
        "policy": "explicit_per_run:v1",
        "bindings": [{"run_id": str(uuid4()), "acquisition_id": str(uuid4())}],
    }
    fixture.spec = ScientificSpecV1.model_validate(payload)
    prepared, guard = prepare(fixture)
    published = publish(fixture, prepared, guard)
    path = (
        fixture.root / prepared.chunks[0].storage_key if damage == "chunk" else fixture.source_path
    )
    path.write_bytes(b"tampered retained evidence")
    with pytest.raises(RetainedStorageError, match="digest_mismatch"):
        replay_retained_scalar(
            fixture.engine,
            fixture.actor,
            published.execution_id,
            storage_root=fixture.root,
            checkpoint=lambda: None,
        )


@pytest.mark.integration
@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
def test_physical_windows_keep_original_native_and_evaluator_coordinates(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        origin = db.get(Run, fixture.run_id).origin_ts_utc
        phase_id, event_id = uuid4(), uuid4()
        db.add_all(
            [
                ProcessPhase(
                    id=phase_id,
                    run_id=fixture.run_id,
                    phase_type="capture",
                    start_time_hours=10,
                    end_time_hours=11,
                ),
                RunEvent(
                    id=event_id,
                    run_id=fixture.run_id,
                    event_type="capture",
                    event_ts_utc=origin + timedelta(hours=11),
                ),
            ]
        )
        db.commit()
    for window in (
        {"kind": "all"},
        {"kind": "interval", "start_hours": 0.0, "end_hours": 1.0},
        {"kind": "phase", "phase": {"policy": "unique_phase_type:v1", "phase_type": "capture"}},
        {"kind": "event", "event": {"policy": "unique_event_type:v1", "event_type": "capture"}},
    ):
        payload = fixture.spec.model_dump(mode="json")
        payload["selection"]["window"] = window
        payload["calculation"] = (
            {"method": "event_value:v1", "parameters": {"selection": "exact"}}
            if window["kind"] == "event"
            else {"method": "sample_mean:v1"}
        )
        fixture.spec = ScientificSpecV1.model_validate(payload)
        prepared, _ = prepare(fixture)
        assert prepared.context.result.value == (3 if window["kind"] == "event" else 2)
        records = [
            record
            for chunk in prepared.chunks
            if chunk.kind == "observations"
            for record in _chunk_records(fixture.root, chunk, lambda: None)
        ]
        second = next(record for record in records if record.native_time_hours.decode() == 1)
        assert second.evaluation_time_hours.decode() == (
            11 if window["kind"] in {"phase", "event"} else 1
        )
        recorded = prepared.context.window
        assert recorded.kind == window["kind"]
        if window["kind"] == "interval":
            assert (recorded.start_hours, recorded.end_hours) == (0.0, 1.0)
        if window["kind"] == "phase":
            assert (recorded.instance_id, recorded.start_hours, recorded.end_hours) == (
                phase_id,
                10.0,
                11.0,
            )
        if window["kind"] == "event":
            assert (recorded.instance_id, recorded.event_hours) == (event_id, 11.0)


@pytest.mark.integration
def test_an_interval_window_is_recorded_in_the_preview_and_the_stored_manifest(scalar_fixture):
    """A windowed scalar records its own bounds in preview, retained and stored provenance.

    The snapshot reported an unbounded window for every interval window, so a frozen
    completion could not tell a scalar computed over part of a run from one computed
    over all of it. The accounting was already right, which is what made it plausible.
    """
    fixture = scalar_fixture
    payload = fixture.spec.model_dump(mode="json")
    payload["selection"]["window"] = {"kind": "interval", "start_hours": 1.0, "end_hours": 3.0}
    windowed = ScientificSpecV1.model_validate(payload)
    unbounded, _sources, _guard = preview(fixture)
    previewed, _sources, _guard = preview(fixture, windowed)
    fixture.spec = windowed
    prepared, guard = prepare(fixture)
    published = publish(fixture, prepared, guard)
    expected = {
        "kind": "interval",
        "instance_id": None,
        "start_hours": 1.0,
        "end_hours": 3.0,
        "event_hours": None,
        "reason": None,
        "evidence": {},
    }
    with Session(fixture.engine) as db:
        stored = db.get(ScientificInputManifest, published.manifest_id)
        assert stored.context["window"] == expected
    for context in (previewed, prepared.context):
        assert context.window.model_dump(mode="json") == expected
        assert context.result.accounting.outside_window == 1
        assert context.result.accounting.included == 1
        assert context.result.value == 3
    assert unbounded.window.kind == "all"
    assert unbounded.result.accounting.outside_window == 0
    assert unbounded.result.value == 2


@pytest.mark.integration
def test_origin_the_python_adapter_rejects_aborts_the_snapshot(scalar_fixture, monkeypatch):
    monkeypatch.setattr(retained_channels, "ORIGIN_ADAPTER", TypeAdapter(ManualObservationOrigin))

    with pytest.raises(ValidationError):
        prepare(scalar_fixture)


@pytest.mark.integration
def test_manual_assay_zero_text_and_projection_alias_keep_distinct_meaning(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        run = db.get(Run, fixture.run_id)
        metric = db.get(MeasurementType, fixture.spec.input.metric_id)
        unit = db.get(Unit, metric.default_unit_id)
        fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
        sample = Sample(
            id=uuid4(), run_id=run.id, sample_code="synthetic-manual", sample_time_hours=0
        )
        db.add(sample)
        db.flush()
        for method in ("zero", "censored"):
            identity = uuid4()
            acquisition = create_manual_acquisition(db, run=run, entry_id=identity)
            result = AssayResult(
                id=identity,
                run_id=run.id,
                sample_id=sample.id,
                acquisition_id=acquisition.id,
                observation_origin={"kind": "manual_entry", "entry_id": str(identity)},
                measurement_type_id=metric.id,
                measurement_type_version=metric.current_version,
                unit_id=unit.id,
                canonical_unit_id=unit.id if method == "zero" else None,
                value_numeric=0 if method == "zero" else None,
                canonical_value_numeric=0 if method == "zero" else None,
                value_text="<LOD" if method == "censored" else None,
                method=method,
                quality="good",
            )
            record_assay_unit_evidence(
                result, metric, unit, unit, catalogue_fingerprint=fingerprint
            )
            db.add(result)
        measurement = db.scalar(
            select(Measurement).where(Measurement.run_id == run.id).order_by(Measurement.time_hours)
        )
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        alias = AssayResult(
            id=uuid4(),
            run_id=run.id,
            sample_id=sample.id,
            data_source_id=normalized.data_source_id,
            acquisition_id=measurement.acquisition_id,
            acquisition_source_segment_id=measurement.acquisition_source_segment_id,
            observation_origin=measurement.observation_origin,
            measurement_id=measurement.id,
            measurement_type_id=metric.id,
            measurement_type_version=metric.current_version,
            unit_id=unit.id,
            canonical_unit_id=unit.id,
            value_numeric=1,
            canonical_value_numeric=1,
            method="projection",
            quality="good",
        )
        record_assay_unit_evidence(alias, metric, unit, unit, catalogue_fingerprint=fingerprint)
        db.add(alias)
        db.commit()
    for method in ("zero", "censored", "projection"):
        payload = fixture.spec.model_dump(mode="json")
        payload["input"] = {
            "metric_id": str(fixture.spec.input.metric_id),
            "source_kind": "assay_results",
            "assay_method": method,
        }
        fixture.spec = ScientificSpecV1.model_validate(payload)
        prepared, _ = prepare(fixture)
        assert prepared.context.selected_count == 1
        if method == "zero":
            assert prepared.context.result.value == 0
            assert prepared.context.result.accounting.included == 1
            assert not prepared.sources
        elif method == "censored":
            assert prepared.context.result.value is None
            assert prepared.context.result.accounting.missing_value == 1
            assert not prepared.sources
        else:
            assert prepared.context.result.value is None
            assert prepared.context.resolver_exclusions == {"projection_alias": 1}


@pytest.mark.integration
@pytest.mark.parametrize("oversized", ["record", "catalogue"])
def test_retained_limits_reject_complete_inputs_without_truncation(scalar_fixture, oversized):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        if oversized == "record":
            measurement = db.scalar(select(Measurement).where(Measurement.run_id == fixture.run_id))
            metadata = dict(measurement.measurement_metadata)
            metadata["scientific_unit_review"] = {
                **metadata["scientific_unit_review"],
                "oversized_evidence": "x" * (5 * 1024**2),
            }
            measurement.measurement_metadata = metadata
            rewrite_run_channels(db, fixture.run_id)
        else:
            db.get(MeasurementType, fixture.spec.input.metric_id).description = "x" * (6 * 1024**2)
        db.commit()
    with pytest.raises(RetainedStorageError, match=f"retained_{oversized}_limit"):
        prepare(fixture)
    with Session(fixture.engine) as db:
        assert db.query(AnalysisRun).count() == 0


@pytest.mark.integration
def test_storage_accounting_commit_remains_inside_wall_clock_budget(scalar_fixture, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(budget_module, "monotonic", lambda: clock[0])
    with ExitStack() as transaction:
        db = transaction.enter_context(storage_transaction(scalar_fixture.engine))
        assert db.scalar(text("SELECT 1")) == 1
        clock[0] = 6.0
        with pytest.raises(budget_module.TransactionBudgetExceeded):
            transaction.close()


@pytest.mark.integration
@pytest.mark.parametrize("overflow", [False, True])
def test_output_conversion_uses_frozen_exact_affine_chain(scalar_fixture, overflow):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        unit = Unit(
            id=uuid4(),
            symbol="synthetic_affine",
            name="Synthetic affine output",
            unit_type="concentration",
            base_unit_id=fixture.spec.output.unit_id,
        )
        unit.set_conversion_factor(Fraction(1, 10**18) if overflow else Fraction(1, 2))
        unit.set_conversion_offset(Fraction(0) if overflow else Fraction(10))
        db.add(unit)
        db.flush()
        fingerprints = unit_evidence_fingerprints(db)
        for row in db.scalars(select(Measurement).where(Measurement.run_id == fixture.run_id)):
            metadata = dict(row.measurement_metadata)
            metadata["scientific_unit_review"] = {
                **metadata["scientific_unit_review"],
                "catalogue_fingerprint": fingerprints[str(row.measurement_type_id)],
            }
            row.measurement_metadata = metadata
            if overflow and row.value_numeric == 1:
                row.value_numeric = 1e308
        rewrite_run_channels(db, fixture.run_id)
        db.commit()
        definitions = catalogue_snapshot(
            list(db.scalars(select(MeasurementType))),
            list(db.scalars(select(Unit))),
            list(db.scalars(select(UnitAlias))),
        )
        fixture.plan = fixture.plan.model_copy(
            update={"expected_catalogue_digest": definitions["catalogue_digest"]}
        )
        payload = fixture.spec.model_dump(mode="json")
        payload["output"]["unit_id"] = str(unit.id)
        fixture.spec = ScientificSpecV1.model_validate(payload)
    prepared, _ = prepare(fixture)
    records = [
        record
        for chunk in prepared.chunks
        if chunk.kind == "observations"
        for record in _chunk_records(fixture.root, chunk, lambda: None)
    ]
    if overflow:
        assert prepared.context.result.reason == "non_finite_value"
        assert prepared.context.result.accounting.non_finite == 1
        assert any(
            record.output_value and record.output_value.kind == "overflow" for record in records
        )
    else:
        assert prepared.context.result.value == -16
        first = next(record for record in records if record.canonical_value.decode() == 1)
        assert first.output_value.decode() == -18
        assert first.reported_value.decode() == 1
        assert first.normalized_value.decode() == 1


@pytest.fixture
def retained_matrix(scalar_fixture, monkeypatch):
    fixture = scalar_fixture
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    with Session(fixture.engine) as db:
        registration, _ = register_pilot_plan(
            db, plan=fixture.plan, operator="Synthetic matrix test", activate=True
        )
        plan_id = registration.id
        db.commit()
    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/experiments",
                json={"name": "Retained study", "experiment_type": "optimization"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert created.status_code == 201, created.text
            experiment_id = UUID(created.json()["result"]["id"])
            bound = client.post(
                f"/api/experiments/{experiment_id}/runs",
                json={
                    "bindings": [
                        {
                            "run_id": str(fixture.run_id),
                            "unit": {"sample_role": "treatment", "block_label": "A"},
                        }
                    ]
                },
                headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
            )
            assert bound.status_code == 200, bound.text
            defined = _put_responses(
                client,
                experiment_id,
                {
                    "responses": [
                        {
                            "label": "Retained mean",
                            "position": 1,
                            "is_primary": True,
                            "spec": fixture.spec.model_dump(mode="json"),
                        }
                    ]
                },
            )
            assert defined.status_code == 200, defined.text
            version = _versions(client, experiment_id)["Retained mean"]["active_spec"]
            admitted = _recompute(
                client,
                experiment_id,
                {"run_ids": [str(fixture.run_id)], "spec_version_ids": [version["id"]]},
            )
            assert admitted.status_code == 202, admitted.text
    finally:
        app.dependency_overrides.clear()
    prepared, guard = prepare(fixture)
    published = publish(fixture, prepared, guard)
    with Session(fixture.engine) as db:
        job = db.scalar(select(ResponseJob).where(ResponseJob.experiment_id == experiment_id))
        db.add(
            ExperimentResponseResult(
                workspace_id=job.workspace_id,
                experiment_id=experiment_id,
                response_id=job.response_id,
                run_id=job.run_id,
                spec_version_id=job.spec_version_id,
                spec_version=version["version"],
                analysis_run_id=published.execution_id,
                analysis_result_id=published.result_id,
                input_manifest_id=published.manifest_id,
                job_id=job.id,
                method=job.method,
                implementation_digest=job.implementation_digest,
                run_data_revision=published.run_revision,
                catalogue_epoch=published.catalog_epoch,
                plan_registration_id=plan_id,
                plan_digest=job.plan_digest,
            )
        )
        db.commit()
    alternate = publish(fixture, *prepare(fixture))
    contested, contested_guard = prepare(fixture)
    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            other = client.post(
                "/api/experiments",
                json={"name": "Alternate study", "experiment_type": "optimization"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert other.status_code == 201, other.text
            other_id = UUID(other.json()["result"]["id"])
            defined = _put_responses(
                client,
                other_id,
                {
                    "responses": [
                        {
                            "label": "Alternate mean",
                            "position": 1,
                            "is_primary": True,
                            "spec": fixture.spec.model_dump(mode="json"),
                        }
                    ]
                },
            )
            assert defined.status_code == 200, defined.text
            alternate_response = _versions(client, other_id)["Alternate mean"]
            alternate_response_id = UUID(alternate_response["id"])
            alternate_spec_version_id = UUID(alternate_response["active_spec"]["id"])
    finally:
        app.dependency_overrides.clear()
    queries = []

    def reject_observations(_conn, _cursor, statement, *_args):
        lowered = statement.lower()
        assert not any(
            f"from {table}" in lowered or f"join {table}" in lowered
            for table in (
                "measurements",
                "measurements_raw",
                "measurements_normalized",
                "assay_results",
                "scientific_manifest_chunks",
                "scientific_manifest_sources",
            )
        )
        queries.append(lowered)

    def no_evaluation(*_args, **_kwargs):
        pytest.fail("Prepared reads cannot evaluate or traverse retained input files")

    authenticate_files = execution.assert_retained_file_unchanged
    monkeypatch.setattr(execution, "evaluate", no_evaluation)
    monkeypatch.setattr(execution, "assert_retained_file_unchanged", no_evaluation)

    def read(summary=False):
        event.listen(fixture.engine, "before_cursor_execute", reject_observations)
        try:
            with scientific_read_session(fixture.engine) as db:
                if summary:
                    return read_study_summary(
                        db,
                        DEVELOPMENT_SANDBOX_ID,
                        experiment_id,
                        PreparedSelection(),
                        SummaryOptions(),
                    )
                return prepared_study.read_study_matrix(
                    db, DEVELOPMENT_SANDBOX_ID, experiment_id, PreparedSelection()
                )
        finally:
            event.remove(fixture.engine, "before_cursor_execute", reject_observations)

    return SimpleNamespace(
        fixture=fixture,
        experiment_id=experiment_id,
        published=published,
        alternate=alternate,
        contested=contested,
        contested_guard=contested_guard,
        alternate_response_id=alternate_response_id,
        alternate_spec_version_id=alternate_spec_version_id,
        queries=queries,
        reject_observations=reject_observations,
        no_evaluation=no_evaluation,
        authenticate_files=authenticate_files,
        read=read,
    )


@pytest.fixture
def completed_retained_matrix(retained_matrix):
    fixture = retained_matrix.fixture
    experiment_id = retained_matrix.experiment_id
    with Session(fixture.engine) as db:
        study = db.get(Experiment, experiment_id)
        study.name = "Renamed context"
        study.record_revision += 1
        study.context_revision += 1
        db.commit()
    with Session(fixture.engine) as db:
        unit = db.scalar(
            select(ExperimentDesignUnit).where(
                ExperimentDesignUnit.current_run_id == fixture.run_id,
                ExperimentDesignUnit.experiment_id == experiment_id,
            )
        )
        unit.sample_role = "blank"
        study = db.get(Experiment, experiment_id)
        study.record_revision += 1
        study.context_revision += 1
        db.commit()
    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            body = {"action": "complete", "conclusion": "All retained values are current."}
            completed = _transition(client, experiment_id, body)
            assert completed.status_code == 200, completed.text
            snapshot_id = client.get(
                f"/api/experiments/{experiment_id}/completion-snapshots"
            ).json()["snapshots"][0]["id"]
            snapshot_path = f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}"
            frozen = client.get(snapshot_path).json()
            export_path = f"/api/experiments/{experiment_id}/export"
            matrix_params = {"representation": "matrix"}
            history_params = {**matrix_params, "completion_snapshot_id": snapshot_id}
            current_export = client.get(export_path, params=matrix_params)
            original_history = client.get(export_path, params=history_params)
            history_matrix = original_history.json()["matrix"]
            original_history_csv = client.get(
                export_path, params={**history_params, "format": "csv"}
            )
            yield SimpleNamespace(
                client=client,
                body=body,
                snapshot_id=snapshot_id,
                snapshot_path=snapshot_path,
                frozen=frozen,
                export_path=export_path,
                matrix_params=matrix_params,
                history_params=history_params,
                current_export=current_export,
                original_history=original_history,
                history_matrix=history_matrix,
                original_history_csv=original_history_csv,
            )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.integration
def test_prepared_matrix_reads_real_retained_scalar_and_frozen_units_without_observations(
    retained_matrix,
):
    read = retained_matrix.read
    published = retained_matrix.published
    first = read()
    cell = first.rows[0].cells[0]
    assert cell.freshness == "current" and cell.scalar.value == 2.0
    assert cell.latest_job.state == "queued"
    assert cell.analysis_run_id == published.execution_id
    summary = read(summary=True).responses[0]
    assert summary.eligible_count == 1 and summary.blocks[0].statistics.mean == 2.0
    assert summary.members[0].analysis_run_id == published.execution_id


@pytest.mark.integration
def test_prepared_context_changes_preserve_scalar_and_update_summary_eligibility(retained_matrix):
    fixture = retained_matrix.fixture
    experiment_id = retained_matrix.experiment_id
    read = retained_matrix.read
    first = read()
    cell = first.rows[0].cells[0]
    with Session(fixture.engine) as db:
        study = db.get(Experiment, experiment_id)
        study.name = "Renamed context"
        study.record_revision += 1
        study.context_revision += 1
        db.commit()
    renamed = read()
    assert renamed.rows[0].cells[0] == cell
    assert renamed.record_revision != first.record_revision
    assert renamed.context_revision != first.context_revision
    with Session(fixture.engine) as db:
        unit = db.scalar(
            select(ExperimentDesignUnit).where(
                ExperimentDesignUnit.current_run_id == fixture.run_id,
                ExperimentDesignUnit.experiment_id == experiment_id,
            )
        )
        unit.sample_role = "blank"
        study = db.get(Experiment, experiment_id)
        study.record_revision += 1
        study.context_revision += 1
        db.commit()
    after_role = read(summary=True).responses[0]
    assert after_role.eligible_count == 0 and after_role.exclusions == {"blank": 1}
    assert read().rows[0].cells[0] == cell


@pytest.mark.integration
def test_completion_fences_retained_publication_and_replays_pinned_snapshot(
    retained_matrix, monkeypatch
):
    fixture = retained_matrix.fixture
    experiment_id = retained_matrix.experiment_id
    contested = retained_matrix.contested
    contested_guard = retained_matrix.contested_guard
    published = retained_matrix.published
    reject_observations = retained_matrix.reject_observations
    contested_files = tuple(fixture.root / item.storage_key for item in contested.file_proofs)
    frozen_prepare = completion_responses.prepare_study
    refusals = []

    def publish_while_freezing(db, *args, **kwargs):
        with retained_file_exclusion(fixture.root, contested_files):
            with Session(fixture.engine) as other, other.begin():
                other.execute(text("SET LOCAL lock_timeout = '250ms'"))
                publication = execution.begin_retained_publication(
                    other, fixture.actor, contested, storage_root=fixture.root
                )
                with pytest.raises(DBAPIError) as caught:
                    execution.publish_retained_scalar(
                        other, publication, contested_guard, audit=AuditContext.test(fixture.actor)
                    )
                assert "from runs" in caught.value.statement.lower()
                refusals.append(caught.value.orig.sqlstate)
        return frozen_prepare(db, *args, **kwargs)

    app.dependency_overrides[require_auth] = lambda: fixture.actor
    try:
        with TestClient(app) as client:
            body = {"action": "complete", "conclusion": "All retained values are current."}
            etag = _etag(client, experiment_id)
            monkeypatch.setattr(completion_responses, "prepare_study", publish_while_freezing)
            event.listen(fixture.engine, "before_cursor_execute", reject_observations)
            try:
                completed = _transition(
                    client, experiment_id, body, key="scalar-complete", etag=etag
                )
            finally:
                event.remove(fixture.engine, "before_cursor_execute", reject_observations)
                monkeypatch.setattr(completion_responses, "prepare_study", frozen_prepare)
            assert completed.status_code == 200, completed.text
            assert refusals == ["55P03"]
            replay = _transition(client, experiment_id, body, key="scalar-complete", etag=etag)
            assert (
                replay.json() == completed.json() and replay.headers["Command-Replayed"] == "true"
            )
            snapshot_id = client.get(
                f"/api/experiments/{experiment_id}/completion-snapshots"
            ).json()["snapshots"][0]["id"]
            snapshot_path = f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}"
            frozen = client.get(snapshot_path).json()
            assert frozen["response_manifest"]["schema_version"] == 2
            assert frozen["response_manifest"]["incomplete_reasons"] == []
            assert frozen["response_manifest"]["matrix"]["rows"][0]["cells"][0][
                "analysis_run_id"
            ] == str(published.execution_id)
            assert frozen["scalar_pins"]["total"] == 1
            assert frozen["scalar_pins"]["pins"][0]["input_manifest_id"] == str(
                published.manifest_id
            )
            page = client.get(snapshot_path, params={"pin_offset": 1, "pin_limit": 1}).json()
            assert page["scalar_pins"] == {"pins": [], "total": 1, "limit": 1, "offset": 1}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.integration
def test_retained_matrix_exports_match_live_and_completion_representations(
    completed_retained_matrix, retained_matrix
):
    experiment_id = retained_matrix.experiment_id
    client = completed_retained_matrix.client
    body = completed_retained_matrix.body
    snapshot_id = completed_retained_matrix.snapshot_id
    frozen = completed_retained_matrix.frozen
    export_path = completed_retained_matrix.export_path
    matrix_params = completed_retained_matrix.matrix_params
    history_params = completed_retained_matrix.history_params

    def json_cells(payload):
        return [
            (
                run["id"],
                cell["response_id"],
                cell["freshness"],
                None if cell["scalar"] is None else cell["scalar"]["value"],
                cell["analysis_result_id"],
            )
            for run in payload["rows"]
            for cell in run["cells"]
        ]

    def csv_cells(body_text):
        return [
            (
                row["run_id"],
                row["response_id"],
                row["freshness"],
                None if row["value"] == "" else float(row["value"]),
                row["analysis_result_id"] or None,
            )
            for row in csv.DictReader(io.StringIO(body_text))
            if row["row_kind"] == "cell"
        ]

    live = client.get(f"/api/experiments/{experiment_id}/matrix")
    assert live.status_code == 200, live.text
    current_export = client.get(export_path, params=matrix_params)
    assert current_export.status_code == 200, current_export.text
    assert current_export.json()["matrix"] == live.json()
    assert current_export.json()["completion"] is None
    assert current_export.headers["Cache-Control"] == "private, no-store"
    current_csv = client.get(export_path, params={**matrix_params, "format": "csv"})
    assert current_csv.status_code == 200, current_csv.text
    assert csv_cells(current_csv.text) == json_cells(live.json())
    original_history = client.get(export_path, params=history_params)
    assert original_history.status_code == 200, original_history.text
    history_matrix = original_history.json()["matrix"]
    assert original_history.json()["completion"] == {
        "id": snapshot_id,
        "conclusion": body["conclusion"],
        "digest": frozen["digest"],
        "created_at": frozen["created_at"],
        "change_id": frozen["change_id"],
        "receipt_id": frozen["receipt_id"],
        "acknowledge_incomplete": False,
        "incomplete_reasons": [],
    }
    revisions = ("record_revision", "context_revision")
    assert {key: value for key, value in history_matrix.items() if key not in revisions} == {
        key: value for key, value in live.json().items() if key not in revisions
    }
    original_history_csv = client.get(export_path, params={**history_params, "format": "csv"})
    assert original_history_csv.status_code == 200, original_history_csv.text
    assert csv_cells(original_history_csv.text) == json_cells(history_matrix)


@pytest.mark.integration
def test_completion_scalar_pins_refuse_mutation_and_mixed_lineage(
    completed_retained_matrix, retained_matrix
):
    fixture = retained_matrix.fixture
    alternate = retained_matrix.alternate
    alternate_response_id = retained_matrix.alternate_response_id
    alternate_spec_version_id = retained_matrix.alternate_spec_version_id
    snapshot_id = completed_retained_matrix.snapshot_id
    with Session(fixture.engine) as db:
        pin = db.query(ExperimentCompletionScalarPin).one()
        pin_values = {
            column.name: getattr(pin, column.name)
            for column in ExperimentCompletionScalarPin.__table__.columns
        }
        for statement in (
            "UPDATE experiment_completion_scalar_pins SET analysis_run_id=:id",
            "DELETE FROM experiment_completion_scalar_pins",
        ):
            with pytest.raises(IntegrityError):
                db.execute(text(statement), {"id": uuid4()})
            db.rollback()
        db.add(ExperimentCompletionScalarPin(**pin_values))
        with pytest.raises(IntegrityError, match="publication transaction"):
            db.flush()
        db.rollback()
        saved = db.get(ExperimentCompletionSnapshot, UUID(snapshot_id))
        snapshot_values = {
            column.name: getattr(saved, column.name)
            for column in ExperimentCompletionSnapshot.__table__.columns
        }
        revisions = count(saved.record_revision + 100)

        def publishing_snapshot():
            revision = next(revisions)
            values = {**snapshot_values, "id": uuid4(), "record_revision": revision}
            values["response_manifest"] = json.loads(json.dumps(saved.response_manifest))
            values["response_manifest"]["matrix"]["record_revision"] = str(revision)
            db.add(ExperimentCompletionSnapshot(**values))
            db.flush()
            return values["id"]

        for substitution, constraint in (
            ({"response_id": alternate_response_id}, "completion_scalar_pin_spec_fkey"),
            ({"spec_version_id": alternate_spec_version_id}, "completion_scalar_pin_spec_fkey"),
            ({"analysis_result_id": alternate.result_id}, "completion_scalar_pin_result_fkey"),
            ({"input_manifest_id": alternate.manifest_id}, "completion_scalar_pin_manifest_fkey"),
        ):
            db.add(
                ExperimentCompletionScalarPin(
                    **{**pin_values, "snapshot_id": publishing_snapshot(), **substitution}
                )
            )
            with pytest.raises(IntegrityError) as caught:
                db.flush()
            assert caught.value.orig.sqlstate == "23503"
            assert caught.value.orig.diag.constraint_name == constraint
            db.rollback()
        for substitution, refusal, deferred in (
            ({"workspace_id": COMPANY_HISTORY_ID}, "publication transaction", False),
            (
                {
                    "analysis_run_id": alternate.execution_id,
                    "analysis_result_id": alternate.result_id,
                    "input_manifest_id": alternate.manifest_id,
                },
                "do not match retained manifest",
                True,
            ),
        ):
            db.add(
                ExperimentCompletionScalarPin(
                    **{**pin_values, "snapshot_id": publishing_snapshot(), **substitution}
                )
            )
            if deferred:
                db.flush()
            check = db.commit if deferred else db.flush
            with pytest.raises(IntegrityError, match=refusal) as caught:
                check()
            assert caught.value.orig.sqlstate == "23514"
            db.rollback()
        assert db.query(ExperimentCompletionSnapshot).count() == 1
        assert db.query(ExperimentCompletionScalarPin).count() == 1


@pytest.mark.integration
def test_republished_and_stale_values_preserve_completion_history(
    completed_retained_matrix, retained_matrix, monkeypatch
):
    fixture = retained_matrix.fixture
    experiment_id = retained_matrix.experiment_id
    published = retained_matrix.published
    contested = retained_matrix.contested
    contested_guard = retained_matrix.contested_guard
    authenticate_files = retained_matrix.authenticate_files
    no_evaluation = retained_matrix.no_evaluation
    queries = retained_matrix.queries
    read = retained_matrix.read
    client = completed_retained_matrix.client
    body = completed_retained_matrix.body
    snapshot_path = completed_retained_matrix.snapshot_path
    frozen = completed_retained_matrix.frozen
    export_path = completed_retained_matrix.export_path
    matrix_params = completed_retained_matrix.matrix_params
    history_params = completed_retained_matrix.history_params
    current_export = completed_retained_matrix.current_export
    original_history = completed_retained_matrix.original_history
    history_matrix = completed_retained_matrix.history_matrix
    original_history_csv = completed_retained_matrix.original_history_csv
    queries.clear()
    cell = read().rows[0].cells[0]
    baseline_queries = len(queries)
    frozen_symbol = cell.evidence.output_unit.symbol
    reopened = _transition(client, experiment_id, {"action": "reopen", "reason": "Continue"})
    assert reopened.status_code == 200, reopened.text
    monkeypatch.setattr(execution, "assert_retained_file_unchanged", authenticate_files)
    try:
        republished = publish(fixture, contested, contested_guard)
    finally:
        monkeypatch.setattr(execution, "assert_retained_file_unchanged", no_evaluation)
    with Session(fixture.engine) as db:
        pointer = db.query(ExperimentResponseResult).filter_by(experiment_id=experiment_id).one()
        pointer.analysis_run_id = republished.execution_id
        pointer.analysis_result_id = republished.result_id
        pointer.input_manifest_id = republished.manifest_id
        db.commit()
    moved = read().rows[0].cells[0]
    assert moved.freshness == "current" and moved.scalar == cell.scalar
    assert moved.analysis_run_id == republished.execution_id != published.execution_id
    assert client.get(snapshot_path).json() == frozen
    assert frozen["scalar_pins"]["pins"][0]["analysis_run_id"] == str(published.execution_id)
    cell = moved
    with Session(fixture.engine) as db:
        for index in range(100):
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=fixture.run_id,
                    measurement_type_id=fixture.spec.input.metric_id,
                    unit_id=fixture.spec.output.unit_id,
                    value_numeric=1000.0 + index,
                    time_hours=10.0 + index,
                    quality="good",
                )
            )
        db.get(Run, fixture.run_id).data_revision += 1
        db.get(Run, fixture.run_id).name = "Renamed execution"
        db.get(Experiment, experiment_id).name = "Renamed after completion"
        relabelled = db.scalar(
            select(ExperimentDesignUnit).where(
                ExperimentDesignUnit.current_run_id == fixture.run_id,
                ExperimentDesignUnit.experiment_id == experiment_id,
            )
        )
        relabelled.label, relabelled.block_label = "Relabelled after completion", "Z"
        db.get(Unit, fixture.spec.output.unit_id).symbol = "Changed label"
        db.commit()
    queries.clear()
    stale = read().rows[0].cells[0]
    assert len(queries) == baseline_queries
    assert stale.freshness == "stale" and "run_changed" in stale.freshness_reasons
    assert "catalogue_changed" in stale.freshness_reasons
    assert stale.scalar == cell.scalar and stale.analysis_run_id == cell.analysis_run_id
    assert stale.evidence.output_unit.symbol == frozen_symbol
    assert client.get(snapshot_path).json() == frozen
    refused = _transition(client, experiment_id, body)
    assert refused.status_code == 409 and refused.json()["detail"]["reasons"] == ["stale_response"]
    acknowledged = _transition(
        client,
        experiment_id,
        {**body, "acknowledge_incomplete": True, "reason": "Retain prior measurement generation."},
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert client.get(snapshot_path).json() == frozen
    assert client.get(export_path, params=history_params).content == original_history.content
    assert (
        client.get(export_path, params={**history_params, "format": "csv"}).content
        == original_history_csv.content
    )
    assert history_matrix["experiment_name"] == "Renamed context"
    assert history_matrix["rows"][0]["name"] == "Synthetic retained fixture"
    assert history_matrix["rows"][0]["unit"]["block_label"] == "A"
    assert history_matrix["rows"][0]["cells"][0]["analysis_run_id"] == str(published.execution_id)
    assert (
        history_matrix["rows"][0]["cells"][0]["evidence"]["output_unit"]["symbol"] == frozen_symbol
    )
    changed = client.get(export_path, params=matrix_params)
    assert changed.status_code == 200, changed.text
    assert changed.content != current_export.content
    assert changed.json()["matrix"]["experiment_name"] == "Renamed after completion"
    assert changed.json()["matrix"]["rows"][0]["name"] == "Renamed execution"
    assert changed.json()["matrix"]["rows"][0]["unit"]["block_label"] == "Z"
    assert changed.json()["matrix"]["rows"][0]["cells"][0]["freshness"] == "stale"
    assert changed.json()["matrix"]["rows"][0]["cells"][0]["analysis_run_id"] == str(
        republished.execution_id
    )


class SyntheticPreparationGuard:
    def __init__(self):
        self.connection = None
        self.closed = False
        self.checks = 0

    def register_backend(self, connection):
        self.connection = connection
        assert connection.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
        assert (
            connection.execute(text("SHOW transaction_isolation")).scalar_one() == "repeatable read"
        )

    def clear_backend(self):
        assert self.connection is None or self.connection.closed
        self.closed = True

    def check_active(self):
        self.checks += 1


def preview(fixture, spec=None):
    guard = SyntheticPreparationGuard()
    context, sources = execution.prepare_scalar_preview(
        fixture.engine,
        fixture.actor,
        fixture.run_id,
        spec or fixture.spec,
        guard,
        catalogue_plan=fixture.plan,
        storage_root=fixture.root,
        deadline_monotonic=monotonic() + 60,
    )
    return context, sources, guard


def retained(fixture, spec=None):
    prepared, _guard = prepare(SimpleNamespace(**{**vars(fixture), "spec": spec or fixture.spec}))
    return prepared


def _domain_counts(engine):
    models = (
        AnalysisRun,
        AnalysisResult,
        ScientificInputManifest,
        ScientificManifestChunk,
        ScientificManifestSource,
        ScientificBlob,
        ScientificStorageReservation,
        AuditLog,
    )
    with Session(engine) as db:
        return {model.__name__: db.query(model).count() for model in models}


@pytest.mark.integration
@pytest.mark.parametrize("method", ["min:v1", "max:v1", "sample_mean:v1", "last:v1"])
def test_a_preview_and_a_retained_scalar_agree_on_every_parameterless_method(
    scalar_fixture, method
):
    fixture = scalar_fixture
    spec = fixture.spec.model_copy(
        update={"calculation": fixture.spec.calculation.model_copy(update={"method": method})}
    )
    context, sources, guard = preview(fixture, spec)
    prepared = retained(fixture, spec)
    assert guard.closed and guard.checks >= 4
    assert context.result == prepared.context.result
    assert context.selected_count == prepared.context.selected_count == 4
    assert context.resolver_exclusions == prepared.context.resolver_exclusions
    assert dict(context) == {
        key: value for key, value in dict(prepared.context).items() if key != "reservation_id"
    }
    assert [(item.data_source_id, item.role, item.sha256) for item in sources] == [
        (item.data_source_id, item.role, item.sha256) for item in prepared.sources
    ]


@pytest.mark.integration
def test_a_preview_and_a_retained_scalar_agree_on_the_event_value_method(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        run = db.get(Run, fixture.run_id)
        db.add(
            RunEvent(
                id=uuid4(),
                run_id=run.id,
                event_type="induction",
                event_ts_utc=run.origin_ts_utc + timedelta(hours=1),
                time_source="manual",
            )
        )
        db.commit()
    spec = ScientificSpecV1.model_validate(
        {
            "input": {
                "metric_id": str(fixture.spec.input.metric_id),
                "source_kind": "measurements",
            },
            "selection": {
                "window": {
                    "kind": "event",
                    "event": {"policy": "unique_event_type:v1", "event_type": "induction"},
                }
            },
            "calculation": {
                "method": "event_value:v1",
                "parameters": {"selection": "nearest", "tolerance_hours": 2.0},
            },
            "output": {"unit_id": str(fixture.spec.output.unit_id)},
        }
    )
    context, _sources, _guard = preview(fixture, spec)
    prepared = retained(fixture, spec)
    assert context.result == prepared.context.result
    assert context.result.method == "event_value:v1"
    assert context.window == prepared.context.window


@pytest.mark.integration
def test_a_preview_keeps_the_true_outcome_of_an_incompatible_output_unit(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        foreign = db.scalar(select(Unit.id).where(Unit.symbol == "h"))
    spec = fixture.spec.model_copy(
        update={"output": fixture.spec.output.model_copy(update={"unit_id": foreign})}
    )
    context, _sources, _guard = preview(fixture, spec)
    prepared = retained(fixture, spec)
    assert context.output_unit_reason is not None
    assert context.result == prepared.context.result
    assert context.result.outcome != "value"


@pytest.mark.integration
def test_a_preview_keeps_the_true_outcome_of_an_ambiguous_acquisition(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        establish_scientific_read_fixture(db, run_ids=[fixture.run_id], new_acquisition=True)
        db.commit()
    context, _sources, _guard = preview(fixture)
    prepared = retained(fixture)
    assert context.acquisition_reason == prepared.context.acquisition_reason
    assert context.eligible_acquisition_count == prepared.context.eligible_acquisition_count
    assert context.result == prepared.context.result


@pytest.mark.integration
def test_a_preview_keeps_the_true_outcome_of_a_missing_acquisition_binding(scalar_fixture):
    fixture = scalar_fixture
    spec = ScientificSpecV1.model_validate(
        {
            **fixture.spec.model_dump(mode="json"),
            "input": {
                **fixture.spec.input.model_dump(mode="json"),
                "acquisition_selection": {
                    "policy": "explicit_per_run:v1",
                    "bindings": [{"run_id": str(uuid4()), "acquisition_id": str(uuid4())}],
                },
            },
        }
    )
    context, _sources, _guard = preview(fixture, spec)
    prepared = retained(fixture, spec)
    assert context.acquisition is None
    assert context.acquisition_reason == prepared.context.acquisition_reason
    assert context.result == prepared.context.result


@pytest.mark.integration
def test_a_preview_writes_no_evidence_reservation_execution_or_audit_row(scalar_fixture):
    fixture = scalar_fixture
    before = _domain_counts(fixture.engine)
    files = sorted(path.name for path in fixture.root.rglob("*") if path.is_file())
    context, sources, _guard = preview(fixture)
    assert context.result.outcome == "value" and sources
    assert _domain_counts(fixture.engine) == before
    assert sorted(path.name for path in fixture.root.rglob("*") if path.is_file()) == files


@pytest.mark.integration
@pytest.mark.parametrize("path", ["preview", "durable"])
def test_an_input_above_the_row_limit_refuses_before_its_points_are_read(
    scalar_fixture, monkeypatch, path
):
    fixture = scalar_fixture
    fetched = []
    original = channel_cells.fetch_stored_channels

    def fetch(*args, **kwargs):
        fetched.append(kwargs)
        return original(*args, **kwargs)

    def run(limit):
        monkeypatch.setattr(execution, "PREVIEW_ROW_LIMIT", limit)
        monkeypatch.setattr(
            execution, "RETAINED_BUDGET", replace(execution.RETAINED_BUDGET, row_limit=limit)
        )
        return preview(fixture) if path == "preview" else prepare(fixture)

    monkeypatch.setattr(channel_cells, "fetch_stored_channels", fetch)
    with pytest.raises(RetainedStorageError, match="retained_observation_limit"):
        run(3)
    assert not fetched
    assert _domain_counts(fixture.engine)["AnalysisRun"] == 0
    run(4)
    assert len(fetched) == 1


@pytest.mark.integration
def test_an_input_the_chunks_cannot_hold_refuses_before_its_points_are_read(
    scalar_fixture, monkeypatch
):
    fetched = []
    original = channel_cells.fetch_stored_channels

    def fetch(*args, **kwargs):
        fetched.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(channel_cells, "fetch_stored_channels", fetch)
    monkeypatch.setattr(execution, "CHUNKED_OBSERVATIONS", 3)
    with pytest.raises(RetainedStorageError, match="retained_chunk_limit"):
        prepare(scalar_fixture)
    assert not fetched
    assert _domain_counts(scalar_fixture.engine)["AnalysisRun"] == 0
    preview(scalar_fixture)
    monkeypatch.setattr(execution, "CHUNKED_OBSERVATIONS", 4)
    prepare(scalar_fixture)
    assert len(fetched) == 2


def test_no_observation_is_smaller_than_the_record_the_chunk_count_assumes():
    absent = RetainedNumber.encode(None)
    shortest = {"assay_method": "", "value_text": "", "unit_resolution": "", "metric_version": 0}
    smallest = RetainedObservation(
        **{
            name: shortest.get(name)
            for name in RetainedObservation.model_fields
            if name not in {"schema_version", "kind"}
        }
        | dict.fromkeys(
            (
                "reported_value",
                "normalized_value",
                "canonical_value",
                "native_time_hours",
                "evaluation_time_hours",
            ),
            absent,
        )
        | {
            "quality": "bad",
            "exclusion": "projection_alias",
            "unit_evidence": {},
            "unit_review": {},
        }
    )
    encoded = canonical_bytes(smallest.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    assert len(encoded) + 1 > execution.LEAST_OBSERVATION_BYTES


@pytest.mark.integration
def test_the_interactive_budget_actually_bounds_the_preview_transaction(
    scalar_fixture, monkeypatch
):
    """The documented interactive row must reach PostgreSQL, not just the constants file."""
    budgets = []
    original = execution.transaction_budget

    def record(connection, **kwargs):
        budgets.append(kwargs)
        return original(connection, **kwargs)

    monkeypatch.setattr(execution, "transaction_budget", record)
    preview(scalar_fixture)
    assert len(budgets) == 1
    assert budgets[0]["statement_timeout_ms"] == 5_000
    assert budgets[0]["lock_timeout_ms"] == 250
    assert 0 < budgets[0]["timeout_ms"] <= 60_000
    budgets.clear()
    retained(scalar_fixture)
    assert budgets[0]["statement_timeout_ms"] == 300_000
    assert budgets[0]["timeout_ms"] == 600_000


@pytest.mark.integration
@pytest.mark.parametrize(
    ("limit", "ceiling", "refusal"),
    [
        pytest.param("MAX_CHUNK_BYTES", 8, "retained_record_limit", id="provenance-record"),
        pytest.param("MAX_CONTEXT_BYTES", 16, "retained_context_limit", id="context"),
    ],
)
def test_a_preview_refuses_an_oversized_input_exactly_as_the_durable_path_does(
    scalar_fixture, monkeypatch, limit, ceiling, refusal
):
    """Preview keeps no evidence, but it must not admit inputs the durable path refuses."""
    monkeypatch.setattr(execution, limit, ceiling)
    with pytest.raises(RetainedStorageError) as previewed:
        preview(scalar_fixture)
    with pytest.raises(RetainedStorageError) as published:
        retained(scalar_fixture)
    assert str(previewed.value) == str(published.value) == refusal
    assert _domain_counts(scalar_fixture.engine)["AnalysisRun"] == 0


@pytest.mark.integration
def test_a_preview_cannot_succeed_where_the_durable_chunk_ceiling_refuses(
    scalar_fixture, monkeypatch
):
    """The 512-chunk ceiling bounds retained evidence, which a preview never accumulates.

    Rather than make a preview encode every record just to count bytes it will not keep,
    which would spend its ten-second budget on accounting, the preview is bounded by its
    own eligible-row cap. What must hold is that it never returns a scalar for an input
    the durable path refuses on that ceiling.
    """
    monkeypatch.setattr(execution._ChunkWriter, "append", _refuse_after_one_chunk())
    with pytest.raises(RetainedStorageError, match="retained_chunk_limit"):
        retained(scalar_fixture)
    monkeypatch.setattr(execution, "PREVIEW_ROW_LIMIT", 1)
    with pytest.raises(RetainedStorageError, match="retained_observation_limit"):
        preview(scalar_fixture)


def _refuse_after_one_chunk():
    original = execution._ChunkWriter.append

    def append(self, record):
        if len(self.chunks) >= 1:
            raise RetainedStorageError("retained_chunk_limit")
        return original(self, record)

    return append


@pytest.mark.integration
def test_timestamp_only_assay_last_is_stable_when_origin_is_redeclared(scalar_fixture):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        run = db.get(Run, fixture.run_id)
        metric = db.get(MeasurementType, fixture.spec.input.metric_id)
        unit = db.get(Unit, metric.default_unit_id)
        sample = create_sample(
            db,
            run_id=run.id,
            run_origin=run.origin_ts_utc,
            sample_code="timestamp-only",
            sample_ts_utc=run.origin_ts_utc + timedelta(hours=2),
        )
        create_assay_result(
            db,
            workspace_id=run.workspace_id,
            sample=sample,
            metric=metric,
            unit=unit,
            resolver=load_unit_resolver(db),
            catalogue_fingerprint=unit_evidence_fingerprints(db)[str(metric.id)],
            value_numeric=7,
        )
        bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
        assert sample.sample_time_hours == 2.0
        db.commit()
    payload = fixture.spec.model_dump(mode="json")
    payload["input"] = {
        "metric_id": str(fixture.spec.input.metric_id),
        "source_kind": "assay_results",
    }
    payload["calculation"]["method"] = "last:v1"
    fixture.spec = ScientificSpecV1.model_validate(payload)
    before = retained(fixture)
    assert before.context.result.value == 7
    with Session(fixture.engine) as db:
        run = db.get(Run, fixture.run_id)
        result = declare_run_origin(db, run, run.origin_ts_utc)
        assert not result.changed and result.rows_rebased == 0
        db.commit()
    after = retained(fixture)
    assert after.context.result == before.context.result


def test_rate_replay_uses_retained_basis_values_and_preserves_legacy_unit_shape():
    from app.schemas.retained_inputs import (
        RetainedObservation,
        RetainedScalarResult,
        RetainedWindow,
    )
    from app.services.scientific_methods import evaluate

    run_id, acquisition_id, basis_id, output_id, metric_id = [uuid4() for _ in range(5)]
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": metric_id, "source_kind": "measurements"},
            "calculation": {
                "method": "rate:v1",
                "parameters": {"fit": "log_linear", "input_basis": {"unit_id": basis_id}},
            },
            "output": {"unit_id": output_id},
        }
    )
    records = []
    for time, value in [(0.0, 1.0), (1.0, 2.0), (3.0, 8.0)]:
        fields = {
            name: None
            for name in RetainedObservation.model_fields
            if RetainedObservation.model_fields[name].is_required()
        }
        fields.update(
            acquisition_id=acquisition_id,
            origin={"kind": "manual_entry", "entry_id": uuid4()},
            quality="good",
            reported_value=RetainedNumber.encode(value),
            normalized_value=RetainedNumber.encode(value),
            canonical_value=RetainedNumber.encode(value),
            output_value=RetainedNumber.encode(value),
            native_time_hours=RetainedNumber.encode(time),
            evaluation_time_hours=RetainedNumber.encode(time),
        )
        record = RetainedObservation.model_validate(fields)
        records.append(
            RetainedObservation.model_validate_json(
                canonical_bytes(record.model_dump(mode="json"), ASCII_COMPACT_FINITE)
            )
        )
    result = RetainedScalarResult.from_result(
        evaluate(
            spec,
            execution._input(
                run_id,
                spec,
                SimpleNamespace(id=acquisition_id),
                None,
                None,
                RetainedWindow(kind="all"),
                (execution._observation(record) for record in records),
            ),
        )
    )
    assert result.value == pytest.approx(0.6931471805599453, abs=1e-15)
    assert result.fit.n == 3 and result.fit.r_squared == pytest.approx(1, abs=1e-15)
    assert result.evaluator_version == 2 and result.fit.standard_error_reason is None
    unit = Unit(id=basis_id, symbol="basis", base_unit_id=None)
    payload = execution.retained_units({basis_id: unit})[0].model_dump(mode="json")
    assert set(payload) == {
        "id",
        "symbol",
        "base_unit_id",
        "factor_numerator",
        "factor_denominator",
        "offset_numerator",
        "offset_denominator",
    }


@pytest.mark.integration
def test_rate_preview_retained_replay_and_relation_epoch(scalar_fixture):
    from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
    from app.services.scientific_catalog import read_catalog_epoch
    from app.services.scientific_rate_units import set_rate_unit

    fixture = scalar_fixture
    basis_id = fixture.spec.output.unit_id
    with Session(fixture.engine) as db:
        output_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L/h"))
        fingerprint = scientific_catalog_fingerprint(db)
        epoch = read_catalog_epoch(db)
        pin = RateUnitPin(output_unit_id=output_id, numerator_unit_id=basis_id)
        set_rate_unit(db, pin, operator="Fixture author", rationale="Independent rate golden")
        assert read_catalog_epoch(db) == epoch + 1
        assert scientific_catalog_fingerprint(db) == fingerprint
        rows = db.scalars(
            select(Measurement)
            .where(Measurement.run_id == fixture.run_id)
            .order_by(Measurement.time_hours)
        ).all()
        for row, time, value in zip(rows[:3], [0.0, 1.0, 3.0], [1.0, 2.0, 2.0], strict=True):
            row.time_hours, row.value_numeric, row.quality = time, value, "good"
            row.value_condition = "finite"
        rewrite_run_channels(db, fixture.run_id)
        db.get(Run, fixture.run_id).data_revision += 1
        db.commit()
    rate = RateApproval(
        fit="linear",
        input_basis={"unit_id": basis_id},
        output_unit_id=output_id,
        rationale="Independent irregular 2/7 native-hour fixture",
    )
    approval = fixture.plan.metrics[0].model_copy(update={"rate_approvals": [rate]})
    fixture.plan = fixture.plan.model_copy(update={"metrics": [approval], "rate_units": [pin]})
    fixture.spec = ScientificSpecV1.model_validate(
        {
            "input": fixture.spec.input.model_dump(),
            "calculation": {
                "method": "rate:v1",
                "parameters": {"input_basis": {"unit_id": basis_id}},
            },
            "output": {"unit_id": output_id},
        }
    )
    context, _sources, _guard = preview(fixture, fixture.spec)
    prepared, guard = prepare(fixture)
    assert context.result == prepared.context.result
    assert context.result.value == 2 / 7 and context.result.fit.r_squared == 4 / 7
    assert context.result.fit.standard_error == pytest.approx(3**0.5 / 7, rel=1e-15)
    assert context.result.fit.degrees_of_freedom == 1
    assert context.rate.relation == pin and context.rate.approval == rate
    assert context.result.accounting.included == 3 and context.result.accounting.missing_value == 1
    published = publish(fixture, prepared, guard)
    with Session(fixture.engine) as db:
        db.execute(
            text("DELETE FROM scientific_rate_units WHERE output_unit_id=:id"), {"id": output_id}
        )
        db.commit()
    replayed = replay_retained_scalar(
        fixture.engine,
        fixture.actor,
        published.execution_id,
        storage_root=fixture.root,
        checkpoint=lambda: None,
    )
    assert replayed == context.result


@pytest.mark.integration
def test_log_rate_counts_mixed_source_exclusion_and_replays_it(scalar_fixture):
    from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
    from app.services.scientific_rate_units import set_rate_unit

    fixture = scalar_fixture
    basis_id = fixture.spec.output.unit_id
    with Session(fixture.engine) as db:
        inverse = Unit(
            id=uuid4(),
            symbol="test_inverse_hour",
            name="Fixture inverse native hour",
            unit_type="test_rate",
        )
        shifted = Unit(
            id=uuid4(),
            symbol="test_shifted_basis",
            name="Fixture affine source",
            unit_type="concentration",
            base_unit_id=basis_id,
        )
        shifted.set_conversion_factor(Fraction(1))
        shifted.set_conversion_offset(Fraction(5))
        db.add_all([inverse, shifted])
        db.flush()
        pin = RateUnitPin(output_unit_id=inverse.id, numerator_unit_id=None)
        set_rate_unit(db, pin, operator="Fixture author", rationale="Reviewed inverse-hour fixture")
        fingerprints = unit_evidence_fingerprints(db)
        rows = db.scalars(
            select(Measurement)
            .where(Measurement.run_id == fixture.run_id)
            .order_by(Measurement.time_hours)
        ).all()
        for row, time, value in zip(
            rows, [0.0, 1.0, 3.0, 2.0], [1.0, 2.0, 8.0, 100.0], strict=True
        ):
            row.time_hours, row.value_numeric, row.quality = time, value, "good"
            row.value_condition = "finite"
            metadata = dict(row.measurement_metadata)
            metadata["scientific_unit_review"] = {
                **metadata["scientific_unit_review"],
                "catalogue_fingerprint": fingerprints[str(row.measurement_type_id)],
            }
            row.measurement_metadata = metadata
        shifted_column(db, rows[-1], shifted.id)
        rewrite_run_channels(db, fixture.run_id)
        db.get(Run, fixture.run_id).data_revision += 1
        db.flush()
        digest = catalogue_snapshot(
            list(db.scalars(select(MeasurementType))),
            list(db.scalars(select(Unit))),
            list(db.scalars(select(UnitAlias))),
        )["catalogue_digest"]
        shifted_id, inverse_id = shifted.id, inverse.id
        db.commit()
    rate = RateApproval(
        fit="log_linear",
        input_basis={"unit_id": basis_id},
        output_unit_id=inverse_id,
        rationale="Reviewed synthetic ratio-scale basis",
    )
    approval = fixture.plan.metrics[0].model_copy(
        update={"rate_approvals": [rate], "source_unit_ids": [basis_id, shifted_id]}
    )
    fixture.plan = fixture.plan.model_copy(
        update={"metrics": [approval], "rate_units": [pin], "expected_catalogue_digest": digest}
    )
    fixture.spec = ScientificSpecV1.model_validate(
        {
            "input": fixture.spec.input.model_dump(),
            "calculation": {
                "method": "rate:v1",
                "parameters": {"fit": "log_linear", "input_basis": {"unit_id": basis_id}},
            },
            "output": {"unit_id": inverse_id},
        }
    )
    context, _sources, _guard = preview(fixture)
    assert context.result.value == pytest.approx(0.6931471805599453, abs=1e-15)
    assert context.result.fit.n == 3
    assert context.resolver_exclusions == {"log_unit_incompatible": 1}
    assert context.selected_count == 4
    prepared, guard = prepare(fixture)
    assert prepared.context.result == context.result
    assert prepared.context.resolver_exclusions == context.resolver_exclusions
    published = publish(fixture, prepared, guard)
    assert (
        replay_retained_scalar(
            fixture.engine,
            fixture.actor,
            published.execution_id,
            storage_root=fixture.root,
            checkpoint=lambda: None,
        )
        == context.result
    )


@pytest.mark.integration
def test_rate_relation_required_audit_failure_rolls_back_epoch_and_row(scalar_fixture, monkeypatch):
    from app.schemas.catalogue_readiness import RateUnitPin
    from app.services import scientific_rate_units
    from app.services.scientific_catalog import read_catalog_epoch

    fixture = scalar_fixture

    def fail_audit(*args, **kwargs):
        raise RuntimeError("Required audit fixture failure")

    monkeypatch.setattr(scientific_rate_units, "stage_required_audit", fail_audit)
    with Session(fixture.engine) as db:
        output_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L/h"))
        before = read_catalog_epoch(db)
        fingerprint = scientific_catalog_fingerprint(db)
        with pytest.raises(RuntimeError, match="Required audit"):
            scientific_rate_units.set_rate_unit(
                db,
                RateUnitPin(
                    output_unit_id=output_id, numerator_unit_id=fixture.spec.output.unit_id
                ),
                operator="Fixture author",
                rationale="Rollback fixture",
            )
        db.rollback()
        assert read_catalog_epoch(db) == before
        assert scientific_catalog_fingerprint(db) == fingerprint
        assert (
            db.execute(
                text("SELECT output_unit_id FROM scientific_rate_units WHERE output_unit_id=:id"),
                {"id": output_id},
            ).first()
            is None
        )
