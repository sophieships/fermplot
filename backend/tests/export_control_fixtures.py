"""Shared export control fixtures for integration suites."""

import hashlib
import os
from time import monotonic, sleep
from uuid import UUID, uuid4

from sqlalchemy import text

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


def _lapse_lease(db, attempt_id: UUID) -> None:
    """Lapse an attempt's lease and return once the database clock has passed it."""
    db.execute(
        text(
            "UPDATE report_export_attempts SET lease_expires_at ="
            " claimed_at + interval '1 millisecond' WHERE id = :attempt"
        ),
        {"attempt": attempt_id},
    )
    db.commit()
    # `claimed_at` is stamped from the application clock, the schema keeps the lease after
    # it, and every expiry reads `clock_timestamp()`: while the server's clock runs behind
    # the host's, no writable lease is in its past and the attempt still counts as live.
    deadline = monotonic() + 30.0
    while not db.scalar(
        text(
            "SELECT clock_timestamp() > lease_expires_at FROM report_export_attempts"
            " WHERE id = :attempt"
        ),
        {"attempt": attempt_id},
    ):
        db.rollback()
        if monotonic() > deadline:
            raise AssertionError("the database clock never reached the lapsed lease")
        sleep(0.005)
    db.rollback()


def _attach(db, claim, manifest, content=b"%PDF-1.7 bytes") -> UUID:
    return attach_output(
        db,
        claim,
        manifest=manifest,
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        digests={"profile": PROFILE},
    )
