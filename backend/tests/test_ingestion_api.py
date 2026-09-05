"""Regression tests for ingestion endpoint auth wiring."""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import MagicMock

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.api.endpoints import ingestion as ingestion_endpoint

import pytest
from fastapi.params import Depends as DependsParam
from fastapi.routing import APIRoute

from app.api.endpoints.ingestion import (
    _retry_allowed,
    _safe_error_message,
    get_ingestion_job,
    list_ingestions,
    list_run_ingestions,
    reprocess_data_source,
    retry_ingestion_job,
    router,
)
from app.core.auth import require_auth
from app.models.domain import DataSource, IngestionJob, Run, UploadedFile
from app.schemas.auth import Principal, WorkspaceAccess


def _assert_signature_does_not_require_auth(func) -> None:
    for parameter in inspect.signature(func).parameters.values():
        if isinstance(parameter.default, DependsParam):
            assert parameter.default.dependency is not require_auth


def _get_route(path: str, method: str) -> APIRoute:
    for route in router.routes:
        if isinstance(route, APIRoute) and route.path == path and method in route.methods:
            return route
    raise AssertionError(f"Route not found: {method} {path}")


def test_ingestion_router_declares_require_auth_dependency():
    assert any(dep.dependency is require_auth for dep in router.dependencies)


def test_ingestion_handlers_do_not_declare_require_auth_directly():
    _assert_signature_does_not_require_auth(list_ingestions)
    _assert_signature_does_not_require_auth(list_run_ingestions)
    _assert_signature_does_not_require_auth(get_ingestion_job)
    _assert_signature_does_not_require_auth(reprocess_data_source)
    _assert_signature_does_not_require_auth(retry_ingestion_job)


def test_all_ingestion_routes_include_require_auth_dependency():
    routes = [
        _get_route("/ingestions", "GET"),
        _get_route("/runs/{run_id}/ingestions", "GET"),
        _get_route("/ingestions/{job_id}", "GET"),
        _get_route("/ingestions/{data_source_id}/reprocess", "POST"),
        _get_route("/ingestions/{job_id}/retry", "POST"),
    ]

    for route in routes:
        assert any(dep.call is require_auth for dep in route.dependant.dependencies)


