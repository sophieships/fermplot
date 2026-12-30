"""Golden-contract requests for boards and report publications."""

from uuid import UUID, uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.models.domain import Artifact
from app.services import scientific_admission
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    missing_refusals,
    operations,
    refusal,
    registered,
    send,
    settings,
)
from tests.report_publication_fixtures import ACKNOWLEDGED, BOARD, _document, _place, _publish
from tests.report_publication_fixtures import study as study

pytestmark = pytest.mark.integration
OPERATIONS = [op for tag in ("boards", "reports") for op in operations(tag=tag)]


@pytest.fixture(autouse=True)
def preparation_budget(monkeypatch):
    """Allow generated examples to share the seeded principal's preparation budget."""
    for scope in scientific_admission.PREPARATION_MINUTE_LIMITS:
        monkeypatch.setitem(scientific_admission.PREPARATION_MINUTE_LIMITS, scope, 100000)


@pytest.fixture
def report_world(study, authed_client, operation):
    """Publish real artifact evidence for the read operations."""
    client = authed_client(study)
    publication_id = None
    if "report-" in operation.path:
        items = _document(study)
        _place(study, items)
        publication = _publish(study, items)
        assert publication.status_code == 201, publication.text
        publication_id = publication.json()["result"]["id"]
    return study, client, publication_id


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_boards_reports(operation, report_world, ids):
    study, client, publication_id = report_world
    identifiers = ids(study, board_id=BOARD, publication_id=publication_id)
    headers = authorized_headers(study.actor)

    def known_missing(case, response):
        if response.status_code != 404 or response.json() != {"detail": {"code": "not_found"}}:
            return False
        if any(
            value == identifiers[name][1] for name, value in (case.path_parameters or {}).items()
        ):
            return True
        if isinstance(case.body, dict):
            with Session(study.engine) as db:
                return any(
                    db.get(Artifact, UUID(item["artifact_id"])) is None
                    for item in case.body.get("items", [])
                    if isinstance(item, dict) and "artifact_id" in item
                )
        return False

    def known_validation(case, response):
        code = (
            "invalid_publication_request"
            if operation.path.endswith("/publish")
            else "invalid_board_request"
        )
        return (
            operation.definition.raw["operationId"]
            in {"create_board", "update_board", "publish_board"}
            and response.status_code == 422
            and response.json()
            == {"detail": {"code": code, "message": "Check the request fields and try again."}}
        )

    known = (
        ("body-schema", known_validation),
        (
            "body-schema",
            lambda case, response: (
                operation.definition.raw["operationId"]
                in {"list_boards", "list_report_publications"}
                and "cursor" in (case.query or {})
                and response.status_code == 422
                and response.json() == {"detail": {"code": "invalid_cursor"}}
            ),
        ),
    )

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if operation.path.endswith("/archive") and case.path_parameters["board_id"] == str(BOARD):
            created = client.post(
                "/api/boards",
                json={"title": "Disposable board"},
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

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known, not_found=known_missing)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare, known=known, not_found=known_missing)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(
            case, client, invalid_body=True, prepare=prepare, known=known, not_found=known_missing
        )

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


MISSING = {"item_key": "missing", "artifact_id": str(uuid4())}
EVIDENCE = {**MISSING, "version_id": str(uuid4()), "materialization_id": str(uuid4())}
PUBLICATION = {"title": "Contract pin", "items": [EVIDENCE], "acknowledgements": ACKNOWLEDGED}
BOARD_BODIES = {
    "POST /api/boards": {"title": "Contract pin", "items": [MISSING]},
    "PUT /api/boards/{board_id}": {"title": "Contract pin", "items": [MISSING]},
    "POST /api/boards/{board_id}/publish": PUBLICATION,
}


def test_board_and_report_refusals_conform(study, authed_client):
    client = authed_client(study)
    etag = client.get(f"/api/boards/{BOARD}").headers["ETag"]
    headers = {**authorized_headers(study.actor), "If-Match": etag}
    rows = {"board_id": BOARD}
    addressed = [operation for operation in OPERATIONS if operation.path_parameters]

    answers = missing_refusals(client, headers, addressed, {}, BOARD_BODIES)
    for key, body in BOARD_BODIES.items():
        answers[key] = refusal(send(client, headers, key, path=rows, body=body))
    assert answers == dict.fromkeys(answers, (404, "not_found"))

    for key in BOARD_BODIES:
        code = "invalid_publication_request" if "publish" in key else "invalid_board_request"
        response = send(client, headers, key, path=rows, body={}, invalid_body=True)
        assert refusal(response) == (422, code), key
    for key in ("GET /api/boards", "GET /api/report-publications"):
        listed = send(client, headers, key, query={"cursor": ""})
        assert refusal(listed) == (422, "invalid_cursor"), key
