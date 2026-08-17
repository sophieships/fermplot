"""Tests for the read-only experiments API."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.api.endpoints import experiments as experiments_endpoints
from app.api.endpoints.experiments import _run_count_column
from app.core.auth import require_auth
from app.core.authorization import require_workspace_viewer
from app.db.database import get_db
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Experiment, Run
from app.schemas.auth import Principal, WorkspaceAccess

REPO_ROOT = Path(__file__).resolve().parents[2]
PERMISSION_PATH = REPO_ROOT / "docs" / "contracts" / "workspace-route-permissions.json"
READ_SCOPE_PATH = REPO_ROOT / "docs" / "contracts" / "workspace-read-scopes.json"
LIST_OPERATION = "GET /api/experiments"
DETAIL_OPERATION = "GET /api/experiments/{experiment_id}"


def _principal(*, workspace: bool = False) -> Principal:
    access = (
        WorkspaceAccess(id=uuid4(), slug="sandbox", name="Sandbox", role="viewer")
        if workspace
        else None
    )
    return Principal(
        id=uuid4(),
        display_name="tester",
        principal_type="service",
        roles=["admin"],
        workspaces=[access] if access else [],
        active_workspace=access,
    )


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
        return [row if self._with_run_counts else row[0] for row in self._page()]

    def first(self):
        page = self._page()
        if not page:
            return None
        return page[0] if self._with_run_counts else page[0][0]


class FakeExperimentDB:
    """Fake session exposing one prepared experiment query."""

    def __init__(self, rows: list[tuple[SimpleNamespace, int]]):
        self.query_object = FakeExperimentQuery(rows)

    def query(self, *_entities):
        return self.query_object


def _get(path: str, db: FakeExperimentDB, principal: Principal):
    app.dependency_overrides[require_auth] = lambda: principal
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            return client.get(path)
    finally:
        app.dependency_overrides.clear()


def test_list_experiments_returns_identity_status_and_run_count():
    """The list exposes each experiment's identity plus how many runs it groups."""
    experiment = _experiment()
    archived = _experiment(name="DOE-0", status="archived", description=None)
    db = FakeExperimentDB([(experiment, 3), (archived, 0)])

    response = _get("/api/experiments", db, _principal())

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "experiments": [
            {
                "id": str(experiment.id),
                "name": "DOE-1",
                "description": "Two-factor screen",
                "status": "active",
                "run_count": 3,
                "created_at": experiment.created_at.isoformat().replace("+00:00", "Z"),
                "updated_at": experiment.updated_at.isoformat().replace("+00:00", "Z"),
            },
            {
                "id": str(archived.id),
                "name": "DOE-0",
                "description": None,
                "status": "archived",
                "run_count": 0,
                "created_at": archived.created_at.isoformat().replace("+00:00", "Z"),
                "updated_at": archived.updated_at.isoformat().replace("+00:00", "Z"),
            },
        ],
        "total": 2,
        "limit": 50,
        "offset": 0,
    }


def test_list_experiments_pages_within_the_bounded_limit():
    """`limit` pages the list and refuses a page larger than the contract allows."""
    rows = [(_experiment(name=f"DOE-{index}"), index) for index in range(3)]
    db = FakeExperimentDB(rows)

    paged = _get("/api/experiments?limit=1&offset=1", db, _principal())
    unbounded = _get("/api/experiments?limit=201", db, _principal())

    assert paged.status_code == 200
    assert [item["name"] for item in paged.json()["experiments"]] == ["DOE-1"]
    assert paged.json() == {
        "experiments": paged.json()["experiments"],
        "total": 3,
        "limit": 1,
        "offset": 1,
    }
    assert unbounded.status_code == 422


