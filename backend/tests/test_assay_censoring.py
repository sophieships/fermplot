"""A censored assay result is stored and listed, and no computation reads it as a number (#2096)."""

import csv
import io
import zipfile
from datetime import datetime, timedelta, timezone
from functools import partial
from math import nextafter
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    AssayResult,
    MeasurementChannel,
    MeasurementType,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.acquisitions import source_cell_origin
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import record_assay_unit_evidence
from app.services.unit_resolution import load_unit_resolver
from tests.retained_execution_fixtures import assay_source, prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    manual_result,
    manual_sample,
    prepare_ingest_env,
)
from tests.value_fidelity_oracle import decode_assay_groups

pytestmark = pytest.mark.integration


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _censor(result_id, censoring: str, *, session=SessionLocal) -> None:
    with session() as db:
        db.execute(
            update(AssayResult).where(AssayResult.id == result_id).values(censoring=censoring)
        )
        db.commit()


def test_censoring_is_stored_only_as_left_or_right_beside_a_numeric_value(ingest_env, client):
    headers = {"Authorization": ingest_env}
    sample_id = manual_sample(client, headers, create_run("censoring-check"))
    numeric = manual_result(
        client,
        headers,
        sample_id,
        measurement_type_code="glucose",
        unit_symbol="g/L",
        value_numeric=10.04,
    )
    text = manual_result(
        client,
        headers,
        sample_id,
        measurement_type_code="glucose",
        unit_symbol="g/L",
        value_text="pending",
        method="enzymatic",
    )

    for censoring in ("left", "right"):
        _censor(numeric, censoring)
        with SessionLocal() as db:
            assert db.scalar(select(AssayResult.censoring).where(AssayResult.id == numeric)) == (
                censoring
            )
    for result_id, censoring in ((text, "left"), (numeric, "below")):
        with pytest.raises(IntegrityError) as refused:
            _censor(result_id, censoring)
        assert refused.value.orig.diag.constraint_name == "chk_assay_results_censoring"


def test_at_time_preserves_channel_identity_outside_the_plot_filter(ingest_env, client):
    headers = {"Authorization": ingest_env}
    run_id = create_run("at-time-chart-filter")
    ingestion = ingest(
        client, ingest_env, "readings.csv", "Time (h),Glucose (g/L)\n0,1\n1,2\n", run_id
    )
    assert ingestion["status"] == "completed", ingestion
    manual_result(
        client,
        headers,
        manual_sample(client, headers, run_id),
        measurement_type_code="glucose",
        unit_symbol="g/L",
        value_numeric=9,
    )
    body = {
        "series_representation": "acquisition-v2",
        "run_ids": [run_id],
        "at_times": [{"metric_code": "glucose", "requested_hours": 12}],
        "event_anchor_kind": None,
    }

    def read_cells():
        responses = [
            client.post("/api/runs/compare", json={**body, **metrics}, headers=headers)
            for metrics in ({"metrics": ["glucose"]}, {"metrics": ["od_600"]}, {})
        ]
        for response in responses:
            assert response.status_code == 200, response.text
        plotted, unplotted, catalog = (response.json() for response in responses)
        assert plotted["at_time_results"] == unplotted["at_time_results"]
        assert plotted["at_time_results"] == catalog["at_time_results"]
        assert unplotted["quality_exclusions"] == []
        assert any(metric["variable_name"] == "glucose" for metric in catalog["metrics"])
        [cell] = plotted["at_time_results"]
        return cell["series_count"], cell["value"], cell["reason"]

    assert read_cells() == (2, None, "multiple_series")
    with SessionLocal() as db:
        for channel in db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ):
            channel.quality = [CHANNEL_QUALITY_CODES.index("bad")] * channel.point_count
        db.commit()
    assert read_cells() == (1, 9, None)


