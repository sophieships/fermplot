from __future__ import annotations

from dataclasses import dataclass

WORKSPACE_MODE = frozenset({"workspace"})
EITHER_MODE = frozenset({"workspace", "runs"})


@dataclass(frozen=True)
class DelegatedAllowance:
    scopes: frozenset[str]
    resource_modes: frozenset[str]

    def accepts(self, scopes: frozenset[str]) -> bool:
        # Even zero-scope discovery routes are closed to a folder watcher.
        if "files:stage" in scopes:
            return self.scopes == scopes == {"files:stage"}
        return self.scopes <= scopes


ALLOWED_OPERATIONS: dict[str, DelegatedAllowance] = {
    "POST /api/source-files": DelegatedAllowance(frozenset({"files:stage"}), WORKSPACE_MODE),
    "GET /api/capabilities": DelegatedAllowance(frozenset(), EITHER_MODE),
    "GET /api/event-kinds": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/operation-modes": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/metrics": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/metrics/{code}": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/organisms": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/organisms/{organism_code}": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/organisms/{organism_code}/dry-weight-factors": DelegatedAllowance(
        frozenset({"data:read"}), EITHER_MODE
    ),
    "GET /api/runs": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/runs/{run_id}": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/runs/{run_id}/export": DelegatedAllowance(frozenset({"export:read"}), EITHER_MODE),
    "GET /api/workspace-export": DelegatedAllowance(frozenset({"export:read"}), WORKSPACE_MODE),
    "GET /api/species": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "POST /api/scientific-queries": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "POST /api/scientific-queries/estimate": DelegatedAllowance(
        frozenset({"data:read"}), EITHER_MODE
    ),
    "GET /api/experiments": DelegatedAllowance(frozenset({"experiments:read"}), WORKSPACE_MODE),
    "GET /api/experiments/{experiment_id}": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/matrix": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/summary": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/analysis-plan": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/factors": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/design-units": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/conditions": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/responses": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/treatments": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "POST /api/experiments": DelegatedAllowance(frozenset({"experiments:draft"}), WORKSPACE_MODE),
    "PUT /api/experiments/{experiment_id}/analysis-plan": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/factors": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/design-units": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/conditions": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/responses": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "GET /api/templates": DelegatedAllowance(frozenset({"templates:read"}), EITHER_MODE),
    "GET /api/templates/{key}": DelegatedAllowance(frozenset({"templates:read"}), EITHER_MODE),
    "POST /api/templates/{key}/preview": DelegatedAllowance(
        frozenset({"templates:read"}), WORKSPACE_MODE
    ),
    "POST /api/templates/{key}/instantiate": DelegatedAllowance(
        frozenset({"templates:read", "artifacts:draft"}), WORKSPACE_MODE
    ),
    "GET /api/artifact-kinds": DelegatedAllowance(frozenset(), EITHER_MODE),
    "GET /api/artifacts": DelegatedAllowance(frozenset({"artifacts:read"}), WORKSPACE_MODE),
    "GET /api/artifacts/{artifact_id}": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "GET /api/artifacts/{artifact_id}/versions": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "GET /api/artifact-materializations/{materialization_id}": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "POST /api/artifacts/preview": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
    "POST /api/artifacts": DelegatedAllowance(frozenset({"artifacts:draft"}), WORKSPACE_MODE),
    "POST /api/artifacts/{artifact_id}/versions": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
    "POST /api/artifacts/{artifact_id}/refresh": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
    "GET /api/boards": DelegatedAllowance(frozenset({"artifacts:read"}), WORKSPACE_MODE),
    "GET /api/boards/{board_id}": DelegatedAllowance(frozenset({"artifacts:read"}), WORKSPACE_MODE),
    "POST /api/boards": DelegatedAllowance(frozenset({"artifacts:draft"}), WORKSPACE_MODE),
    "PUT /api/boards/{board_id}": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
}

