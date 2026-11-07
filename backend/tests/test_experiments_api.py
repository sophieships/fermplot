"""Tests for the read-only experiments API."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.authorization import require_workspace_viewer
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Experiment, Run


def _experiment(**overrides) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    values = {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "name": "DOE-1",
        "description": "Two-factor screen",
        "status": "active",
        "created_at": now,
        "updated_at": now,
        "objective": None,
        "experiment_type": "unknown",
        "program": None,
        "legacy_status": None,
        "owner_membership_id": None,
        "predecessor_id": None,
        "started_at": None,
        "completed_at": None,
        "archived_at": None,
        "archived_from_status": None,
        "record_revision": 0,
        "context_revision": 0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeExperimentQuery:
    """Chainable stand-in that records filters and pages the rows it was given."""

    def __init__(self, rows: list[tuple[SimpleNamespace, int]]):
        self.rows = rows
        self.criteria: list[object] = []
        self._with_run_counts = False
        self._offset = 0
        self._limit: int | None = None

    def filter(self, *criteria):
        self.criteria.extend(criteria)
        return self

    def add_columns(self, *_columns):
        self._with_run_counts = True
        return self

    def order_by(self, *_criteria):
        return self

    def offset(self, offset):
        self._offset = offset
        return self

    def limit(self, limit):
        self._limit = limit
        return self

    def count(self):
        return len(self.rows)

    def _page(self):
        end = None if self._limit is None else self._offset + self._limit
        return self.rows[self._offset : end]

    def all(self):
        return [(*row, 0, 0) if self._with_run_counts else row[0] for row in self._page()]

    def first(self):
        page = self._page()
        if not page:
            return None
        return (*page[0], 0, 0) if self._with_run_counts else page[0][0]


class FakeExperimentDB:
    """Fake session exposing one prepared experiment query."""

    def __init__(self, rows: list[tuple[SimpleNamespace, int]]):
        self.query_object = FakeExperimentQuery(rows)

    def query(self, *_entities):
        return self.query_object


def _get(api_client, path: str, db: FakeExperimentDB, principal):
    return api_client(principal=principal, authorization=principal, db=db).get(path)


def test_list_experiments_returns_identity_status_and_run_count(principal_factory, api_client):
    experiment = _experiment()
    archived = _experiment(name="DOE-0", status="archived", description=None)
    db = FakeExperimentDB([(experiment, 3), (archived, 0)])

    response = _get(api_client, "/api/experiments", db, principal_factory("viewer"))

    assert response.status_code == 200
    body = response.json()
    for item in body["experiments"]:
        for field in (
            "objective",
            "experiment_type",
            "program",
            "legacy_status",
            "owner_membership_id",
            "predecessor_id",
            "record_revision",
            "context_revision",
            "planned_unit_count",
            "bound_unit_count",
            "started_at",
            "completed_at",
            "archived_at",
            "archived_from_status",
        ):
            item.pop(field)
    assert body == {
        "experiments": [
            {
                "id": str(experiment.id),
                "name": "DOE-1",
                "description": "Two-factor screen",
                "status": "active",
                "editable": True,
                "run_count": 3,
                "created_at": experiment.created_at.isoformat().replace("+00:00", "Z"),
                "updated_at": experiment.updated_at.isoformat().replace("+00:00", "Z"),
            },
            {
                "id": str(archived.id),
                "name": "DOE-0",
                "description": None,
                "status": "archived",
                "editable": False,
                "run_count": 0,
                "created_at": archived.created_at.isoformat().replace("+00:00", "Z"),
                "updated_at": archived.updated_at.isoformat().replace("+00:00", "Z"),
            },
        ],
        "total": 2,
        "limit": 50,
        "offset": 0,
    }


def test_list_experiments_pages_within_the_bounded_limit(principal_factory, api_client):
    rows = [(_experiment(name=f"DOE-{index}"), index) for index in range(3)]
    db = FakeExperimentDB(rows)

    paged = _get(api_client, "/api/experiments?limit=1&offset=1", db, principal_factory("viewer"))
    unbounded = _get(api_client, "/api/experiments?limit=201", db, principal_factory("viewer"))

    assert paged.status_code == 200
    assert [item["name"] for item in paged.json()["experiments"]] == ["DOE-1"]
    assert paged.json() == {
        "experiments": paged.json()["experiments"],
        "total": 3,
        "limit": 1,
        "offset": 1,
    }
    assert unbounded.status_code == 422


def test_list_experiments_rejects_a_status_outside_the_vocabulary(principal_factory, api_client):
    db = FakeExperimentDB([])

    response = _get(api_client, "/api/experiments?status=deleted", db, principal_factory("viewer"))

    assert response.status_code == 422


def test_get_experiment_returns_the_detail_record(principal_factory, api_client):
    experiment = _experiment()
    db = FakeExperimentDB([(experiment, 7)])

    response = _get(
        api_client, f"/api/experiments/{experiment.id}", db, principal_factory("viewer")
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(experiment.id)
    assert response.json()["run_count"] == 7


def test_get_experiment_hides_a_foreign_or_unknown_id_behind_one_response(
    principal_factory,
    api_client,
):
    principal = principal_factory(
        "viewer", workspace_slug="sandbox", workspace_name="Sandbox", in_workspaces=True
    )
    db = FakeExperimentDB([])
    client = api_client(db=db, overrides={require_workspace_viewer: lambda: principal})
    response = client.get(f"/api/experiments/{uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "not_found"}}


def test_get_experiment_rejects_a_malformed_identifier(principal_factory, api_client):
    db = FakeExperimentDB([])

    response = _get(api_client, "/api/experiments/not-a-uuid", db, principal_factory("viewer"))

    assert response.status_code == 422


def _seed_experiment_rows(database_url: str) -> dict[str, str]:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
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
            db.add_all(
                [
                    Run(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        experiment_id=sandbox.id,
                        name="Sandbox Run 1",
                        status="completed",
                    ),
                    Run(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        experiment_id=sandbox.id,
                        name="Sandbox Run 2",
                        status="completed",
                    ),
                    Run(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        name="Sandbox Unassigned Run",
                        status="completed",
                    ),
                    Run(
                        id=uuid4(),
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        experiment_id=sandbox_archived.id,
                        name="Sandbox Archived Run",
                        status="archived",
                    ),
                    Run(
                        id=uuid4(),
                        workspace_id=COMPANY_HISTORY_ID,
                        experiment_id=company.id,
                        name="Company Run",
                        status="completed",
                    ),
                ]
            )
            identifiers = {
                "sandbox": str(sandbox.id),
                "sandbox_archived": str(sandbox_archived.id),
                "company": str(company.id),
            }
            db.commit()
            return identifiers
    finally:
        engine.dispose()


@pytest.mark.integration
def test_experiment_reads_are_workspace_local(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    ids = _seed_experiment_rows(guarded_database.database_url)

    with TestClient(app) as client:
        listing = client.get("/api/experiments")
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["total"] == 2
        assert ids["company"] not in listing.text
        by_id = {item["id"]: item for item in body["experiments"]}
        assert set(by_id) == {ids["sandbox"], ids["sandbox_archived"]}
        assert [item["id"] for item in body["experiments"]] == [
            ids["sandbox"],
            ids["sandbox_archived"],
        ]
        second_page = client.get("/api/experiments?limit=1&offset=1")
        assert [item["id"] for item in second_page.json()["experiments"]] == [
            ids["sandbox_archived"]
        ]
        assert by_id[ids["sandbox"]]["run_count"] == 2
        # Zero despite holding one archived run, which discovery treats as deleted (#473).
        assert by_id[ids["sandbox_archived"]]["run_count"] == 0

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
def test_experiment_list_matches_any_of_the_repeated_statuses(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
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
    finally:
        engine.dispose()

    with TestClient(app) as client:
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
