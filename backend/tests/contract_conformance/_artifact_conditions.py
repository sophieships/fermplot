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
    """Match pinned refusals and absent-resource conditions for their operations."""
    if response.status_code == 500:
        spec = case.body.get("spec") if isinstance(case.body, dict) else None
        return (operation_key(case.operation) == "POST /api/artifacts/{artifact_id}/versions"
                and isinstance(spec, dict) and spec.get("kind") == "markdown:v1"
                and isinstance(spec.get("title"), str) and "\x00" in spec["title"]
                and response.headers.get("content-type", "").startswith("text/plain")
                and response.text == "Internal Server Error")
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
            "POST /api/artifacts/{artifact_id}/versions": "artifact_id",
        }
        if key in absent_paths:
            parameter = absent_paths[key]
            if (case.path_parameters or {}).get(parameter) == identifiers[parameter][1]:
                return True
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
        if key in {"POST /api/artifacts/{artifact_id}/versions", "POST /api/artifacts/preview", "POST /api/artifacts"} and isinstance(case.body, dict):
            spec = case.body.get("spec")
            if isinstance(spec, dict) and spec.get("kind") == "markdown:v1":
                definition = MarkdownSpec.model_validate(spec)
                cited = [node.materialization_id for block in definition.blocks
                         for node in _inline_nodes(block) if node.type == "citation"]
                with Session(study.engine) as db:
                    return any(db.get(ArtifactMaterialization, identity) is None for identity in cited)
        return False
    if response.status_code == 400 and key in {"POST /api/artifacts/{artifact_id}/refresh", "POST /api/artifacts/preview", "POST /api/artifacts", "POST /api/artifacts/{artifact_id}/versions"}:
        return (case.media_type == "application/json" and isinstance(case.body, bytes)
                and body_is_invalid(case) and body == {"detail": "There was an error parsing the body"})
    if response.status_code == 202 and key == "POST /api/artifacts" and isinstance(case.body, dict):
        spec = case.body.get("spec")
        return case.body.get("preparation") == "async" and isinstance(spec, dict) and body.get("operation") == "artifacts.create" and body.get("status_code") == 202 and isinstance(body.get("result"), dict) and body["result"].get("kind") == "artifact_request"
    if response.status_code == 422 and body == {"detail": {"code": "invalid_artifact_request"}}:
        return key in {"POST /api/artifacts", "POST /api/artifacts/preview",
                       "POST /api/artifacts/{artifact_id}/refresh", "POST /api/artifacts/{artifact_id}/versions"}
    if response.status_code == 422 and body == {"detail": {"code": "invalid_cursor"}}:
        return key in {"GET /api/artifacts", "GET /api/artifacts/{artifact_id}/versions", "GET /api/artifact-materialization-requests"} and "cursor" in (case.query or {})
    if response.status_code == 409 and body == {"detail": {"code": "artifact_async_preparation_unsupported"}}:
        return isinstance(case.body, dict) and case.body.get("preparation") == "async" and (key in {"POST /api/artifacts/{artifact_id}/refresh", "POST /api/artifacts/{artifact_id}/versions"} or (key == "POST /api/artifacts" and isinstance(case.body.get("spec"), dict) and case.body["spec"].get("kind") == "markdown:v1"))
    if key == "POST /api/artifacts/{artifact_id}/versions" and response.status_code == 409 and body == {"detail": {"code": "artifact_kind_mismatch"}}:
        return isinstance(case.body, dict) and isinstance(case.body.get("spec"), dict) and case.body["spec"].get("kind") != "markdown:v1" and (case.path_parameters or {}).get("artifact_id") == identifiers["artifact_id"][0]
    return key == "POST /api/artifact-materialization-requests/{request_id}/cancel" and response.status_code == 409 and body == {"detail": {"code": "artifact_request_terminal"}}