def test_list_experiments_escapes_wildcards_in_the_search_term():
    """A literal `%` or `_` in a search term is a character, not a wildcard.

    Unescaped, `search=50%` matches every experiment, so the user reads a whole workspace
    as the result of a specific search. The fake session cannot execute SQL, so the
    criterion the endpoint built is compiled and inspected instead.
    """
    db = FakeExperimentDB([])

    assert _get("/api/experiments?search=50%25_a", db, _principal()).status_code == 200

    compiled = [
        str(criterion.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        for criterion in db.query_object.criteria
    ]
    # `%` and `\` arrive doubled in the compiled text (paramstyle escaping); what matters
    # is that both wildcards reached SQL behind the escape character.
    assert any(r"50\\%%\\_a" in text for text in compiled), compiled
    assert any("ESCAPE" in text for text in compiled), compiled
    # Both columns stay searchable, as they are in run discovery.
    assert any("experiments.description ILIKE" in text for text in compiled), compiled


def test_list_experiments_rejects_a_status_outside_the_vocabulary():
    """Only the two documented statuses are filterable; anything else is a 422."""
    db = FakeExperimentDB([])

    response = _get("/api/experiments?status=deleted", db, _principal())

    assert response.status_code == 422


def test_experiment_reads_scope_their_query_to_the_workspace_column(
    monkeypatch: pytest.MonkeyPatch,
):
    """Both reads must hand the workspace owner column to the shared scoping helper.

    The fake session cannot execute a WHERE clause, so this pins the one thing a fake
    can still prove: that neither route reads experiments without going through
    `scope_workspace_query` on `Experiment.workspace_id`.
    """
    scoped: list[object] = []

    def recording_scope(query, workspace_column, principal):
        scoped.append(workspace_column)
        return query

    monkeypatch.setattr(experiments_endpoints, "scope_workspace_query", recording_scope)
    experiment = _experiment()
    db = FakeExperimentDB([(experiment, 1)])

    assert _get("/api/experiments", db, _principal()).status_code == 200
    assert _get(f"/api/experiments/{experiment.id}", db, _principal()).status_code == 200
    assert [column is Experiment.workspace_id for column in scoped] == [True, True]


def test_run_count_excludes_archived_runs():
    """The count must not include runs the list it links to will not show.

    Asserted on the compiled SQL because the predicate is the whole point: an archived run
    is a deleted run as far as discovery is concerned (#473), so a count that includes it
    would put a number next to a link to `/runs?experiment_id=` that the linked page
    contradicts.
    """
    sql = str(
        _run_count_column().compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "runs.status != 'archived'" in sql
    assert "runs.experiment_id = experiments.id" in sql
    assert "runs.workspace_id = experiments.workspace_id" in sql


def test_get_experiment_returns_the_detail_record():
    """Detail carries the same fields as a list item, including the run count."""
    experiment = _experiment()
    db = FakeExperimentDB([(experiment, 7)])

    response = _get(f"/api/experiments/{experiment.id}", db, _principal())

    assert response.status_code == 200
    assert response.json()["id"] == str(experiment.id)
    assert response.json()["run_count"] == 7


def test_get_experiment_hides_a_foreign_or_unknown_id_behind_one_response(
    monkeypatch: pytest.MonkeyPatch,
):
    """A miss is one generic 404 with no detail beyond the code.

    That this is the *same* response a hidden experiment gets is the integration test's
    assertion; a fake session cannot hide a row it was never given.
    """
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    principal = _principal(workspace=True)
    db = FakeExperimentDB([])
    app.dependency_overrides[require_workspace_viewer] = lambda: principal
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            response = client.get(f"/api/experiments/{uuid4()}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "not_found"}}


def test_get_experiment_rejects_a_malformed_identifier():
    """A malformed UUID is a 422, not a lookup that could leak a miss as a 404."""
    db = FakeExperimentDB([])

    response = _get("/api/experiments/not-a-uuid", db, _principal())

    assert response.status_code == 422


def test_experiment_routes_are_classified_and_wired_as_workspace_viewer_reads():
    """Both routes carry the viewer dependency their contract entries promise."""
    permissions = json.loads(PERMISSION_PATH.read_text())
    read_scopes = json.loads(READ_SCOPE_PATH.read_text())
    routes = {
        f"{method} {route.path_format}": route
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    for operation in (LIST_OPERATION, DETAIL_OPERATION):
        assert permissions[operation] == "workspace_viewer"
        assert read_scopes[operation]["scope"] == "workspace"
        assert read_scopes[operation]["owner"] == "Experiment.workspace_id"
        assert read_scopes[operation]["access_path"] == "workspace_query_filter"
        dependencies = {
            getattr(dependency.call, "__name__", "")
            for dependency in routes[operation].dependant.dependencies
        }
        assert "require_workspace_viewer" in dependencies

    assert read_scopes[LIST_OPERATION]["hidden_behavior"] == {
        "semantics": "foreign_rows_excluded"
    }
    assert read_scopes[DETAIL_OPERATION]["hidden_behavior"] == {
        "status": 404,
        "code": "not_found",
    }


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
    """Experiments and their run counts stop at the active workspace boundary."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    ids = _seed_experiment_rows(guarded_database.database_url)

    with TestClient(app) as client:
        listing = client.get("/api/experiments")
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["total"] == 2
        assert ids["company"] not in listing.text
        by_id = {item["id"]: item for item in body["experiments"]}
        assert set(by_id) == {ids["sandbox"], ids["sandbox_archived"]}
        # Newest first, which is what makes the bounded name page the useful 200.
        assert [item["id"] for item in body["experiments"]] == [
            ids["sandbox"],
            ids["sandbox_archived"],
        ]
        second_page = client.get("/api/experiments?limit=1&offset=1")
        assert [item["id"] for item in second_page.json()["experiments"]] == [
            ids["sandbox_archived"]
        ]
        # Only the two assigned runs count: the unassigned sandbox run and the company run,
        # which belongs to another workspace's experiment, are both outside this group.
        assert by_id[ids["sandbox"]]["run_count"] == 2
        # Zero despite holding one archived run, which discovery treats as deleted (#473).
        assert by_id[ids["sandbox_archived"]]["run_count"] == 0

        active = client.get("/api/experiments?status=active")
        archived = client.get("/api/experiments?status=archived")
        searched = client.get("/api/experiments?search=retired")
        assert [item["id"] for item in active.json()["experiments"]] == [ids["sandbox"]]
        assert [item["id"] for item in archived.json()["experiments"]] == [
            ids["sandbox_archived"]
        ]
        assert [item["id"] for item in searched.json()["experiments"]] == [
            ids["sandbox_archived"]
        ]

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
