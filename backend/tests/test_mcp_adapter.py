"""MCP tool schemas, declared routes and committed guide contracts."""

from __future__ import annotations

import json
import re
from uuid import uuid4

import anyio
import httpx2 as httpx
import pytest
from mcp.client._memory import InMemoryTransport
from mcp.client.session import ClientSession

from app.kernel.wire import RECEIPT_ID_HEADER
from app.mcp import ADAPTER_NAME, ADAPTER_VERSION
from app.mcp.guide import GUIDE_FILE, TOOLS_FILE, render_guide, render_manifest, tool_manifest
from app.mcp.schemas import TEMPLATE_KEY_MAX, TEMPLATE_KEY_PATTERN
from app.mcp.tools import SDK_PROTOCOL_VERSION, SDK_VERSION, TOOL_NAMES, TOOL_ROUTES, build_server
from app.services.starter_templates import TEMPLATES
from tests.mcp_adapter_fixtures import (
    ARTIFACT,
    ARTIFACT_ID,
    ARTIFACT_RECEIPT,
    BACKEND,
    BINDINGS,
    BOARD,
    BOARD_ID,
    BOARD_RECEIPT,
    COMPARISON,
    GRID,
    MATERIALIZATION_ID,
    NARRATIVE,
    RECEIPT,
    STUDY_ID,
    STUDY_RECEIPT,
    WORKSPACE,
    _api,
    _call,
    _refusal,
)

FIXTURES = BACKEND.parent / "docs" / "contracts" / "mcp"


# Each would steer the request path, query or fragment if the key were an open string;
# httpx normalises dot segments and splits on ``?`` and ``#`` before sending.
HOSTILE_TEMPLATE_KEYS = (
    "../../api/boards#",
    "../../api/artifacts",
    "run-comparison:v1/../../boards#",
    "run-comparison:v1?x=1",
    "run-comparison:v1#frag",
    "run-comparison%2Fv1",
    "run-comparison%3Av1",
    "run-comparison:v1/",
    "RUN-COMPARISON:V1",
    "run-comparison:v01",
    "run-comparison",
    "a" * 70 + ":v1",
    "",
)


def test_the_server_exposes_exactly_its_tools_and_refuses_any_other():
    api, _, settings = _api()
    server = build_server(api, settings)

    async def scenario():
        async with InMemoryTransport(server) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools = (await session.list_tools()).tools
                refused = [
                    await session.call_tool(name, {})
                    for name in ("publish_board", "export_report", "create_api_token", "http")
                ]
                return init, tools, refused

    init, tools, refused = anyio.run(scenario)

    assert (init.server_info.name, init.server_info.version) == (ADAPTER_NAME, ADAPTER_VERSION)
    assert [tool.name for tool in tools] == list(TOOL_NAMES)
    assert set(TOOL_NAMES) == {
        "get_capabilities",
        "find_experiments",
        "find_study_design",
        "find_runs",
        "list_templates",
        "query_science",
        "preview_evidence",
        "find_artifacts",
        "preview_artifact",
        "get_compare_link",
        "create_draft_evidence",
        "create_draft_artifact",
        "create_draft_board",
        "create_draft_study",
        "edit_study_factors",
        "edit_study_design_units",
        "edit_study_conditions",
        "edit_study_responses",
        "get_operation",
    }
    creating = {
        "create_draft_evidence",
        "create_draft_artifact",
        "create_draft_board",
        "create_draft_study",
    }
    retiring = {
        "edit_study_factors",
        "edit_study_design_units",
        "edit_study_conditions",
        "edit_study_responses",
        "get_operation",
    }
    for tool in tools:
        assert tool.annotations.open_world_hint is False
        assert tool.annotations.read_only_hint is (tool.name not in creating | retiring)
        assert (tool.annotations.destructive_hint is True) is (tool.name in retiring), tool.name
        if tool.name in creating | retiring:
            assert tool.annotations.idempotent_hint is True, tool.name
        assert tool.input_schema["additionalProperties"] is False, tool.name
    for result in refused:
        assert result.is_error
        assert "Unknown tool" in result.content[0].text


