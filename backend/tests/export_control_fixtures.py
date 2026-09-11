"""Shared export control fixtures for integration suites."""

import hashlib
import os
from uuid import UUID, uuid4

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


def _attach(db, claim, manifest, content=b"%PDF-1.7 bytes") -> UUID:
    return attach_output(
        db,
        claim,
        manifest=manifest,
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        digests={"profile": PROFILE},
    )
