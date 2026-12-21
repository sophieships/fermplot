"""MCP draft receipts, command replay and journal state transitions."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from uuid import uuid4

import anyio
import httpx2 as httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from app.kernel.wire import IDEMPOTENCY_KEY_HEADER, RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.mcp.client import ApiRefusal, ApiResponse
from app.mcp.drafts import TEMPLATE_DRAFT, Drafts
from app.mcp.journal import CommandJournal, DraftKeyReused
from app.mcp.tools import build_server
from tests.mcp_adapter_fixtures import (
    BINDINGS,
    BOARD,
    BOARD_ID,
    COMPARISON,
    RECEIPT,
    _api,
    _call,
    _journaled,
    _refusal,
)


def test_the_human_link_comes_from_the_configured_origin_not_the_response():
    api, recorder, settings = _api(
        httpx.Response(
            201,
            json=RECEIPT,
            headers={
                RECEIPT_ID_HEADER: RECEIPT["receipt_id"],
                "Location": "https://evil.example/boards/steal",
            },
        ),
        httpx.Response(200, json=BOARD),
    )
    server = build_server(api, settings)

    result = anyio.run(
        _call,
        server,
        "create_draft_evidence",
        {"template_key": "run-comparison:v2", "bindings": BINDINGS, "draft_key": "draft-0001"},
    )

    assert result.is_error is False
    body = result.structured_content
    assert body["human_link"] == f"https://app.example.test/boards/{BOARD_ID}"
    assert body["board"] == BOARD
    assert body["status"] == "committed"
    assert body["replayed"] is False
    assert [request.url.path for request in recorder.requests] == [
        "/api/templates/run-comparison:v2/instantiate",
        f"/api/boards/{BOARD_ID}",
    ]
    assert recorder.requests[0].headers[IDEMPOTENCY_KEY_HEADER] == "draft-0001"
    assert all(request.url.host == "api.example.test" for request in recorder.requests)


def test_the_receipt_and_link_come_first_and_a_refused_board_read_rides_beside_them():
    denied = {"detail": {"code": "delegated_scope_denied"}}
    api, recorder, settings = _api(
        httpx.Response(201, json=RECEIPT, headers={RECEIPT_ID_HEADER: RECEIPT["receipt_id"]}),
        httpx.Response(403, json=denied),
        httpx.Response(403, json=denied),
    )
    server = build_server(api, settings)
    arguments = {"template_key": COMPARISON, "bindings": BINDINGS, "draft_key": "draft-0001"}

    draft = anyio.run(_call, server, "create_draft_evidence", arguments)
    recovered = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})

    assert draft.is_error is False
    body = draft.structured_content
    assert (body["status"], body["board_id"]) == ("committed", str(BOARD_ID))
    assert body["board"] is None
    assert body["receipt"] == RECEIPT
    assert body["human_link"] == f"https://app.example.test/boards/{BOARD_ID}"
    assert body["board_refusal"] == {
        "code": "delegated_scope_denied",
        "status": 403,
        "detail": {"code": "delegated_scope_denied"},
        "repair": (
            "The credential lacks a scope this operation needs; the human mints a credential "
            "with it."
        ),
    }
    assert recovered.structured_content["human_link"] == body["human_link"]
    assert recovered.structured_content["board_refusal"]["code"] == "delegated_scope_denied"
    assert [r.url.path for r in recorder.requests] == [
        f"/api/templates/{COMPARISON}/instantiate",
        f"/api/boards/{BOARD_ID}",
        f"/api/boards/{BOARD_ID}",
    ]


def test_a_lost_response_is_recovered_through_the_same_key():
    server, journal, recorder = _journaled(
        httpx.ReadTimeout("no response"),
        httpx.Response(
            201, json=RECEIPT, headers={RECEIPT_ID_HEADER: str(uuid4()), REPLAYED_HEADER: "true"}
        ),
        httpx.Response(200, json=BOARD),
    )
    arguments = {
        "template_key": "run-comparison:v2",
        "bindings": BINDINGS,
        "draft_key": "draft-0001",
    }

    lost = _refusal(anyio.run(_call, server, "create_draft_evidence", arguments))
    recovered = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})

    assert lost["code"] == "response_lost"
    assert lost["operation_id"] == "draft-0001"
    assert journal.get("draft-0001").status == "committed"
    body = recovered.structured_content
    assert (body["status"], body["recovered"], body["replayed"], body["attempts"]) == (
        "committed",
        True,
        True,
        2,
    )
    assert body["board_id"] == str(BOARD_ID)
    submissions = [r for r in recorder.requests if r.url.path.endswith("/instantiate")]
    assert len(submissions) == 2
    assert {r.headers[IDEMPOTENCY_KEY_HEADER] for r in submissions} == {"draft-0001"}
    assert json.loads(submissions[0].content) == json.loads(submissions[1].content)


@pytest.mark.parametrize(
    "unsettled",
    [
        httpx.Response(
            409, json={"detail": {"code": "command_busy"}}, headers={"Retry-After": "1"}
        ),
        httpx.Response(500, text="Internal Server Error"),
        httpx.Response(502, text="bad gateway"),
        httpx.Response(503, json={"detail": "maintenance"}),
        httpx.Response(504, text="upstream timed out"),
    ],
    ids=["command_busy", "500", "502", "503", "504"],
)
def test_an_unsettled_draft_stays_pending_until_get_operation_replays_it(unsettled):
    server, journal, recorder = _journaled(
        unsettled,
        httpx.Response(
            201, json=RECEIPT, headers={RECEIPT_ID_HEADER: str(uuid4()), REPLAYED_HEADER: "true"}
        ),
        httpx.Response(200, json=BOARD),
    )
    arguments = {"template_key": COMPARISON, "bindings": BINDINGS, "draft_key": "draft-0001"}

    pending = _refusal(anyio.run(_call, server, "create_draft_evidence", arguments))
    assert (pending["status"], pending["operation_id"]) == (unsettled.status_code, "draft-0001")
    assert "get_operation" in pending["repair"]
    assert journal.get("draft-0001").status == "submitted"

    recovered = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})

    body = recovered.structured_content
    assert (body["status"], body["recovered"], body["replayed"], body["attempts"]) == (
        "committed",
        True,
        True,
        2,
    )
    assert body["board_id"] == str(BOARD_ID)
    submissions = [r for r in recorder.requests if r.url.path.endswith("/instantiate")]
    assert len(submissions) == 2
    assert {r.headers[IDEMPOTENCY_KEY_HEADER] for r in submissions} == {"draft-0001"}
    assert submissions[0].content == submissions[1].content
    assert [r.url.path for r in recorder.requests][2:] == [f"/api/boards/{BOARD_ID}"]


def test_a_definitive_refusal_releases_the_key_and_is_never_replayed():
    server, journal, recorder = _journaled(
        httpx.Response(409, json={"detail": {"code": "idempotency_key_mismatch"}}),
        httpx.Response(
            422,
            json={"detail": {"code": "template_binding_incomplete", "slots": ["metric_id"]}},
        ),
    )

    mismatch = _refusal(
        anyio.run(
            _call,
            server,
            "create_draft_evidence",
            {"template_key": COMPARISON, "bindings": BINDINGS, "draft_key": "draft-0001"},
        )
    )
    outcome = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})
    reissued = _refusal(
        anyio.run(
            _call,
            server,
            "create_draft_evidence",
            {
                "template_key": COMPARISON,
                "bindings": {**BINDINGS, "title": "Another"},
                "draft_key": "draft-0001",
            },
        )
    )

    assert (mismatch["code"], mismatch["status"]) == ("idempotency_key_mismatch", 409)
    assert "operation_id" not in mismatch
    assert outcome.structured_content["status"] == "refused"
    assert outcome.structured_content["refusal"]["code"] == "idempotency_key_mismatch"
    assert reissued["code"] == "template_binding_incomplete"
    assert len(recorder.requests) == 2


def test_an_unknown_operation_points_back_at_the_idempotent_command():
    api, recorder, settings = _api()
    server = build_server(api, settings)

    refusal = _refusal(anyio.run(_call, server, "get_operation", {"operation_id": "draft-9999"}))

    assert refusal["code"] == "unknown_operation"
    assert "same draft_key" in refusal["repair"]
    assert recorder.requests == []


def test_a_draft_key_names_one_operation_and_body_until_the_api_refuses_it():
    journal = CommandJournal()
    first = journal.open("draft-0001", "artifacts.create", {"spec": {"title": "A"}})

    with pytest.raises(DraftKeyReused):
        journal.open("draft-0001", "artifacts.create", {"spec": {"title": "B"}})
    with pytest.raises(DraftKeyReused):
        journal.open("draft-0001", "boards.create", {"spec": {"title": "A"}})

    journal.refuse(first, {"code": "invalid_artifact_request"})
    reissued = journal.open("draft-0001", "boards.create", {"board": {"title": "B"}})
    assert (reissued.status, reissued.operation, reissued.arguments, reissued.attempts) == (
        "submitted",
        "boards.create",
        {"board": {"title": "B"}},
        1,
    )


def test_a_late_receipt_cannot_replace_the_receipt_for_a_reissued_draft():
    journal = CommandJournal()
    key = "draft-0001"
    older = journal.open(key, "boards.create", {"title": "Older draft"})
    journal.refuse(older, {"code": "invalid_board_request"})
    current = journal.open(key, "boards.create", {"title": "Current draft"})
    journal.commit(current, {"record_revision": "2"}, replayed=False)
    journal.commit(older, {"record_revision": "1"}, replayed=True)

    kept = journal.get(key)
    assert kept is not None
    assert kept.receipt == {"record_revision": "2"}
    assert kept.replayed is False


@pytest.mark.parametrize("retry", ["create", "get_operation"])
def test_a_first_refusal_cannot_release_the_key_of_an_in_flight_retry(monkeypatch, retry):
    journal = CommandJournal()
    refuse = journal.refuse
    deciding_refusal, release_refusal = Event(), Event()
    retry_in_flight, release_retry = Event(), Event()

    def pause_refusal(entry, payload):
        deciding_refusal.set()
        assert release_refusal.wait(5)
        return refuse(entry, payload)

    def send(_api, entry):
        if entry.attempts == 1:
            raise ApiRefusal(422, {"code": "invalid_artifact_request"})
        retry_in_flight.set()
        assert release_retry.wait(5)
        return ApiResponse(201, {"record_revision": "1"}, None, True)

    monkeypatch.setattr(journal, "refuse", pause_refusal)
    api, _, settings = _api()
    kind = replace(TEMPLATE_DRAFT, send=send, created=lambda *_: {})
    drafts = Drafts(api, settings, journal, (kind,))
    key = "draft-0001"
    arguments = {"title": "Original"}
    with ThreadPoolExecutor(max_workers=2) as executor:
        first_call = executor.submit(drafts.draft, key, kind, arguments)
        assert deciding_refusal.wait(5)
        if retry == "create":
            repeated = executor.submit(drafts.draft, key, kind, arguments)
        else:
            repeated = executor.submit(drafts.recover, key)
        try:
            assert retry_in_flight.wait(5)
            release_refusal.set()
            with pytest.raises(ToolError) as refused:
                first_call.result(timeout=5)
            with pytest.raises(ToolError, match="draft_key_reused"):
                drafts.draft(key, kind, {"title": "Different"})
        finally:
            release_retry.set()
        result = repeated.result(timeout=5)

    payload = json.loads(str(refused.value))
    assert (payload["code"], payload["operation_id"]) == ("invalid_artifact_request", key)
    assert result["attempts"] == 2
    kept = drafts.recover(key)
    assert kept["receipt"]["record_revision"] == "1"
    assert kept["replayed"] is True


def test_a_401_after_submission_keeps_the_draft_unknown_and_its_key_held():
    server, journal, recorder = _journaled(
        httpx.Response(401, json={"detail": {"code": "invalid_token"}}),
    )
    arguments = {"template_key": COMPARISON, "bindings": BINDINGS, "draft_key": "draft-0001"}

    withheld = _refusal(anyio.run(_call, server, "create_draft_evidence", arguments))
    pending = _refusal(anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"}))
    replaced = _refusal(
        anyio.run(
            _call,
            server,
            "create_draft_evidence",
            {**arguments, "bindings": {**BINDINGS, "title": "Another"}},
        )
    )

    assert (withheld["code"], withheld["operation_id"]) == ("invalid_token", "draft-0001")
    assert "repeat create_draft_evidence with this draft_key" in withheld["repair"]
    assert (pending["code"], pending["operation_id"]) == ("credential_unusable", "draft-0001")
    assert journal.get("draft-0001").status == "submitted"
    assert replaced["code"] == "draft_key_reused"
    assert len(recorder.requests) == 1
