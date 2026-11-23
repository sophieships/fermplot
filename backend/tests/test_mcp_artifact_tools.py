"""MCP artifact and board drafting tools: requests, recovery and links."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import anyio
import httpx2 as httpx

from app.kernel.wire import IDEMPOTENCY_KEY_HEADER, RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.mcp.tools import build_server

from tests.mcp_adapter_fixtures import (
    ARTIFACT,
    ARTIFACT_ID,
    ARTIFACT_RECEIPT,
    BOARD,
    BOARD_ID,
    BOARD_RECEIPT,
    GRID,
    MATERIALIZATION_ID,
    NARRATIVE,
    _api,
    _call,
    _journaled,
    _refusal,
)


def _receipt(body, *, replayed=False):
    headers = {RECEIPT_ID_HEADER: str(uuid4())}
    if replayed:
        headers[REPLAYED_HEADER] = "true"
    return httpx.Response(201, json=body, headers=headers)


def test_a_lost_artifact_create_is_replayed_with_the_same_body_and_key():
    server, journal, recorder = _journaled(
        httpx.ReadTimeout("no response"),
        _receipt(ARTIFACT_RECEIPT, replayed=True),
        httpx.Response(200, json=ARTIFACT),
    )
    arguments = {"spec": NARRATIVE, "draft_key": "draft-0001"}

    lost = _refusal(anyio.run(_call, server, "create_draft_artifact", arguments))
    recovered = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})

    assert (lost["code"], lost["operation_id"]) == ("response_lost", "draft-0001")
    body = recovered.structured_content
    assert (body["status"], body["operation"], body["recovered"], body["replayed"]) == (
        "committed",
        "artifacts.create",
        True,
        True,
    )
    assert (body["artifact_id"], body["head_materialization_id"]) == (
        str(ARTIFACT_ID),
        str(MATERIALIZATION_ID),
    )
    first, replay, read = recorder.requests
    assert first.content == replay.content
    assert json.loads(first.content) == {
        "spec": {**NARRATIVE, "schema_version": 1},
        "preparation": "inline",
    }
    assert {first.headers[IDEMPOTENCY_KEY_HEADER], replay.headers[IDEMPOTENCY_KEY_HEADER]} == {
        "draft-0001"
    }
    assert read.url.path == f"/api/artifacts/{ARTIFACT_ID}"


def test_an_artifact_read_refusal_is_reported_beside_the_committed_draft():
    server, _, _ = _journaled(
        _receipt(ARTIFACT_RECEIPT),
        httpx.Response(403, json={"detail": {"code": "delegated_scope_denied"}}),
    )

    result = anyio.run(
        _call, server, "create_draft_artifact", {"spec": NARRATIVE, "draft_key": "draft-0001"}
    )

    body = result.structured_content
    assert (body["status"], body["artifact_id"], body["artifact"]) == (
        "committed",
        str(ARTIFACT_ID),
        None,
    )
    assert body["head_materialization_id"] is None
    assert body["artifact_refusal"]["code"] == "delegated_scope_denied"


def test_a_board_create_returns_the_human_link_and_the_board():
    server, _, recorder = _journaled(_receipt(BOARD_RECEIPT), httpx.Response(200, json=BOARD))

    result = anyio.run(
        _call, server, "create_draft_board", {"board": GRID, "draft_key": "draft-0001"}
    )

    body = result.structured_content
    assert (body["operation"], body["board_id"], body["board"]) == (
        "boards.create",
        str(BOARD_ID),
        BOARD,
    )
    assert body["human_link"] == f"https://app.example.test/boards/{BOARD_ID}"
    sent = json.loads(recorder.requests[0].content)
    assert sent["mode"] == "grid"
    assert sent["items"][0]["layout"] == {"column_span": 12, "row_span": 1}


def test_a_refused_board_releases_its_key_with_the_citation_repair():
    server, journal, recorder = _journaled(
        httpx.Response(422, json={"detail": {"code": "board_citation_mismatch"}}),
        _receipt(BOARD_RECEIPT),
        httpx.Response(200, json=BOARD),
    )
    arguments = {"board": GRID, "draft_key": "draft-0001"}

    refused = _refusal(anyio.run(_call, server, "create_draft_board", arguments))
    reported = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})
    repaired = anyio.run(
        _call,
        server,
        "create_draft_board",
        {**arguments, "board": {**GRID, "title": "Repaired"}},
    )

    assert refused["code"] == "board_citation_mismatch"
    assert "exactly the materializations its narrative cites" in refused["repair"]
    assert reported.structured_content["status"] == "refused"
    assert reported.structured_content["operation"] == "boards.create"
    assert repaired.structured_content["status"] == "committed"
    assert len(recorder.requests) == 3


def test_a_spec_the_api_validators_refuse_sends_no_request():
    server, _, recorder = _journaled()
    run_id = str(uuid4())
    spec = {
        "kind": "timeseries:v1",
        "title": "Overlay",
        "query": {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [run_id, run_id],
        },
    }

    preview = anyio.run(_call, server, "preview_artifact", {"spec": spec})
    draft = anyio.run(
        _call, server, "create_draft_artifact", {"spec": spec, "draft_key": "draft-0001"}
    )

    assert preview.is_error and draft.is_error
    assert "Selection identities must be unique" in preview.content[0].text
    assert "Selection identities must be unique" in draft.content[0].text
    assert recorder.requests == []


def test_a_refused_repeat_after_a_lost_response_keeps_the_draft_open():
    server, journal, recorder = _journaled(
        httpx.ReadTimeout("no response"),
        httpx.Response(429, json={"detail": {"code": "preparation_rate_exceeded"}}),
        _receipt(ARTIFACT_RECEIPT, replayed=True),
        httpx.Response(200, json=ARTIFACT),
    )
    arguments = {"spec": NARRATIVE, "draft_key": "draft-0001"}

    anyio.run(_call, server, "create_draft_artifact", arguments)
    refused = _refusal(anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"}))
    pending = journal.get("draft-0001").status
    recovered = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0001"})

    assert (refused["code"], refused["status"]) == ("preparation_rate_exceeded", 429)
    assert (refused["operation_id"], pending) == ("draft-0001", "submitted")
    assert "get_operation" in refused["repair"]
    body = recovered.structured_content
    assert (body["status"], body["replayed"], body["attempts"]) == ("committed", True, 3)
    assert body["artifact_id"] == str(ARTIFACT_ID)
    posts = [request for request in recorder.requests if request.method == "POST"]
    assert len({(r.headers[IDEMPOTENCY_KEY_HEADER], r.content) for r in posts}) == 1
    assert len(posts) == 3


def test_a_draft_key_used_for_an_artifact_is_refused_for_a_board():
    server, _, recorder = _journaled(httpx.ReadTimeout("no response"))
    anyio.run(
        _call, server, "create_draft_artifact", {"spec": NARRATIVE, "draft_key": "draft-0001"}
    )

    reused = _refusal(
        anyio.run(_call, server, "create_draft_board", {"board": GRID, "draft_key": "draft-0001"})
    )

    assert reused["code"] == "draft_key_reused"
    assert len(recorder.requests) == 1


def test_find_artifacts_sends_filters_and_refuses_an_identity_with_them():
    api, recorder, settings = _api(httpx.Response(200, json={"items": [], "next_cursor": None}))
    server = build_server(api, settings)

    page = anyio.run(
        _call, server, "find_artifacts", {"search": {"kind": "kpi:v1", "freshness": "stale"}}
    )
    mixed = anyio.run(
        _call,
        server,
        "find_artifacts",
        {"search": {"artifact_id": str(ARTIFACT_ID), "kind": "kpi:v1"}},
    )

    assert page.structured_content == {"items": [], "next_cursor": None}
    assert dict(recorder.requests[0].url.params) == {
        "kind": "kpi:v1",
        "freshness": "stale",
        "limit": "25",
    }
    assert mixed.is_error and "given alone" in mixed.content[0].text
    assert len(recorder.requests) == 1


def test_the_compare_link_names_the_runs_and_metrics_on_the_app_origin():
    api, recorder, settings = _api()
    server = build_server(api, settings)
    runs = [str(uuid4()), str(uuid4())]

    linked = anyio.run(
        _call, server, "get_compare_link", {"run_ids": runs, "metric_codes": ["OD600", "pH"]}
    )
    comma = anyio.run(
        _call, server, "get_compare_link", {"run_ids": runs, "metric_codes": ["OD600,pH"]}
    )

    link = urlsplit(linked.structured_content["human_link"])
    assert (link.scheme, link.netloc, link.path) == (
        "https",
        "app.example.test",
        "/analytics/compare",
    )
    assert parse_qs(link.query) == {"runs": [",".join(runs)], "metrics": ["OD600,pH"]}
    assert comma.is_error
    assert recorder.requests == []