def test_at_time_uses_sample_hours_and_assay_tolerance_without_a_metric_category(
    ingest_env, client
):
    headers = {"Authorization": ingest_env}
    run_id = create_run("at-time-sample-frame")
    origin = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        assert run is not None and metric is not None
        run.origin_ts_utc, run.origin_kind = origin, "declared"
        metric.measurement_category = None
        db.add(
            RunEvent(
                run_id=run.id,
                event_type="inoculation",
                event_ts_utc=origin + timedelta(hours=3),
                time_source="manual",
            )
        )
        db.commit()
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={
            "sample_code": "timed-assay",
            "sample_ts_utc": (origin + timedelta(hours=8)).isoformat(),
        },
        headers=keyed(headers),
    )
    assert sample.status_code == 201, sample.text
    manual_result(
        client,
        headers,
        sample.json()["result"]["id"],
        measurement_type_code="glucose",
        unit_symbol="g/L",
        value_numeric=9,
    )
    for mode, requested, expected_hour in (("absolute", 4, 8), ("relative", 1, 5)):
        response = client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v2",
                "run_ids": [run_id],
                "alignment": mode,
                "event_anchor_kind": "inoculation",
                "at_times": [{"metric_code": "glucose", "requested_hours": requested}],
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        [cell] = response.json()["at_time_results"]
        assert (cell["value"], cell["observation_hours"], cell["distance_hours"]) == (
            9.0,
            expected_hour,
            4.0,
        )


def test_run_reads_return_a_censored_result_apart_and_withhold_it_as_result_censored(
    ingest_env, client
):
    headers = {"Authorization": ingest_env}
    run_id = create_run("censored-run-reads")
    ingestion = ingest(
        client,
        ingest_env,
        "censored-assays.csv",
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S-1,8,glucose,2,g/L\n"
        "S-2,10,glucose,10.04,g/L\n",
        run_id,
        file_kind="assay",
    )
    assert ingestion["status"] == "completed", ingestion
    unitless = manual_result(
        client,
        headers,
        manual_sample(client, headers, run_id),
        measurement_type_code="od_600",
        unit_symbol="1",
        value_numeric=0.264,
    )
    with SessionLocal() as db:
        bound = db.scalar(
            select(AssayResult.id).where(
                AssayResult.run_id == run_id, AssayResult.value_numeric == 10.04
            )
        )
    _censor(bound, "left")
    _censor(unitless, "right")

    listed = client.get(f"/api/runs/{run_id}/assay-results", headers=headers)
    assert listed.status_code == 200, listed.text
    assert sorted(
        (row["metric_code"], row["value_numeric"], row["censoring"])
        for row in listed.json()["assay_results"]
    ) == [("glucose", 2.0, None), ("glucose", 10.04, "left"), ("od_600", 0.264, "right")]

    data = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "metrics": ["glucose", "od_600"]},
        headers=headers,
    )
    assert data.status_code == 200, data.text
    science = data.json()
    assert [
        (row["metric_code"], row["canonical_value_numeric"], row["censoring"])
        for row in decode_assay_groups(science["assay_results"])
    ] == [("glucose", 2.0, None)]
    assert science["assay_result_total"] == 1
    assert [
        (row["id"], row["value_numeric"], row["canonical_value_numeric"], row["censoring"])
        for row in decode_assay_groups(science["assay_censored_results"])
    ] == [(str(bound), 10.04, 10.04, "left")]
    assert (
        decode_assay_groups(science["assay_censored_results"])[0]["descriptor"]["view"]["frame"]
        == "run_relative"
    )
    assert science["assay_censored_total"] == 1
    assert sorted(
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in science["assay_eligibility_exclusions"]
    ) == [("glucose", "result_censored", 1), ("od_600", "canonical_unit_missing", 1)]
    assert science["assay_quality_exclusions"] == []

    compared = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": [str(run_id)],
            "at_times": [
                {"metric_code": "glucose", "requested_hours": hours}
                for hours in (4.0, nextafter(4.0, 0.0), 10.0)
            ],
        },
        headers=headers,
    )
    assert compared.status_code == 200, compared.text
    body = compared.json()
    assert [metric["variable_name"] for metric in body["metrics"]] == ["glucose"]
    boundary, outside, censored = body["at_time_results"]
    assert (boundary["value"], boundary["requested_hours"], boundary["observation_hours"]) == (
        2.0,
        4.0,
        8.0,
    )
    assert boundary["distance_hours"] == 4.0
    assert (outside["value"], outside["observation_hours"], outside["distance_hours"]) == (
        None,
        8.0,
        4.0,
    )
    assert (censored["value"], censored["observation_hours"], censored["distance_hours"]) == (
        None,
        10.0,
        0.0,
    )

    exported = client.get(f"/api/runs/{run_id}/export?include=assays", headers=headers)
    assert exported.status_code == 200, exported.text
    archive = zipfile.ZipFile(io.BytesIO(exported.content))
    rows = csv.DictReader(io.StringIO(archive.read("assays.csv").decode()))
    assert sorted(
        (
            row["metric_code"],
            row["value"],
            row["reported_value"],
            row["censoring"],
            row["ineligibility_reason"],
        )
        for row in rows
    ) == [
        ("glucose", "", "10.04", "left", "result_censored"),
        ("glucose", "2.0", "2.0", "", ""),
        ("od_600", "", "0.264", "right", "canonical_unit_missing"),
    ]