def validation_case(study, example):
    """Construct one minimized artifact validation or citation request."""
    headers = {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())}
    if example == "create-parser-body":
        return schema["/api/artifacts"]["post"].Case(body=b"\x00" * 9, media_type="application/json", headers=headers)
    if example == "version-parser-body":
        artifact_id = _created_artifact(study, _markdown_spec())
        headers["If-Match"] = study.etag(artifact_id)
        return schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=b"\x80", media_type="application/json", headers=headers)
    if example == "create-markdown-missing-citation":
        spec = _markdown_spec(uuid4())
        spec["blocks"][0]["content"] = [spec["blocks"][1]["content"].pop()]
        return schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example == "version-markdown-nul-title":
        artifact_id = _created_artifact(study, _markdown_spec())
        headers["If-Match"] = study.etag(artifact_id)
        spec = _markdown_spec()
        spec["title"] = "\x00"
        return schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body={"spec": spec}, media_type="application/json", headers=headers)
    if example == "create-async-markdown":
        return schema["/api/artifacts"]["post"].Case(body={"spec": _markdown_spec(), "preparation": "async"}, media_type="application/json", headers=headers)
    if example in {"refresh-async-markdown", "version-async-markdown"}:
        spec = _markdown_spec()
        artifact_id = _created_artifact(study, spec)
        body = {"preparation": "async"}
        suffix = "refresh"
        if example == "version-async-markdown":
            suffix = "versions"
            body["spec"] = spec
        return schema[f"/api/artifacts/{{artifact_id}}/{suffix}"]["post"].Case(
            path_parameters={"artifact_id": str(artifact_id)}, body=body, media_type="application/json",
            headers={**headers, "If-Match": study.etag(artifact_id)},
        )
    if example == 'create-kpi-missing-experiment':
        spec = _kpi_spec(study)
        spec["query"]["experiment_id"] = str(uuid4())
        case = schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())})
        return case
    if example == "create-kpi-treatment-without-condition":
        spec = _kpi_spec(study)
        spec["query"]["group_by"] = "treatment"
        return schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example == "preview-two-factors-without-condition":
        spec = _table_spec(study)
        spec["query"]["condition_kind"] = None
        spec["query"]["factor_version_ids"] = [str(uuid4()), str(uuid4())]
        return schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example in {"refresh-empty-field", "version-block-sort-with-legacy-direction"}:
        artifact_id = _created_artifact(study, _markdown_spec())
        headers["If-Match"] = study.etag(artifact_id)
        if example == "refresh-empty-field":
            path = "/api/artifacts/{artifact_id}/refresh"
            body = {"": None}
        else:
            path = "/api/artifacts/{artifact_id}/versions"
            spec = _table_spec(study)
            spec["query"]["sort"] = {"kind": "block", "direction": "asc"}
            spec["query"]["direction"] = "desc"
            body = {"spec": spec}
        return schema[path]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=body, media_type="application/json", headers=headers)
    if example == "create-table-missing-experiment":
        spec = _table_spec(study)
        spec["query"]["experiment_id"] = str(uuid4())
        case = schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())})
        return case
    if example == 'version-empty-factors':
        artifact_id = _created_artifact(study, _markdown_spec())
        spec = _table_spec(study)
        spec["query"]["factor_version_ids"] = []
        case = schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body={"spec": spec}, media_type="application/json", headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)})
        return case
    if example == 'preview-kpi-range-without-block':
        case = schema["/api/artifacts/preview"]["post"].Case(body={"spec": _kpi_spec(study, statistic="above_range_count")}, media_type="application/json", headers=authorized_headers(study.actor))
        return case
    if example == "create-table-treatment-without-condition":
        spec = _table_spec(study)
        spec["query"]["group_by"] = "treatment"
        return schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example == "preview-nonempty-factors-without-condition":
        spec = _table_spec(study)
        spec["query"]["condition_kind"] = None
        spec["query"]["factor_version_ids"] = [str(uuid4())]
        return schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example in {"refresh-zero-preparation", "version-block-sort-with-response"}:
        artifact_id = _created_artifact(study, _markdown_spec())
        headers["If-Match"] = study.etag(artifact_id)
        if example == "refresh-zero-preparation":
            path = "/api/artifacts/{artifact_id}/refresh"
            body = {"preparation": "0"}
        else:
            path = "/api/artifacts/{artifact_id}/versions"
            spec = _table_spec(study)
            spec["query"]["sort"] = {"kind": "block", "direction": "asc"}
            spec["query"]["sort_response_id"] = str(uuid4())
            body = {"spec": spec}
        return schema[path]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=body, media_type="application/json", headers=headers)
    if example in {"create-kpi-condition", "create-kpi-recorded-condition"}:
        spec = _kpi_spec(study)
        spec["query"]["condition_kind"] = "recorded" if example == "create-kpi-recorded-condition" else "planned"
        return schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example == "preview-missing-citation":
        spec = _markdown_spec(uuid4())
        spec["blocks"][0]["content"] = [spec["blocks"][1]["content"].pop()]
        return schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    if example in {"preview-empty-factors", "preview-factor-sort-without-condition"}:
        spec = _table_spec(study)
        if example == "preview-empty-factors":
            headers = authorized_headers(study.actor)
            spec["query"]["factor_version_ids"] = []
        else:
            spec["query"]["sort"] = {"kind": "factor", "factor_version_id": str(uuid4()), "direction": "asc"}
        return schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=headers)
    artifact_id = _created_artifact(study, _markdown_spec())
    headers["If-Match"] = study.etag(artifact_id)
    if example in {"refresh-invalid-preparation", "refresh-empty-preparation"}:
        path = "/api/artifacts/{artifact_id}/refresh"
        body = {"preparation": "" if example == "refresh-empty-preparation" else "__not_in_enum__"}
    else:
        assert example in {"version-factor-sort-without-condition", "version-nonempty-factors-without-condition", "version-treatment-without-condition"}
        path = "/api/artifacts/{artifact_id}/versions"
        spec = _table_spec(study)
        if example == "version-nonempty-factors-without-condition":
            spec["query"]["factor_version_ids"] = [str(uuid4())]
        elif example == "version-treatment-without-condition":
            spec["query"]["group_by"] = "treatment"
        else:
            spec["query"]["sort"] = {"kind": "factor", "factor_version_id": str(uuid4()), "direction": "asc"}
        body = {"spec": spec}
    return schema[path]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body=body, media_type="application/json", headers=headers)


def missing_artifact_case(method, path, parameter, body, study):
    """Construct a command request with an absent artifact parent or request target."""
    arguments = {"path_parameters": {parameter: str(uuid4())}, "headers": {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())}}
    if body is not None:
        arguments.update(body=body, media_type="application/json")
    return schema[path][method].Case(**arguments)
