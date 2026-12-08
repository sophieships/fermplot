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
    limits: tuple[tuple[float, Censoring], ...],
    measured,
    *,
    window=None,
    tolerance=None,
    report_milligrams=False,
    output_milligrams=False,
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
        limit_unit = output_unit = unit
        if report_milligrams or output_milligrams:
            milligrams = db.scalars(select(Unit).where(Unit.symbol == "mg/L")).one()
            plan = refresh_fixture_plan(db, fixture.plan)
            approval = plan.metrics[0]
            approval = approval.model_copy(
                update={"source_unit_ids": [*approval.source_unit_ids, milligrams.id]}
            )
            plan = plan.model_copy(update={"metrics": [approval]})
            register_pilot_plan(db, plan=plan, operator="test-effects", activate=True)
            limit_unit = milligrams if report_milligrams else unit
            output_unit = milligrams if output_milligrams else unit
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
                measurements.append((0 if method == "last:v1" else 1, value + index, None))
            if run_id == censored_run:
                measurements.extend(
                    (1 if method == "last:v1" else 2 * index, limit, direction)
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
                    censoring=direction,
                    quality=censored_quality if direction else "good",
                    data_source_id=source.id if source else None,
                    acquisition_source_segment=segment,
                )
                if direction is not None:
                    censored_assays.append(assay.id)
        output_unit_id = output_unit.id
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
    assert cell["evidence"]["resolver_exclusions"] == {"result_censored": len(limits)}
    assert cell["scalar"]["value"] == (measured * 1000 if output_milligrams else measured)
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
    ("method", "only_censored", "censoring"),
    [
        ("max:v1", False, "left"),
        ("max:v1", False, "right"),
        ("max:v1", True, "left"),
        ("last:v1", False, "left"),
        ("sample_mean:v1", False, "left"),
    ],
    ids=["peak-below-range", "peak-above-range", "peak-without-value", "final", "mean"],
)
def test_censored_assay_withholds_the_response_until_it_is_uncensored(
    study, scalar_fixture, method, only_censored, censoring
):
    limit = 1.0 if censoring == "left" else 50.0
    measured = None if only_censored else 3.0 if censoring == "left" else 40.0
    evidence, (censored_assay,) = _prepare_response(
        study, scalar_fixture, method, ((limit, censoring),), measured
    )
    _assert_effects(study, fits=method == "max:v1" and not only_censored and censoring == "left")
    assert evidence["censoring_bounds"] == {
        "left_count": int(censoring == "left"),
        "largest_left_limit": limit if censoring == "left" else None,
        "right_count": int(censoring == "right"),
        "smallest_right_limit": limit if censoring == "right" else None,
    }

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
@pytest.mark.parametrize(
    ("method", "limits", "measured", "fits", "left", "right"),
    [
        pytest.param(
            "max:v1", ((0.1, "left"), (0.5, "left")), 0.3, False, 0.5, None, id="peak-limit-above"
        ),
        pytest.param("max:v1", ((3.0, "left"),), 3.0, True, 3.0, None, id="peak-at-limit"),
        pytest.param(
            "min:v1", ((5.0, "right"), (3.0, "right")), 3.0, True, None, 3.0, id="minimum-at-limit"
        ),
        pytest.param(
            "min:v1",
            ((1.0, "left"), (50.0, "right")),
            3.0,
            False,
            1.0,
            50.0,
            id="minimum-below-range",
        ),
        pytest.param(
            "min:v1",
            ((0.1, "right"), (0.5, "right")),
            0.3,
            False,
            None,
            0.1,
            id="minimum-limit-below",
        ),
    ],
)
def test_extreme_depends_on_the_most_restrictive_limit(
    study, scalar_fixture, method, limits, measured, fits, left, right
):
    evidence, _ = _prepare_response(study, scalar_fixture, method, limits, measured)
    _assert_effects(study, fits=fits)
    assert evidence["censoring_bounds"] == {
        "left_count": sum(direction == "left" for _, direction in limits),
        "largest_left_limit": left,
        "right_count": sum(direction == "right" for _, direction in limits),
        "smallest_right_limit": right,
    }


@pytest.mark.parametrize("study", ["screening"], indirect=True)
@pytest.mark.parametrize("method", ["max:v1", "sample_mean:v1"])
def test_censored_assay_before_the_response_window_is_irrelevant(study, scalar_fixture, method):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        method,
        ((50.0, "left"),),
        3.0,
        window={"kind": "interval", "start_hours": 1.0, "end_hours": 2.0},
    )
    _assert_effects(study, fits=True)
    assert evidence["censoring_bounds"]["left_count"] == 0


@pytest.mark.parametrize("study", ["screening"], indirect=True)
def test_peak_ignores_censoring_from_excluded_quality(study, scalar_fixture):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        "max:v1",
        ((50.0, "right"),),
        3.0,
        censored_quality="suspect",
    )
    _assert_effects(study, fits=True)
    assert evidence["censoring_bounds"] == {
        "left_count": 0,
        "largest_left_limit": None,
        "right_count": 0,
        "smallest_right_limit": None,
    }


@pytest.mark.parametrize("study", ["screening"], indirect=True)
@pytest.mark.parametrize(
    ("tolerance", "fits"), [(1.0, False), (0.5, True)], ids=["within", "outside"]
)
def test_event_value_counts_censoring_only_within_the_event_window(
    study, scalar_fixture, tolerance, fits
):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        "event_value:v1",
        ((1.0, "left"),),
        3.0,
        tolerance=tolerance,
    )
    _assert_effects(study, fits=fits)
    assert evidence["censoring_bounds"]["left_count"] == int(not fits)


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
def test_unconvertible_limit_withholds_even_with_a_converted_limit(study, scalar_fixture):
    evidence, _ = _prepare_response(
        study,
        scalar_fixture,
        "max:v1",
        ((1e308, "left"), (1.0, "left")),
        3.0,
        output_milligrams=True,
    )
    _assert_effects(study, fits=False)
    assert evidence["censoring_bounds"]["left_count"] == 2
    assert evidence["censoring_bounds"]["largest_left_limit"] is None
