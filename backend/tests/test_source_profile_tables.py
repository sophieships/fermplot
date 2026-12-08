"""Approval scans keep published matches when an attempt ends partway through."""

from dataclasses import replace
from datetime import timedelta
from functools import partial
from threading import Event
from uuid import UUID

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import Job, SourceProfileRevision, StagedSourceFileLayout, Workspace
from app.models.source_profile_scan import SourceProfileScanProgress
from app.services.initiating_authority import initiating_actor
from app.services.jobs import NewJob, enqueue_unreceipted
from app.workers import job_queue, source_profile_tables
from app.workers.job_queue import JobRefused
from tests.layout_profile_fixtures import HOURS, document, value
from tests.migration_fixtures import _alembic
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _drain_approved_tables
from tests.source_file_split_fixtures import splitting as splitting
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _stage

pytestmark = pytest.mark.integration

CLAIM_TIMES = ("claimed_at", "lease_expires_at", "wall_deadline_at")


@pytest.fixture
def approval(splitting):
    client, engine = splitting
    file_ids = set()
    for index in range(4):
        content = f"Time (h),Glucose (g/L)\n0,{index}\n1,{index + 1}\n".encode()
        staged = _stage(client, {}, content=content, filename=f"match-{index}.csv")
        assert staged.status_code == 201, staged.text
        example = staged.json()["result"]["id"]
        file_ids.add(UUID(example))
    layout = document(["Time (h)", "Glucose (g/L)"], [HOURS, value()], encoding="cp1252")
    profile_id, revision_id = _approved_revision(client, {}, example, layout)
    with Session(engine) as db:
        reviewed = db.get_one(SourceProfileRevision, UUID(revision_id)).layout_fingerprint
        job_id = db.scalars(select(Job.id)).one()
    assert not _recorded(engine, reviewed)
    return client, engine, profile_id, reviewed, job_id, file_ids


def _recorded(engine, reviewed):
    with Session(engine) as db:
        return set(
            db.scalars(
                select(StagedSourceFileLayout.staged_source_file_id).where(
                    StagedSourceFileLayout.sheet.is_(None),
                    StagedSourceFileLayout.layout_fingerprint == reviewed,
                )
            )
        )


def _claim(engine, *, wall_seconds=30):
    kind = source_profile_tables.SOURCE_PROFILE_TABLES_KIND
    shorter = replace(kind, policy=replace(kind.policy, wall_deadline_seconds=wall_seconds))
    claim = job_queue.transact(
        engine, partial(job_queue.claim, kind=shorter, owner="approval-test")
    )
    assert claim is not None
    return claim


def _attempt(engine, claim):
    source_profile_tables.run_attempt(
        claim,
        stop=Event(),
        wall_deadline_monotonic=30,
        database_url=engine.url.render_as_string(hide_password=False),
    )