def _analyser_results(fixture, values, *, source=True) -> list:
    with Session(fixture.engine) as db:
        run = db.get_one(Run, fixture.run_id)
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        imported = assay_source(db, run, fixture.root) if source else (None, None)
        written = []
        for hours, value in values:
            sample = create_sample(
                db,
                run_id=run.id,
                run_origin=run.origin_ts_utc,
                sample_code=f"analyser-{uuid4()}",
                sample_time_hours=hours,
            )
            written.append(
                create_assay_result(
                    db,
                    workspace_id=run.workspace_id,
                    sample=sample,
                    metric=metric,
                    unit=db.get(Unit, metric.default_unit_id),
                    resolver=load_unit_resolver(db),
                    catalogue_fingerprint=unit_evidence_fingerprints(db)[str(metric.id)],
                    value_numeric=None if isinstance(value, str) else value,
                    value_text=value if isinstance(value, str) else None,
                    method="analyser",
                    data_source_id=imported[0].id if source else None,
                    acquisition_source_segment=imported[1],
                ).id
            )
        db.commit()
    return written


def test_a_censored_result_never_enters_the_mean_or_decides_the_acquisition(scalar_fixture):
    fixture = scalar_fixture
    payload = fixture.spec.model_dump(mode="json")
    payload["input"] = {
        "metric_id": str(fixture.spec.input.metric_id),
        "source_kind": "assay_results",
        "assay_method": "analyser",
    }
    fixture.spec = ScientificSpecV1.model_validate(payload)
    in_fixture = partial(Session, fixture.engine)
    _, bound = _analyser_results(fixture, [(1.0, 2.0), (2.0, 10.0)])
    _censor(bound, "left", session=in_fixture)

    prepared, _ = prepare(fixture)

    assert prepared.context.selected_count == 2
    assert prepared.context.resolver_exclusions == {"result_censored": 1}
    assert prepared.context.result.accounting.included == 1
    assert prepared.context.result.value == 2.0

    (manual,) = _analyser_results(fixture, [(3.0, 0.5)], source=False)
    _censor(manual, "right", session=in_fixture)

    prepared, _ = prepare(fixture)

    assert prepared.context.result.value is None
    assert prepared.context.result.reason == "acquisition_ambiguous"


def test_a_projection_of_a_curated_measurement_is_never_censored_or_counted_twice(
    scalar_fixture, client
):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        from tests.scientific_read_fixtures import insert_legacy_assay_projection

        run = db.get_one(Run, fixture.run_id)
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        unit = db.get_one(Unit, metric.default_unit_id)
        channel = db.scalar(
            select(MeasurementChannel)
            .where(MeasurementChannel.run_id == run.id)
            .order_by(MeasurementChannel.first_time_hours, MeasurementChannel.chunk_no)
        )
        assert channel is not None
        earliest = min(
            range(channel.point_count),
            key=lambda i: (channel.time_hours[i], channel.row_index[i]),
        )
        sample = Sample(id=uuid4(), run_id=run.id, sample_code="projection", sample_time_hours=0)
        db.add(sample)
        db.flush()
        projection = AssayResult(
            id=uuid4(),
            run_id=run.id,
            sample_id=sample.id,
            data_source_id=channel.data_source_id,
            acquisition_id=channel.acquisition_id,
            acquisition_source_segment_id=channel.acquisition_source_segment_id,
            observation_origin=source_cell_origin(
                channel.data_source_id, channel.row_index[earliest], channel.column_name
            ),
            measurement_type_id=metric.id,
            measurement_type_version=metric.current_version,
            unit_id=unit.id,
            canonical_unit_id=unit.id,
            value_numeric=channel.value[earliest],
            canonical_value_numeric=channel.value[earliest],
            method="projection",
            quality="good",
        )
        fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
        record_assay_unit_evidence(
            projection, metric, unit, unit, catalogue_fingerprint=fingerprint
        )
        insert_legacy_assay_projection(db, projection)
        db.commit()
        projection_id = projection.id

    with pytest.raises(IntegrityError) as refused:
        _censor(projection_id, "left", session=partial(Session, fixture.engine))
    assert refused.value.orig.diag.constraint_name == "chk_assay_results_censoring"

    response = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": [str(fixture.run_id)],
            "at_times": [{"metric_code": "glucose", "requested_hours": 0}],
        },
    )
    assert response.status_code == 200, response.text
    [cell] = response.json()["at_time_results"]
    assert (cell["series_count"], cell["value"]) == (1, 1.0)