DENIED_OPERATIONS: frozenset[str] = frozenset(
    {
        "POST /api/boards/{board_id}/publish",
        "GET /api/report-publications",
        "GET /api/report-publications/{publication_id}",
        "GET /",
        "GET /health",
        "GET /api/access-requests",
        "POST /api/access-requests/{request_id}/approve",
        "POST /api/access-requests/{request_id}/decline",
        "GET /api/reference-sets",
        "POST /api/reference-sets",
        "PUT /api/reference-sets/{set_id}",
        "GET /api/reference-sets/{set_id}/runs/{run_id}",
        "GET /api/activity",
        "GET /api/catalogue-status",
        "GET /api/analysis-choices",
        "GET /api/balance-methods",
        "GET /api/analysis-runs",
        "GET /api/analysis-runs/{analysis_run_id}",
        "GET /api/api-tokens",
        "POST /api/api-tokens",
        "POST /api/api-tokens/{token_id}/revoke",
        "GET /api/artifact-materialization-requests",
        "GET /api/artifact-materialization-requests/{request_id}",
        "POST /api/artifact-materialization-requests/{request_id}/cancel",
        "POST /api/artifacts/review",
        "POST /api/artifacts/{artifact_id}/archive",
        "POST /api/boards/{board_id}/archive",
        "GET /api/audit-logs",
        "GET /api/auth/demo",
        "GET /api/auth/invite",
        "GET /api/auth/me",
        "GET /api/auth/mode",
        "GET /api/auth/oidc/callback",
        "POST /api/auth/oidc/start",
        "GET /api/auth/password-reset",
        "POST /api/auth/accept-invite",
        "POST /api/auth/demo",
        "POST /api/auth/forgot-password",
        "POST /api/auth/login",
        "POST /api/auth/logout",
        "POST /api/auth/password-reset",
        "POST /api/auth/refresh",
        "POST /api/auth/request-access",
        "POST /api/browser-errors",
        "POST /api/curation/actions/{action_id}/reverse",
        "POST /api/curation/data-sources/{data_source_id}/columns/remap-metric",
        "POST /api/curation/measurements/deviation-note",
        "POST /api/curation/measurements/mark-invalid",
        "POST /api/curation/measurements/mark-suspect",
        "POST /api/curation/measurements/restore-quality",
        "POST /api/curation/measurements/edit-value",
        "POST /api/curation/metric-mappings/{mapping_id}/remap",
        "POST /api/data-sources/{data_source_id}/change",
        "POST /api/data-sources/{data_source_id}/change/preview",
        "POST /api/data-sources/{data_source_id}/channel-rules",
        "DELETE /api/data-sources/{data_source_id}/clock-alignment",
        "PUT /api/data-sources/{data_source_id}/clock-alignment",
        "GET /api/data-sources/{data_source_id}/metric-mappings",
        "GET /api/data/normalized",
        "GET /api/docs/schema",
        "GET /api/docs/schema/tables",
        "GET /api/experiments/facets",
        "GET /api/experiments/owners",
        "POST /api/experiments/move-runs",
        "PATCH /api/experiments/{experiment_id}",
        "GET /api/experiments/{experiment_id}/activity",
        "GET /api/experiments/{experiment_id}/completion-snapshots",
        "GET /api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}",
        "POST /api/experiments/{experiment_id}/duplicate",
        "GET /api/experiments/{experiment_id}/effects",
        "GET /api/experiments/{experiment_id}/effects/captures/{capture_id}",
        "GET /api/experiments/{experiment_id}/effects/prediction",
        "GET /api/experiments/{experiment_id}/effects/confirmations",
        "POST /api/experiments/{experiment_id}/effects/confirmations",
        "POST /api/experiments/{experiment_id}/effects/equipment",
        "POST /api/experiments/{experiment_id}/analysis-plan/control-preview",
        "POST /api/experiments/{experiment_id}/design-proposals/preview",
        "POST /api/experiments/{experiment_id}/design-proposals/apply",
        "GET /api/experiments/{experiment_id}/design-proposals/history",
        "POST /api/experiments/{experiment_id}/design-proposals/sizing",
        "GET /api/experiments/{experiment_id}/export",
        "GET /api/experiments/{experiment_id}/reference-runs",
        "POST /api/experiments/{experiment_id}/reference-runs",
        "POST /api/experiments/{experiment_id}/reference-runs/{run_id}/remove",
        "GET /api/experiments/{experiment_id}/response-input-runs",
        "GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/acquisitions",
        "GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/events",
        "GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/phases",
        "GET /api/experiments/{experiment_id}/response-jobs",
        "POST /api/experiments/{experiment_id}/responses/preview",
        "POST /api/experiments/{experiment_id}/responses/recompute",
        "POST /api/experiments/{experiment_id}/responses/refresh",
        "GET /api/experiments/{experiment_id}/responses/{response_id}/history",
        "GET /api/experiments/{experiment_id}/responses/{response_id}/diff",
        "PUT /api/experiments/{experiment_id}/opening-amounts",
        "DELETE /api/experiments/{experiment_id}/opening-amounts/{species}",
        "POST /api/experiments/{experiment_id}/runs",
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        "POST /api/experiments/{experiment_id}/transitions",
        "GET /api/ingestions",
        "GET /api/ingestions/{job_id}",
        "POST /api/ingestions/{data_source_id}/reprocess",
        "POST /api/ingestions/{job_id}/retry",
        "PATCH /api/metric-mappings/{mapping_id}",
        "POST /api/metric-mappings/{mapping_id}/confirm",
        "GET /api/metric-types/selected",
        "GET /api/metric-types/{metric_id}/quality-rules",
        "PUT /api/metric-types/{metric_id}/quality-rules",
        "POST /api/metrics",
        "DELETE /api/metrics/{code}",
        "PUT /api/metrics/{code}",
        "GET /api/metrics/{code}/history",
        "POST /api/metrics/{code}/review",
        "POST /api/organisms",
        "PATCH /api/organisms/{organism_code}",
        "GET /api/response-jobs/{job_id}",
        "POST /api/response-jobs/{job_id}/cancel",
        "GET /api/runs/facets",
        "GET /api/runs/summary",
        "POST /api/runs/compare",
        "POST /api/runs/export.xlsx",
        "POST /api/runs/compare/metrics",
        "POST /api/runs/compare/pca",
        "DELETE /api/runs/{run_id}",
        "PATCH /api/runs/{run_id}",
        "GET /api/runs/{run_id}/acquisitions",
        "GET /api/runs/{run_id}/assay-results",
        "GET /api/runs/{run_id}/calibrations",
        "GET /api/seed-links",
        "POST /api/runs/{run_id}/seed-links",
        "GET /api/notes/{subject}/{subject_id}",
        "POST /api/notes/{subject}/{subject_id}",
        "PATCH /api/notes/{subject}/{subject_id}/{note_id}",
        "DELETE /api/notes/{subject}/{subject_id}/{note_id}",
        "GET /api/runs/{run_id}/opening-amounts",
        "PUT /api/runs/{run_id}/opening-amounts",
        "DELETE /api/runs/{run_id}/opening-amounts/{species}",
        "GET /api/runs/{run_id}/ph-calibration",
        "PUT /api/runs/{run_id}/ph-calibration",
        "GET /api/runs/{run_id}/do-calibration",
        "PUT /api/runs/{run_id}/do-calibration",
        "GET /api/runs/{run_id}/gas-source",
        "PUT /api/runs/{run_id}/gas-source",
        "GET /api/runs/{run_id}/gas-series",
        "DELETE /api/runs/{run_id}/calibrations/{metric_id}",
        "PUT /api/runs/{run_id}/calibrations/{metric_id}",
        "GET /api/runs/{run_id}/curation-actions",
        "GET /api/runs/{run_id}/curation-metrics",
        "GET /api/runs/{run_id}/flagged-points",
        "GET /api/runs/{run_id}/data",
        "GET /api/runs/{run_id}/data-sources",
        "GET /api/runs/{run_id}/events",
        "POST /api/runs/{run_id}/events",
        "POST /api/runs/{run_id}/event-import",
        "POST /api/runs/{run_id}/event-import/preview",
        "PATCH /api/runs/{run_id}/events/{event_id}",
        "PUT /api/runs/{run_id}/operation-mode",
        "GET /api/runs/{run_id}/superseded-snapshots/{job_id}",
        "GET /api/runs/{run_id}/quantities",
        "GET /api/runs/{run_id}/quantities/readings",
        "GET /api/runs/{run_id}/quantities/inputs",
        "POST /api/runs/{run_id}/quantities/preview",
        "POST /api/runs/{run_id}/quantities",
        "GET /api/runs/{run_id}/ingestions",
        "GET /api/runs/{run_id}/metric-mappings",
        "GET /api/runs/{run_id}/phases",
        "POST /api/runs/{run_id}/phases",
        "PUT /api/runs/{run_id}/phases/{phase_id}",
        "GET /api/runs/{run_id}/samples",
        "POST /api/runs/{run_id}/samples",
        "DELETE /api/runs/{run_id}/volume-source",
        "GET /api/runs/{run_id}/volume-source",
        "GET /api/runs/{run_id}/setup",
        "GET /api/run-templates",
        "POST /api/run-templates",
        "DELETE /api/run-templates/{template_id}",
        "POST /api/runs",
        "GET /api/runs/{run_id}/solutions",
        "POST /api/runs/{run_id}/solutions",
        "PUT /api/runs/{run_id}/solutions/{solution_id}",
        "DELETE /api/runs/{run_id}/solutions/{solution_id}",
        "POST /api/runs/{run_id}/solutions/{solution_id}/additions",
        "DELETE /api/runs/{run_id}/solutions/{solution_id}/additions/{addition_id}",
        "GET /api/runs/{run_id}/scale",
        "PUT /api/runs/{run_id}/vessel",
        "GET /api/vessels",
        "POST /api/vessels",
        "GET /api/vessels/{vessel_id}",
        "PUT /api/vessels/{vessel_id}",
        "DELETE /api/vessels/{vessel_id}",
        "PUT /api/runs/{run_id}/volume-source",
        "GET /api/samples/{sample_id}",
        "GET /api/samples/{sample_id}/assay-results",
        "POST /api/samples/{sample_id}/assay-results",
        "GET /api/samples/{sample_id}/corrections",
        "POST /api/samples/{sample_id}/corrections",
        "GET /api/assay-results/{result_id}/corrections",
        "POST /api/assay-results/{result_id}/corrections",
        "GET /api/analysis-conventions",
        "GET /api/analysis-conventions/{version}",
        "GET /api/settings",
        "GET /api/settings/timezone/default",
        "GET /api/settings/{key}",
        "PUT /api/settings/{key}",
        "GET /api/source-files",
        "GET /api/source-files/count",
        "GET /api/source-files/{source_file_id}",
        "DELETE /api/source-files/{source_file_id}",
        "GET /api/source-files/{source_file_id}/inspection",
        "GET /api/source-files/{source_file_id}/jobs/{job_id}",
        "DELETE /api/source-files/{source_file_id}/jobs/{job_id}",
        "GET /api/source-files/{source_file_id}/ambr-channels",
        "GET /api/source-files/{source_file_id}/assay-reader-keys",
        "POST /api/source-files/{source_file_id}/preview",
        "POST /api/source-files/{source_file_id}/series",
        "POST /api/source-files/{source_file_id}/specified-schema",
        "POST /api/source-files/{source_file_id}/split",
        "GET /api/source-file-splits/{split_id}",
        "POST /api/source-file-batches",
        "POST /api/source-file-batches/{batch_id}/ingest",
        "GET /api/source-file-batches/{batch_id}",
        "GET /api/source-profiles",
        "POST /api/source-profiles",
        "GET /api/source-profiles/library",
        "POST /api/source-profiles/library/{entry}/import",
        "GET /api/source-profiles/{profile_id}",
        "POST /api/source-profiles/{profile_id}/revisions",
        "GET /api/source-profiles/{profile_id}/revisions/{revision_id}",
        "GET /api/source-profiles/{profile_id}/revisions/{revision_id}/sources",
        "POST /api/source-profiles/{profile_id}/revisions/{revision_id}/approve",
        "POST /api/source-profiles/{profile_id}/revisions/{revision_id}/reject",
        "POST /api/source-profiles/{profile_id}/retire",
        "POST /api/species",
        "PATCH /api/species/{species_code}",
        "GET /api/units",
        "GET /api/units/{unit_id}",
        "PUT /api/units/{unit_id}",
        "POST /api/upload",
        "POST /api/upload/file-kind",
        "GET /api/upload/limits",
        "GET /api/users",
        "POST /api/users",
        "PATCH /api/users/{user_id}",
        "POST /api/users/{user_id}/api-tokens/{token_id}/revoke",
        "POST /api/users/{user_id}/invite",
        "POST /api/users/{user_id}/memberships",
        "DELETE /api/users/{user_id}/memberships/{workspace_id}",
        "GET /api/workspace-audit-logs",
        "POST /api/workspace-api-tokens/{token_id}/revoke",
    }
)

CLASSIFIED_OPERATIONS: frozenset[str] = frozenset(ALLOWED_OPERATIONS) | DENIED_OPERATIONS


def allowance_for(operation: str) -> DelegatedAllowance | None:
    """Return the allowance for one ``METHOD path`` operation, or ``None`` when denied."""
    return ALLOWED_OPERATIONS.get(operation)


def granted_operations(scopes: frozenset[str], resource_mode: str) -> list[str]:
    return sorted(
        operation
        for operation, allowance in ALLOWED_OPERATIONS.items()
        if allowance.accepts(scopes) and resource_mode in allowance.resource_modes
    )
