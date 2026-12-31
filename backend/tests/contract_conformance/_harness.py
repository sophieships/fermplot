"""Generate golden-contract cases and record only the six conformance defect classes."""

import base64
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from uuid import uuid4

import pytest
import schemathesis
from hypothesis import HealthCheck, assume
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st
from schemathesis import checks
from schemathesis.core import NOT_SET
from schemathesis.core.failures import FailureGroup
from schemathesis.core.transport import Response
from schemathesis.generation import GenerationMode
from schemathesis.generation.meta import ParameterLocation
from schemathesis.specs.openapi import checks as openapi_checks

from app.auth import active_workspace

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "docs/contracts/fixtures/golden/openapi.json"
DOCUMENT = json.loads(GOLDEN.read_text())
schema = schemathesis.openapi.from_path(GOLDEN)
settings = hypothesis_settings(
    deadline=None,
    max_examples=int(os.environ.get("CONTRACT_EXAMPLES", "25")),
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    derandomize=True,
)
EXECUTED = Counter()
REPRO_COUNTS = Counter()
RUN_ID = os.environ.setdefault(
    "CONTRACT_RUN_ID", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
)
CHECKS = (
    ("server-error", checks.not_a_server_error),
    ("undeclared-status", openapi_checks.status_code_conformance),
    ("content-type", openapi_checks.content_type_conformance),
    ("body-schema", openapi_checks.response_schema_conformance),
    ("header-schema", openapi_checks.response_headers_conformance),
)
SECRET = re.compile(r"authorization|cookie|token|password|secret|api[-_]?key", re.I)


def operations(*, tag=None):
    return [
        result.ok()
        for result in schema.get_all_operations()
        if tag is None or tag in result.ok().definition.raw.get("tags", [])
    ]


def operation_key(operation):
    return f"{operation.method.upper()} {operation.path}"


def registered(operation, *, marks=()):
    return pytest.param(operation, id=operation_key(operation), marks=marks)


def authed_client(api_client, study, principal=None):
    return api_client(principal=principal or study.actor, raise_server_exceptions=False)


def authorized_headers(principal, *, authorization="", api_key=""):
    headers = {"X-API-Key": api_key, "authorization": authorization}
    if principal.active_workspace is not None:
        headers["X-Workspace-ID"] = str(active_workspace(principal).id)
    return headers


def identifier_choices(study, **extra):
    assert study.actor.active_workspace is not None, "Study principal requires an active workspace"
    existing = {
        "experiment_id": study.experiment_id,
        "run_id": study.run_ids[0],
        "user_id": study.actor.id,
        "workspace_id": active_workspace(study.actor).id,
        **study.catalogue,
    }
    existing.update({name: value for name, value in vars(study).items() if name.endswith("_id")})
    existing.update(extra)
    return {name: (str(value), str(uuid4())) for name, value in existing.items()}


@st.composite
def cases(draw, operation, ids=None, *, missing=False, invalid_body=False, headers=None):
    path_parameters = {}
    for parameter in operation.path_parameters:
        if ids and parameter.name in ids:
            path_parameters[parameter.name] = ids[parameter.name][int(missing)]
    if missing:
        unmapped = {
            parameter.name for parameter in operation.path_parameters
        } - path_parameters.keys()
        assert not unmapped, f"Missing real/missing identifier pairs for: {sorted(unmapped)}"
    positive = draw(operation.as_strategy(path_parameters=path_parameters or None, headers=headers))
    if not invalid_body:
        return positive
    negative = draw(
        operation.as_strategy(
            generation_mode=GenerationMode.NEGATIVE,
            path_parameters=positive.path_parameters or {},
            query=positive.query or {},
            headers=positive.headers or {},
            cookies=positive.cookies or {},
        ).filter(lambda case: case.meta.is_negative_at(ParameterLocation.BODY))
    )
    assume(body_is_invalid(negative))
    positive.body = negative.body
    positive.media_type = negative.media_type
    return positive


