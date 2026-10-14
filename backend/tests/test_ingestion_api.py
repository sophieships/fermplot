"""Regression tests for ingestion endpoint auth wiring."""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import MagicMock

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import operators

from app.api.endpoints import ingestion as ingestion_endpoint

import pytest

from app.api.endpoints.ingestion import (
    _retry_allowed,
    _safe_error_message,
    list_ingestions,
    reprocess_data_source,
)
from app.models.domain import DataSource, IngestionJob, Run, UploadedFile
from app.schemas.auth import Principal, WorkspaceAccess


@pytest.mark.parametrize("action", ["reprocess", "retry"])
def test_ingestion_writes_refuse_a_request_without_a_session(api_client, action):
    response = api_client(lifespan=False).post(f"/api/ingestions/{uuid4()}/{action}")

    assert response.status_code == 401


def test_reprocess_commits_queue_state_without_opening_source_file():
    workspace_id = uuid4()
    data_source_id = str(uuid4())
    run = Run(id=uuid4(), workspace_id=workspace_id, name="Missing source", data_revision=0)
    data_source = DataSource(
        id=UUID(data_source_id),
        workspace_id=workspace_id,
        run_id=run.id,
        source_type="csv_upload",
        source_name="missing.csv",
    )

    class _Query:
        def __init__(self, result):
            self.result = result

        def filter(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def first(self):
            return self.result

    class _FakeDB:
        committed = False
        rolled_back = False
        added = []

        def get(self, model, identifier):
            if model is DataSource and str(identifier) == data_source_id:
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
            return _Query(data_source if model is DataSource else None)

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
            active_workspace=WorkspaceAccess(
                id=workspace_id, slug="lab", name="Lab", role="technician"
            ),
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
    if criterion.operator is operators.in_op:
        return actual in expected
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


class _FakeIngestionListDB:
    """Session double for a single bounded job listing, with no per-file count reads."""

    def __init__(self, rows):
        self.query_object = _FakeIngestionQuery(rows)

    def query(self, *entities):
        assert entities[0] is IngestionJob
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


def test_list_ingestions_returns_only_active_workspace_jobs():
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


def test_list_ingestions_returns_run_and_file_context():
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


def test_list_ingestions_reports_what_each_job_landed():
    workspace_id = uuid4()
    initial = _row(workspace_id, status="superseded")
    replacement = _row(workspace_id)
    failed = _row(workspace_id, status="failed")
    assay = _row(workspace_id)
    pending = _row(workspace_id, status="pending")
    initial["job"].step_details = {"curate": {"rows_curated": 1204}}
    replacement["file_id"] = initial["file_id"]
    replacement["job"].data_source_id = initial["job"].data_source_id
    replacement["job"].step_details = {"curate": {"rows_curated": 17}}
    failed["file_id"] = initial["file_id"]
    failed["job"].step_details = {"curate": {"rows_curated": 0}}
    assay["job"].step_details = {
        "assay_ingest": {"rows_parsed": 8, "samples_created": 3, "assay_results_created": 8},
        "result": {"rows_processed": 8},
    }
    rows = [initial, replacement, failed, assay, pending]
    response = _list_ingestions(_FakeIngestionListDB(rows), _viewer(workspace_id))
    jobs = {job.id: job for job in response.jobs}
    assert [jobs[str(row["job"].id)].row_count for row in rows] == [1204, 17, 0, None, None]
    assay_job = jobs[str(assay["job"].id)]
    assert (assay_job.samples_created, assay_job.assay_results_created, assay_job.rows_processed) == (3, 8, 8)


def test_list_ingestions_counts_a_job_without_a_worker_result(api_client):
    workspace_id = uuid4()
    corpus = _row(workspace_id)
    corpus["job"].step_details = {
        "parse": {"total_rows": 240},
        "normalize": {},
        "validate": {},
        "curate": {"rows_curated": 1920},
    }
    stopped_before_curate = _row(workspace_id, status="failed")
    stopped_before_curate["job"].step_details = {"parse": {"total_rows": 240}}
    viewer = _viewer(workspace_id)
    client = api_client(
        principal=viewer,
        authorization=viewer,
        db=_FakeIngestionListDB([corpus, stopped_before_curate]),
        lifespan=False,
    )

    response = client.get("/api/ingestions")

    assert response.status_code == 200, response.text
    counters = ("row_count", "rows_processed", "samples_created", "assay_results_created")
    jobs = {job["id"]: tuple(job[name] for name in counters) for job in response.json()["jobs"]}
    assert jobs == {
        str(corpus["job"].id): (1920, 240, None, None),
        str(stopped_before_curate["job"].id): (None, None, None, None),
    }


def test_list_ingestions_paginates_newest_first():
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


def test_list_ingestions_filters_by_since_and_status():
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
    status_only = _list_ingestions(_FakeIngestionListDB(rows), principal, status=["failed"])
    both = _list_ingestions(
        _FakeIngestionListDB(rows),
        principal,
        since=since,
        status=["failed"],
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


def test_list_ingestions_accepts_several_statuses():
    workspace_id = uuid4()
    failed = _row(workspace_id, status="failed")
    dead_letter = _row(workspace_id, status="dead_letter", created_at=BASE_TIME - timedelta(hours=1))
    completed = _row(workspace_id, status="completed")

    response = _list_ingestions(
        _FakeIngestionListDB([failed, dead_letter, completed]),
        _viewer(workspace_id),
        status=["failed", "dead_letter"],
    )

    assert [job.id for job in response.jobs] == [
        str(failed["job"].id),
        str(dead_letter["job"].id),
    ]
    assert response.total == 2


@pytest.mark.parametrize("error_type", [RuntimeError, IntegrityError])
def test_reprocess_queue_failure_exposes_only_coded_correlated_message(monkeypatch, caplog, error_type):
    workspace = WorkspaceAccess(id=uuid4(), slug="lab", name="Lab", role="technician")
    source = DataSource(
        id=uuid4(), workspace_id=workspace.id, run_id=uuid4(), source_kind="timeseries"
    )
    run = Run(id=source.run_id, workspace_id=workspace.id, name="run")
    db = MagicMock()
    db.get.side_effect = lambda model, key: source if model is DataSource else run
    db.query.return_value.filter.return_value.filter.return_value.first.return_value = source
    private_message = "private_constraint /srv/private.csv driver password parameter"
    error = (IntegrityError("INSERT private_table", {}, Exception(private_message))
             if error_type is IntegrityError else RuntimeError(private_message))
    monkeypatch.setattr(ingestion_endpoint, "_active_ingestion_job", lambda *args: None)
    monkeypatch.setattr(ingestion_endpoint, "enqueue_reprocess_job", MagicMock(side_effect=error))
    with pytest.raises(HTTPException) as caught:
        inspect.unwrap(reprocess_data_source)(
            request=SimpleNamespace(), data_source_id=str(source.id),
            actor=Principal(
                id=uuid4(),
                display_name="actor",
                principal_type="service",
                roles=["admin"],
                active_workspace=workspace,
            ),
            db=db,
        )
    assert caught.value.status_code == 500
    assert caught.value.detail["code"] == "reprocessing_queue_creation_failed"
    assert "private_constraint" not in str(caught.value.detail)
    assert private_message in caplog.text
    assert caught.value.detail["correlation_id"] in caplog.text
    db.rollback.assert_called_once()
