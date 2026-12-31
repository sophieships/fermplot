"""Effects withholds responses that depend on censored assay values."""

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.assay_rows import Censoring
from app.core.quality import MeasurementQuality
from app.models.domain import AssayResult, MeasurementType, Run, RunEvent, Unit
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import assay_source, refresh_fixture_plan
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def _prepare_response(
    study,
    fixture,
    method,
    limits: tuple[tuple[float | None, Censoring | None], ...],
    measured,
    *,
    window=None,
    tolerance=None,
    report_milligrams=False,
    early=False,
    censored_quality: MeasurementQuality = "good",
):
    calculation = {"method": method}
    if tolerance is not None:
        window = {
            "kind": "event",
            "event": {"policy": "unique_event_kind:v1", "event_kind": "induction"},
        }
        calculation["parameters"] = {"selection": "prior", "tolerance_hours": tolerance}
    censored_run = study.run_ids[0]
    censored_assays = []
    with Session(study.engine) as db:
        metric_id = fixture.spec.input.metric_id
        metric = db.get_one(MeasurementType, metric_id)
        unit = db.get_one(Unit, metric.default_unit_id)
        limit_unit = unit
        if report_milligrams:
            milligrams = db.scalars(select(Unit).where(Unit.symbol == "mg/L")).one()
            plan = refresh_fixture_plan(db, fixture.plan)
            approval = plan.metrics[0]
            approval = approval.model_copy(
                update={"source_unit_ids": [*approval.source_unit_ids, milligrams.id]}
            )
            plan = plan.model_copy(update={"metrics": [approval]})
            register_pilot_plan(db, plan=plan, operator="test-effects", activate=True)
            limit_unit = milligrams
        resolver = load_unit_resolver(db)
        fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
        for index, run_id in enumerate(study.run_ids):
            run = db.get_one(Run, run_id)
            source, segment = (None, None)
            if tolerance is not None:
                assert run.origin_ts_utc is not None
                source, segment = assay_source(db, run, fixture.root)
                db.add(
                    RunEvent(
                        run_id=run_id,
                        event_type="induction",
                        event_kind="induction",
                        event_ts_utc=run.origin_ts_utc + timedelta(hours=1),
                        time_source="manual",
                    )
                )
            measurements = []
            if measured is not None or run_id != censored_run:
                value = 3.0 if measured is None else measured
                measurements.append(
                    (72 if early else 0 if method == "last:v1" else 1, value + index, None)
                )
            if run_id == censored_run:
                measurements.extend(
                    (0 if early else 1 if method == "last:v1" else 2 * index, limit, direction)
                    for index, (limit, direction) in enumerate(limits)
                )
            for time, value, direction in measurements:
                sample = create_sample(
                    db,
                    run_id=run_id,
                    run_origin=run.origin_ts_utc,
                    sample_code=f"Hour {time}",
                    sample_time_hours=time,
                )
                assay = create_assay_result(
                    db,
                    workspace_id=run.workspace_id,
                    sample=sample,
                    metric=metric,
                    unit=limit_unit if direction else unit,
                    resolver=resolver,
                    catalogue_fingerprint=fingerprint,
                    value_numeric=value,
                    value_text="n.d." if value is None else None,
                    censoring=direction,
                    quality=censored_quality if direction else "good",
                    data_source_id=source.id if source else None,
                    acquisition_source_segment=segment,
                )
                if direction is not None:
                    censored_assays.append(assay.id)
        output_unit_id = unit.id
        db.commit()

    definition = _versions(study.client, study.experiment_id)["Peak"]
    study.write(
        "PUT",
        "/responses",
        {
            "responses": [
                {
                    "id": definition["id"],
                    "spec": {
                        **definition["active_spec"]["spec"],
                        "calculation": calculation,
                        "input": {"metric_id": str(metric_id), "source_kind": "assay_results"},
                        "output": {"unit_id": str(output_unit_id)},
                        **({"selection": {"window": window}} if window else {}),
                    },
                }
            ]
        },
    )
    study.refresh(study.run_ids)
    matrix = study.client.get(study.root + "/matrix").json()
    cell = next(row for row in matrix["rows"] if row["id"] == str(censored_run))["cells"][0]
    assert cell["freshness"] == "current"
    if method in {"last:v1", "event_value:v1"}:
        assert cell["evidence"]["resolver_exclusions"] == {}
        assert cell["scalar"]["accounting"]["included"] == 1
    elif any(direction for _, direction in limits):
        assert cell["evidence"]["resolver_exclusions"] == {"result_censored": len(limits)}
    assert cell["scalar"]["value"] == (None if method == "last:v1" and not early else measured)
    return cell["evidence"], censored_assays