def test_every_tool_emits_exactly_the_requests_its_route_table_declares():
    ok = httpx.Response(200, json={})

    def receipt(body):
        return httpx.Response(201, json=body, headers={RECEIPT_ID_HEADER: str(uuid4())})

    board = httpx.Response(200, json=BOARD)
    artifact = httpx.Response(200, json=ARTIFACT)
    lost = httpx.ReadTimeout("no response")
    study_parts = ("factors", "design-units", "conditions", "responses")
    study_edits = {
        "edit_study_factors": {"factors": [{"id": str(uuid4()), "name": "pH"}]},
        "edit_study_design_units": {"units": [{"position": 1, "sample_role": "control"}]},
        "edit_study_conditions": {
            "assignments": [
                {
                    "unit_id": str(uuid4()),
                    "factor_id": str(uuid4()),
                    "kind": "planned",
                    "value_numeric": "7",
                }
            ]
        },
        "edit_study_responses": {"responses": [{"id": str(uuid4()), "label": "Titer"}]},
    }
    api, recorder, settings = _api(
        ok,  # get_capabilities
        ok,  # find_experiments
        ok,  # find_runs
        ok,  # list_templates
        *(ok for _ in study_parts),  # find_study_design, each part
        ok,  # query_science, estimate_only
        ok,  # query_science
        ok,  # preview_evidence
        ok,  # find_artifacts, a page
        ok,  # find_artifacts, one artifact
        ok,  # find_artifacts, one materialization
        ok,  # preview_artifact
        lost,  # create_draft_evidence
        receipt(RECEIPT),  # get_operation replays the command ...
        board,  # ... and reads the board
        receipt(RECEIPT),  # create_draft_evidence under a second key commits ...
        board,  # ... and reads the board
        lost,  # create_draft_artifact
        receipt(ARTIFACT_RECEIPT),
        artifact,
        receipt(ARTIFACT_RECEIPT),
        artifact,
        lost,  # create_draft_board
        receipt(BOARD_RECEIPT),
        board,
        receipt(BOARD_RECEIPT),
        board,
        *(answer for _ in range(5) for answer in (lost, receipt(STUDY_RECEIPT))),
    )
    server = build_server(api, settings)
    query = {"kind": "series", "series_representation": "acquisition-v1", "run_ids": [str(uuid4())]}
    calls = [
        ("get_capabilities", {}),
        ("find_experiments", {}),
        ("find_runs", {}),
        ("list_templates", {}),
        *(
            ("find_study_design", {"search": {"experiment_id": str(STUDY_ID), "part": part}})
            for part in study_parts
        ),
        ("query_science", {"query": query, "estimate_only": True}),
        ("query_science", {"query": query}),
        ("preview_evidence", {"template_key": COMPARISON, "bindings": BINDINGS}),
        ("find_artifacts", {}),
        ("find_artifacts", {"search": {"artifact_id": str(ARTIFACT_ID)}}),
        ("find_artifacts", {"search": {"materialization_id": str(MATERIALIZATION_ID)}}),
        ("preview_artifact", {"spec": NARRATIVE}),
        ("get_compare_link", {"run_ids": [str(uuid4())]}),
        (
            "create_draft_evidence",
            {"template_key": COMPARISON, "bindings": BINDINGS, "draft_key": "draft-0001"},
        ),
        ("get_operation", {"operation_id": "draft-0001"}),
        (
            "create_draft_evidence",
            {"template_key": COMPARISON, "bindings": BINDINGS, "draft_key": "draft-0002"},
        ),
        ("create_draft_artifact", {"spec": NARRATIVE, "draft_key": "draft-0003"}),
        ("get_operation", {"operation_id": "draft-0003"}),
        ("create_draft_artifact", {"spec": NARRATIVE, "draft_key": "draft-0004"}),
        ("create_draft_board", {"board": GRID, "draft_key": "draft-0005"}),
        ("get_operation", {"operation_id": "draft-0005"}),
        ("create_draft_board", {"board": GRID, "draft_key": "draft-0006"}),
        (
            "create_draft_study",
            {"study": {"name": "S", "experiment_type": "other"}, "draft_key": "draft-0007"},
        ),
        ("get_operation", {"operation_id": "draft-0007"}),
    ]
    for index, (tool, batch) in enumerate(study_edits.items(), start=8):
        key = f"draft-{index:04d}"
        edit = {
            "experiment_id": str(STUDY_ID),
            "record_revision": "1",
            "batch": batch,
            "draft_key": key,
        }
        calls += [(tool, edit), ("get_operation", {"operation_id": key})]
    emitted: dict[str, set[tuple[str, str]]] = {name: set() for name in TOOL_NAMES}

    for name, arguments in calls:
        before = len(recorder.requests)
        anyio.run(_call, server, name, arguments)
        emitted[name] |= {(r.method, r.url.path) for r in recorder.requests[before:]}

    for name, routes in TOOL_ROUTES.items():
        identities = {
            "key": COMPARISON,
            "board_id": BOARD_ID,
            "artifact_id": ARTIFACT_ID,
            "materialization_id": MATERIALIZATION_ID,
            "experiment_id": STUDY_ID,
        }
        declared = {(route.method, route.path.format(**identities)) for route in routes}
        assert emitted[name] == declared, name
    assert all(request.url.host == "api.example.test" for request in recorder.requests)
    paged = {"/api/artifacts", *(f"/api/experiments/{STUDY_ID}/{part}" for part in study_parts)}
    assert all(
        not request.url.query
        for request in recorder.requests[4:]
        if request.method != "GET" or request.url.path not in paged
    )


