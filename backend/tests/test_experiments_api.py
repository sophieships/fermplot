"""Tests for the read-only experiments API."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import Experiment, Run


@pytest.mark.integration
@pytest.mark.core
def test_experiment_reads_are_workspace_local(development_db, api_client):
    db = development_db
    sandbox = Experiment(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name="Sandbox Screen",
        description="Visible experiment",
        created_at=datetime(2026, 8, 2, tzinfo=timezone.utc),
    )
    sandbox_archived = Experiment(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name="Sandbox Retired",
        status="archived",
        created_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
    )
    company = Experiment(
        id=uuid4(),
        workspace_id=COMPANY_HISTORY_ID,
        name="Company Screen",
    )
    db.add_all([sandbox, sandbox_archived, company])
    db.flush()
    for name, experiment, status in (
        ("First", sandbox, "completed"),
        ("Second", sandbox, "completed"),
        ("Unassigned", None, "completed"),
        ("Archived", sandbox_archived, "archived"),
        ("Company", company, "completed"),
    ):
        db.add(
            Run(
                workspace_id=experiment.workspace_id if experiment else DEVELOPMENT_SANDBOX_ID,
                experiment_id=experiment.id if experiment else None,
                name=name,
                status=status,
            )
        )
    ids = {
        "sandbox": str(sandbox.id),
        "sandbox_archived": str(sandbox_archived.id),
        "company": str(company.id),
    }
    db.commit()
    client = api_client()
    listing = client.get("/api/experiments")
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert (body["total"], body["limit"], body["offset"]) == (2, 50, 0)
    assert ids["company"] not in listing.text
    assert [
        (
            e["id"],
            e["name"],
            e["description"],
            e["status"],
            e["editable"],
            e["run_count"],
            e["created_at"],
        )
        for e in body["experiments"]
    ] == [
        (
            ids["sandbox"],
            "Sandbox Screen",
            "Visible experiment",
            "active",
            True,
            2,
            "2026-08-02T00:00:00Z",
        ),
        (
            ids["sandbox_archived"],
            "Sandbox Retired",
            None,
            "archived",
            False,
            0,
            "2026-08-01T00:00:00Z",
        ),
    ]
    second_page = client.get("/api/experiments?limit=1&offset=1")
    assert second_page.json() == {
        "experiments": [body["experiments"][1]],
        "total": 2,
        "limit": 1,
        "offset": 1,
    }

    active = client.get("/api/experiments?status=active")
    archived = client.get("/api/experiments?status=archived")
    searched = client.get("/api/experiments?search=retired")
    assert [item["id"] for item in active.json()["experiments"]] == [ids["sandbox"]]
    assert [item["id"] for item in archived.json()["experiments"]] == [ids["sandbox_archived"]]
    assert [item["id"] for item in searched.json()["experiments"]] == [ids["sandbox_archived"]]

    described = client.get("/api/experiments?search=visible")
    assert [item["id"] for item in described.json()["experiments"]] == [ids["sandbox"]]
    assert client.get("/api/experiments?search=%25").json()["total"] == 0
    assert client.get("/api/experiments?search=Sandbox_Screen").json()["total"] == 0

    visible = client.get(f"/api/experiments/{ids['sandbox']}")
    assert visible.status_code == 200, visible.text
    assert visible.json()["name"] == "Sandbox Screen"
    assert visible.json()["run_count"] == 2

    hidden = client.get(f"/api/experiments/{ids['company']}")
    unknown = client.get(f"/api/experiments/{uuid4()}")
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json() == unknown.json() == {"detail": {"code": "not_found"}}

    scoped_runs = client.get(f"/api/runs?experiment_id={ids['sandbox']}")
    assert scoped_runs.status_code == 200
    assert scoped_runs.json()["total"] == 2
    foreign_runs = client.get(f"/api/runs?experiment_id={ids['company']}")
    assert foreign_runs.status_code == 200
    assert foreign_runs.json()["total"] == 0


@pytest.mark.integration
def test_experiment_list_matches_any_of_the_repeated_statuses(development_db, api_client):
    db = development_db
    rows = [
        ("Planned", "planned", 1),
        ("Completed", "completed", 2),
        ("Active", "active", 3),
        *((f"Archived {day}", "archived", day) for day in range(4, 15)),
    ]
    db.add_all(
        Experiment(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name=name,
            status=status,
            created_at=datetime(2026, 8, day, tzinfo=timezone.utc),
        )
        for name, status, day in rows
    )
    db.commit()
    client = api_client()
    either = client.get("/api/experiments?status=planned&status=completed&limit=1")
    assert either.status_code == 200, either.text
    assert either.json()["total"] == 2
    assert [item["name"] for item in either.json()["experiments"]] == ["Completed"]
    next_page = client.get("/api/experiments?status=planned&status=completed&limit=1&offset=1")
    assert [item["name"] for item in next_page.json()["experiments"]] == ["Planned"]

    single = client.get("/api/experiments?status=active")
    assert [item["name"] for item in single.json()["experiments"]] == ["Active"]

    unfiltered = client.get("/api/experiments?limit=200")
    assert unfiltered.json()["total"] == 14


@pytest.mark.parametrize("suffix", ["?limit=201", "?status=deleted", "/not-a-uuid"])
def test_experiments_reject_invalid_requests(validation_client, suffix):
    assert validation_client.get("/api/experiments" + suffix).status_code == 422
