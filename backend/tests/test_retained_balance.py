"""Resolve stored balance inputs from the import and entry commands used by labs."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.endpoints import response_preview as preview_endpoint
from app.api.endpoints import upload as upload_endpoint
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile.grammar import canonical_json
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.domain import (
    AssayResult,
    MeasurementType,
    Run,
    ScientificInputManifest,
    ScientificManifestAcquisition,
    ScientificManifestChunk,
    ScientificManifestSource,
    Unit,
)
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.retained_storage import RetainedStorageError
from app.services.run_balance_inputs import load_run_facts
from app.services.scientific_admission import admit_preparation, finish_preparation
from app.services.scientific_balance import evaluate_balance
from app.services.scientific_catalog import metric_identity
from app.services.scientific_methods import Unresolved
from tests.balance_response_fixtures import (
    _author_version,
    _prepare_version,
    _prepared,
    balance_spec,
)
from tests.ingestion_job_fixtures import ingestion_job_loop
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile
from tests.migration_fixtures import _alembic
from tests.response_fixtures import _experiment_with_runs
from tests.retained_execution_fixtures import refresh_fixture_plan
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import replay_retained_balance
from tests.scientific_balance_fixtures import vessel_facts
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration
_ASSAY = "sample_code,sample_time_hours,analyte,value,unit,method,injection\n"


@pytest.fixture
def lab(scalar_fixture, api_client, monkeypatch):
    fixture = scalar_fixture
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(fixture.root))
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", fixture.root)
    client = api_client(principal=fixture.actor)
    experiment, (run_id,), _ = _experiment_with_runs(client, fixture.engine, runs=1)
    with Session(fixture.engine) as db:
        run = db.get_one(Run, run_id)
        run.origin_kind = "declared"
        run.origin_ts_utc = datetime(2026, 1, 1, tzinfo=UTC)
        units = dict(db.execute(select(Unit.symbol, Unit.id)).tuples().all())
        metrics = {}
        for code, unit in [
            ("glucose", "g/L"),
            ("lactate_conc", "g/L"),
            ("sampled_volume", "L"),
            ("vessel_weight", "g"),
            ("broth_density", "g/L"),
        ]:
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.default_unit_id = units[unit]
            metric.is_reviewed = True
            metrics[code] = (metric.id, units[unit])
        db.commit()
    return SimpleNamespace(
        client=client,
        fixture=fixture,
        run=run_id,
        experiment=experiment,
        url=f"/api/runs/{run_id}",
        metrics=metrics,
        units=units,
    )


def _activate(lab, repeat_limit=None):
    with Session(lab.fixture.engine) as db:
        plan = refresh_fixture_plan(db, lab.fixture.plan)
        approvals = [
            PilotMetricApproval(
                metric_id=metric,
                canonical_unit_id=unit,
                absent_unit="withhold",
                source_unit_ids=[unit],
                rationale="Explicit test identity",
                repeat_limit=repeat_limit if code == "glucose" else None,
            )
            for code, (metric, unit) in lab.metrics.items()
        ]
        registration, report = register_pilot_plan(
            db,
            plan=plan.model_copy(update={"metrics": approvals}),
            operator="test operator",
            activate=True,
        )
        assert report["ready"], report["issues"]
        db.commit()
        return registration.id


def _upload(lab, name, rows, *, file_kind="assay", layout=None):
    data = {"run_id": str(lab.run), "file_kind": file_kind}
    if layout is not None:
        data["layout_profile"] = canonical_json(layout)
    reply = lab.client.post(
        "/api/upload",
        headers=keyed({}),
        data=data,
        files={"file": (name, rows.encode(), "text/csv")},
    )
    assert reply.status_code == 202, reply.text
    assert ingestion_job_loop(lab.fixture.engine).run_once()
    job = lab.client.get(f"/api/ingestions/{reply.json()['job_id']}")
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "completed", job.text
    return job.json()["data_source_id"]


def _yield_spec(lab):
    return balance_spec(
        "yield:v1",
        formed_concentration=lab.metrics["lactate_conc"][0],
        consumed_concentration=lab.metrics["glucose"][0],
    )


def _post_preview(lab, spec):
    return lab.client.post(
        f"/api/experiments/{lab.experiment}/responses/preview",
        json={"run_id": str(lab.run), "spec": spec},
    )


def _preview(lab, spec):
    response = _post_preview(lab, spec)
    assert response.status_code == 200, response.text
    return response.json()["snapshot"]["inputs"]


def _retain_graph(lab, prepared):
    context = prepared.context
    with Session(lab.fixture.engine) as db:
        db.add(
            ScientificInputManifest(
                id=prepared.manifest_id,
                workspace_id=context.workspace_id,
                run_id=context.run_id,
                schema_version=2,
                root_sha256=prepared.root_sha256,
                context=context.model_dump(mode="json"),
                observed_count=context.selected_count,
                chunk_count=len(prepared.chunks),
                chunk_bytes=sum(chunk.byte_length for chunk in prepared.chunks),
                source_count=len(prepared.sources),
            )
        )
        db.flush()
        db.add_all(prepared.acquisitions)
        db.add_all(
            [
                ScientificManifestChunk(
                    manifest_id=prepared.manifest_id,
                    workspace_id=context.workspace_id,
                    **chunk.model_dump(exclude={"storage_key", "sha256"}),
                )
                for chunk in prepared.chunks
            ]
        )
        db.flush()
        db.add_all(
            [
                ScientificManifestSource(
                    manifest_id=prepared.manifest_id,
                    workspace_id=context.workspace_id,
                    **source.model_dump(),
                )
                for source in prepared.sources
            ]
        )
        db.commit()


def _replay(lab, prepared):
    fixture = lab.fixture
    return replay_retained_balance(
        fixture.engine,
        fixture.actor,
        prepared.manifest_id,
        storage_root=fixture.root,
        checkpoint=lambda: None,
    )


def test_yield_replays_two_assay_sets_and_censored_residual_after_current_rows_change(lab):
    _upload(
        lab,
        "product.csv",
        _ASSAY + "P0,0,lactate_conc,1,g/L,HPLC,I1\nP10,10,lactate_conc,6,g/L,HPLC,I1\n",
    )
    _upload(
        lab,
        "substrate.csv",
        "Sample,Time (h),Glucose (g/L)\nS0,0,10\nS10,10,<0.1\n",
        layout=profile(
            ["Sample", "Time (h)", "Glucose (g/L)"],
            [SAMPLE_CODE, HOURS, analyte("glucose")],
            target="samples",
        ),
    )
    plan = _activate(lab)
    prepared = _prepared(lab, _yield_spec(lab), plan)
    _retain_graph(lab, prepared)
    with Session(lab.fixture.engine) as db:
        pins = dict(
            db.execute(
                select(
                    ScientificManifestAcquisition.input_key,
                    ScientificManifestAcquisition.acquisition_id,
                ).where(ScientificManifestAcquisition.manifest_id == prepared.manifest_id)
            )
            .tuples()
            .all()
        )
        product, substrate = (lab.metrics[code][0] for code in ("lactate_conc", "glucose"))
        expected = dict(
            db.execute(
                select(AssayResult.measurement_type_id, AssayResult.acquisition_id)
                .where(AssayResult.run_id == lab.run)
                .distinct()
            )
            .tuples()
            .all()
        )
        assert pins == {
            "formed_concentration": expected[product],
            "consumed_concentration": expected[substrate],
        }
        assert pins["formed_concentration"] != pins["consumed_concentration"]
        identities = {
            metric_id: metric_identity(db, db.get_one(MeasurementType, metric_id))
            for metric_id in (product, substrate)
        }
        db.execute(
            update(AssayResult)
            .where(AssayResult.run_id == lab.run, AssayResult.measurement_type_id == product)
            .values(canonical_value_numeric=99)
        )
        db.commit()
    context, inputs = _replay(lab, prepared)
    assert {key: info.selected_count for key, info in context.inputs.items()} == {
        "formed_concentration": 2,
        "consumed_concentration": 2,
    }
    assert sorted(
        (o.time_hours, o.value, o.censoring) for o in inputs["formed_concentration"].observations
    ) == [
        (0, 1, None),
        (10, 6, None),
    ]
    assert sorted(
        (o.time_hours, o.value, o.censoring) for o in inputs["consumed_concentration"].observations
    ) == [
        (0, 10, None),
        (10, 0.1, "left"),
    ]
    facts, channels = vessel_facts(lab.run, uuid4(), [(0, 2), (10, 2)])
    result = evaluate_balance(context.spec, inputs, identities, facts=facts, channels=channels)
    assert result.outcome == "bounded" and result.display_value is None
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx(
        (0.500000, 0.505051), abs=5e-7
    )


@pytest.mark.parametrize(
    ("values", "limit", "expected", "reason"),
    [
        ((5.0, 5.4), None, 5.2, None),
        ((5.0, 6.5), 0.10, 5.75, "repeats_disagree"),
        ((5.0, 6.5), None, 5.75, None),
    ],
)
def test_imported_injections_keep_their_ids_and_applicable_repeat_threshold(
    lab, values, limit, expected, reason
):
    _upload(
        lab,
        "repeats.csv",
        _ASSAY
        + "\n".join(
            f"S10,10,glucose,{value},g/L,HPLC,I{index}" for index, value in enumerate(values, 1)
        )
        + "\n",
    )
    _activate(lab, limit)
    endpoint = lab.client.get(lab.url + "/assay-results")
    assert endpoint.status_code == 200, endpoint.text
    ids = {row["id"] for row in endpoint.json()["assay_results"]}
    snapshot = _preview(lab, _yield_spec(lab))["consumed_concentration"]
    assert (snapshot["selected_count"], snapshot["reason"]) == (2, reason)
    (pooled,) = snapshot["repeat_groups"]
    assert (pooled["value"], pooled["time_hours"]) == (expected, 10.0)
    assert {row["assay_result_id"] for row in pooled["readings"]} == ids
    if values[1] == 6.5:
        (disagreement,) = snapshot["repeat_disagreements"]
        assert disagreement["withheld"] == (limit is not None)
        assert [item["value"] for item in disagreement["readings"]] == [5.0, 6.5]
    else:
        assert snapshot["repeat_disagreements"] == []


def test_typed_samples_at_one_time_each_contribute_a_withdrawal(lab):
    for code, value in [("S10-A", 5.0), ("S10-B", 5.2)]:
        sample = lab.client.post(
            lab.url + "/samples",
            headers=keyed({}),
            json={"sample_code": code, "sample_time_hours": 10, "volume_ml": 50},
        )
        assert sample.status_code == 201, sample.text
        sample_id = sample.json()["result"]["id"]
        reading = lab.client.post(
            f"/api/samples/{sample_id}/assay-results",
            headers=keyed({}),
            json={
                "measurement_type_code": "glucose",
                "unit_symbol": "g/L",
                "method": "HPLC",
                "value_numeric": value,
            },
        )
        assert reading.status_code == 201, reading.text
    _activate(lab)
    snapshot = _preview(lab, _yield_spec(lab))["consumed_concentration"]
    (pooled,) = snapshot["repeat_groups"]
    assert pooled["value"] == 5.1
    assert {row["sample_code"] for row in pooled["readings"]} == {"S10-A", "S10-B"}
    with Session(lab.fixture.engine) as db:
        assert load_run_facts(db, lab.run).withdrawals.withdrawals == ((10.0, 0.05), (10.0, 0.05))


def test_prepare_and_preview_use_the_experiment_convention_pin(lab):
    def publish_convention(version, threshold):
        document = {
            "schema_version": 1,
            "confidence_level": 0.95,
            "power": 0.80,
            "repeat_relative_difference": threshold,
        }
        with Session(lab.fixture.engine) as db, db.begin():
            db.add(
                AnalysisConventionVersion(
                    version=version,
                    document=document,
                    document_digest=canonical_digest(document, ARTIFACT_V1),
                    reason="Review assay spread",
                    actor_name="Reviewer",
                )
            )

    _upload(
        lab,
        "repeats.csv",
        _ASSAY + "S10,10,glucose,5.0,g/L,HPLC,I1\nS10,10,glucose,6.5,g/L,HPLC,I2\n",
    )
    plan = _activate(lab)
    spec = _yield_spec(lab)
    publish_convention(3, 0.5)
    assert _preview(lab, spec)["consumed_concentration"]["repeat_disagreements"] == []
    plan_url = f"/api/experiments/{lab.experiment}/analysis-plan"
    assert lab.client.get(plan_url).json()["current"] is None
    version = _prepared(lab, spec, plan).context.spec_version_id
    publish_convention(4, 0.10)
    prepared = _prepare_version(lab, version, plan)
    assert prepared.context.convention_version == 3
    assert prepared.context.convention.repeat_relative_difference == 0.5
    assert prepared.context.inputs["consumed_concentration"].repeat_disagreements == ()
    assert _preview(lab, spec)["consumed_concentration"]["repeat_disagreements"] == []


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_prepare_reports_a_pinned_convention_without_an_advisory(lab, guarded_database):
    plan = _activate(lab)
    version = _author_version(lab, _yield_spec(lab))
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    with pytest.raises(RetainedStorageError, match="retained_balance_convention") as refused:
        _prepare_version(lab, version, plan)
    assert refused.value.__notes__ == ["Convention 1: repeat_relative_difference=None"]
    preview = _post_preview(lab, _yield_spec(lab))
    assert preview.status_code == 409, preview.text
    assert preview.json()["detail"] == {"code": "preview_plan_changed"}


def test_duplicate_relative_broth_weight_withholds_until_curated(lab):
    source = _upload(
        lab,
        "broth-weight.csv",
        "Time (h),Vessel Weight (g)\n0,2000\n5,1980\n5,1990\n10,1900\n",
        file_kind="timeseries",
    )
    plan = _activate(lab)
    spec = balance_spec(
        "mass_closure:v1",
        vessel_mass=lab.metrics["vessel_weight"][0],
        density=lab.metrics["broth_density"][0],
    )
    for given in spec["inputs"].values():
        given["source_kind"] = "measurements"
    spec["calculation"]["parameters"].update(volume_source="weight_over_density", tare_g=0)
    before = _preview(lab, spec)["vessel_mass"]
    assert (before["reason"], before["repeated_time_hours"]) == ("repeated_time", 5.0)
    prepared = _prepared(lab, spec, plan)
    _retain_graph(lab, prepared)
    context, inputs = _replay(lab, prepared)
    assert context.inputs["vessel_mass"].repeated_time_hours == 5.0
    withheld = inputs["vessel_mass"].acquisition
    assert isinstance(withheld, Unresolved)
    assert withheld.reason == "repeated_time"
    assert tuple(inputs["vessel_mass"].observations) == ()
    curated = lab.client.post(
        "/api/curation/measurements/mark-invalid",
        headers=keyed({}),
        json={
            "points": [
                {"data_source_id": source, "column_name": "Vessel Weight (g)", "row_index": 1}
            ],
            "reason": "This reading was entered twice.",
        },
    )
    assert curated.status_code == 200, curated.text
    after = _preview(lab, spec)["vessel_mass"]
    assert after["reason"] is None
    assert after["selected_count"] == 4


def test_replay_keeps_an_unaligned_clock_withheld(lab):
    _upload(lab, "substrate.csv", _ASSAY + "S10,10,glucose,5,g/L,HPLC,I1\n")
    _upload(
        lab,
        "withdrawals.csv",
        "Time (h),Sampled Volume (L)\n0,0\n10,0.05\n",
        file_kind="timeseries",
    )
    spec = _yield_spec(lab)
    spec["inputs"]["sampled_volume"] = {
        "metric_id": str(lab.metrics["sampled_volume"][0]),
        "source_kind": "measurements",
    }
    prepared = _prepared(lab, spec, _activate(lab))
    _retain_graph(lab, prepared)

    context, inputs = _replay(lab, prepared)
    assert context.inputs["sampled_volume"].reason == "native_time_frame_incompatible"
    withheld = inputs["sampled_volume"].acquisition
    assert isinstance(withheld, Unresolved)
    assert withheld.reason == "native_time_frame_incompatible"
    assert tuple(inputs["sampled_volume"].observations) == ()


def test_balance_preview_refuses_when_interactive_preparation_is_busy(lab):
    _activate(lab)
    actor = lab.fixture.actor
    with Session(lab.fixture.engine) as db, db.begin():
        slots = [
            admit_preparation(
                db,
                workspace_id=actor.active_workspace.id,
                principal_id=actor.id,
                ttl_seconds=30,
            ).token
            for _ in range(2)
        ]
    refused = _post_preview(lab, _yield_spec(lab))
    assert refused.status_code == 429, refused.text
    assert refused.json()["detail"] == {
        "code": "preparation_concurrency_exceeded",
        "scope": "principal",
        "limit": 2,
    }
    with Session(lab.fixture.engine) as db, db.begin():
        finish_preparation(db, slots[0])
    assert _post_preview(lab, _yield_spec(lab)).status_code == 200


@pytest.mark.parametrize(
    ("storage_code", "status", "preview_code"),
    [
        ("retained_balance_metric_pins", 409, "preview_context_changed"),
        ("retained_balance_basis_missing", 409, "preview_catalogue_changed"),
        ("retained_source_limit", 413, "preview_payload_too_large"),
    ],
)
def test_balance_preview_translates_storage_refusals(
    lab, monkeypatch, storage_code, status, preview_code
):
    def refuse(*_args, **_kwargs):
        raise RetainedStorageError(storage_code)

    _activate(lab)
    monkeypatch.setattr(preview_endpoint, "preview_balance", refuse)
    result = _post_preview(lab, _yield_spec(lab))
    assert result.status_code == status, result.text
    assert result.json()["detail"] == {"code": preview_code}
