"""MCP study drafting tools: the API's validators, revisions, partial patches and recovery."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

import anyio
import httpx2 as httpx

from app.kernel.wire import IDEMPOTENCY_KEY_HEADER, RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.mcp.tools import build_server
from tests.mcp_adapter_fixtures import STUDY_ID, STUDY_RECEIPT, _api, _call, _refusal

FACTOR_ID = UUID("00000000-0000-0000-0000-0000000fac70")
UNIT_ID = UUID("00000000-0000-0000-0000-00000000a1a1")
METRIC_ID = UUID("00000000-0000-0000-0000-0000000005c1")


def _receipt(record_revision: str, *, status: int = 200, replayed: bool = False):
    body = {
        **STUDY_RECEIPT,
        "result": {**STUDY_RECEIPT["result"], "record_revision": record_revision},
    }
    headers = {RECEIPT_ID_HEADER: body["receipt_id"]}
    if replayed:
        headers[REPLAYED_HEADER] = "true"
    return httpx.Response(status, json=body, headers=headers)


def _edit(tool: str, batch: dict, *, revision: str = "1", key: str = "draft-0002"):
    return (
        tool,
        {
            "experiment_id": str(STUDY_ID),
            "record_revision": revision,
            "batch": batch,
            "draft_key": key,
        },
    )


def _event_response(parameters: dict) -> dict:
    return {
        "label": "Titer at induction",
        "position": 1,
        "spec": {
            "input": {"metric_id": str(METRIC_ID), "source_kind": "measurements"},
            "selection": {
                "window": {
                    "kind": "event",
                    "event": {"policy": "unique_event_kind:v1", "event_kind": "induction"},
                }
            },
            "calculation": {"method": "event_value:v1", "parameters": parameters},
            "output": {"unit_id": None, "dimensionless": True},
        },
    }


def test_a_study_is_created_then_edited_at_its_revision_with_only_the_fields_named():
    api, recorder, settings = _api(_receipt("1", status=201), _receipt("2"))
    server = build_server(api, settings)
    new_factor = {"name": "Temp", "kind": "numeric", "position": 2, "dimensionless": True}

    created = anyio.run(
        _call,
        server,
        "create_draft_study",
        {
            "study": {"name": "Feed study", "experiment_type": "optimization"},
            "draft_key": "draft-0001",
        },
    )
    edited = anyio.run(
        _call,
        server,
        *_edit(
            "edit_study_factors", {"factors": [{"id": str(FACTOR_ID), "name": "pH"}, new_factor]}
        ),
    )

    study_link = f"https://app.example.test/experiments/{STUDY_ID}"
    assert created.is_error is False and edited.is_error is False
    assert created.structured_content["experiment_id"] == str(STUDY_ID)
    assert created.structured_content["record_revision"] == "1"
    assert created.structured_content["human_link"] == study_link
    assert edited.structured_content["record_revision"] == "2"
    assert edited.structured_content["human_link"] == study_link
    create, edit = recorder.requests
    assert (create.method, create.url.path) == ("POST", "/api/experiments")
    assert create.headers[IDEMPOTENCY_KEY_HEADER] == "draft-0001"
    assert "If-Match" not in create.headers
    assert json.loads(create.content) == {"name": "Feed study", "experiment_type": "optimization"}
    assert (edit.method, edit.url.path) == ("PUT", f"/api/experiments/{STUDY_ID}/factors")
    assert edit.headers["If-Match"] == f'"experiment:{STUDY_ID}:1"'
    assert edit.headers[IDEMPOTENCY_KEY_HEADER] == "draft-0002"
    assert json.loads(edit.content) == {
        "factors": [{"id": str(FACTOR_ID), "name": "pH"}, new_factor]
    }


def test_a_batch_is_sent_as_utf8_so_it_takes_the_bytes_rest_would():
    api, recorder, settings = _api(_receipt("2"))
    server = build_server(api, settings)
    batch = {"units": [{"position": 1, "sample_role": "control", "label": "Kultur µ-1"}]}

    edited = anyio.run(_call, server, *_edit("edit_study_design_units", batch))

    assert edited.is_error is False, edited.content
    (sent,) = recorder.requests
    assert "Kultur µ-1".encode() in sent.content
    assert b"\\u00b5" not in sent.content


def test_an_exact_event_value_needs_no_tolerance_as_the_api_accepts_it():
    api, recorder, settings = _api(_receipt("2"))
    server = build_server(api, settings)

    edited = anyio.run(
        _call,
        server,
        *_edit("edit_study_responses", {"responses": [_event_response({"selection": "exact"})]}),
    )

    assert edited.is_error is False, edited.content
    (sent,) = recorder.requests
    (response,) = json.loads(sent.content)["responses"]
    assert response["spec"]["calculation"]["parameters"] == {
        "selection": "exact",
        "tolerance_hours": 0.0,
    }


def test_a_batch_the_api_validators_refuse_sends_nothing():
    api, recorder, settings = _api()
    server = build_server(api, settings)

    refused = [
        anyio.run(
            _call,
            server,
            *_edit(
                "edit_study_responses",
                {"responses": [_event_response({"selection": "nearest", "tolerance_hours": 0})]},
            ),
        ),
        anyio.run(
            _call,
            server,
            *_edit("edit_study_factors", {"factors": [{"name": "pH", "position": 1}]}),
        ),
        anyio.run(
            _call,
            server,
            *_edit(
                "edit_study_conditions",
                {
                    "assignments": [
                        {
                            "unit_id": str(UNIT_ID),
                            "factor_id": str(FACTOR_ID),
                            "kind": "recorded",
                            "value_numeric": "7.0",
                        }
                    ]
                },
            ),
        ),
    ]

    assert [result.is_error for result in refused] == [True, True, True]
    assert "positive tolerance_hours" in refused[0].content[0].text
    assert "New factors require name, kind and position" in refused[1].content[0].text
    assert "Recorded values require provenance" in refused[2].content[0].text
    assert recorder.requests == []


def test_a_lost_edit_is_replayed_with_the_same_revision_batch_and_key():
    api, recorder, settings = _api(httpx.ReadTimeout("no response"), _receipt("5", replayed=True))
    server = build_server(api, settings)
    assignment = {
        "unit_id": str(UNIT_ID),
        "factor_id": str(FACTOR_ID),
        "kind": "planned",
        "value_numeric": "7.0",
    }

    lost = anyio.run(
        _call,
        server,
        *_edit("edit_study_conditions", {"assignments": [assignment]}, revision="4"),
    )
    recovered = anyio.run(_call, server, "get_operation", {"operation_id": "draft-0002"})

    assert _refusal(lost)["code"] == "response_lost"
    body = recovered.structured_content
    assert (body["status"], body["operation"], body["recovered"], body["replayed"]) == (
        "committed",
        "experiment.conditions.edit",
        True,
        True,
    )
    assert body["record_revision"] == "5"
    first, again = recorder.requests
    for request in (first, again):
        assert request.url.path == f"/api/experiments/{STUDY_ID}/conditions"
        assert request.headers["If-Match"] == f'"experiment:{STUDY_ID}:4"'
        assert request.headers[IDEMPOTENCY_KEY_HEADER] == "draft-0002"
    assert first.content == again.content
    assert json.loads(first.content) == {"assignments": [assignment]}


def test_a_stale_revision_is_refused_with_its_repair_and_the_key_is_released():
    stale = {
        "detail": {
            "code": "precondition_failed",
            "current_record_revision": "3",
            "etag": f'"experiment:{STUDY_ID}:3"',
        }
    }
    api, recorder, settings = _api(httpx.Response(412, json=stale), _receipt("4"))
    server = build_server(api, settings)
    batch = {
        "responses": [{"id": str(uuid4()), "label": "Final titer"}],
        "change_reason": "correction",
    }

    refused = _refusal(anyio.run(_call, server, *_edit("edit_study_responses", batch)))
    retried = anyio.run(_call, server, *_edit("edit_study_responses", batch, revision="3"))

    assert (refused["code"], refused["status"]) == ("precondition_failed", 412)
    assert refused["detail"]["current_record_revision"] == "3"
    assert "find_study_design" in refused["repair"]
    assert retried.structured_content["record_revision"] == "4"
    assert [request.headers["If-Match"] for request in recorder.requests] == [
        f'"experiment:{STUDY_ID}:1"',
        f'"experiment:{STUDY_ID}:3"',
    ]


def test_find_study_design_reads_one_page_of_one_part():
    factor_page = {"items": [], "total": 21, "limit": 10, "offset": 20}
    condition_page = {"items": [], "total": 0, "limit": 50, "offset": 0}
    api, recorder, settings = _api(
        httpx.Response(200, json=factor_page), httpx.Response(200, json=condition_page)
    )
    server = build_server(api, settings)

    factors = anyio.run(
        _call,
        server,
        "find_study_design",
        {
            "search": {
                "experiment_id": str(STUDY_ID),
                "part": "factors",
                "include_retired": True,
                "limit": 10,
                "offset": 20,
            }
        },
    )
    conditions = anyio.run(
        _call,
        server,
        "find_study_design",
        {"search": {"experiment_id": str(STUDY_ID), "part": "conditions"}},
    )
    retired_conditions = anyio.run(
        _call,
        server,
        "find_study_design",
        {"search": {"experiment_id": str(STUDY_ID), "part": "conditions", "include_retired": True}},
    )

    assert factors.structured_content == {"items": [], "total": 21, "limit": 10, "offset": 20}
    assert conditions.structured_content == {"items": [], "total": 0, "limit": 50, "offset": 0}
    assert retired_conditions.is_error
    assert "include_retired" in retired_conditions.content[0].text
    first, second = recorder.requests
    assert first.url.path == f"/api/experiments/{STUDY_ID}/factors"
    assert dict(first.url.params) == {"limit": "10", "offset": "20", "include_retired": "true"}
    assert second.url.path == f"/api/experiments/{STUDY_ID}/conditions"
    assert dict(second.url.params) == {"limit": "50", "offset": "0"}


def test_a_study_input_outside_the_closed_schema_sends_nothing():
    api, recorder, settings = _api()
    server = build_server(api, settings)
    factor = {"name": "pH", "kind": "numeric", "position": 1, "dimensionless": True}

    refusals = [
        anyio.run(
            _call,
            server,
            "create_draft_study",
            {
                "study": {"name": "Feed study", "experiment_type": "optimization", "status": "x"},
                "draft_key": "draft-0001",
            },
        ),
        anyio.run(
            _call, server, *_edit("edit_study_factors", {"factors": [factor]}, revision="01")
        ),
        anyio.run(
            _call,
            server,
            *_edit("edit_study_factors", {"factors": [{**factor, "status": "active"}]}),
        ),
        anyio.run(
            _call,
            server,
            *_edit("edit_study_design_units", {"units": [{"id": str(UNIT_ID), "retire": False}]}),
        ),
    ]

    assert [result.is_error for result in refusals] == [True, True, True, True]
    assert recorder.requests == []
