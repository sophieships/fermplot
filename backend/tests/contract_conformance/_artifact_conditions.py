"""Exact request and response conditions for independently pinned artifact defects."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.models.domain import (
    Artifact,
    ArtifactMaterialization,
    Experiment,
    ExperimentResponseDefinition,
    Run,
)
from app.schemas.artifacts import MarkdownSpec
from app.services.artifact_markdown import inline_nodes
from tests.contract_conformance._harness import operation_key


def missing_artifact_target(case, response, study, identifiers):
    """Return whether a 404 answers a request that names an absent artifact target."""
    key = operation_key(case.operation)
    if response.status_code == 404 and response.json() == {"detail": {"code": "not_found"}}:
        absent_paths = {
            "GET /api/artifact-materialization-requests/{request_id}": "request_id",
            "GET /api/artifact-materializations/{materialization_id}": "materialization_id",
            "GET /api/artifacts/{artifact_id}": "artifact_id",
            "POST /api/artifact-materialization-requests/{request_id}/cancel": "request_id",
            "POST /api/artifacts/{artifact_id}/archive": "artifact_id",
            "POST /api/artifacts/{artifact_id}/refresh": "artifact_id",
            "GET /api/artifacts/{artifact_id}/versions": "artifact_id",
            "POST /api/artifacts/{artifact_id}/versions": "artifact_id",
        }
        if key in absent_paths:
            parameter = absent_paths[key]
            if (case.path_parameters or {}).get(parameter) == identifiers[parameter][1]:
                return True
        if key == "POST /api/artifacts/review" and isinstance(case.body, dict):
            if identity := case.body.get("materialization_id"):
                with Session(study.engine) as db:
                    return db.get(ArtifactMaterialization, UUID(identity)) is None
        if key == "GET /api/artifact-materialization-requests":
            artifact_id = (case.query or {}).get("artifact_id")
            if artifact_id is not None:
                with Session(study.engine) as db:
                    return db.get(Artifact, UUID(artifact_id)) is None
        if key in {"POST /api/artifacts/preview", "POST /api/artifacts"} and isinstance(
            case.body, dict
        ):
            spec = case.body.get("spec")
            if isinstance(spec, dict) and spec.get("kind") in {"response_table:v1", "kpi:v1"}:
                query = spec.get("query")
                if isinstance(query, dict) and isinstance(query.get("experiment_id"), str):
                    with Session(study.engine) as db:
                        return db.get(Experiment, UUID(query["experiment_id"])) is None
            if isinstance(spec, dict) and spec.get("kind") == "timeseries:v1":
                query = spec.get("query")
                if isinstance(query, dict) and isinstance(query.get("run_ids"), list):
                    with Session(study.engine) as db:
                        return any(db.get(Run, UUID(run_id)) is None for run_id in query["run_ids"])
            if isinstance(spec, dict) and spec.get("kind") == "effects:v1":
                experiment_id = spec.get("experiment_id")
                response_id = spec.get("response_id")
                if isinstance(experiment_id, str) and isinstance(response_id, str):
                    with Session(study.engine) as db:
                        definition = db.get(ExperimentResponseDefinition, UUID(response_id))
                        return (
                            definition is None
                            or definition.experiment_id != UUID(experiment_id)
                            or definition.workspace_id != active_workspace(study.actor).id
                            or definition.retired_at is not None
                        )
        if key in {
            "POST /api/artifacts/{artifact_id}/versions",
            "POST /api/artifacts/preview",
            "POST /api/artifacts",
        } and isinstance(case.body, dict):
            spec = case.body.get("spec")
            if isinstance(spec, dict) and spec.get("kind") == "markdown:v1":
                definition = MarkdownSpec.model_validate(spec)
                cited = [
                    node.materialization_id
                    for block in definition.blocks
                    for node in inline_nodes(block)
                    if node.type == "citation"
                ]
                with Session(study.engine) as db:
                    return any(
                        db.get(ArtifactMaterialization, identity) is None for identity in cited
                    )
    return False


def known_artifact_defect(case, response):
    """Match the pinned validation refusals the artifact routes do not declare yet."""
    if response.status_code != 422:
        return False
    key = operation_key(case.operation)
    body = response.json()
    if body == {
        "detail": {
            "code": "invalid_artifact_request",
            "message": "Check the request fields and try again.",
        }
    }:
        return key in {
            "POST /api/artifacts",
            "POST /api/artifacts/preview",
            "POST /api/artifacts/{artifact_id}/versions",
        }
    if body == {"detail": {"code": "invalid_cursor"}}:
        return key in {
            "GET /api/artifacts",
            "GET /api/artifacts/{artifact_id}/versions",
            "GET /api/artifact-materialization-requests",
        } and "cursor" in (case.query or {})
    return False