def test_reprocess_commits_queue_state_without_opening_source_file():
    data_source_id = str(uuid4())
    run = Run(id=uuid4(), name="Missing source", data_revision=0)
    data_source = DataSource(
        id=uuid4(),
        run_id=run.id,
        source_type="csv_upload",
        source_name="missing.csv",
    )

    class _Query:
        def filter(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def first(self):
            return None

    class _FakeDB:
        committed = False
        rolled_back = False
        added = []

        def get(self, model, identifier):
            if model is DataSource and identifier == data_source_id:
                return data_source
            if model is Run and identifier == run.id:
                return run
            if model is IngestionJob:
                for obj in self.added:
                    if isinstance(obj, IngestionJob) and obj.id == identifier:
                        return obj
            return None

        def add(self, obj):
            self.added.append(obj)

        def query(self, model):
            return _Query()

        def flush(self):
            for obj in self.added:
                if getattr(obj, "id", None) is None:
                    obj.id = uuid4()
                if getattr(obj, "created_at", None) is None:
                    obj.created_at = datetime.now(timezone.utc)

        def commit(self):
            self.committed = True

        def rollback(self):
            self.rolled_back = True

    db = _FakeDB()

    handler = inspect.unwrap(reprocess_data_source)
    response = handler(
        request=SimpleNamespace(),
        data_source_id=data_source_id,
        actor=Principal(
            id=uuid4(),
            display_name="test-actor",
            principal_type="service",
            roles=["admin"],
        ),
        db=db,
    )

    assert response.status == "pending"
    assert response.run_id == str(run.id)
    assert db.committed is True
    assert db.rolled_back is False
    job = next(obj for obj in db.added if isinstance(obj, IngestionJob))
    assert job.step_details["worker"]["kind"] == "reprocess"


def test_terminal_failure_exposes_safe_cause_and_authorized_retry():
    workspace_id = uuid4()
    principal = Principal(
        id=uuid4(),
        display_name="technician",
        principal_type="service",
        roles=["technician"],
        active_workspace=WorkspaceAccess(
            id=workspace_id,
            slug="lab",
            name="Lab",
            role="technician",
        ),
    )
    job = IngestionJob(
        id=uuid4(),
        data_source_id=uuid4(),
        status="dead_letter",
        failure_kind="exhausted",
        error_message="psycopg details that must remain private",
        error_detail={"code": "source_file_missing", "file_path": "/private/source.csv"},
    )

    assert _safe_error_message(job) == "The retained source file is unavailable."
    assert _retry_allowed(job, principal) is True

    # The registry, not the failure kind: a restored file lets the same generation
    # ingest, and no operator action lets a malformed file parse.
    job.failure_kind = "permanent"
    assert _retry_allowed(job, principal) is True

    job.error_detail = {"code": "assay_csv_invalid"}
    assert _retry_allowed(job, principal) is False

    job.error_detail = {"code": "unknown_unit"}
    assert _retry_allowed(job, principal) is True


BASE_TIME = datetime(2026, 8, 16, 12, 0, tzinfo=timezone.utc)


def _matches(row: dict, criterion) -> bool:
    column = criterion.left
    expected = criterion.right.value
    actual = (
        row[column.key]
        if column.table.name == "data_sources"
        else getattr(row["job"], column.key)
    )
    return criterion.operator(actual, expected)


class _FakeIngestionQuery:
    """Query double evaluating filters in memory; joins and order_by are recorded, not proven."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.joins: list[tuple[str, object]] = []
        self.order_by_terms: list[str] = []
        self._offset = 0
        self._limit = None

    def join(self, target, *args, **kwargs):
        self.joins.append(("join", target))
        return self

    def outerjoin(self, target, *args, **kwargs):
        self.joins.append(("outerjoin", target))
        return self

    def filter(self, criterion):
        self.rows = [row for row in self.rows if _matches(row, criterion)]
        return self

    def order_by(self, *terms):
        self.order_by_terms = [str(term) for term in terms]
        self.rows.sort(
            key=lambda row: (row["job"].created_at, str(row["job"].id)),
            reverse=True,
        )
        return self

    def count(self):
        return len(self.rows)

    def offset(self, offset):
        self._offset = offset
        return self

    def limit(self, limit):
        self._limit = limit
        return self

    def all(self):
        end = None if self._limit is None else self._offset + self._limit
        return [
            (
                row["job"],
                row["run_id"],
                row["run_name"],
                row["file_id"],
                row["filename"],
                row["file_size"],
            )
            for row in self.rows[self._offset : end]
        ]


class _FakeRowCountQuery:
    """The grouped count per uploaded file; filters are recorded, not evaluated."""

    def __init__(self, counts):
        self.counts = counts

    def filter(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def all(self):
        return list(self.counts.items())


class _FakeIngestionListDB:
    """Session double returning one shared, stateful query; build a fresh instance per call."""

    def __init__(self, rows, row_counts=None):
        self.query_object = _FakeIngestionQuery(rows)
        self.row_count_query = _FakeRowCountQuery(row_counts or {})

    def query(self, *entities):
        # The endpoint runs a second, unrelated query for the row counts; handing it the
        # stateful listing double would let its filters mutate the rows under assertion.
        first = entities[0] if entities else None
        if getattr(first, "table", None) is not None and first.table.name == "measurements":
            return self.row_count_query
        return self.query_object


def _row(
    workspace_id: UUID,
    *,
    status: str = "completed",
    created_at: datetime = BASE_TIME,
    run_name: str = "Run A",
    filename: str | None = "batch.csv",
    file_size: int | None = 2048,
) -> dict:
    return {
        "workspace_id": workspace_id,
        "run_id": uuid4(),
        "run_name": run_name,
        "file_id": uuid4() if filename is not None else None,
        "filename": filename,
        "file_size": file_size if filename is not None else None,
        "job": IngestionJob(
            id=uuid4(),
            data_source_id=uuid4(),
            status=status,
            current_step="validate",
            created_at=created_at,
            completed_at=None,
        ),
    }


def _viewer(workspace_id: UUID) -> Principal:
    return Principal(
        id=uuid4(),
        display_name="viewer",
        principal_type="service",
        roles=["viewer"],
        active_workspace=WorkspaceAccess(
            id=workspace_id,
            slug="sandbox",
            name="Sandbox",
            role="viewer",
        ),
    )


def _list_ingestions(db, principal, **kwargs):
    handler = inspect.unwrap(list_ingestions)
    return handler(
        request=SimpleNamespace(),
        principal=principal,
        db=db,
        **{"limit": 20, "offset": 0, "since": None, "status": None, **kwargs},
    )


@pytest.fixture
def workspace_enforcement(monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")


def test_list_ingestions_returns_only_active_workspace_jobs(workspace_enforcement):
    workspace_id = uuid4()
    visible = _row(workspace_id)
    hidden = _row(uuid4(), run_name="Foreign Run", filename="foreign.csv")
    db = _FakeIngestionListDB([visible, hidden])

    response = _list_ingestions(db, _viewer(workspace_id))

    assert response.total == 1
    assert [job.id for job in response.jobs] == [str(visible["job"].id)]
    assert response.has_more is False
    serialized = response.model_dump_json()
    assert str(hidden["job"].id) not in serialized
    assert "Foreign Run" not in serialized


def test_list_ingestions_returns_run_and_file_context(workspace_enforcement):
    workspace_id = uuid4()
    row = _row(workspace_id, run_name="Fed-batch 12", filename="fedbatch.csv")
    api_row = _row(workspace_id, run_name="API import", filename=None)
    db = _FakeIngestionListDB([row, api_row])

    response = _list_ingestions(db, _viewer(workspace_id))
    jobs = {job.id: job for job in response.jobs}

    # The row-shaped double cannot see join semantics, so pin the join kinds:
    # an inner join to UploadedFile would drop every source without a file.
    assert db.query_object.joins == [
        ("join", DataSource),
        ("join", Run),
        ("outerjoin", UploadedFile),
    ]
    assert response.limit == 20
    listed = jobs[str(row["job"].id)]
    assert listed.run_id == str(row["run_id"])
    assert listed.run_name == "Fed-batch 12"
    assert listed.filename == "fedbatch.csv"
    assert listed.data_source_id == str(row["job"].data_source_id)
    assert jobs[str(api_row["job"].id)].filename is None


def test_list_ingestions_reports_what_each_job_landed(workspace_enforcement):
    workspace_id = uuid4()
    landed = _row(workspace_id, filename="fedbatch.csv", file_size=4096)
    landed_nothing = _row(workspace_id, filename="empty.csv", file_size=12)
    from_an_api = _row(workspace_id, filename=None)
    db = _FakeIngestionListDB(
        [landed, landed_nothing, from_an_api],
        row_counts={landed["file_id"]: 1_204},
    )

    jobs = {job.id: job for job in _list_ingestions(db, _viewer(workspace_id)).jobs}

    assert jobs[str(landed["job"].id)].row_count == 1_204
    assert jobs[str(landed["job"].id)].file_size_bytes == 4096
    assert jobs[str(landed_nothing["job"].id)].row_count == 0
    assert jobs[str(from_an_api["job"].id)].row_count is None
    assert jobs[str(from_an_api["job"].id)].file_size_bytes is None


def test_list_ingestions_paginates_newest_first(workspace_enforcement):
    workspace_id = uuid4()
    rows = [
        _row(workspace_id, created_at=BASE_TIME - timedelta(hours=index))
        for index in range(3)
    ]
    db = _FakeIngestionListDB(rows)
    principal = _viewer(workspace_id)

    first_page = _list_ingestions(db, principal, limit=2)

    assert first_page.total == 3
    assert first_page.limit == 2
    assert first_page.has_more is True
    assert [job.id for job in first_page.jobs] == [
        str(rows[0]["job"].id),
        str(rows[1]["job"].id),
    ]
    assert db.query_object.order_by_terms == [
        "ingestion_jobs.created_at DESC",
        "ingestion_jobs.id DESC",
    ]

    last_page = _list_ingestions(_FakeIngestionListDB(rows), principal, limit=2, offset=2)

    assert last_page.offset == 2
    assert last_page.has_more is False
    assert [job.id for job in last_page.jobs] == [str(rows[2]["job"].id)]


def test_list_ingestions_filters_by_since_and_status(workspace_enforcement):
    workspace_id = uuid4()
    since = BASE_TIME - timedelta(hours=1)
    recent_failure = _row(workspace_id, status="failed")
    recent_success = _row(workspace_id, status="completed")
    # `since` is an inclusive lower bound.
    boundary_failure = _row(workspace_id, status="failed", created_at=since)
    old_failure = _row(
        workspace_id,
        status="failed",
        created_at=BASE_TIME - timedelta(days=2),
    )
    rows = [recent_failure, recent_success, boundary_failure, old_failure]
    principal = _viewer(workspace_id)

    since_only = _list_ingestions(
        _FakeIngestionListDB(rows),
        principal,
        since=since,
    )
    status_only = _list_ingestions(_FakeIngestionListDB(rows), principal, status="failed")
    both = _list_ingestions(
        _FakeIngestionListDB(rows),
        principal,
        since=since,
        status="failed",
    )

    assert {job.id for job in since_only.jobs} == {
        str(recent_failure["job"].id),
        str(recent_success["job"].id),
        str(boundary_failure["job"].id),
    }
    assert {job.id for job in status_only.jobs} == {
        str(recent_failure["job"].id),
        str(boundary_failure["job"].id),
        str(old_failure["job"].id),
    }
    assert [job.id for job in both.jobs] == [
        str(recent_failure["job"].id),
        str(boundary_failure["job"].id),
    ]
    assert both.total == 2


@pytest.mark.parametrize("error_type", [RuntimeError, IntegrityError])
def test_reprocess_queue_failure_exposes_only_coded_correlated_message(monkeypatch, caplog, error_type):
    source = DataSource(id=uuid4(), run_id=uuid4(), source_kind="timeseries")
    run = Run(id=source.run_id, name="run")
    db = MagicMock()
    db.get.side_effect = lambda model, key: source if model is DataSource else run
    db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
    private_message = "private_constraint /srv/private.csv driver password parameter"
    error = (IntegrityError("INSERT private_table", {}, Exception(private_message))
             if error_type is IntegrityError else RuntimeError(private_message))
    monkeypatch.setattr(ingestion_endpoint, "_active_ingestion_job", lambda *args: None)
    monkeypatch.setattr(ingestion_endpoint, "enqueue_reprocess_job", MagicMock(side_effect=error))
    with pytest.raises(HTTPException) as caught:
        inspect.unwrap(reprocess_data_source)(
            request=SimpleNamespace(), data_source_id=str(source.id),
            actor=Principal(id=uuid4(), display_name="actor", principal_type="service", roles=["admin"]),
            db=db,
        )
    assert caught.value.status_code == 500
    assert caught.value.detail["code"] == "reprocessing_queue_creation_failed"
    assert "private_constraint" not in str(caught.value.detail)
    assert private_message in caplog.text
    assert caught.value.detail["correlation_id"] in caplog.text
    db.rollback.assert_called_once()
