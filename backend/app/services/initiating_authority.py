"""Retain credential identity for deferred work without retaining bearer credentials."""

import hashlib
from collections.abc import Mapping
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.domain import ServicePrincipal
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


def initiating_authority_fields(actor: Principal) -> dict:
    """Snapshot server-verified credential identity for a queued command."""
    return {
        "principal_id": actor.id,
        "principal_type": actor.principal_type,
        "actor_name": actor.display_name,
        "credential_kind": actor.credential_type or "development",
        "session_id": actor.session_id,
        "credential_expires_at": actor.credential_expires_at,
        "api_key_fingerprint": (
            hashlib.sha256(actor.api_key_hash.encode()).hexdigest()
            if actor.api_key_hash is not None
            else None
        ),
    }


def restore_initiating_authority(db: Session, *, workspace_id: UUID, fields: Mapping) -> Principal:
    """Reconstruct credential identity; callers must lock and verify live authority next."""
    kind = fields["credential_kind"]
    api_key_hash = None
    if kind == "api_key":
        api_key_hash = (
            db.query(ServicePrincipal.api_key_hash)
            .filter(ServicePrincipal.id == fields["principal_id"])
            .scalar()
        )
        if (
            api_key_hash is None
            or hashlib.sha256(api_key_hash.encode()).hexdigest() != fields["api_key_fingerprint"]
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
