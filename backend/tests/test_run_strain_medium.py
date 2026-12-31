"""Whole-field discovery, spelling counts and workspace visibility."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import DataSource, IngestionJob, Run

pytestmark = [pytest.mark.integration, pytest.mark.core]


def test_strain_and_medium_filters_keep_the_rest_of_the_query_scoped(development_db, api_client):
    def record(
        name, strain, medium, *, workspace=DEVELOPMENT_SANDBOX_ID, status="completed", month=10
    ):
        development_db.add(
            Run(
                id=uuid4(),
                workspace_id=workspace,
                status=status,
                name=name,
                run_start_ts_utc=datetime(2026, month, 1, tzinfo=UTC),
                organism_code="escherichia_coli",
                strain=strain,
                run_metadata={"medium": medium},
            )
        )

    record("A", "MG1655", "M_9%")
    record("B", "K-12 MG1655", "M_9%")
    record("C", "Other_1", 42)
    record("D", "K-12 MG1655", "MX9%")
    record("E", None, "Rich")
    record("Old", "MG1655", "Rich", month=9)
    record("Archived", "MG1655", "Rich", status="archived")
    record("Elsewhere", "MG1655", "Rich", workspace=COMPANY_HISTORY_ID)
    development_db.commit()
    client = api_client()
    dates = {"started_after": "2026-10-01", "started_before": "2026-12-31"}
    fields = {"strain": ["mg1655", "other_1"], "medium": ["m_9%", "rich"]}

    def runs(**params):
        response = client.get("/api/runs", params={**dates, **params})
        assert response.status_code == 200, response.text
        return {row["name"]: (row["strain"], row["medium"]) for row in response.json()["runs"]}

    assert runs(**fields) == {"A": ("MG1655", "M_9%")}
    assert runs(**fields, strain_medium_match="or") == {
        "A": ("MG1655", "M_9%"),
        "B": ("K-12 MG1655", "M_9%"),
        "C": ("Other_1", None),
        "E": (None, "Rich"),
    }
    assert set(runs(search="m_9%")) == {"A", "B"}
    assert set(runs(search="OTHER_")) == {"C"}
    facets = client.get("/api/runs/facets", params=dates).json()["facets"]

    def counts(field):
        return {bucket["value"]: bucket["count"] for bucket in facets[field]["buckets"]}

    assert counts("strain") == {"MG1655": 1, "K-12 MG1655": 2, "Other_1": 1}
    assert counts("medium") == {"M_9%": 2, "MX9%": 1, "Rich": 1}
    assert facets["medium"]["missing_count"] == 1


def test_all_recorded_strains_and_media_are_available_beyond_the_facet_limit(
    development_db, api_client
):
    for i in range(51):
        development_db.add(
            Run(
                id=uuid4(),
                name=f"Batch {i}",
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                organism_code="escherichia_coli",
                strain=f"Line {i}",
                run_metadata={"medium": f"Medium {i}"},
            )
        )
    development_db.commit()
    fields = api_client().get("/api/runs/facets").json()["facets"]
    assert len(fields["strain"]["buckets"]) == len(fields["medium"]["buckets"]) == 51


def test_failed_drops_stay_out_of_explicit_draft_filters_and_counts(development_db, api_client):
    for name in ("Failed drop", "Manual"):
        run = Run(
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name=name,
            status="draft",
            organism_code="escherichia_coli",
            strain="MG1655",
            run_metadata={"medium": "M9", "drop_created": name == "Failed drop"},
        )
        development_db.add(run)
        development_db.flush()
        if name == "Failed drop":
            source = DataSource(
                workspace_id=run.workspace_id,
                run_id=run.id,
                source_kind="timeseries",
                source_type="csv_upload",
            )
            development_db.add(source)
            development_db.flush()
            development_db.add(
                IngestionJob(
                    data_source_id=source.id,
                    status="failed",
                    completed_at=datetime(2026, 10, 2, tzinfo=UTC),
                )
            )
    development_db.commit()

    client = api_client()
    params = {"status": "draft", "strain": "MG1655", "medium": "M9"}
    page = client.get("/api/runs", params=params).json()
    assert [item["name"] for item in page["runs"]] == ["Manual"]
    facets = client.get("/api/runs/facets", params={"status": "draft"}).json()
    assert facets["total"] == page["total"] == 1
    for field in ("strain", "medium"):
        assert [item["count"] for item in facets["facets"][field]["buckets"]] == [1]