@pytest.mark.parametrize("recover", ["release", "reap"])
def test_a_scan_past_its_deadline_keeps_matches_and_resumes(
    approval, backdate_row, monkeypatch, recover
):
    _, engine, _, reviewed, job_id, file_ids = approval
    claim = _claim(engine)
    reader = source_profile_tables.read_candidate
    read = []
    now = 0.0

    def advance_time(db, eligible, file_id, root, layout):
        nonlocal now
        data = reader(db, eligible, file_id, root, layout)
        read.append(file_id)
        now += 6
        if len(read) == 2:
            now = 31
            backdate_row("jobs", job_id, timedelta(seconds=31), *CLAIM_TIMES)
        return data

    with monkeypatch.context() as first_attempt:
        first_attempt.setattr(source_profile_tables, "monotonic", lambda: now)
        first_attempt.setattr(source_profile_tables, "read_candidate", advance_time)
        with pytest.raises(JobRefused, match="^deadline_exceeded$") as refused:
            _attempt(engine, claim)

    if recover == "reap":
        assert job_queue.transact(engine, job_queue.reap) == 1
    else:
        job_queue.transact(engine, partial(job_queue.release, claim=claim, code=refused.value.code))

    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        assert (_recorded(engine, reviewed), job.state, job.attempt_count) == (
            {read[0]},
            "queued",
            1,
        )

    retried = []

    def trace_read(db, eligible, file_id, root, layout):
        retried.append(file_id)
        return reader(db, eligible, file_id, root, layout)

    backdate_row("jobs", job_id, timedelta(seconds=2), "run_after")
    with monkeypatch.context() as retry:
        retry.setattr(source_profile_tables, "read_candidate", trace_read)
        _drain_approved_tables(engine)

    assert set(retried) == file_ids - {read[0]}
    after_retry = _recorded(engine, reviewed)
    assert after_retry == file_ids
    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        assert (job.state, job.attempt_count) == ("succeeded", 2)
        db.execute(
            delete(StagedSourceFileLayout).where(
                StagedSourceFileLayout.layout_fingerprint == reviewed
            )
        )
        enqueue_unreceipted(
            db,
            initiating_actor(db, job),
            NewJob(job.kind, job.max_attempts, payload=job.payload, dedupe_key=job.dedupe_key),
        )
        db.commit()

    _drain_approved_tables(engine)
    assert _recorded(engine, reviewed) == after_retry


def test_a_bad_file_is_logged_and_the_other_files_are_recorded(approval, monkeypatch, caplog):
    _, engine, _, reviewed, job_id, file_ids = approval
    bad_id = min(file_ids)
    reader = source_profile_tables.read_candidate

    def unreadable(db, eligible, file_id, root, layout):
        if file_id == bad_id:
            raise OSError("reading staged bytes failed")
        return reader(db, eligible, file_id, root, layout)

    monkeypatch.setattr(source_profile_tables, "read_candidate", unreadable)
    _drain_approved_tables(engine)

    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        assert (_recorded(engine, reviewed), job.state) == (file_ids - {bad_id}, "succeeded")
    assert any(
        all(value in record.getMessage() for value in (str(bad_id), str(job_id), "OSError"))
        and record.exc_info
        and record.exc_info[0] is OSError
        for record in caplog.records
    )


def test_a_scan_resumes_past_nonmatching_files_after_its_deadline(
    approval, backdate_row, monkeypatch
):
    _, engine, _, reviewed, job_id, file_ids = approval
    claim = _claim(engine)
    reader = source_profile_tables.read_candidate
    first_reads = []
    retried = []
    now = 0.0

    def first_attempt_read(db, eligible, file_id, root, layout):
        first_reads.append(file_id)
        return b"Time (h),Lactate (g/L)\n0,1\n1,2\n"

    def clock():
        nonlocal now
        moment = now
        if len(first_reads) == 2:
            now = 31
        return moment

    with monkeypatch.context() as first_attempt:
        first_attempt.setattr(source_profile_tables, "_CHUNK_FILES", 1)
        first_attempt.setattr(source_profile_tables, "monotonic", clock)
        first_attempt.setattr(source_profile_tables, "read_candidate", first_attempt_read)
        with pytest.raises(JobRefused, match="^deadline_exceeded$") as refused:
            _attempt(engine, claim)

    assert len(first_reads) == 2
    assert not _recorded(engine, reviewed)
    assert job_queue.transact(engine, partial(job_queue.heartbeat, claim=claim)) is None
    assert (
        job_queue.transact(engine, partial(job_queue.release, claim=claim, code=refused.value.code))
        == "queued"
    )

    def retry_read(db, eligible, file_id, root, layout):
        retried.append(file_id)
        if file_id in first_reads:
            return b"Time (h),Lactate (g/L)\n0,1\n1,2\n"
        return reader(db, eligible, file_id, root, layout)

    monkeypatch.setattr(source_profile_tables, "read_candidate", retry_read)
    backdate_row("jobs", job_id, timedelta(seconds=2), "run_after")
    _drain_approved_tables(engine)

    remaining = file_ids - set(first_reads)
    assert retried == sorted(remaining)
    assert first_reads + retried == sorted(file_ids)
    assert _recorded(engine, reviewed) == remaining
    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        assert (job.state, job.attempt_count) == ("succeeded", 2)


