"""Server capability gates and the current session's effective operation projection."""

import hashlib
import json
import os
from typing import get_args

from fastapi import HTTPException

from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import WORKSPACE_ROLE_LEVEL
from app.core.delegated_policy import granted_operations
from app.core.payload_limits import ARTIFACT_SPEC_BYTES, SCIENTIFIC_PAYLOAD_BYTES
from app.core.screening_limits import (
    MAX_FILE_BYTES,
    MAX_MAPPED_METRIC_COLUMNS,
    MAX_ROWS,
    PREVIEW_TTL_HOURS,
    REPORTED_PROBLEM_LIMIT,
)
from app.schemas.auth import Principal
from app.schemas.capabilities import (
    CapabilityName,
    CapabilityState,
    DelegatedAuthority,
    SessionCapabilities,
)

IMPLEMENTED_CAPABILITIES = frozenset({"planning", "responses"})
PLANNING_LIMITS = {
    "home_runs": 500,
    "planned_units": 500,
    "factors": 20,
    "reference_runs": 12,
    "command_bytes": 4 * 1024 * 1024,
    "read_page": 200,
}
PLANNING_OPERATIONS = {
    "experiments.upload_destination": "technician",
    "experiments.create": "scientist",
    "experiments.duplicate": "scientist",
    "experiments.update": "scientist",
    "experiments.design.write": "scientist",
    "experiments.bind": "scientist",
    "experiments.unassign": "scientist",
    "experiments.move": "scientist",
    "experiments.reference.write": "scientist",
    "experiments.start": "scientist",
    "experiments.complete": "scientist",
    "experiments.reopen": "scientist",
    "experiments.archive": "admin",
    "experiments.restore": "admin",
    "experiments.classify_legacy": "admin",
}
RESPONSE_LIMITS = {
    "responses": 12,
    "recompute_pairs": 6144,
    "queued_jobs": 500,
    "active_jobs": 2,
}
RESPONSE_OPERATIONS = {
    "responses.write": "scientist",
    "responses.recompute": "scientist",
    "response_jobs.cancel": "scientist",
}
ARTIFACT_LIMITS = {
    "payload_bytes": SCIENTIFIC_PAYLOAD_BYTES,
    "narrative_bytes": 16 * 1024,
    "list_page": 100,
    "spec_bytes": ARTIFACT_SPEC_BYTES,
}
ARTIFACT_OPERATIONS = {
    "artifacts.create": "technician",
    "artifacts.version": "technician",
    "artifacts.refresh": "technician",
    "artifacts.archive": "technician",
    "artifacts.cancel_materialization": "technician",
    "boards.create": "technician",
    "boards.update": "technician",
    "boards.archive": "technician",
    "templates.instantiate": "technician",
}
AGENT_ACCESS_OPERATIONS = {
    "agent_access.mint": "scientist",
    "agent_access.list": "scientist",
    "agent_access.revoke": "scientist",
}


SCREENING_LIMITS = {
    "file_bytes": MAX_FILE_BYTES,
    "rows": MAX_ROWS,
    "mapped_metrics": MAX_MAPPED_METRIC_COLUMNS,
    "reported_problems": REPORTED_PROBLEM_LIMIT,
    "preview_ttl_hours": PREVIEW_TTL_HOURS,
    "culture_positions": 500,
}
SCREENING_OPERATIONS = {
    "screening.imports.preview": "technician",
    "screening.imports.commit": "technician",
}
REPORT_LIMITS = {
    "items": 24,
    "chart_panels": 24,
    "retained_points": 96_000,
    "manifest_bytes": 16 * 1024 * 1024,
    "list_page": 100,
}
REPORT_OPERATIONS = {"reports.publish": "scientist"}


def configured_capabilities() -> dict[CapabilityName, bool]:
    """Read closed feature flags and reject unsupported or unscoped enablement."""
    configured = {}
    for name in get_args(CapabilityName):
        variable = f"FEATURE_{name.upper()}_ENABLED"
        raw = os.getenv(variable, "false").lower()
        if raw not in {"true", "false"}:
            raise RuntimeError(f"{variable} must be true or false")
        configured[name] = raw == "true"
    enabled = {name for name, value in configured.items() if value}
    if enabled and not workspace_enforcement_enabled():
        raise RuntimeError("Workbench capabilities require workspace enforcement")
    unsupported = enabled - IMPLEMENTED_CAPABILITIES
    if unsupported:
        names = ", ".join(sorted(unsupported))
        raise RuntimeError(f"Capabilities are unavailable in this build: {names}")
    return configured


