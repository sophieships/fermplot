"""Exact request and response conditions for independently pinned artifact defects."""

from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.models.domain import Artifact, ArtifactMaterialization, Experiment, Run
from app.schemas.artifacts import MarkdownSpec
from app.services.artifact_kinds import _inline_nodes
from tests.artifact_fixtures import _created_artifact, _kpi_spec, _markdown_spec, _table_spec
from tests.contract_conformance._harness import (
    authorized_headers, body_is_invalid, operation_key, schema,
)


def known_artifact_defect(case, response, study, identifiers):
    """Match a pinned defect only for its operation, response and input condition."""
    if response.status_code not in {202, 400, 404, 409, 422}:
        return False
    key = operation_key(case.operation)
    body = response.json()
    if response.status_code == 404 and body == {"detail": {"code": "not_found"}}:
        absent_paths = {
            "GET /api/artifact-materialization-requests/{request_id}": "request_id",
            "GET /api/artifact-materializations/{materialization_id}": "materialization_id",
            "GET /api/artifacts/{artifact_id}": "artifact_id",
            "POST /api/artifact-materialization-requests/{request_id}/cancel": "request_id",
            "POST /api/artifacts/{artifact_id}/archive": "artifact_id",
            "POST /api/artifacts/{artifact_id}/refresh": "artifact_id",
            "GET /api/artifacts/{artifact_id}/versions": "artifact_id",
        }
        if key in absent_paths:
            parameter = absent_paths[key]
            return (case.path_parameters or {}).get(parameter) == identifiers[parameter][1]
        if key == "GET /api/artifact-materialization-requests":
            artifact_id = (case.query or {}).get("artifact_id")
            if artifact_id is not None:
                with Session(study.engine) as db:
                    return db.get(Artifact, UUID(artifact_id)) is None
        if key in {"POST /api/artifacts/preview", "POST /api/artifacts"} and isinstance(case.body, dict):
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
        if key in {"POST /api/artifacts/{artifact_id}/versions", "POST /api/artifacts/preview"} and isinstance(case.body, dict):
            spec = case.body.get("spec")
            if isinstance(spec, dict) and spec.get("kind") == "markdown:v1":
                definition = MarkdownSpec.model_validate(spec)
                cited = [node.materialization_id for block in definition.blocks
                         for node in _inline_nodes(block) if node.type == "citation"]
                with Session(study.engine) as db:
                    return any(db.get(ArtifactMaterialization, identity) is None for identity in cited)
        return False
    if response.status_code == 400 and key == "POST /api/artifacts/{artifact_id}/refresh":
        return (case.media_type == "application/json" and isinstance(case.body, bytes)
                and body_is_invalid(case) and body == {"detail": "There was an error parsing the body"})
    if response.status_code == 202 and key == "POST /api/artifacts" and isinstance(case.body, dict):
        spec = case.body.get("spec")
        return case.body.get("preparation") == "async" and isinstance(spec, dict) and spec.get("kind") == "timeseries:v1" and body.get("operation") == "artifacts.create" and body.get("status_code") == 202 and isinstance(body.get("result"), dict) and body["result"].get("kind") == "artifact_request"
    if response.status_code == 422 and body == {"detail": {"code": "invalid_artifact_request"}}:
        if key == "POST /api/artifacts" and isinstance(case.body, dict):
            spec = case.body.get("spec")
            return isinstance(spec, dict) and spec.get("kind") == "kpi:v1" and isinstance(spec.get("query"), dict) and spec["query"].get("condition_kind") == "planned"
        if key == "POST /api/artifacts/preview" and isinstance(case.body, dict):
            spec = case.body.get("spec")
            if isinstance(spec, dict) and spec.get("kind") == "response_table:v1":
                query = spec.get("query")
                return isinstance(query, dict) and query.get("factor_version_ids") == [] and query.get("condition_kind") is None
            return isinstance(spec, dict) and spec.get("kind") == "kpi:v1" and spec.get("statistic") in {"below_range_count", "within_range_count", "above_range_count"} and spec.get("block_label") is None
        if key == "POST /api/artifacts/{artifact_id}/refresh":
            return (isinstance(case.body, bytes) and body_is_invalid(case)) or (isinstance(case.body, dict) and case.body.get("preparation") == "__not_in_enum__")
        if key == "POST /api/artifacts/{artifact_id}/versions" and isinstance(case.body, dict):
            spec = case.body.get("spec")
            return isinstance(spec, dict) and spec.get("kind") == "response_table:v1" and isinstance(spec.get("query"), dict) and (spec["query"].get("factor_version_ids") == [] or (spec["query"].get("condition_kind") is None and (spec["query"].get("group_by") == "treatment" or (isinstance(spec["query"].get("sort"), dict) and spec["query"]["sort"].get("kind") == "factor"))))
    if response.status_code == 422 and body == {"detail": {"code": "invalid_cursor"}}:
        return key in {"GET /api/artifacts", "GET /api/artifacts/{artifact_id}/versions", "GET /api/artifact-materialization-requests"} and "cursor" in (case.query or {})
    if response.status_code == 409 and body == {"detail": {"code": "artifact_async_preparation_unsupported"}}:
        return key == "POST /api/artifacts/{artifact_id}/refresh" and isinstance(case.body, dict) and case.body.get("preparation") == "async"
    if key == "POST /api/artifacts/{artifact_id}/versions" and response.status_code == 409 and body == {"detail": {"code": "artifact_kind_mismatch"}}:
        return isinstance(case.body, dict) and isinstance(case.body.get("spec"), dict) and case.body["spec"].get("kind") != "markdown:v1" and (case.path_parameters or {}).get("artifact_id") == identifiers["artifact_id"][0]
    return key == "POST /api/artifact-materialization-requests/{request_id}/cancel" and response.status_code == 409 and body == {"detail": {"code": "artifact_request_terminal"}}


def validation_case(study, example):
    """Construct one minimized artifact validation or citation request."""
    headers = {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())}
    if example == "create-kpi-condition":
        spec = _kpi_spec(study)
        spec["query"]["condition_kind"] = "planned"
        return schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example == "preview-missing-citation":
        spec = _markdown_spec(uuid4())
        spec["blocks"][0]["content"] = [spec["blocks"][1]["content"].pop()]
        return schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    artifact_id = _created_artifact(study, _markdown_spec())
    headers["If-Match"] = study.etag(artifact_id)
    if example == "refresh-invalid-preparation":
        path = "/api/artifacts/{artifact_id}/refresh"
        body = {"preparation": "__not_in_enum__"}
    else:
        assert example == "version-factor-sort-without-condition"
        path = "/api/artifacts/{artifact_id}/versions"
        spec = _table_spec(study)
        spec["query"]["sort"] = {"kind": "factor", "factor_version_id": str(uuid4()), "direction": "asc"}
        body = {"spec": spec}
    return schema[path]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=body, media_type="application/json", headers=headers)