def test_the_template_key_grammar_admits_every_catalogue_key():
    grammar = re.compile(TEMPLATE_KEY_PATTERN)

    def admitted(key: str) -> bool:
        return len(key) <= TEMPLATE_KEY_MAX and grammar.match(key) is not None

    assert all(admitted(template.key) for template in TEMPLATES)
    assert not any(admitted(key) for key in HOSTILE_TEMPLATE_KEYS)


def test_a_template_key_outside_the_grammar_is_refused_before_any_request():
    api, recorder, settings = _api()
    server = build_server(api, settings)

    for key in HOSTILE_TEMPLATE_KEYS:
        preview = anyio.run(
            _call, server, "preview_evidence", {"template_key": key, "bindings": BINDINGS}
        )
        draft = anyio.run(
            _call,
            server,
            "create_draft_evidence",
            {"template_key": key, "bindings": BINDINGS, "draft_key": "draft-0001"},
        )
        assert preview.is_error and draft.is_error, key
        assert "template_key" in preview.content[0].text, key
    assert recorder.requests == []


def test_query_science_forwards_the_validated_query_and_returns_the_api_body():
    result_body = {"schema_version": 1, "kind": "series", "series": []}
    api, recorder, settings = _api(httpx.Response(200, json=result_body))
    server = build_server(api, settings)
    run_id = str(uuid4())

    result = anyio.run(
        _call,
        server,
        "query_science",
        {
            "query": {
                "kind": "series",
                "series_representation": "acquisition-v1",
                "run_ids": [run_id],
            }
        },
    )

    assert result.is_error is False
    assert result.structured_content == result_body
    assert recorder.requests[0].url.path == "/api/scientific-queries"
    assert json.loads(recorder.requests[0].content) == {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": [run_id],
    }


def test_an_unknown_top_level_argument_is_refused_before_any_request_is_sent():
    api, recorder, settings = _api()
    server = build_server(api, settings)

    results = [
        anyio.run(_call, server, "find_runs", {"unexpected_field": "ignored"}),
        anyio.run(_call, server, "list_templates", {"scope": "all"}),
        anyio.run(
            _call,
            server,
            "create_draft_evidence",
            {
                "template_key": COMPARISON,
                "bindings": BINDINGS,
                "draft_key": "draft-0001",
                "publish": True,
            },
        ),
    ]

    for result in results:
        assert result.is_error
        assert "Extra inputs are not permitted" in result.content[0].text
    assert recorder.requests == []


def test_find_runs_sends_the_chosen_statuses_as_the_status_filter():
    api, recorder, settings = _api(httpx.Response(200, json={}))
    server = build_server(api, settings)

    result = anyio.run(
        _call, server, "find_runs", {"search": {"statuses": ["running", "archived"]}}
    )

    assert not result.is_error
    assert recorder.requests[0].url.params.get_list("status") == ["running", "archived"]


def test_a_run_status_the_api_never_stores_is_refused_before_any_request():
    api, recorder, settings = _api()
    server = build_server(api, settings)

    result = anyio.run(_call, server, "find_runs", {"search": {"statuses": ["failed"]}})

    assert result.is_error
    assert recorder.requests == []


