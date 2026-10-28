"""Golden-contract requests for boards, report publications and their exports."""

from uuid import UUID, uuid4

import pytest
from hypothesis import given

from app.services import scientific_admission
from tests.artifact_fixtures import artifact_study  # noqa: F401
from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.report_export_fixtures import register_worker
from tests.report_publication_fixtures import BOARD, _document, _place, _publish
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


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_boards_reports(operation, report_world, ids):
    study, client, publication_id, export_id = report_world
    identifiers = ids(study, board_id=BOARD, publication_id=publication_id, export_id=export_id)
    headers = authorized_headers(study.actor)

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
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
