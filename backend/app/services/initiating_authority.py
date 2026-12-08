"""Retain credential identity for deferred work without retaining bearer credentials."""

from collections.abc import Mapping
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.core.system_identity import system_principal
from app.models.domain import Job, ServicePrincipal
from app.schemas.auth import Principal, WorkspaceAccess

INITIATING_AUTHORITY_FIELDS = (
    "principal_id",
    "principal_type",
    "actor_name",
    "credential_kind",
    "session_id",
    "credential_expires_at",
    "api_key_fingerprint",
)


def initiating_authority_fields(actor: Principal) -> dict[str, Any]:
    """Snapshot server-verified credential identity for a queued command."""
    return {
        "principal_id": actor.id,
        "principal_type": actor.principal_type,
        "actor_name": actor.display_name,
        "credential_kind": actor.credential_type or "development",
        "session_id": actor.session_id,
        "credential_expires_at": actor.credential_expires_at,
        "api_key_fingerprint": (
            sha256_hex(actor.api_key_hash.encode()) if actor.api_key_hash is not None else None
        ),
    }


def restore_initiating_authority(
    db: Session, *, workspace_id: UUID, fields: Mapping[str, Any]
) -> Principal:
    """Reconstruct credential identity; callers must lock and verify live authority next."""
    kind = fields["credential_kind"]
    if kind == "system":
        actor = system_principal(workspace_id)
        if fields["principal_id"] != actor.id:
            raise HTTPException(401, detail={"code": "credential_revoked"})
        return actor
    api_key_hash = None
    if kind == "api_key":
        api_key_hash = (
            db.query(ServicePrincipal.api_key_hash)
            .filter(ServicePrincipal.id == fields["principal_id"])
            .scalar()
        )
        if (
            api_key_hash is None
            or sha256_hex(api_key_hash.encode()) != fields["api_key_fingerprint"]
        ):
            raise HTTPException(401, detail={"code": "credential_revoked"})
    return Principal(
        id=fields["principal_id"],
        display_name=fields["actor_name"],
        principal_type=fields["principal_type"],
        roles=[],
        credential_type=None if kind == "development" else kind,
        session_id=fields["session_id"],
        credential_expires_at=fields["credential_expires_at"],
        api_key_hash=api_key_hash,
        active_workspace=WorkspaceAccess(id=workspace_id, slug="", name="", role="technician"),
    )


def initiating_actor(db: Session, job: Job) -> Principal:
    """Reconstruct the identity that asked for ``job``; callers verify its live authority next."""
    return restore_initiating_authority(
        db,
        workspace_id=job.workspace_id,
        fields={name: getattr(job, name) for name in INITIATING_AUTHORITY_FIELDS},
    )


def host_operator(actor_name: str, workspace_id: UUID) -> Principal:
    """Return the principal of an operator command run on the host, which has no credential.

    Its identity is derived from the name, so every run by one operator records the same
    principal on the work it queues.
    """
    return Principal(
        id=uuid5(NAMESPACE_URL, f"host-operator:{actor_name}"),
        display_name=actor_name,
        principal_type="service",
        roles=[],
        active_workspace=WorkspaceAccess(id=workspace_id, slug="", name="", role="admin"),
    )
