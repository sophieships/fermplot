"""Tests for metric mapping review API endpoints."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    DataSource,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UploadedFile,
)


@pytest.mark.integration
@pytest.mark.core
def test_run_and_source_mapping_reviews_filter_the_stored_candidates(development_db, api_client):
    db = development_db
    states = {
        "confirmed fuzzy": (True, "fuzzy"),
        "unconfirmed fuzzy": (False, "fuzzy"),
        "confirmed exact": (True, "exact"),
        "unconfirmed manual": (False, "manual"),
    }
    metric = MeasurementType(
        id=uuid4(),
        code="review_filter_metric",
        name="Review Filter Metric",
        current_version=2,
        is_reviewed=False,
    )
    candidate = MeasurementType(
        id=uuid4(), code="review_candidate", name="Review Candidate", current_version=1
    )
    unit = db.scalars(select(Unit).where(Unit.symbol == "g/L")).one()
    db.add(candidate)
    run = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Review Run")
    other = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Other Run")
    db.add_all([metric, run, other])
    db.flush()
    sources = []
    for label, owner in [("reviewed", run), ("sibling", run), ("unrelated", other)]:
        uploaded = UploadedFile(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            filename=f"{label}.csv",
            file_size=0,
            status="completed",
        )
        db.add(uploaded)
        db.flush()
        source = DataSource(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            run_id=owner.id,
            uploaded_file_id=uploaded.id,
            source_type="csv_upload",
            source_name=f"{label}.csv",
        )
        db.add(source)
        sources.append(source)
    db.flush()
    reviewed, sibling, unrelated = sources
    for source, column in [(sibling, "probe A"), (sibling, "probe B"), (unrelated, "probe A")]:
        db.add(
            MetricMapping(data_source_id=source.id, column_name=column, resolution_method="manual")
        )
    for source in sources:
        for column_name, (is_confirmed, method) in states.items():
            db.add(
                MetricMapping(
                    id=uuid4(),
                    data_source_id=source.id,
                    column_name=column_name,
                    measurement_type_id=metric.id,
                    resolution_method=method,
                    candidates_json=["review_candidate"] if method == "fuzzy" else [],
                    unit_id=unit.id,
                    unit_origin="header",
                    unit_resolution="resolved",
                    unit_symbol_raw="g/L",
                    confidence=100,
                    is_confirmed=is_confirmed,
                )
            )
    db.commit()
    reviewed_id = reviewed.id
    run_id = run.id

    client = api_client()
    review = client.get(
        f"/api/runs/{run_id}/metric-mappings",
        params={"confirmation_state": "unconfirmed", "resolution_method": "fuzzy"},
    )
    assert review.status_code == 200, review.text
    assert review.json()["total"] == 2
    rows = review.json()["mappings"]
    assert sorted(row["data_source"]["uploaded_filename"] for row in rows) == [
        "reviewed.csv",
        "sibling.csv",
    ]
    for row in rows:
        assert row["original_column"] == "unconfirmed fuzzy"
        assert row["current_metric"]["code"] == "review_filter_metric"
        assert row["current_metric"]["is_reviewed"] is False
        assert row["unit"]["symbol"] == "g/L"
        [suggestion] = row["candidates"]
        assert suggestion["code"] == "review_candidate"
        assert suggestion["display_name"] == "Review Candidate"

    for confirmation, method, expected in [
        (
            "all",
            None,
            {"confirmed fuzzy", "unconfirmed fuzzy", "confirmed exact", "unconfirmed manual"},
        ),
        ("confirmed", None, {"confirmed fuzzy", "confirmed exact"}),
        ("unconfirmed", None, {"unconfirmed fuzzy", "unconfirmed manual"}),
        ("all", "fuzzy", {"confirmed fuzzy", "unconfirmed fuzzy"}),
        ("confirmed", "fuzzy", {"confirmed fuzzy"}),
        ("unconfirmed", "fuzzy", {"unconfirmed fuzzy"}),
    ]:
        params = {"confirmation_state": confirmation}
        if method is not None:
            params["resolution_method"] = method
        response = client.get(f"/api/data-sources/{reviewed_id}/metric-mappings", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == len(expected), params
        assert {row["original_column"] for row in body["mappings"]} == expected, params
        assert {row["data_source"]["id"] for row in body["mappings"]} == {str(reviewed_id)}

    comparison = client.post(
        "/api/runs/compare",
        json={"run_ids": [str(run_id)], "series_representation": "acquisition-v2"},
    )
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["series"] == []
    [warning] = comparison.json()["warnings"]
    assert warning["code"] == "no_curated_measurements"
    assert warning["detail"] == {"run_id": str(run_id), "unresolved_mapping_count": 2}


def test_metric_mapping_routes_require_auth(client):
    response = client.get(f"/api/runs/{uuid4()}/metric-mappings")

    assert response.status_code == 401