@pytest.mark.parametrize(("censored", "expected"), [(0, 7.4), (1, None)])
def test_a_last_sample_cannot_be_replaced_by_an_earlier_number(scalar_fixture, censored, expected):
    fixture = scalar_fixture
    payload = fixture.spec.model_dump(mode="json")
    payload["input"] = {
        "metric_id": str(fixture.spec.input.metric_id),
        "source_kind": "assay_results",
        "assay_method": "analyser",
    }
    payload["calculation"] = {"method": "last:v1"}
    fixture.spec = ScientificSpecV1.model_validate(payload)
    ids = _analyser_results(fixture, [(0.0, 0.05), (72.0, 7.4)])
    _censor(ids[censored], "left", session=partial(Session, fixture.engine))
    prepared, _ = prepare(fixture)
    result = prepared.context.result
    assert result.value == expected
    assert result.reason == ("result_censored" if expected is None else None)


def test_manual_result_without_enough_sample_is_an_endpoint(scalar_fixture):
    fixture = scalar_fixture
    payload = fixture.spec.model_dump(mode="json")
    payload["input"] = {
        "metric_id": str(fixture.spec.input.metric_id),
        "source_kind": "assay_results",
        "assay_method": "analyser",
    }
    payload["calculation"] = {"method": "last:v1"}
    fixture.spec = ScientificSpecV1.model_validate(payload)
    _analyser_results(fixture, [(24.0, 5.0), (72.0, "QNS")], source=False)
    prepared, _ = prepare(fixture)
    result = prepared.context.result
    assert (result.value, result.reason, result.time_hours) == (None, "endpoint_unreadable", 72)


@pytest.mark.parametrize(
    ("operation", "limit", "value"),
    [("difference:v1", 0.1, None), ("scale:v1", 3.0, None), ("scale:v1", 0.1, 0.002)],
)
def test_detection_limits_are_assessed_before_combining_sources(
    scalar_fixture, operation, limit, value
):
    fixture = scalar_fixture
    raw = fixture.spec.model_dump(mode="json")
    unit = raw["output"]["unit_id"]
    assay = dict(
        metric_id=raw["input"]["metric_id"], source_kind="assay_results", assay_method="analyser"
    )
    _, bound = _analyser_results(fixture, [(1.0, 2.0), (2.0, limit)])
    _censor(bound, "left", session=partial(Session, fixture.engine))
    formula = dict(left_name="Product", operation=operation, input_unit_id=unit)
    if operation == "difference:v1":
        formula["right"] = dict(
            name="Substrate",
            input=assay,
            method="last:v1",
            unit_id=unit,
            quality=["good"],
            window={"kind": "all"},
        )
    else:
        raw.update(input=assay, calculation={"method": "max:v1"})
        formula.update(factor=0.001, factor_unit="1")
    fixture.spec = ScientificSpecV1.model_validate({**raw, "formula": formula})
    prepared, _ = prepare(fixture)
    context = prepared.context
    assert context.result.value == value
    assert context.censoring_bounds.left_count == int(value is None)
    if value is None:
        assert context.result.reason == "calculation_censored"
