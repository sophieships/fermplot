"""Settings-surface contracts for delegated credentials; only creation carries a secret."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.delegation import DelegatedRoleCeilingName, DelegatedScopeName
from app.models.domain import (
    DELEGATED_FIXED_RUN_MAX,
    DELEGATED_FIXED_RUN_MIN,
)
from app.schemas.common import JsonInteger

DelegatedResourceModeName = Literal["workspace", "runs"]
DelegatedStatus = Literal["active", "expired", "revoked"]

DEFAULT_TTL_DAYS = 30
MAXIMUM_TTL_DAYS = 90


class DelegatedCredentialCreate(BaseModel):
    """One request to mint a delegated credential for the caller's own workspace."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    scopes: list[DelegatedScopeName] = Field(min_length=1, max_length=7)
    role_ceiling: DelegatedRoleCeilingName
    resource_mode: DelegatedResourceModeName
    run_ids: list[UUID] = Field(default_factory=list, max_length=DELEGATED_FIXED_RUN_MAX)
    expires_in_days: JsonInteger = Field(default=DEFAULT_TTL_DAYS, ge=1, le=MAXIMUM_TTL_DAYS)

    @model_validator(mode="after")
    def _check_resource_selection(self) -> "DelegatedCredentialCreate":
        """Require an explicit run list for a fixed-run grant and forbid one otherwise.

        Raises:
            ValueError: The run selection does not match the requested resource mode,
                a scope is repeated, or a draft scope's commands sit above the ceiling.
        """
        if len(set(self.scopes)) != len(self.scopes):
            raise ValueError("scopes must be unique")
        if self.resource_mode == "runs":
            distinct = set(self.run_ids)
            if len(distinct) != len(self.run_ids) or not (
                DELEGATED_FIXED_RUN_MIN <= len(distinct) <= DELEGATED_FIXED_RUN_MAX
            ):
                raise ValueError(
                    f"a fixed-run credential needs {DELEGATED_FIXED_RUN_MIN} to "
                    f"{DELEGATED_FIXED_RUN_MAX} distinct run_ids"
                )
        elif self.run_ids:
            raise ValueError("run_ids belong only to a fixed-run credential")
        if "files:stage" in self.scopes and (
            self.scopes != ["files:stage"]
            or self.role_ceiling != "technician"
            or self.resource_mode != "workspace"
            or not self.name.strip()
        ):
            raise ValueError(
                "Use a named, upload-only workspace credential with a technician ceiling"
            )
        if "artifacts:draft" in self.scopes and self.role_ceiling == "viewer":
            raise ValueError("the draft scope requires at least a technician ceiling")
        if "experiments:draft" in self.scopes and self.role_ceiling != "scientist":
            raise ValueError("the study draft scope requires a scientist ceiling")
        return self


class DelegatedCredentialSummary(BaseModel):
    """Everything the settings list may show about a credential; never its secret."""

    model_config = ConfigDict(extra="forbid", strict=True)

    id: UUID
    name: str
    fingerprint: str
    workspace_id: UUID
    role_ceiling: DelegatedRoleCeilingName
    resource_mode: DelegatedResourceModeName
    scopes: list[DelegatedScopeName]
    run_ids: list[UUID]
    includes_future_study_runs: bool
    status: DelegatedStatus
    issued_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None


class DelegatedCredentialCreated(BaseModel):
    """The one response that carries a secret; a replay of the same key carries none."""

    model_config = ConfigDict(extra="forbid", strict=True)

    credential: DelegatedCredentialSummary
    secret: str | None
    secret_available: bool


class DelegatedCredentialList(BaseModel):
    """The caller's own credentials in the active workspace."""

    model_config = ConfigDict(extra="forbid", strict=True)

    credentials: list[DelegatedCredentialSummary]