def require_capability_enabled(name: CapabilityName) -> None:
    """Refuse new commands when their server-authoritative capability is disabled."""
    if not configured_capabilities()[name]:
        raise HTTPException(404, detail={"code": "capability_unavailable", "capability": name})


def delegated_authority(principal: Principal) -> DelegatedAuthority | None:
    """Project the presented delegated ceiling; enforcement stays with the policy guard."""
    grant = principal.delegated
    if grant is None:
        return None
    return DelegatedAuthority(
        fingerprint=grant.fingerprint,
        resource_mode=grant.resource_mode,
        role_ceiling=grant.role_ceiling,
        scopes=sorted(grant.scopes),
        run_count=len(grant.run_ids),
        expires_at=grant.expires_at,
        operations=granted_operations(grant.scopes, grant.resource_mode),
    )


def session_capabilities(principal: Principal) -> SessionCapabilities:
    """Project effective operations from current server flags and workspace membership."""
    configured = configured_capabilities()
    workspace = principal.active_workspace
    ready = bool(
        workspace_enforcement_enabled()
        and principal.registered
        and workspace
        and not principal.context_required
    )
    level = WORKSPACE_ROLE_LEVEL.get(workspace.role, -1) if ready else -1
    states = {}
    for name, enabled in configured.items():
        operations = []
        if name == "planning" and level >= WORKSPACE_ROLE_LEVEL["viewer"]:
            operations.extend(["experiments.read", "experiments.export"])
            if enabled:
                operations.extend(
                    operation for operation, floor in PLANNING_OPERATIONS.items()
                    if level >= WORKSPACE_ROLE_LEVEL[floor]
                )
        if name == "responses" and enabled and level >= WORKSPACE_ROLE_LEVEL["viewer"]:
            operations.extend(["responses.read", "response_jobs.read"])
            operations.extend(
                operation for operation, floor in RESPONSE_OPERATIONS.items()
                if level >= WORKSPACE_ROLE_LEVEL[floor]
            )
        if name == "artifacts" and level >= WORKSPACE_ROLE_LEVEL["viewer"]:
            operations.extend(
                [
                    "artifacts.read",
                    "artifacts.preview",
                    "boards.read",
                    "templates.read",
                    "templates.preview",
                ]
            )
            if enabled:
                operations.extend(
                    operation for operation, floor in ARTIFACT_OPERATIONS.items()
                    if level >= WORKSPACE_ROLE_LEVEL[floor]
                )
        if name == "agent_access" and enabled:
            operations.extend(
                operation for operation, floor in AGENT_ACCESS_OPERATIONS.items()
                if level >= WORKSPACE_ROLE_LEVEL[floor]
            )
        if name == "screening" and enabled and level >= WORKSPACE_ROLE_LEVEL["viewer"]:
            operations.append("screening.imports.read")
            operations.extend(
                operation for operation, floor in SCREENING_OPERATIONS.items()
                if level >= WORKSPACE_ROLE_LEVEL[floor]
            )
        if name == "reports" and level >= WORKSPACE_ROLE_LEVEL["viewer"]:
            operations.append("reports.read")
            if enabled and principal.principal_type == "user":
                operations.extend(
                    operation for operation, floor in REPORT_OPERATIONS.items()
                    if level >= WORKSPACE_ROLE_LEVEL[floor]
                )
        states[name] = CapabilityState(enabled=enabled and ready, operations=sorted(operations))
    contract = {
        "schema": SessionCapabilities.model_json_schema(),
        "operations": {
            **PLANNING_OPERATIONS,
            **RESPONSE_OPERATIONS,
            **ARTIFACT_OPERATIONS,
            **AGENT_ACCESS_OPERATIONS,
            **SCREENING_OPERATIONS,
            **REPORT_OPERATIONS,
        },
        "limits": {
            "planning": PLANNING_LIMITS,
            "responses": RESPONSE_LIMITS,
            "artifacts": ARTIFACT_LIMITS,
            "screening": SCREENING_LIMITS,
            "reports": REPORT_LIMITS,
        },
    }
    digest = hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()
    return SessionCapabilities(
        schema_digest=digest,
        workspace_id=workspace.id if ready else None,
        context_required=principal.context_required,
        capabilities=states,
        limits=(
            {
                **{f"planning.{key}": value for key, value in PLANNING_LIMITS.items()},
                **{f"responses.{key}": value for key, value in RESPONSE_LIMITS.items()},
                **{f"artifacts.{key}": value for key, value in ARTIFACT_LIMITS.items()},
                **{f"screening.{key}": value for key, value in SCREENING_LIMITS.items()},
                **{f"reports.{key}": value for key, value in REPORT_LIMITS.items()},
            }
            if ready
            else {}
        ),
        delegated=delegated_authority(principal),
    )