def body_is_invalid(case, response=None):
    if response is not None and case.media_type == "multipart/form-data":
        if not isinstance(case.body, dict):
            return True
        sent = case.derive()
        for part in _multipart_parts(
            response.request.content, response.request.headers["content-type"]
        ):
            if part.get_filename() is not None:
                name = part.get_param("name", header="content-disposition")
                sent.body[name] = part.get_payload(decode=True).decode("latin1")
        return not openapi_checks._form_body_is_valid_as_sent(
            Response.from_any(response), sent, case.media_type
        )
    if case.body is NOT_SET:
        return any(body.is_required for body in case.operation.body)
    value = case.body
    if isinstance(value, bytes):
        if "json" in (case.media_type or ""):
            try:
                value = json.loads(value)
            except ValueError:
                return True
        else:
            value = value.decode("latin1")
    return any(
        body.media_type == case.media_type and not body.is_valid(value)
        for body in case.operation.body
    )


def _redact(value):
    if isinstance(value, dict):
        return {
            key: "<redacted>" if SECRET.search(str(key)) else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _multipart_parts(content, content_type):
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode() + content
    )
    return message.iter_parts()


def _body_repro(content, content_type):
    if not content:
        return None
    if "json" in content_type:
        try:
            return json.loads(content)
        except ValueError:
            return {"encoding": "base64", "data": base64.b64encode(content).decode()}
    if "application/x-www-form-urlencoded" in content_type:
        return {
            "encoding": "form-pairs",
            "pairs": [
                [name, "<redacted>" if SECRET.search(name) else value]
                for name, value in parse_qsl(content.decode(), keep_blank_values=True)
            ],
        }
    if "multipart/" in content_type:
        parts = []
        for part in _multipart_parts(content, content_type):
            name = part.get_param("name", header="content-disposition")
            parts.append(
                {
                    "name": name,
                    "filename": part.get_filename(),
                    "content_type": part.get_content_type(),
                    "base64": "<redacted>"
                    if SECRET.search(name or "")
                    else base64.b64encode(part.get_payload(decode=True)).decode(),
                }
            )
        return {"encoding": "multipart-parts", "parts": parts}
    return {"encoding": "base64", "data": base64.b64encode(content).decode()}


def record_failure(op, request, response, cls):
    key = operation_key(op)
    directory = ROOT / "backend/.contract-conformance"
    directory.mkdir(exist_ok=True)
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", op.definition.raw["operationId"])
    try:
        response_body = response.json()
    except ValueError:
        response_body = response.text
    payload = {
        "method": request.method,
        "path": request.url.path,
        "query": [
            [name, "<redacted>" if SECRET.search(name) else value]
            for name, value in request.url.params.multi_items()
        ],
        "headers": dict(request.headers),
        "body": _body_repro(request.content, request.headers.get("content-type", "")),
        "status": response.status_code,
        "response_headers": dict(response.headers),
        "response_body": response_body,
        "class": cls,
    }
    encoded = json.dumps(_redact(payload), indent=2, default=str) + "\n"
    while True:
        REPRO_COUNTS[key] += 1
        output = directory / f"{name}-{REPRO_COUNTS[key]}.json"
        try:
            with output.open("x") as stream:
                stream.write(encoded)
        except FileExistsError:
            continue
        return output


def _is_disabled_session_503(response):
    return (
        response.status_code == 503
        and "application/json" in response.headers.get("content-type", "")
        and response.json() == {"detail": {"code": "session_login_unavailable"}}
    )


