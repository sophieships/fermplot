"""Persisted sample and assay reads, writes, scoping, and pagination."""

from datetime import datetime, timezone
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import (
    AssayResult,
    AuditLog,
    Measurement,
    MeasurementType,
    Run,
    Sample,
    Unit,
    Workspace,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def samples(guarded_database, api_client, principal_factory):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine, expire_on_commit=False) as db:
            owners = [
                Workspace(id=uuid4(), slug=f"samples-{i}", name=f"Samples {i}") for i in range(2)
            ]
            db.add_all(owners)
            db.flush()
            runs = [
                Run(id=uuid4(), workspace_id=owners[i // 2].id, name=f"Run {i}") for i in range(3)
            ]
            db.add_all(runs)
            db.flush()
            rows = [
                Sample(
                    id=uuid4(),
                    run_id=run.id,
                    sample_code=f"S-{i}",
                    sample_time_hours=i,
                    time_source="lims",
                    phase_label="feed",
                    sample_metadata={"vessel": "A1"},
                )
                for i, run in enumerate([runs[0], runs[0], runs[1], runs[2]])
            ]
            db.add_all(rows)
            db.flush()
            grams = db.scalar(select(Unit).where(Unit.symbol == "g/L"))
            milligrams = Unit(
                id=uuid4(),
                symbol="mg/L",
                name="Milligrams per litre",
                unit_type=grams.unit_type,
                base_unit_id=grams.id,
            )
            milligrams.set_conversion_factor(Fraction(1, 1000))
            db.add(milligrams)
            db.flush()
            units = {unit.symbol: unit for unit in (grams, milligrams)}
            metrics = [
                MeasurementType(
                    id=uuid4(),
                    code=f"sample_metric_{i}",
                    name=f"Sample metric {i}",
                    current_version=4,
                    default_unit_id=units["g/L"].id,
                )
                for i in range(2)
            ]
            db.add_all(metrics)
            db.flush()
            measurement = Measurement(
                workspace_id=owners[0].id,
                run_id=runs[0].id,
                measurement_type_id=metrics[0].id,
                time_hours=0,
                value_numeric=3.14,
            )
            db.add(measurement)
            db.flush()
            results = [
                AssayResult(
                    id=uuid4(),
                    sample_id=sample.id,
                    run_id=sample.run_id,
                    measurement_type_id=metrics[i % 2].id,
                    measurement_type_version=4,
                    unit_id=units["mg/L"].id,
                    canonical_unit_id=units["g/L"].id,
                    value_numeric=3140,
                    canonical_value_numeric=3.14,
                    measurement_id=measurement.id if i == 0 else None,
                    quality="bad" if i == 1 else "good",
                    result_metadata={"instrument": "hplc-01"},
                )
                for i, sample in enumerate([rows[0], rows[0], rows[1], rows[2], rows[3]])
            ]
            db.add_all(results)
            db.commit()
            actor = principal_factory("scientist", workspace_id=owners[0].id, principal_type="user")
            client = api_client(principal=actor, authorization=actor, db=db, lifespan=False)
            yield client, db, runs, rows, results, metrics, units
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "suffix,field,count", [("samples", "samples", 2), ("assay-results", "assay_results", 3)]
)
def test_reads_traverse_every_cursor_page(samples, suffix, field, count):
    client, _, runs, rows, results, _, _ = samples
    expected = rows[:count] if suffix == "samples" else results[:count]
    path = f"/api/runs/{runs[0].id}/{suffix}"
    seen, cursor = [], None
    while True:
        page = client.get(
            path, params={"cursor": "true", "limit": 1, **({"after_id": cursor} if cursor else {})}
        )
        assert page.status_code == 200, page.text
        body = page.json()
        assert body["total"] == len(expected) and body["offset"] == 0
        seen.extend(item["id"] for item in body[field])
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
        assert cursor == seen[-1] and len(seen) <= len(expected)
    assert seen == sorted(str(row.id) for row in expected)
    assert client.get(path, params={"after_id": seen[0]}).status_code == 422
    offset = client.get(path, params={"limit": 1, "offset": 1}).json()
    assert len(offset[field]) == 1 and offset["total"] == len(expected)


def test_reads_filter_real_rows_and_preserve_reported_and_canonical_values(samples):
    client, _, runs, rows, results, metrics, _ = samples
    sample = client.get(f"/api/samples/{rows[0].id}").json()
    assert {
        key: sample[key] for key in ("sample_code", "time_source", "phase_label", "metadata")
    } == {
        "sample_code": "S-0",
        "time_source": "lims",
        "phase_label": "feed",
        "metadata": {"vessel": "A1"},
    }
    path = f"/api/runs/{runs[0].id}/assay-results"
    for params, expected in (
        ({"sample_id": str(rows[0].id)}, results[:2]),
        ({"metric_code": metrics[0].code}, [results[0], results[2]]),
        ({"quality": "bad"}, [results[1]]),
    ):
        body = client.get(path, params=params).json()
        assert {item["id"] for item in body["assay_results"]} == {str(item.id) for item in expected}
    body = client.get(f"/api/samples/{rows[0].id}/assay-results").json()
    assert {item["id"] for item in body["assay_results"]} == {str(item.id) for item in results[:2]}
    assay = next(item for item in body["assay_results"] if item["id"] == str(results[0].id))
    assert {
        key: assay[key]
        for key in (
            "sample_id",
            "metric_code",
            "metric_display_name",
            "measurement_type_version",
            "unit_symbol",
            "value_numeric",
            "canonical_unit_symbol",
            "canonical_value_numeric",
            "measurement_id",
            "metadata",
        )
    } == {
        "sample_id": str(rows[0].id),
        "metric_code": "sample_metric_0",
        "metric_display_name": "Sample metric 0",
        "measurement_type_version": 4,
        "unit_symbol": "mg/L",
        "value_numeric": 3140,
        "canonical_unit_symbol": "g/L",
        "canonical_value_numeric": 3.14,
        "measurement_id": str(results[0].measurement_id),
        "metadata": {"instrument": "hplc-01"},
    }
    assert client.get(path, params={"quality": "legacy_valid"}).status_code == 422


def test_foreign_and_unknown_objects_return_identical_404(samples):
    client, _, runs, rows, _, _, _ = samples
    for foreign, absent in (
        (f"/api/runs/{runs[2].id}/samples", f"/api/runs/{uuid4()}/samples"),
        (f"/api/runs/{runs[2].id}/assay-results", f"/api/runs/{uuid4()}/assay-results"),
        (f"/api/samples/{rows[3].id}", f"/api/samples/{uuid4()}"),
        (f"/api/samples/{rows[3].id}/assay-results", f"/api/samples/{uuid4()}/assay-results"),
    ):
        hidden, missing = client.get(foreign), client.get(absent)
        assert hidden.status_code == missing.status_code == 404, (
            foreign,
            hidden.text,
            missing.text,
        )
        assert hidden.json() == missing.json()


def test_manual_writes_commit_values_audit_and_one_revision(samples):
    client, db, runs, _, _, metrics, units = samples
    path = f"/api/runs/{runs[0].id}/samples"
    payload = {
        "sample_code": "manual",
        "sample_name": "Feed sample",
        "sample_time_hours": 8,
        "phase_label": "feed",
        "metadata": {"vessel": "A1"},
    }
    created = client.post(path, json=payload)
    assert created.status_code == 201, created.text
    sample = created.json()
    assert sample["data_revision"] == "1" and sample["time_source"] == "manual"
    assert {key: sample[key] for key in payload} == payload
    duplicate = client.post(path, json=payload)
    assert duplicate.status_code == 409
    result_path = f"/api/samples/{sample['id']}/assay-results"
    for index, unit in enumerate(({"unit_symbol": "g/L"}, {"unit_id": str(units["g/L"].id)}), 2):
        response = client.post(
            result_path,
            json={
                "measurement_type_code": metrics[0].code,
                "value_numeric": 4.2,
                "method": "HPLC",
                "preparation": "filtered",
                "dilution_factor": 5,
                "note": "diluted",
                "metadata": {"instrument": "hplc-01"},
                **unit,
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert {
            key: body[key]
            for key in (
                "value_numeric",
                "method",
                "preparation",
                "dilution_factor",
                "unit_symbol",
            )
        } == {
            "value_numeric": 4.2,
            "method": "HPLC",
            "preparation": "filtered",
            "dilution_factor": 5,
            "unit_symbol": "g/L",
        }
        assert {key: body["metadata"][key] for key in ("instrument", "note")} == {
            "instrument": "hplc-01",
            "note": "diluted",
        }
        assert body["data_revision"] == str(index)
    text_result = client.post(
        result_path,
        json={
            "measurement_type_code": metrics[0].code,
            "unit_symbol": "g/L",
            "value_text": "below detection limit",
        },
    )
    assert text_result.status_code == 201, text_result.text
    assert text_result.json()["canonical_status"] == "no_value"
    for reference in (
        {"measurement_type_code": "unknown", "unit_symbol": "g/L"},
        {"measurement_type_code": metrics[0].code, "unit_symbol": "unknown"},
    ):
        assert client.post(result_path, json={"value_numeric": 1, **reference}).status_code == 422
    assert client.post(f"/api/runs/{uuid4()}/samples", json=payload).status_code == 404
    assert (
        client.post(
            f"/api/samples/{uuid4()}/assay-results",
            json={
                "measurement_type_code": metrics[0].code,
                "unit_symbol": "g/L",
                "value_numeric": 1,
            },
        ).status_code
        == 404
    )
    with Session(db.bind) as observed:
        assert observed.get(Run, runs[0].id).data_revision == 4
        assert (
            observed.scalar(select(Sample).where(Sample.id == UUID(sample["id"]))).sample_name
            == "Feed sample"
        )
        assert (
            observed.query(AssayResult).filter(AssayResult.sample_id == UUID(sample["id"])).count()
            == 3
        )
        audits = observed.scalars(
            select(AuditLog).where(AuditLog.workspace_id == runs[0].workspace_id)
        ).all()
        assert [row.target_type for row in audits].count("sample") == 1
        assert [row.target_type for row in audits].count("assay_result") == 3


def test_an_unknown_unit_names_the_units_the_analyte_accepts(samples):
    client, _, _, rows, _, metrics, _ = samples

    response = client.post(
        f"/api/samples/{rows[0].id}/assay-results",
        json={"measurement_type_code": metrics[0].code, "unit_symbol": "AU", "value_numeric": 1},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == {
        "code": "unknown_unit",
        "message": "Unknown unit 'AU'. Units accepted for Sample metric 0: g/L, mg/L",
        "unit": "AU",
        "accepted_units": ["g/L", "mg/L"],
    }


def test_timestamp_samples_project_only_when_the_run_has_an_origin(samples):
    client, db, runs, _, _, _, _ = samples
    for known in (False, True):
        run = runs[int(known)]
        run.origin_ts_utc = datetime(2025, 1, 1, tzinfo=timezone.utc) if known else None
        run.origin_kind = "declared" if known else None
        db.commit()
        for suffix in ("", "Z"):
            response = client.post(
                f"/api/runs/{run.id}/samples",
                json={
                    "sample_code": f"timestamp-{suffix}",
                    "sample_ts_utc": f"2025-01-01T02:00:00{suffix}",
                },
            )
            assert response.status_code == 201, response.text
            assert response.json()["sample_time_hours"] == (2 if known else None)
