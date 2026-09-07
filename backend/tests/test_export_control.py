"""Claim, lease, attachment and terminal fences of report export attempts on PostgreSQL."""

import hashlib
import os
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.domain import ReportExportAttempt, ReportExportFile, ReportExportRequest
from app.workers.export_control import (
    ExportClaim,
    attach_output,
    attempt_refused,
    claim_next_request,
    expire_lost_attempts,
    finalize_attempt,
    heartbeat_attempt,
    load_manifest,
    record_child_identity,
)
from app.workers.process_identity import HostIdentity
from app.workers.response_control import AttemptRefused
from tests.report_fixtures import build_manifest
from tests.test_report_exports_api import exports, register_worker  # noqa: F401

pytestmark = pytest.mark.integration
HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())
BUILD = "d" * 64
PROFILE = "publication-v1"


def _claim(db, **overrides) -> ExportClaim | None:
    return claim_next_request(
        db,
        host=HOST,
        service_instance_id=HOST.service_instance_id,
        supervisor_pid=os.getpid(),
        supervisor_start_ticks=1,
        renderer_profile=PROFILE,
        renderer_build=BUILD,
        **overrides,
    )


def _queued(exports, export_format="pdf") -> UUID:  # noqa: F811
    register_worker(exports.engine)
    return UUID(exports.request(body={"format": export_format}).json()["result"]["id"])


def _attach(db, claim, manifest, content=b"%PDF-1.7 bytes") -> UUID:
    return attach_output(
        db,
        claim,
        manifest=manifest,
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        digests={"profile": PROFILE},
    )


def test_claims_take_the_oldest_queued_request_of_the_worker_profile(exports):  # noqa: F811
    first = _queued(exports)
    second = _queued(exports, "html")
    with Session(exports.engine) as db:
        claim = _claim(db)
        assert claim is not None and claim.request_id == first
        assert claim.attempt_number == 1 and claim.format == "pdf"
        assert claim.wall_deadline_at - db.get_one(
            ReportExportAttempt, claim.attempt_id
        ).claimed_at == timedelta(seconds=120)
        again = _claim(db)
        assert again is not None and again.request_id == second
        assert _claim(db) is None
        request = db.get_one(ReportExportRequest, first)
        assert request.state == "running" and request.attempt_count == 1
        assert request.control_revision == 2
        assert record_child_identity(db, claim, child_pid=4242, child_start_ticks=99) is True
        assert heartbeat_attempt(db, claim) is True
        assert attempt_refused(db, claim) is None


def test_a_lost_lease_requeues_twice_and_fails_the_third_attempt(exports):  # noqa: F811
    export_id = _queued(exports)
    with Session(exports.engine) as db:
        for attempt_number in (1, 2, 3):
            claim = _claim(db, lease_seconds=1)
            assert claim is not None and claim.attempt_number == attempt_number
            db.execute(
                text(
                    "UPDATE report_export_attempts"
                    " SET lease_expires_at = claimed_at + interval '1 millisecond'"
                    " WHERE id = :attempt"
                ),
                {"attempt": claim.attempt_id},
            )
            db.commit()
            assert expire_lost_attempts(db) == 1
            assert attempt_refused(db, claim) == "lease_expired"
            assert heartbeat_attempt(db, claim) is False
            request = db.get_one(ReportExportRequest, export_id)
            db.refresh(request)
            assert request.state == ("queued" if attempt_number < 3 else "failed")
        assert request.failure_code == "lease_expired" and request.finished_at is not None
        assert _claim(db) is None
        assert db.query(ReportExportFile).count() == 0


def test_a_superseded_owner_attaches_nothing(exports):  # noqa: F811
    export_id = _queued(exports)
    with Session(exports.engine) as db:
        stale = _claim(db, lease_seconds=1)
        db.execute(
            text(
                "UPDATE report_export_attempts"
                " SET lease_expires_at = claimed_at + interval '1 millisecond'"
            )
        )
        db.commit()
        expire_lost_attempts(db)
        current = _claim(db)
        assert current is not None and current.attempt_number == 2
        with pytest.raises(AttemptRefused, match="superseded|lease_expired"):
            _attach(db, stale, exports.manifest)
        assert db.query(ReportExportFile).count() == 0
        request = db.get_one(ReportExportRequest, export_id)
        db.refresh(request)
        assert request.state == "running" and request.output_id is None
        file_id = _attach(db, current, exports.manifest)
        db.refresh(request)
        assert request.state == "succeeded" and request.output_id == file_id
        stored = db.get_one(ReportExportFile, file_id)
        assert stored.attempt_id == current.attempt_id
        prefix = exports.manifest.publication_id.hex[:8]
        assert stored.filename == f"Titer-study-edition-1-{prefix}.pdf"
        assert finalize_attempt(
            db,
            request_id=export_id,
            attempt_id=current.attempt_id,
            token=current.token,
            code="rendered",
            exit_confirmed=True,
        ) == "succeeded"
        db.commit()
        attempt = db.get_one(ReportExportAttempt, current.attempt_id)
        assert attempt.terminal_reason == "rendered" and attempt.released_at is not None


