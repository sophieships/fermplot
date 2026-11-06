"""Golden-contract requests for boards, report publications and their exports."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Artifact
from hypothesis import given

from app.services import scientific_admission
from tests.artifact_fixtures import artifact_study  # noqa: F401
from tests.contract_conformance._harness import (
    authorized_headers,
    body_is_invalid,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.report_export_fixtures import register_worker
from tests.report_publication_fixtures import ACKNOWLEDGED, BOARD, _document, _place, _publish
from tests.report_publication_fixtures import study as study  # noqa: F401
from tests.test_report_exports_api import _attach_file

pytestmark = pytest.mark.integration
OPERATIONS = [op for tag in ("boards", "reports", "report-exports") for op in operations(tag=tag)]


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    """Allow generated examples to share the seeded principal's preparation budget."""
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


@pytest.fixture
def report_world(study, authed_client, operation):
    """Publish real artifact evidence and store an export for the read operations."""
    client = authed_client(study)
    publication_id = export_id = None
    if "report-" in operation.path:
        items = _document(study)
        _place(study, items)
        publication = _publish(study, items)
        assert publication.status_code == 201, publication.text
        publication_id = publication.json()["result"]["id"]
    if "{export_id}" in operation.path:
        register_worker(study.engine)
        exported = client.post(
            f"/api/report-publications/{publication_id}/exports",
            json={"format": "pdf"},
            headers={**authorized_headers(study.actor), "Idempotency-Key": str(uuid4()),
                     "If-Match": f'"report_publication:{publication_id}:1"'},
        )
        assert exported.status_code == 202, exported.text
        export_id = exported.json()["result"]["id"]
        _attach_file(study, UUID(export_id), b"%PDF-1.7 contract fixture")
    return study, client, publication_id, export_id


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_boards_reports(operation, report_world, ids):
    study, client, publication_id, export_id = report_world
    identifiers = ids(study, board_id=BOARD, publication_id=publication_id, export_id=export_id)
    headers = authorized_headers(study.actor)

    def known_missing(case, response):
        if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
            return False
        if any(value == identifiers[name][1] for name, value in (case.path_parameters or {}).items()):
            return True
        if isinstance(case.body, dict):
            with Session(study.engine) as db:
                return any(db.get(Artifact, UUID(item["artifact_id"])) is None
                           for item in case.body.get("items", [])
                           if isinstance(item, dict) and "artifact_id" in item)
        return False

    def known_validation(case, response):
        code = "invalid_publication_request" if operation.path.endswith("/publish") else "invalid_board_request"
        return (operation.definition.raw["operationId"] in {
                    "create_board", "update_board", "publish_board"}
                and response.status_code == 422 and response.json() == {"detail": {"code": code}})

    def known_nul_title(case, response):
        return (operation.definition.raw["operationId"] in {"create_board", "update_board"}
                and isinstance(case.body, dict) and isinstance(case.body.get("title"), str)
                and "\x00" in case.body["title"]
                and response.status_code == 500 and response.text == "Internal Server Error")

    known = (
        ("server-error", known_nul_title),
        ("undeclared-status", known_nul_title),
        ("undeclared-status", lambda case, response:
            operation.definition.raw["operationId"] in {
                "publish_board", "create_report_export", "create_board", "update_board"}
            and isinstance(case.body, bytes) and body_is_invalid(case)
            and response.status_code == 400
            and response.json() == {"detail": "There was an error parsing the body"}),
        ("undeclared-status", known_missing),
        ("body-schema", known_validation),
        ("body-schema", lambda case, response:
            operation.definition.raw["operationId"] in {
                "list_boards", "list_report_publications", "list_report_exports"}
            and "cursor" in (case.query or {}) and response.status_code == 422
            and response.json() == {"detail": {"code": "invalid_cursor"}}),
        ("undeclared-status", lambda case, response:
            operation.definition.raw["operationId"] == "create_report_export"
            and response.status_code == 202
            and response.json().get("operation") == "report_exports.create"
            and response.json().get("result", {}).get("kind") == "report_export"),
    )

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if operation.path.endswith("/archive") and case.path_parameters["board_id"] == str(BOARD):
            created = client.post(
                "/api/boards", json={"title": "Disposable board", "mode": "document"},
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert created.status_code == 201, created.text
            case.path_parameters["board_id"] = created.json()["result"]["id"]
        if any(header.name.lower() == "if-match" for header in operation.headers):
            if "board_id" in (case.path_parameters or {}):
                target = f"/api/boards/{case.path_parameters['board_id']}"
            else:
                target = f"/api/report-publications/{case.path_parameters['publication_id']}"
            detail = client.get(target, headers=headers)
            if detail.status_code == 200:
                case.headers["If-Match"] = detail.headers["ETag"]
        if operation.path.endswith("/exports"):
            register_worker(study.engine)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


PIN_CASES = [
    (op, "missing-path") for op in OPERATIONS if op.path_parameters
] + [
    (op, "missing-artifact") for op in OPERATIONS
    if op.definition.raw["operationId"] in {"create_board", "update_board", "publish_board"}
] + [
    (op, "invalid-body") for op in OPERATIONS
    if op.definition.raw["operationId"] in {"create_board", "update_board", "publish_board"}
] + [
    (op, "cursor") for op in OPERATIONS
    if op.definition.raw["operationId"] in {
        "list_boards", "list_report_publications", "list_report_exports"}
] + [(op, "queued") for op in OPERATIONS if op.definition.raw["operationId"] == "create_report_export"] + [
    (op, "nul-title") for op in OPERATIONS
    if op.definition.raw["operationId"] in {"create_board", "update_board"}
] + [
    (op, "malformed-json") for op in OPERATIONS
    if op.definition.raw["operationId"] in {"publish_board", "create_report_export"}
] + [
    (op, "malformed-json") for op in OPERATIONS
    if op.definition.raw["operationId"] in {"create_board", "update_board"}
]


@pytest.mark.parametrize("operation,kind", [
    pytest.param(op, kind, id=f"{op.definition.raw['operationId']}-{kind}",
                 marks=() if kind == "nul-title" else pytest.mark.xfail(strict=True, reason=f"#{issue}: contract-conformance "
                 f"{'body-schema' if kind in {'invalid-body', 'cursor'} else 'server-error' if kind == 'nul-title' else 'undeclared-status'}"))
    for (op, kind), issue in zip(PIN_CASES, (
        1602, 1602, 1602, 1602, 1603, 1603, 1604, 1605, 1605,
        1602, 1602, 1602, 1606, 1606, 1606, 1598, 1598, 1598, 1607, 1691, 1692, 1561, 1561, 1561, 1561,
    ), strict=True)
])
def test_pin_boards_reports(operation, kind, report_world):
    study, client, publication_id, export_id = report_world
    paths = {"board_id": str(BOARD), "publication_id": publication_id, "export_id": export_id}
    paths = {parameter.name: paths[parameter.name] for parameter in operation.path_parameters}
    headers = {**authorized_headers(study.actor), "Idempotency-Key": str(uuid4())}
    if "board_id" in paths:
        headers["If-Match"] = client.get(f"/api/boards/{BOARD}").headers["ETag"]
    if "publication_id" in paths:
        headers["If-Match"] = f'"report_publication:{publication_id}:1"'
    kwargs = {"path_parameters": paths, "headers": headers}
    if operation.body:
        body = {"mode": "document", "title": "Contract pin", "items": []}
        if operation.path.endswith("/publish"):
            body["acknowledgements"] = ACKNOWLEDGED
            body["items"] = [{"item_key": "missing", "artifact_id": str(uuid4()),
                              "version_id": str(uuid4()), "materialization_id": str(uuid4())}]
        elif operation.path.endswith("/exports"):
            register_worker(study.engine)
            body = {"format": "pdf"}
        if kind == "missing-artifact" and not operation.path.endswith("/publish"):
            body["items"] = [{"item_key": "missing", "artifact_id": str(uuid4())}]
        if kind == "invalid-body":
            body = {}
        if kind == "nul-title":
            body = {"mode": "grid", "title": "\x00"}
        if kind == "malformed-json":
            body = (b"\x00" * 5 if operation.definition.raw["operationId"] in {
                "create_board", "update_board"} else b"\x80")
        kwargs.update(body=body, media_type="application/json")
    if kind == "missing-path":
        for name in paths:
            paths[name] = str(uuid4())
    if kind == "cursor":
        kwargs["query"] = {"cursor": ""}
    check_case(operation.Case(**kwargs), client, invalid_body=kind in {"invalid-body", "malformed-json"})
