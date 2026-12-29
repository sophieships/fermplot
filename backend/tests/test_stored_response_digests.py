"""Response identities keep the bytes stored jobs, previews and retained results carry."""

from types import SimpleNamespace

import pytest

from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.retained_inputs import (
    RetainedAccounting,
    RetainedManifestContext,
    RetainedPlanIdentity,
    RetainedScalarResult,
    RetainedUnit,
    RetainedWindow,
    ScalarSourceEvidence,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import SourceCellOrigin
from app.services import response_history
from app.services.response_dependencies import ResponseDependencies
from app.services.response_input_digests import plan_approval_digest
from app.services.retained_records import _observation as observation_of
from app.services.scientific_methods import Outcome
from app.workers.preview_control import _context_digest as preview_context_digest
from app.workers.preview_control import _input_digest as preview_input_digest
from tests.test_stored_digests import IDENTITY, WHEN, _Document, _observation

pytestmark = pytest.mark.core


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        (None, "25e20fe839fc8aea682067fbe2227a4a125c7e7940efebcf5bf56e46e243c65b"),
        (0.10, "78ff432c6e00f2427ee24aa8213031243abb8550b0bcd4106fbcaa38847b6d5e"),
    ],
)
def test_a_metric_approval_digest_changes_only_with_a_declared_repeat_limit(limit, expected):
    approval = PilotMetricApproval(
        metric_id=IDENTITY,
        canonical_unit_id=IDENTITY,
        source_unit_ids=[IDENTITY],
        absent_unit="withhold",
        rationale="Reviewed method",
        repeat_limit=limit,
    )
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": IDENTITY, "source_kind": "assay_results"},
            "calculation": {"method": "sample_mean:v1"},
            "output": {"unit_id": IDENTITY},
        }
    )
    assert plan_approval_digest(spec, approval, None) == expected


def test_a_response_dependency_identity_is_unchanged():
    dependencies = ResponseDependencies(
        workspace_id=IDENTITY,
        experiment_id=IDENTITY,
        run_id=IDENTITY,
        response_id=IDENTITY,
        spec_version_id=IDENTITY,
        spec_digest="a" * 64,
        method="rate:v1",
        run_data_revision="7",
        catalogue_epoch="3",
        plan_registration_id=IDENTITY,
        plan_digest="b" * 64,
        evaluator_implementation_digest="c" * 64,
        resolver_implementation_digest="d" * 64,
    )
    assert dependencies.digest == (
        "bc6c9d99a19c2986c032ef91a89e7364a0ae957b6f2041ab8508b546915c7bac"
    )


def test_response_preview_identities_are_unchanged():
    source = ScalarSourceEvidence(
        data_source_id=IDENTITY,
        uploaded_file_id=IDENTITY,
        role="original_upload",
        sha256="e" * 64,
        byte_length=12,
    )
    assert preview_input_digest(8, [source]) == (
        "b102a4b2a9315fcd0c55f8a59bcb8f384fbb2c05aed0bad8b4f9b46f3c628bdd"
    )
    context = _Document(name="µ", value=1e20, nested={"b": -0.0, "a": None})
    assert preview_context_digest(context) == (
        "2d735e4f72087531b20be03db672f40f54e57250f9be35f3518d3f30a8ffc74a"
    )


def test_a_retained_observation_origin_id_is_unchanged():
    record = _observation().model_copy(
        update={
            "acquisition_id": IDENTITY,
            "origin": SourceCellOrigin(
                kind="source_cell", data_source_id=IDENTITY, row_index=4, column_name="OD µ"
            ),
        }
    )
    assert observation_of(record).origin_id == (
        '{"column_name":"OD \\u00b5","data_source_id":"3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51",'
        '"kind":"source_cell","row_index":4}'
    )


def test_a_response_history_input_evidence_digest_is_unchanged():
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": IDENTITY, "source_kind": "measurements"},
            "calculation": {"method": "max:v1"},
            "output": {"unit_id": IDENTITY},
        }
    )
    context = RetainedManifestContext(
        workspace_id=IDENTITY,
        run_id=IDENTITY,
        run_revision="7",
        run_origin_ts_utc=None,
        run_origin_kind=None,
        catalogue_fingerprint="d" * 64,
        catalogue_epoch=3,
        plan=RetainedPlanIdentity(
            schema_version=2,
            plan_digest="b" * 64,
            catalogue_digest="d" * 64,
            reviewer="Reviewer",
            reviewed_at=WHEN,
            consumed_approval=PilotMetricApproval(
                metric_id=IDENTITY,
                canonical_unit_id=IDENTITY,
                source_unit_ids=[IDENTITY],
                absent_unit="withhold",
                rationale="Reviewed method",
            ),
        ),
        spec=spec,
        metric={"name": "µ"},
        units=(
            RetainedUnit(
                id=IDENTITY,
                symbol="g/L",
                base_unit_id=None,
                factor_numerator=1,
                factor_denominator=1,
                offset_numerator=0,
                offset_denominator=1,
            ),
        ),
        acquisition=None,
        acquisition_reason=None,
        eligible_acquisition_count=1,
        output_unit_reason=None,
        window=RetainedWindow(kind="all"),
        selected_count=3,
        resolver_exclusions={},
        result=RetainedScalarResult(
            run_id=IDENTITY,
            method="max:v1",
            outcome=Outcome.VALUE,
            accounting=RetainedAccounting(
                quality_excluded=0,
                missing_value=0,
                untimed=0,
                outside_window=0,
                non_finite=0,
                included=3,
            ),
            value=3.0,
            origin_ids=(),
            evaluator_version=3,
            implementation_digest="c" * 64,
        ),
        runtime_python="3.14",
        runtime_implementation="cpython",
        resolver_implementation_digest="e" * 64,
        reservation_id=IDENTITY,
    )
    row = SimpleNamespace(
        job_id=IDENTITY,
        spec_version_id=IDENTITY,
        analysis_run_id=IDENTITY,
        analysis_result_id=IDENTITY,
        input_manifest_id=IDENTITY,
        plan_registration_id=IDENTITY,
        plan_digest="b" * 64,
        implementation_digest="c" * 64,
        method="max:v1",
        created_at=WHEN,
        release=None,
        context=context.model_dump(mode="json"),
        scalar_outputs=context.result.model_dump(mode="json"),
        spec=spec.model_dump(mode="json"),
        input_chunks=[
            {
                "kind": "observations",
                "record_count": 3,
                "sha256": "a" * 64,
                "storage_key": "chunks/µ",
            }
        ],
        input_sources=[{"byte_length": 0, "value": -0.0, "huge": 1e20}],
        ExperimentResponseValueChange=None,
    )
    entry = response_history._entry(row, workspace_id=IDENTITY, run_id=IDENTITY, published={})
    assert entry.science.scalar == context.result
    assert entry.science.input_evidence.observation_count == 3
    assert entry.science.input_evidence.digest == (
        "a2c627cd7a4333de227466bc2d2bf30dcb9df20fdda33ce74fb6470378ab9076"
    )
