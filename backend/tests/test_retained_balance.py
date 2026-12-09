"""Resolve stored balance inputs from the import and entry commands used by labs."""

from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.endpoints import response_preview as preview_endpoint
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.domain import AssayResult, MeasurementType, ScientificManifestAcquisition
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_admission import admit_preparation, finish_preparation
from tests.balance_response_fixtures import (
    _ASSAY,
    _author_version,
    _bounded_yield,
    _prepare_version,
    _prepared,
    _scale,
    _yield_spec,
    balance_spec,
)
from tests.retained_balance_fixtures import (
    _activate,
    _post_preview,
    _probe,
    _replay,
    _retain_graph,
    _upload,
)
from tests.retained_balance_fixtures import (
    lab as lab,
)
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration


def _preview(lab, spec):
    response = _post_preview(lab, spec)
    assert response.status_code == 200, response.text
    return response.json()["snapshot"]["inputs"]


@pytest.mark.core
def test_range_error_excludes_an_assay_from_the_good_only_overlay_and_yield(lab):
    with Session(lab.fixture.engine) as db:
        metric = db.get_one(MeasurementType, lab.metrics["glucose"][0])
        metric.valid_range_max = Decimal("20")
        metric.quality_rules = [{"rule": "range", "params": {}, "severity": "error"}]
        db.commit()
    _upload(
        lab,
        "quality.csv",
        _ASSAY
        + "S0,0,lactate_conc,1,g/L,HPLC,I1\nS10,10,lactate_conc,6,g/L,HPLC,I1\n"
        + "S0,0,glucose,10,g/L,HPLC,I1\nS10,10,glucose,5,g/L,HPLC,I1\n"
        + "S10,10,glucose,30,g/L,HPLC,I2\n",
    )
    _probe(lab, readings="0,2\n10,2\n")
    _activate(lab)

    readings = lab.client.get(lab.url + "/assay-results").json()["assay_results"]
    (excluded,) = [row for row in readings if row["value_numeric"] == 30]
    assert excluded["quality"] == "suspect"
    (flag,) = excluded["validation_flags"]
    assert (flag["rule"], flag["severity"]) == ("above_range", "error")

    overlay = lab.client.get(
        lab.url + "/data",
        params={
            "metrics": ["glucose"],
            "quality": "good",
            "series_representation": "acquisition-v2",
        },
    )
    assert overlay.status_code == 200, overlay.text
    plotted = [
        value for group in overlay.json()["assay_results"] for value in group["reported_values"]
    ]
    assert sorted(plotted) == [5, 10]
    preview = _post_preview(lab, _yield_spec(lab))
    assert preview.status_code == 200, preview.text
    balance = preview.json()
    accounting = balance["result"]["accounting"]["consumed_concentration"]
    assert (accounting["included"], accounting["quality_excluded"]) == (2, 1)
    assert balance["result"]["outcome"] == "value"
    assert balance["result"]["value"] == pytest.approx(1)


def test_yield_replays_two_assay_sets_and_censored_residual_after_current_rows_change(lab):
    spec = _bounded_yield(lab)
    plan = _activate(lab)
    prepared = _prepared(lab, spec, plan)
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
            "run.volume": prepared.context.inputs["run.volume"].acquisition.id,
        }
        assert pins["formed_concentration"] != pins["consumed_concentration"]
        db.execute(
            update(AssayResult)
            .where(AssayResult.run_id == lab.run, AssayResult.measurement_type_id == product)
            .values(canonical_value_numeric=99)
        )
        db.commit()
    context, inputs, result = _replay(lab, prepared)
    assert {key: info.selected_count for key, info in context.inputs.items()} == {
        "formed_concentration": 2,
        "consumed_concentration": 2,
        "run.volume": 2,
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
    preview = _post_preview(lab, _yield_spec(lab))
    assert preview.status_code == 200, preview.text
    snapshot = preview.json()["snapshot"]
    (pooled,) = snapshot["inputs"]["consumed_concentration"]["repeat_groups"]
    assert pooled["value"] == 5.1
    assert {row["sample_code"] for row in pooled["readings"]} == {"S10-A", "S10-B"}
    assert snapshot["run_facts"]["withdrawals"]["withdrawals"] == [[10.0, 0.05], [10.0, 0.05]]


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


def test_prepare_reports_a_pinned_convention_without_an_advisory(lab, guarded_database):
    from sqlalchemy import create_engine, text

    owner = create_engine(guarded_database.migration_database_url)
    try:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE analysis_convention_versions DISABLE TRIGGER trg_analysis_convention_versions_immutable"
                )
            )
            connection.execute(text("DELETE FROM analysis_convention_versions WHERE version > 1"))
            connection.execute(
                text(
                    "ALTER TABLE analysis_convention_versions ENABLE TRIGGER trg_analysis_convention_versions_immutable"
                )
            )
    finally:
        owner.dispose()
    plan = _activate(lab)
    version = _author_version(lab, _yield_spec(lab))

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
    _scale(lab)
    plan = _activate(lab)
    spec = balance_spec("mass_closure:v1")
    before = _preview(lab, spec)["run.volume"]
    assert (before["reason"], before["repeated_time_hours"]) == ("repeated_time", 5.0)
    prepared = _prepared(lab, spec, plan)
    _retain_graph(lab, prepared)
    context, inputs, result = _replay(lab, prepared)
    assert context.inputs["run.volume"].repeated_time_hours == 5.0
    assert (result.reason, result.role, result.time_hours) == ("repeated_time", "run.volume", 5.0)
    assert tuple(inputs["run.volume"].observations) == ()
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
    after = _preview(lab, spec)["run.volume"]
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

    context, inputs, result = _replay(lab, prepared)
    assert context.inputs["sampled_volume"].reason == "native_time_frame_incompatible"
    assert (result.reason, result.role) == ("native_time_frame_incompatible", "sampled_volume")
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


def test_balance_preview_refuses_an_approved_catalogue_change(lab):
    _activate(lab)
    metric_id, _ = lab.metrics["glucose"]
    with Session(lab.fixture.engine) as db, db.begin():
        db.get_one(MeasurementType, metric_id).description = "Revised approved metric"

    response = _post_preview(lab, _yield_spec(lab))
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": "pilot_plan_stale",
        "changed_rows": [{"table": "measurement_types", "key": str(metric_id)}],
    }
    assert response.headers["Cache-Control"] == "private, no-store"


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