@pytest.mark.parametrize(
    ("status", "expected_query"),
    [
        ("draft", "draft"),
        ("running", "running"),
        ("completed", "completed"),
        ("archived", "archived"),
    ],
)
def test_find_runs_accepts_each_known_status(status, expected_query):
    api, recorder, settings = _api(httpx.Response(200, json={}))
    server = build_server(api, settings)

    result = anyio.run(_call, server, "find_runs", {"search": {"statuses": [status]}})

    assert not result.is_error
    assert recorder.requests[0].url.params.get_list("status") == [expected_query]


def test_an_unknown_query_field_is_refused_before_any_request_is_sent():
    api, recorder, settings = _api()
    server = build_server(api, settings)

    result = anyio.run(
        _call,
        server,
        "query_science",
        {
            "query": {
                "kind": "series",
                "series_representation": "acquisition-v1",
                "run_ids": [str(uuid4())],
                "sql": "drop table runs",
            }
        },
    )

    assert result.is_error
    assert recorder.requests == []


def test_a_fixed_run_refusal_of_study_discovery_carries_no_counts():
    api, _, settings = _api(
        httpx.Response(403, json={"detail": {"code": "delegated_resource_denied"}})
    )
    server = build_server(api, settings)

    refusal = _refusal(anyio.run(_call, server, "find_experiments", {}))

    assert refusal == {
        "code": "delegated_resource_denied",
        "status": 403,
        "detail": {"code": "delegated_resource_denied"},
        "repair": (
            "The credential is fixed to explicit runs; study-wide discovery, study "
            "templates, study drafting and artifacts are not available to it."
        ),
    }


def test_a_preview_refusal_is_returned_as_repair_diagnostics():
    api, _, settings = _api(
        httpx.Response(
            422,
            json={"detail": {"code": "template_binding_incomplete", "slots": ["metric_id"]}},
        )
    )
    server = build_server(api, settings)

    refusal = _refusal(
        anyio.run(
            _call,
            server,
            "preview_evidence",
            {"template_key": "run-comparison:v1", "bindings": {"title": "T", "narrative": "N"}},
        )
    )

    assert refusal["code"] == "template_binding_incomplete"
    assert refusal["detail"]["slots"] == ["metric_id"]
    assert refusal["repair"].startswith("Bind every required slot")


def test_get_capabilities_reports_the_pinned_sdk_and_the_credential_restriction():
    capabilities = {
        "schema_version": 1,
        "workspace_id": str(WORKSPACE),
        "capabilities": {},
        "limits": {},
        "delegated": {
            "resource_mode": "runs",
            "run_count": 3,
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "expires_at": "2026-10-06T00:00:00Z",
        },
    }
    api, _, settings = _api(httpx.Response(200, json=capabilities))
    server = build_server(api, settings)

    async def scenario():
        async with InMemoryTransport(server) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                return init, await session.call_tool("get_capabilities", {})

    init, result = anyio.run(scenario)
    body = result.structured_content

    assert body["adapter"] == {
        "name": ADAPTER_NAME,
        "version": ADAPTER_VERSION,
        "sdk_version": SDK_VERSION,
        "sdk_protocol_version": SDK_PROTOCOL_VERSION,
        "protocol_version": init.protocol_version,
        "api_origin": "https://api.example.test",
        "app_origin": "https://app.example.test",
        "workspace_id": str(WORKSPACE),
        "tools": list(TOOL_NAMES),
    }
    assert (SDK_VERSION, SDK_PROTOCOL_VERSION) == ("2.2.0", "2026-07-28")
    assert init.protocol_version == "2025-11-25"
    assert body["restriction"].startswith("Fixed to 3 explicit runs")
    assert body["capabilities"] == capabilities


def test_the_committed_guide_and_tool_fixtures_are_current():
    manifest = tool_manifest()

    assert (FIXTURES / TOOLS_FILE).read_text() == render_manifest(manifest)
    assert (FIXTURES / GUIDE_FILE).read_text() == render_guide(manifest)
    assert manifest["adapter"]["sdk"] == {"package": "mcp", "version": "2.2.0"}
    assert manifest["adapter"]["sdk_protocol_version"] == "2026-07-28"
    assert [tool["name"] for tool in manifest["tools"]] == list(TOOL_NAMES)