def _assert_effects(study, *, fits):
    response = study.effects()
    if fits:
        assert response["outcome"] == "fitted"
        assert response["exclusions"] == {}
        assert len(response["fit"]["units"]) == 4
    else:
        assert (response["outcome"], response["withheld"], response["fit"]) == (
            "withheld",
            "censored_response",
            None,
        )
        assert response["exclusions"] == {"censored_response": 1}


@pytest.mark.parametrize("study", ["screening"], indirect=True)
@pytest.mark.parametrize(
    ("method", "limit", "censoring", "measured"),
    [("max:v1", 50.0, "right", 40.0), ("last:v1", 1.0, "left", 3.0)],
    ids=["peak-above-range", "final"],
)
def test_censored_assay_withholds_the_response_until_it_is_uncensored(
    study, scalar_fixture, method, limit, censoring, measured
):
    _, (censored_assay,) = _prepare_response(
        study, scalar_fixture, method, ((limit, censoring),), measured
    )
    _assert_effects(study, fits=False)

    censored_run = study.run_ids[0]
    with Session(study.engine) as db:
        assay = db.get_one(AssayResult, censored_assay)
        assay.censoring = None
        run = db.get_one(Run, censored_run)
        bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[censored_run])
        db.commit()
    study.refresh([censored_run])

    _assert_effects(study, fits=True)


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_evidence_keeps_the_most_restrictive_limit_in_each_direction(study, scalar_fixture):
    limits = ((0.1, "left"), (0.5, "left"), (0.2, "right"), (0.6, "right"))
    evidence, _ = _prepare_response(study, scalar_fixture, "min:v1", limits, 0.3)
    _assert_effects(study, fits=False)
    assert evidence["censoring_bounds"] == {
        "left_count": 2,
        "largest_left_limit": 0.5,
        "right_count": 2,
        "smallest_right_limit": 0.2,
    }


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_censored_assay_before_the_response_window_is_irrelevant(study, scalar_fixture):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        "max:v1",
        ((50.0, "left"),),
        3.0,
        window={"kind": "interval", "start_hours": 1.0, "end_hours": 2.0},
    )
    _assert_effects(study, fits=True)
    assert evidence["censoring_bounds"]["left_count"] == 0


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_event_value_counts_censoring_only_within_the_event_window(study, scalar_fixture):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        "event_value:v1",
        ((1.0, "left"), (50.0, "right")),
        3.0,
        tolerance=1.0,
    )
    _assert_effects(study, fits=True)
    bounds = evidence["censoring_bounds"]
    assert (bounds["left_count"], bounds["right_count"]) == (1, 0)


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_peak_compares_the_converted_reporting_limit(study, scalar_fixture):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        "max:v1",
        ((1000.0, "left"),),
        3.0,
        report_milligrams=True,
    )
    _assert_effects(study, fits=True)
    assert evidence["censoring_bounds"]["largest_left_limit"] == 1.0


@pytest.mark.parametrize("study", ["screening"], indirect=True)
@pytest.mark.parametrize("limit", [(0.05, "left"), (None, None)])
def test_measured_final_response_after_an_early_limit_is_usable(study, scalar_fixture, limit):
    _prepare_response(study, scalar_fixture, "last:v1", (limit,), 7.4, early=True)
    _assert_effects(study, fits=True)


@pytest.mark.parametrize("study", ["screening"], indirect=True)
@pytest.mark.parametrize("method", ["last:v1", "max:v1", "min:v1", "sample_mean:v1"])
def test_an_unknown_limit_cannot_disappear_from_a_study(study, scalar_fixture, method):
    evidence, _ = _prepare_response(study, scalar_fixture, method, ((None, None),), 7.4)
    assert evidence["censoring_bounds"]["left_count"] == 1
    assert evidence["censoring_bounds"]["largest_left_limit"] is None
    _assert_effects(study, fits=False)
