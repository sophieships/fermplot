"""Persisted sample and assay reads, writes, scoping, and pagination."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.auth import require_auth
from app.models.domain import (
    AssayResult,
    DataSource,
    MeasurementType,
    Run,
    Sample,
    Unit,
    Workspace,
)
from app.services.acquisitions import ensure_source_segment, source_cell_origin
from tests.factories.platform_admins import create_platform_admin
from tests.scientific_read_fixtures import insert_legacy_assay_projection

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
            units = {
                unit.symbol: unit
                for unit in db.scalars(select(Unit).where(Unit.symbol.in_(("g/L", "mg/L"))))
            }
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
            source = DataSource(
                id=uuid4(),
                workspace_id=owners[0].id,
                run_id=runs[0].id,
                source_kind="timeseries",
                source_type="csv_upload",
            )
            db.add(source)
            db.flush()
            segment = ensure_source_segment(
                db,
                source,
                channel_key="sample_metric_0",
                channel_kind="parser_column",
                coordinate_frame="source_relative",
            )
            projection = insert_legacy_assay_projection(
                db,
                AssayResult(
                    id=uuid4(),
                    sample_id=rows[0].id,
                    run_id=rows[0].run_id,
                    data_source_id=source.id,
                    acquisition_id=segment.acquisition_id,
                    acquisition_source_segment_id=segment.id,
                    observation_origin=source_cell_origin(source.id, 0, "sample_metric_0"),
                    measurement_type_id=metrics[0].id,
                    measurement_type_version=4,
                    unit_id=units["mg/L"].id,
                    canonical_unit_id=units["g/L"].id,
                    value_numeric=3140,
                    canonical_value_numeric=3.14,
                    quality="good",
                    result_metadata={"instrument": "hplc-01"},
                ),
            )
            other_results = [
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
                    quality="bad" if i == 1 else "good",
                    result_metadata={"instrument": "hplc-01"},
                )
                for i, sample in enumerate([rows[0], rows[1], rows[2], rows[3]], start=1)
            ]
            db.add_all(other_results)
            results = [projection, *other_results]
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
        "metadata": {"instrument": "hplc-01"},
    }
    assert client.get(path, params={"quality": "legacy_valid"}).status_code == 422


def test_metric_revision_refreshes_independent_assay_flags(samples, monkeypatch):
    client, db, _, _, results, metrics, _ = samples
    admin = create_platform_admin(db, "Assay rule reviewer")
    db.commit()
    metric_id = metrics[0].id
    projection, _, independent, _, other_workspace = results
    other_workspace.quality = "suspect"
    db.commit()
    run_results_path = f"/api/runs/{independent.run_id}/assay-results"
    result_id = str(independent.id)
    rules = [
        {"rule": "warmup", "params": {"duration_hours": 1}, "severity": "warn"},
        {"rule": "threshold", "params": {"max": 3}, "severity": "error"},
        {"rule": "impossible", "params": {"hard_max": 3}, "severity": "error"},
    ]

    def update_rules(configs):
        with monkeypatch.context() as patch:
            patch.setitem(client.app.dependency_overrides, require_auth, lambda: admin)
            reply = client.put(
                f"/api/metric-types/{metric_id}/quality-rules", json={"quality_rules": configs}
            )
            assert reply.status_code == 200, reply.text
        db.expire_all()

    def read_result():
        reply = client.get(run_results_path, params={"result_id": result_id})
        assert reply.status_code == 200, reply.text
        (result,) = reply.json()["assay_results"]
        return result

    update_rules(rules)
    result = read_result()
    assert result["quality"] == "suspect"
    assert [(flag["rule"], flag["severity"]) for flag in result["validation_flags"]] == [
        ("above_threshold", "error"),
        ("impossible", "error"),
    ]
    assert projection.validation_flags is None
    assert other_workspace.validation_flags == result["validation_flags"]

    update_rules(rules[:2])
    result = read_result()
    assert result["quality"] == "good"
    (flag,) = result["validation_flags"]
    assert (flag["rule"], flag["severity"]) == ("above_threshold", "error")
    assert other_workspace.quality == "suspect"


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
