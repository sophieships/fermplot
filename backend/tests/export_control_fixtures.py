"""Shared export control fixtures for integration suites."""

import hashlib
import os
from datetime import datetime, timedelta
from time import monotonic, sleep
from uuid import UUID, uuid4

from sqlalchemy import text

from app.core import clock
from app.workers import export_supervisor
from app.workers.export_control import (
    ExportClaim,
    attach_output,
    claim_next_request,
)
from app.workers.process_identity import HostIdentity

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


def _lapse_lease(db, attempt_id: UUID) -> datetime:
    """Lapse an export attempt's lease, commit once the database clock has passed it, return it."""
    expiry = db.scalar(
        text(
            "UPDATE report_export_attempts SET lease_expires_at = GREATEST(clock_timestamp(),"
            " claimed_at + interval '1 millisecond') WHERE id = :attempt"
            " RETURNING lease_expires_at"
        ),
        {"attempt": attempt_id},
    )
    await_database_clock(db, expiry)
    db.commit()
    return expiry


def await_database_clock(db, moment: datetime) -> None:
    """Return once the database clock has passed `moment`."""
    deadline = monotonic() + 30.0
    while not db.scalar(text("SELECT clock_timestamp() > :moment"), {"moment": moment}):
        if monotonic() > deadline:
            raise AssertionError("the database clock never reached the lapsed lease")
        sleep(0.005)


def _attach(db, claim, manifest, content=b"%PDF-1.7 bytes") -> UUID:
    return attach_output(
        db,
        claim,
        manifest=manifest,
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        digests={"profile": PROFILE},
    )


def skew_host_clock(monkeypatch, skew: timedelta) -> None:
    """Move this host's wall clock by `skew` for `utc_now` and the export supervisor."""

    class Skewed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + skew

    monkeypatch.setattr(clock, "datetime", Skewed)
    monkeypatch.setattr(export_supervisor, "datetime", Skewed, raising=False)