def test_a_changed_or_hidden_publication_is_refused_before_rendering(exports, monkeypatch):  # noqa: F811
    _queued(exports)
    with Session(exports.engine) as db:
        claim = _claim(db)
        changed = build_manifest(title="Titer study, edition 1 (revised)")
        exports.publish(changed)
        with pytest.raises(AttemptRefused, match="publication_changed"):
            load_manifest(db, claim)
        exports.published.clear()
        with pytest.raises(AttemptRefused, match="publication_unavailable"):
            load_manifest(db, claim)
        with pytest.raises(AttemptRefused, match="publication_unavailable"):
            _attach(db, claim, exports.manifest)
        assert db.query(ReportExportFile).count() == 0
        exports.publish(exports.manifest)
        assert load_manifest(db, claim).publication_id == claim.publication_id


def test_revoked_authority_refuses_load_and_attachment(exports):  # noqa: F811
    export_id = _queued(exports)
    with Session(exports.engine) as db:
        claim = _claim(db)
        db.execute(
            text("UPDATE workspace_memberships SET is_active = false WHERE user_id = :user"),
            {"user": exports.technician.id},
        )
        db.commit()
        with pytest.raises(AttemptRefused, match="authorization_revoked"):
            load_manifest(db, claim)
        with pytest.raises(AttemptRefused, match="authorization_revoked"):
            _attach(db, claim, exports.manifest)
        assert db.query(ReportExportFile).count() == 0
        assert finalize_attempt(
            db,
            request_id=export_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="authorization_revoked",
            exit_confirmed=True,
        ) == "failed"
        db.commit()
        request = db.get_one(ReportExportRequest, export_id)
        assert request.failure_code == "authorization_revoked" and request.attempt_count == 1


def test_a_crossed_deadline_or_an_oversized_file_stores_no_bytes(exports):  # noqa: F811
    export_id = _queued(exports)
    with Session(exports.engine) as db:
        claim = _claim(db, wall_deadline_seconds=0.2)
        with pytest.raises(AttemptRefused, match="output_too_large"):
            _attach(db, claim, exports.manifest, content=b"\0" * (64 * 1024**2 + 1))
        db.execute(text("SELECT pg_sleep(0.3)"))
        assert attempt_refused(db, claim) == "deadline_exceeded"
        with pytest.raises(AttemptRefused, match="deadline_exceeded"):
            _attach(db, claim, exports.manifest)
        assert db.query(ReportExportFile).count() == 0
        state = db.scalar(
            select(ReportExportRequest.state).where(ReportExportRequest.id == export_id)
        )
        assert state == "running"


def test_an_expired_lease_cannot_be_renewed_or_record_a_child(exports):
    _queued(exports)
    with Session(exports.engine) as db:
        claim = _claim(db)
        db.execute(text(
            "UPDATE report_export_attempts SET lease_expires_at = "
            "claimed_at + interval '1 millisecond' WHERE id = :attempt"
        ), {"attempt": claim.attempt_id})
        db.commit()
        assert heartbeat_attempt(db, claim) is False
        assert record_child_identity(db, claim, child_pid=4242, child_start_ticks=99) is False
        assert attempt_refused(db, claim) == "lease_expired"
        assert db.query(ReportExportFile).count() == 0


def test_finalizing_a_stale_attempt_leaves_the_new_owner_running(exports):
    export_id = _queued(exports)
    with Session(exports.engine) as db:
        stale = _claim(db)
        db.execute(text(
            "UPDATE report_export_attempts SET lease_expires_at = "
            "claimed_at + interval '1 millisecond' WHERE id = :attempt"
        ), {"attempt": stale.attempt_id})
        db.commit()
        assert expire_lost_attempts(db) == 1
        current = _claim(db)
        assert current.attempt_number == 2
        assert finalize_attempt(
            db, request_id=export_id, attempt_id=stale.attempt_id,
            token=stale.token, code="worker_stopped", exit_confirmed=True,
        ) == "running"
        db.commit()
        request = db.get_one(ReportExportRequest, export_id)
        assert request.state == "running" and request.control_revision == 4
        assert heartbeat_attempt(db, current) is True
        assert db.query(ReportExportFile).count() == 0