def check_case(
    case,
    client,
    *,
    invalid_body=False,
    allow_disabled_session_503=False,
    not_found=None,
    prepare=None,
):
    """Send the case and fail on any conformance defect.

    ``allow_disabled_session_503`` accepts the declared 503 that session routes answer while
    sign-in is off; every other server error still fails.

    ``not_found`` decides whether the request names a missing or hidden target. When it is
    given, a 404 conforms only for such a request, whether or not the route declares 404.
    """
    if prepare is not None:
        prepare(case, client)
    if invalid_body:
        assert body_is_invalid(case), "Invalid-body pass requires a schema-invalid body"
    kwargs = case.as_transport_kwargs(base_url="http://testserver")
    if files := kwargs.get("files"):
        # HTTPX cannot encode integer payloads in Schemathesis's Requests-style file tuples.
        kwargs["files"] = [
            (name, (filename, str(value) if isinstance(value, int) else value, *details))
            for name, (filename, value, *details) in files
        ]
    request = client.build_request(**kwargs)
    # Early ASGI refusals may return without consuming a multipart stream.
    request.read()
    response = client.send(request)
    EXECUTED[operation_key(case.operation)] += 1
    directory = ROOT / "backend/.contract-conformance"
    directory.mkdir(exist_ok=True)
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    (directory / f"counts-{RUN_ID}-{worker}.json").write_text(
        json.dumps({"run": RUN_ID, "worker": worker, "requests": dict(EXECUTED)}, indent=2) + "\n"
    )
    failures = []
    for cls, check in CHECKS:
        try:
            case.validate_response(response, checks=[check])
        except FailureGroup as error:
            failures.append((cls, str(error)))
    definition = case.operation.responses.find_by_status_code(response.status_code)
    if definition is not None:
        missing = [
            name
            for name, header in definition.headers.items()
            if header.is_required and name not in response.headers
        ]
        if missing:
            failures.append(("header-schema", f"Missing declared response headers: {missing}"))
    if invalid_body and 200 <= response.status_code < 300 and body_is_invalid(case, response):
        failures.append(("accepts-invalid", "Schema-invalid request body accepted with 2xx"))
    if not_found is not None and response.status_code == 404:
        if not_found(case, response):
            failures = [(cls, message) for cls, message in failures if cls != "undeclared-status"]
        elif not any(cls == "undeclared-status" for cls, _ in failures):
            failures.append(("undeclared-status", "404 for a request that names no missing target"))
    if allow_disabled_session_503 and _is_disabled_session_503(response):
        failures = [(cls, message) for cls, message in failures if cls != "server-error"]
    for cls, _ in failures:
        record_failure(case.operation, response.request, response, cls)
    assert not failures, "\n".join(f"{cls}: {message}" for cls, message in failures)
    return response


def send(client, headers, key, *, path=None, query=None, body=NOT_SET, **checks):
    """Check one literal request for the operation ``key`` and return its response.

    A path parameter that ``path`` does not give names a row that does not exist.
    """
    method, route = key.split(" ", 1)
    operation = schema[route][method.lower()]
    kwargs: dict[str, Any] = {}
    if body is not NOT_SET:
        kwargs = {"body": body, "media_type": "application/json"}
    case = operation.Case(
        path_parameters={
            parameter.name: str((path or {}).get(parameter.name, uuid4()))
            for parameter in operation.path_parameters
        },
        query=query,
        headers={"Idempotency-Key": str(uuid4()), **headers},
        **kwargs,
    )
    return check_case(case, client, **checks)


def refusal(response):
    """Return the status of a refusal with its code, or with its detail when it has none."""
    detail = response.json()["detail"]
    return response.status_code, detail["code"] if isinstance(detail, dict) else detail


def missing_refusals(client, headers, operations, rows, bodies, queries=None):
    """Return the refusal of each operation when one path parameter names no row.

    Every parameter is tried in turn while ``rows`` names real rows for the others, so a
    route that skips the check on a parent or on a child answers something else here.
    ``bodies`` and ``queries`` give an operation the body and query it requires.
    """
    return {
        (key, parameter.name): refusal(
            send(
                client,
                headers,
                key,
                path={**rows, parameter.name: uuid4()},
                query=(queries or {}).get(key),
                body=bodies[key] if operation.body else NOT_SET,
            )
        )
        for operation in operations
        for key in [operation_key(operation)]
        for parameter in operation.path_parameters
    }
