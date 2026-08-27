"""Coverage for measurement-row metric filtering and type-id resolution."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.core.measurement_identity import metric_filter, resolve_metric_type_ids
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run


def _compiled_metric_filter(metric_codes: list[str], type_ids: list) -> str:
    statement = select(Measurement.id).where(metric_filter(metric_codes, type_ids))
    return str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def test_metric_filter_prunes_on_the_measurement_row():
    sql = _compiled_metric_filter(["vcd"], [uuid4()])

    assert "measurements.measurement_type_id IN" in sql
    assert "measurements.measurement_type_id IS NULL" in sql
    assert "measurement_types" not in sql


def test_metric_filter_with_no_resolved_ids_only_matches_legacy_rows():
    sql = _compiled_metric_filter(["vcd"], [])

    assert "measurements.measurement_type_id IS NULL" in sql
    assert "measurements.metadata ->> 'variable_name'" in sql


@pytest.mark.integration
def test_resolve_metric_type_ids_returns_only_known_codes(guarded_database):
    engine = create_engine(guarded_database.database_url)
    known = {
        "identity_known_one": uuid4(),
        "identity_known_two": uuid4(),
    }
    try:
        with Session(engine) as db:
            db.add_all(
                MeasurementType(id=type_id, code=code, name=code, current_version=1)
                for code, type_id in known.items()
            )
            db.commit()

            resolved = resolve_metric_type_ids(
                db,
                [*known, "identity_unknown"],
            )
    finally:
        engine.dispose()

    assert resolved == known


def _seed_metric_filter_rows(db: Session) -> tuple[dict[str, UUID], UUID]:
    """Seed typed, legacy, and conflicting-metadata metric identities on one run."""
    seed_development(db)
    db.execute(
        text(
            "ALTER TABLE measurements "
            "ALTER COLUMN measurement_type_id DROP NOT NULL"
        )
    )
    metric_a = MeasurementType(id=uuid4(), code="mf_a", name="MF A", current_version=1)
    metric_b = MeasurementType(id=uuid4(), code="mf_b", name="MF B", current_version=1)
    run = Run(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name="Metric Filter Semantics",
        status="completed",
    )
    db.add_all([metric_a, metric_b, run])
    db.flush()

    row_ids = {label: uuid4() for label in "abcde"}
    rows = (
        ("a", metric_a.id, None),
        ("b", metric_b.id, None),
        ("c", None, {"variable_name": "mf_a"}),
        ("d", None, {"variable_name": "mf_zzz"}),
        ("e", metric_a.id, {"variable_name": "mf_b"}),
    )
    db.add_all(
        Measurement(
            id=row_ids[label],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            run_id=run.id,
            measurement_type_id=type_id,
            measurement_type_version=1 if type_id else None,
            measurement_metadata=metadata,
            time_hours=float(index),
            quality="good",
            value_numeric=float(index),
        )
        for index, (label, type_id, metadata) in enumerate(rows, start=1)
    )
    db.commit()
    return row_ids, run.id


@pytest.mark.integration
@pytest.mark.parametrize(
    ("codes", "expected_labels"),
    [
        pytest.param(["mf_a"], {"a", "c", "e"}, id="mf-a"),
        pytest.param(["mf_b"], {"b"}, id="mf-b"),
        pytest.param(["mf_a", "mf_b"], {"a", "b", "c", "e"}, id="both"),
        pytest.param(["mf_unknown"], set(), id="unknown"),
        pytest.param(["mf_a", "mf_a"], {"a", "c", "e"}, id="duplicate"),
        pytest.param([], set(), id="empty"),
    ],
)
def test_metric_filter_matches_the_same_rows_as_the_joined_code(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    codes: list[str],
    expected_labels: set[str],
):
    """Resolved-id filtering preserves typed precedence and legacy fallback semantics."""
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            row_ids, run_id = _seed_metric_filter_rows(db)
            type_ids = resolve_metric_type_ids(db, codes)
            actual = set(
                db.scalars(
                    select(Measurement.id).where(
                        Measurement.run_id == run_id,
                        metric_filter(codes, type_ids.values()),
                    )
                ).all()
            )
    finally:
        engine.dispose()

    assert actual == {row_ids[label] for label in expected_labels}


@pytest.mark.integration
def test_compare_runs_prunes_by_the_requested_metrics(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """The comparison API returns only points typed as its requested metric."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    requested_code = "mf_compare_a"
    excluded_code = "mf_compare_b"
    requested_count = 3
    try:
        with Session(engine) as db:
            seed_development(db)
            requested_metric = MeasurementType(
                id=uuid4(), code=requested_code, name="Compare A", current_version=1
            )
            excluded_metric = MeasurementType(
                id=uuid4(), code=excluded_code, name="Compare B", current_version=1
            )
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Metric Filter Comparison",
                status="completed",
            )
            db.add_all([requested_metric, excluded_metric, run])
            db.flush()
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=float(index),
                    quality="good",
                    value_numeric=value,
                )
                for metric, values in (
                    (requested_metric, (10.0, 11.0, 12.0)),
                    (excluded_metric, (20.0, 21.0)),
                )
                for index, value in enumerate(values)
            )
            db.commit()
            run_id = str(run.id)
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.post(
            "/api/runs/compare",
            json={"run_ids": [run_id], "metrics": [requested_code]},
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert [metric["variable_name"] for metric in payload["metrics"]] == [requested_code]
    assert len(payload["series"]) == 1
    series = payload["series"][0]
    assert series["variable_name"] == requested_code
    assert series["point_count"] == series["original_point_count"] == requested_count
    assert [point["value"] for point in series["points"]] == [10.0, 11.0, 12.0]
    assert excluded_code not in response.text