def test_a_lease_lost_between_chunks_keeps_matches_and_the_retry_completes(
    approval, backdate_row, monkeypatch
):
    _, engine, _, reviewed, job_id, file_ids = approval
    claim = _claim(engine, wall_seconds=600)
    reader = source_profile_tables.read_candidate
    read = []

    def lose_lease(db, eligible, file_id, root, layout):
        read.append(file_id)
        if len(read) == 2:
            backdate_row("jobs", job_id, timedelta(seconds=61), *CLAIM_TIMES)
            assert job_queue.transact(engine, job_queue.reap) == 1
        return reader(db, eligible, file_id, root, layout)

    with monkeypatch.context() as stale:
        stale.setattr(source_profile_tables, "_CHUNK_FILES", 1)
        stale.setattr(source_profile_tables, "monotonic", lambda: 0)
        stale.setattr(source_profile_tables, "read_candidate", lose_lease)
        with pytest.raises(JobRefused, match="^lease_lost$"):
            _attempt(engine, claim)

    assert _recorded(engine, reviewed) == {read[0]}
    assert len(read) == 2
    backdate_row("jobs", job_id, timedelta(seconds=2), "run_after")
    _drain_approved_tables(engine)
    assert _recorded(engine, reviewed) == file_ids
    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        assert (job.state, job.attempt_count) == ("succeeded", 2)


def test_a_retirement_between_chunks_ends_the_scan_with_its_earlier_matches(approval, monkeypatch):
    client, engine, profile_id, reviewed, job_id, _ = approval
    reader = source_profile_tables.read_candidate
    read = []

    def retire(db, eligible, file_id, root, layout):
        if len(read) == 1:
            response = client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed({}))
            assert response.status_code == 200, response.text
        read.append(file_id)
        return reader(db, eligible, file_id, root, layout)

    monkeypatch.setattr(source_profile_tables, "monotonic", lambda: len(read) * 6)
    monkeypatch.setattr(source_profile_tables, "read_candidate", retire)
    _drain_approved_tables(engine)

    assert _recorded(engine, reviewed) == {read[0]}
    assert len(read) == 2
    with Session(engine) as db:
        assert db.get_one(Job, job_id).state == "succeeded"


def test_the_scan_cursor_belongs_to_its_jobs_workspace_and_cascades_with_the_job(approval):
    _, engine, _, reviewed, job_id, file_ids = approval
    _drain_approved_tables(engine)

    with Session(engine) as db:
        job = db.get_one(Job, job_id)
        other_workspace = db.scalar(
            select(Workspace.id).where(Workspace.id != job.workspace_id).limit(1)
        )
        assert other_workspace is not None
        reassign = (
            update(SourceProfileScanProgress)
            .where(SourceProfileScanProgress.id == job_id)
            .values(workspace_id=other_workspace)
        )
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(reassign)
        db.delete(job)
        db.commit()

    with Session(engine) as db:
        assert db.get(SourceProfileScanProgress, job_id) is None
    assert _recorded(engine, reviewed) == file_ids


def test_downgrade_keeps_jobs_and_recorded_matches(approval, guarded_database):
    _, engine, _, reviewed, job_id, file_ids = approval
    _drain_approved_tables(engine)

    downgraded = _alembic(guarded_database, "downgrade", "production_start_event_20261207")
    assert downgraded.returncode == 0, downgraded.stderr
    assert _recorded(engine, reviewed) == file_ids
    with Session(engine) as db:
        assert db.get_one(Job, job_id).state == "succeeded"
