"""A saved treatment comparison is stale, and cannot be reused, once its review is outdated."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    AssayResult,
    MeasurementChannel,
    MeasurementType,
    Sample,
    Unit,
    UnitAlias,
)
from app.services import artifact_catalogue
from app.services.acquisitions import source_cell_origin
from app.services.pilot_catalogue_plans import register_pilot_plan
from tests.artifact_fixtures import (
    _async_refresh,
    _create,
    _created_artifact,
    _detail,
    claim_materialization,
    materialize,
)
from tests.artifact_fixtures import series_study as series_study
from tests.condition_fixtures import _assign
from tests.database_synchronization import wait_for_blocked_session
from tests.report_publication_fixtures import (
    _artifact,
    _chart_board,
    _pin,
    _publish,
    _publish_chart,
    _published,
)
from tests.response_fixtures import _plan
from tests.scientific_read_fixtures import insert_legacy_assay_projection
from tests.treatment_comparison_fixtures import (
    AT_TIMES,
    TITER,
    TITER_VALUES,
    mark_reading_invalid,
    panel_of,
    review_treatments,
    reviewed_spec,
)
from tests.treatment_comparison_fixtures import grouped_study as grouped_study
from tests.unit_resolution_support import activate_ph_plan, ingest, manual_result, manual_sample

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("series_study", [TITER_VALUES], indirect=True),
]


def _reject_a_reading(study):
    mark_reading_invalid(study, study.run_ids[2], 12.0)


def _record_an_assay(study):
    sample = manual_sample(
        study.client, {}, str(study.run_ids[3]), sample_code="D-1", sample_time_hours=1
    )
    manual_result(
        study.client,
        {},
        sample,
        measurement_type_code="glucose",
        unit_symbol="g/L",
        value_numeric=4,
    )


def _move_a_run_to_another_group(study):
    control, moved, *others = study.setpoints
    _assign(study, [control, {**moved, "value_numeric": "2"}, *others])


def _rename_metric(study, code):
    with Session(study.engine) as db, db.begin():
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
        metric.name = f"Renamed {code}"


def _rename_the_titer(study):
    _rename_metric(study, TITER)


def _assert_an_edit_ends_reuse(study, spec, edit, reason):
    """Save and publish a comparison, edit an input, and check that only its history remains."""
    chart, saved = _artifact(study, spec)
    assert chart["freshness"]["data_state"] == "fresh"
    board_id, pinned = _chart_board(study, chart, saved), [_pin("chart", chart, saved)]
    publication_id = _published(study, pinned, board=board_id).json()["result"]["id"]

    edit(study)

    freshness = _detail(study, chart["id"])["artifact"]["freshness"]
    assert freshness["data_state"] == "stale"
    assert reason in freshness["reasons"]
    for refused in (_create(study, spec), _async_refresh(study, chart["id"])):
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "compare_capture_inputs_changed"
    published = _publish(study, pinned, board=board_id)
    assert published.status_code == 409, published.text
    assert published.json()["detail"]["code"] == "publication_inputs_changed"
    assert reason in published.json()["detail"]["reasons"]
    read = study.client.get(f"/api/report-publications/{publication_id}").json()
    assert read["manifest"]["items"][0]["payload"] == saved["payload"]


@pytest.fixture
def unitless_study(grouped_study):
    """The grouped study with a pH column that states no unit in its first run."""
    study = grouped_study
    with Session(study.engine) as db, db.begin():
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "pH"))
        ph.is_reviewed = True
    rows = "Time (h),pH\n0,6.8\n1,6.9\n"
    ingest(study.client, "Bearer unused", "ph.csv", rows, str(study.run_ids[0]))
    return study


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (_reject_a_reading, "run_changed"),
        (_record_an_assay, "run_changed"),
        (_move_a_run_to_another_group, "context_changed"),
        (_rename_the_titer, "catalogue_changed"),
    ],
)
def test_an_edit_after_the_review_makes_the_comparison_stale_and_unusable(
    grouped_study, edit, reason
):
    spec = reviewed_spec(review_treatments(grouped_study, at_times=AT_TIMES))

    _assert_an_edit_ends_reuse(grouped_study, spec, edit, reason)


@pytest.mark.parametrize(
    ("reviewed", "switched"), [("adopt_canonical", "withhold"), ("withhold", "adopt_canonical")]
)
def test_a_plan_that_decides_a_missing_unit_otherwise_ends_reuse(
    unitless_study, reviewed, switched
):
    activate_ph_plan(reviewed)
    compared = review_treatments(unitless_study)
    ph = panel_of(compared, "ph")
    [line, _] = [row for row in compared["treatment_series"] if row["panel_id"] == ph]
    assert any(mean is not None for mean in line["mean"]) == (reviewed == "adopt_canonical")

    _assert_an_edit_ends_reuse(
        unitless_study,
        reviewed_spec(compared),
        lambda _: activate_ph_plan(switched),
        "plan_changed",
    )


@pytest.mark.parametrize(
    ("metric", "switched"),
    [("ph", "adopt_canonical"), ("glucose", "withhold")],
    ids=["same decision", "metric with reported units"],
)
def test_a_plan_that_decides_nothing_it_read_leaves_the_comparison_publishable(
    unitless_study, metric, switched
):
    study = unitless_study
    activate_ph_plan("adopt_canonical")
    chart, saved = _artifact(study, reviewed_spec(review_treatments(study, metrics=[metric])))

    activate_ph_plan(switched)

    assert _detail(study, chart["id"])["artifact"]["freshness"]["data_state"] == "fresh"
    assert _publish_chart(study, chart, saved)


def test_a_line_position_without_a_value_cannot_be_published(unitless_study):
    study = unitless_study
    activate_ph_plan("adopt_canonical")
    run_id = str(study.run_ids[1])
    ingest(study.client, "Bearer unused", "late.csv", "Time (h),pH\n0.005,6.8\n", run_id)
    compared = review_treatments(study, run_ids=[run_id], metrics=["ph"])
    chart, saved = _artifact(study, reviewed_spec(compared))
    assert [line["mean"] for line in saved["payload"]["treatment_series"]] == [[None]]
    board_id = _chart_board(study, chart, saved)

    refused = _publish(study, [_pin("chart", chart, saved)], board=board_id)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "publication_item_empty"


def test_a_publication_waits_for_a_plan_switch_and_then_sees_it(unitless_study):
    study = unitless_study
    activate_ph_plan("adopt_canonical")
    chart, saved = _artifact(study, reviewed_spec(review_treatments(study, metrics=["ph"])))
    board_id = _chart_board(study, chart, saved)

    with ThreadPoolExecutor(1) as pool, Session(study.engine) as switch:
        ph = switch.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        approval = {"metric_id": ph.id, "unit_id": ph.default_unit_id}
        register_pilot_plan(
            switch, plan=_plan(switch, approval), operator="test-operator", activate=True
        )
        switch.flush()
        publishing = pool.submit(_publish, study, [_pin("chart", chart, saved)], board=board_id)
        wait_for_blocked_session(switch, completed=publishing.done)
        switch.commit()
        published = publishing.result(timeout=30)

    assert published.status_code == 409, published.text
    assert published.json()["detail"]["reasons"] == ["plan_changed"]


def test_the_unit_of_an_assay_copy_of_a_sensor_reading_is_not_an_input(grouped_study):
    study = grouped_study
    with Session(study.engine) as db, db.begin():
        run_id = study.run_ids[0]
        channel = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id).limit(1)
        ).one()
        unit = db.scalars(select(Unit).where(Unit.symbol == "pH")).one()
        insert_legacy_assay_projection(
            db,
            AssayResult(
                run_id=run_id,
                sample_id=db.scalar(select(Sample.id).where(Sample.run_id == run_id).limit(1)),
                data_source_id=channel.data_source_id,
                acquisition_id=channel.acquisition_id,
                acquisition_source_segment_id=channel.acquisition_source_segment_id,
                observation_origin=source_cell_origin(
                    channel.data_source_id, channel.row_index[0], channel.column_name
                ),
                measurement_type_id=channel.measurement_type_id,
                measurement_type_version=1,
                unit_id=unit.id,
                value_numeric=1,
                quality="good",
            ),
        )
        unit_id = unit.id
    chart, _ = _artifact(study, reviewed_spec(review_treatments(study)))

    with Session(study.engine) as db, db.begin():
        db.add(UnitAlias(unit_id=unit_id, alias="copied unit"))

    assert _detail(study, chart["id"])["artifact"]["freshness"]["data_state"] == "fresh"


def test_an_unrelated_catalogue_edit_leaves_the_saved_comparison_fresh_and_publishable(
    grouped_study,
):
    study = grouped_study
    chart, saved = _artifact(study, reviewed_spec(review_treatments(study, metrics=["glucose"])))

    _rename_metric(study, "ph")

    assert _detail(study, chart["id"])["artifact"]["freshness"]["data_state"] == "fresh"
    assert _publish_chart(study, chart, saved)


def test_a_refresh_repins_a_catalogue_edit_that_left_the_review_unchanged(grouped_study):
    study = grouped_study
    chart, saved = _artifact(study, reviewed_spec(review_treatments(study)))

    with Session(study.engine) as db, db.begin():
        db.add(UnitAlias(unit_id=study.catalogue["unit_id"], alias="titer concentration"))
    assert _detail(study, chart["id"])["artifact"]["freshness"]["reasons"] == ["catalogue_changed"]
    refreshed = _async_refresh(study, chart["id"])

    assert refreshed.status_code == 200, refreshed.text
    after = _detail(study, chart["id"])
    assert after["artifact"]["freshness"]["data_state"] == "fresh"
    head = after["head_materialization"]
    assert head["id"] != saved["id"]
    assert head["payload"]["treatment_series"] == saved["payload"]["treatment_series"]


def test_a_new_calculation_version_makes_the_comparison_stale(grouped_study, monkeypatch):
    study = grouped_study
    artifact_id = _created_artifact(study, reviewed_spec(review_treatments(study)))

    monkeypatch.setattr("app.services.artifact_input_pins.COMPARISON_CALCULATION_VERSION", 10_000)

    freshness = _detail(study, artifact_id)["artifact"]["freshness"]
    assert (freshness["data_state"], freshness["reasons"]) == ("stale", ["method_changed"])


@pytest.mark.parametrize("edited", [False, True])
def test_a_background_attempt_enforces_the_review_too(grouped_study, monkeypatch, edited):
    study = grouped_study
    monkeypatch.setattr(
        artifact_catalogue,
        "KIND_REGISTRY",
        tuple((*entry[:-1], True) for entry in artifact_catalogue.KIND_REGISTRY),
    )
    queued = _create(study, reviewed_spec(review_treatments(study)))
    assert queued.status_code == 202, queued.text
    if edited:
        _reject_a_reading(study)

    refusal = materialize(claim_materialization(study.engine), study.engine)

    assert refusal == ("compare_capture_inputs_changed" if edited else None)
    [artifact] = study.client.get("/api/artifacts").json()["items"]
    head = _detail(study, artifact["id"])["head_materialization"]
    assert (head is None) == edited
