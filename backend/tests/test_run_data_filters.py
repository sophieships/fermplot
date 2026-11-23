"""PostgreSQL behavior coverage for additive run-data filters."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from tests.scientific_read_fixtures import establish_scientific_read_fixture, unavailable_condition
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run


def _seed_run_data_filter_rows(database_url: str) -> dict[str, str]:
    """Seed exact-case metrics, duplicate boundaries, bad values, and a hidden run."""
    engine = create_engine(database_url)
    codes = {
        "alpha": "rd_filter_alpha",
        "upper": "RD_FILTER_ALPHA",
        "beta": "rd_filter_beta",
        "empty": "rd_filter_empty",
    }
    try:
        with Session(engine) as db:
            seed_development(db)
            metrics = {
                name: MeasurementType(
                    id=uuid4(),
                    code=code,
                    name=f"Run Data {name.title()}",
                    current_version=1,
                )
                for name, code in codes.items()
            }
            visible = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name="Run Data Filter Matrix",
                status="completed",
            )
            hidden = Run(
                id=uuid4(),
                workspace_id=COMPANY_HISTORY_ID,
                name="Hidden Run Data Filter Matrix",
                status="completed",
            )
            db.add_all([*metrics.values(), visible, hidden])
            db.flush()

            rows = [
                ("alpha", 0.0, 10.0, "good"),
                ("alpha", 1.0, 11.0, "good"),
                ("alpha", 2.0, 12.0, "good"),
                ("alpha", 2.0, 13.0, "good"),
                ("alpha", 3.0, 14.0, "suspect"),
                ("alpha", 4.0, 15.0, "good"),
                ("upper", 1.0, 21.0, "good"),
                ("beta", 0.0, 30.0, "good"),
                ("beta", 2.0, 32.0, "good"),
                ("empty", 1.0, None, "good"),
                ("empty", 2.0, float("nan"), "good"),
            ]
            db.add_all(
                Measurement(
                    id=UUID(f"dddddddd-dddd-4ddd-8ddd-{index:012d}"),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=visible.id,
                    measurement_type_id=metrics[name].id,
                    measurement_type_version=1,
                    time_hours=time_hours,
                    quality=quality,
                    value_numeric=value,
                    value_text="missing" if value is None else None,
                    value_condition=unavailable_condition(
                        value, "missing" if value is None else None
                    ),
                )
                for index, (name, time_hours, value, quality) in enumerate(rows, start=1)
            )
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=COMPANY_HISTORY_ID,
                    run_id=hidden.id,
                    measurement_type_id=metrics["alpha"].id,
                    measurement_type_version=1,
                    time_hours=1.0,
                    quality="good",
                    value_numeric=999.0,
                )
            )
            db.flush()
            establish_scientific_read_fixture(db, run_ids=[visible.id, hidden.id])
            db.commit()
            return {"visible": str(visible.id), "hidden": str(hidden.id), **codes}
    finally:
        engine.dispose()


def _variables(payload: dict) -> dict[str, dict]:
    return {variable["variable_name"]: variable for variable in payload["variables"]}


@pytest.mark.integration
def test_run_data_metric_selector_matrix(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    seeded = _seed_run_data_filter_rows(guarded_database.database_url)
    path = f"/api/runs/{seeded['visible']}/data?series_representation=acquisition-v1"

    with TestClient(app) as client:
        omitted = client.get(path)
        repeated = client.get(
            path,
            params=[
                ("series_representation", "acquisition-v1"),
                ("metrics", f"  {seeded['beta']}  "),
                ("metrics", seeded["alpha"]),
                ("metrics", seeded["beta"]),
            ],
        )
        mixed_blank = client.get(
            path,
            params=[
                ("series_representation", "acquisition-v1"),
                ("metrics", seeded["alpha"]),
                ("metrics", "   "),
            ],
        )
        all_blank = client.get(
            path,
            params=[("series_representation", "acquisition-v1"), ("metrics", ""), ("metrics", " ")],
        )
        unknown = client.get(
            path, params={"series_representation": "acquisition-v1", "metrics": "rd_filter_unknown"}
        )
        known_unknown = client.get(
            path,
            params=[
                ("series_representation", "acquisition-v1"),
                ("metrics", "rd_filter_unknown"),
                ("metrics", seeded["beta"]),
            ],
        )
        exact_upper = client.get(
            path, params={"series_representation": "acquisition-v1", "metrics": seeded["upper"]}
        )
        wrong_case = client.get(
            path, params={"series_representation": "acquisition-v1", "metrics": "Rd_Filter_Alpha"}
        )
        nul_only = client.get(
            path,
            params={"series_representation": "acquisition-v1", "metrics": "unknown\x00selector"},
        )
        nul_known = client.get(
            path,
            params=[
                ("series_representation", "acquisition-v1"),
                ("metrics", "unknown\x00selector"),
                ("metrics", seeded["alpha"]),
            ],
        )

    assert omitted.status_code == 200, omitted.text
    assert list(_variables(omitted.json())) == [
        seeded["upper"],
        seeded["alpha"],
        seeded["beta"],
    ]
    assert repeated.status_code == 200, repeated.text
    assert list(_variables(repeated.json())) == [seeded["alpha"], seeded["beta"]]
    assert mixed_blank.status_code == 422
    assert all_blank.status_code == 422
    assert unknown.status_code == 200
    assert unknown.json()["variables"] == []
    assert unknown.json()["unified_time"] == []
    assert known_unknown.status_code == 200, known_unknown.text
    assert list(_variables(known_unknown.json())) == [seeded["beta"]]
    assert list(_variables(exact_upper.json())) == [seeded["upper"]]
    assert wrong_case.status_code == 200
    assert wrong_case.json()["variables"] == []
    for refused in (nul_only, nul_known):
        assert refused.status_code == 422, refused.text
        assert refused.json() == {
            "detail": {"code": "nul_character", "location": ["query", "metrics"]}
        }


@pytest.mark.integration
def test_run_data_window_validation_and_inclusive_boundaries(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    seeded = _seed_run_data_filter_rows(guarded_database.database_url)
    path = f"/api/runs/{seeded['visible']}/data?series_representation=acquisition-v1"

    with TestClient(app) as client:
        start_only = client.get(
            path,
            params={
                "series_representation": "acquisition-v1",
                "metrics": seeded["alpha"],
                "start_hours": 3,
            },
        )
        end_only = client.get(
            path,
            params={
                "series_representation": "acquisition-v1",
                "metrics": seeded["alpha"],
                "end_hours": 1,
            },
        )
        equal = client.get(
            path,
            params={
                "series_representation": "acquisition-v1",
                "metrics": seeded["alpha"],
                "start_hours": 2,
                "end_hours": 2,
            },
        )
        closed = client.get(
            path,
            params={
                "series_representation": "acquisition-v1",
                "metrics": seeded["alpha"],
                "start_hours": 1,
                "end_hours": 3,
            },
        )
        reversed_bounds = client.get(
            path,
            params={"series_representation": "acquisition-v1", "start_hours": 3, "end_hours": 2},
        )
        invalid_bounds = {
            (name, value): client.get(
                path, params={"series_representation": "acquisition-v1", name: value}
            )
            for name in ("start_hours", "end_hours")
            for value in ("NaN", "inf", "-inf", "not-a-number")
        }

    assert _variables(start_only.json())[seeded["alpha"]]["times"] == [3.0, 4.0]
    assert _variables(end_only.json())[seeded["alpha"]]["times"] == [0.0, 1.0]
    equal_alpha = _variables(equal.json())[seeded["alpha"]]
    assert equal_alpha["times"] == [2.0, 2.0]
    assert equal_alpha["values"] == [12.0, 13.0]
    assert equal_alpha["original_point_count"] == 2
    closed_alpha = _variables(closed.json())[seeded["alpha"]]
    assert closed_alpha["times"] == [1.0, 2.0, 2.0, 3.0]
    assert closed_alpha["original_point_count"] == 4
    assert closed_alpha["downsampled"] is False
    assert reversed_bounds.status_code == 422
    assert reversed_bounds.json() == {
        "detail": {
            "code": "invalid_hour_window",
            "message": "start_hours must be less than or equal to end_hours",
        }
    }
    for (name, value), response in invalid_bounds.items():
        assert response.status_code == 422
        if value != "not-a-number":
            assert response.json() == {
                "detail": {"code": "invalid_hour_window", "message": f"{name} must be finite"}
            }


@pytest.mark.integration
def test_run_data_filters_preserve_quality_workspace_and_empty_shape(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    seeded = _seed_run_data_filter_rows(guarded_database.database_url)
    path = f"/api/runs/{seeded['visible']}/data?series_representation=acquisition-v1"

    with TestClient(app) as client:
        quality = client.get(
            path,
            params={
                "series_representation": "acquisition-v1",
                "metrics": seeded["alpha"],
                "quality": "good",
            },
        )
        empty = client.get(
            path, params={"series_representation": "acquisition-v1", "metrics": seeded["empty"]}
        )
        hidden = client.get(
            f"/api/runs/{seeded['hidden']}/data?series_representation=acquisition-v1",
            params={
                "series_representation": "acquisition-v1",
                "metrics": seeded["alpha"],
                "start_hours": 0,
                "end_hours": 10,
            },
        )

    assert quality.status_code == 200, quality.text
    quality_alpha = _variables(quality.json())[seeded["alpha"]]
    assert quality_alpha["times"] == [0.0, 1.0, 2.0, 2.0, 4.0]
    assert quality_alpha["original_point_count"] == 5
    assert empty.status_code == 200, empty.text
    assert empty.json()["variables"] == []
    assert empty.json()["unified_time"] == []
    assert empty.json()["downsampled"] is False
    assert empty.json()["downsample_method"] is None
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == {"code": "not_found"}
