"""How a refusal reaches the agent: a JSON ``{code, status, detail, repair}`` tool error.

``code`` and ``detail`` are the API's own safe diagnostic shape; ``repair`` is a fixed
sentence keyed by the code, never derived from response content.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from app.mcp.client import ApiRefusal, ApiUnreachable
from app.mcp.settings import CredentialUnusable

REPAIR_HINTS: dict[str, str] = {
    "invalid_token": "The credential is unknown, expired or revoked; ask the human for a new one.",
    "ambiguous_credentials": "Two different credentials were presented; the adapter sends one.",
    "delegated_route_denied": "This operation is never open to a delegated credential.",
    "delegated_scope_denied": "The credential lacks a scope this operation needs; the human "
    "mints a credential with it.",
    "delegated_resource_denied": "The credential is fixed to explicit runs; study-wide "
    "discovery, study templates, study drafting and artifacts are not available to it.",
    "delegated_study_not_planned": "The study has left planned, so this credential can no "
    "longer edit it; the human edits it in the app.",
    "delegated_study_owner_fixed": "A drafted study is always owned by the human who minted "
    "the credential; omit owner_membership_id.",
    "workspace_context_required": "The configured workspace is not this bearer's only "
    "membership; check FERMPLOT_WORKSPACE_ID.",
    "not_found": "The object is absent or not visible to this credential.",
    "capability_unavailable": "The named capability is off on this server; drafts cannot be "
    "created until an operator enables it.",
    "scientific_query_refused": "Narrow the selection: fewer runs, metrics or points, as the "
    "refusals list.",
    "template_binding_incomplete": "Bind every required slot named in `slots`; list_templates "
    "shows each template's slots.",
    "template_slot_unknown": "Remove the slots named in `slots`; this template does not "
    "declare them.",
    "template_slot_too_small": "Bind at least `allowed` values to the named slot.",
    "template_slot_too_large": "Bind at most `allowed` values to the named slot.",
    "template_binding_invalid": "The bound values make no valid definition for the named item: "
    "a bound identity is the wrong kind, or the title is too long once the item's own suffix "
    "is added.",
    "template_budget_exceeded": "The whole template exceeds one interactive allowance; choose "
    "fewer runs or a narrower template.",
    "invalid_artifact_request": "The spec breaks a rule checked across fields: a repeated id, "
    "start_hours after end_hours, a KPI with matrix controls, a role-scoped KPI naming a "
    "count. Fix it and preview_artifact again.",
    "artifact_effects_results_not_current": "The response's results must be current before "
    "saving Effects.",
    "artifact_response_not_selected": "The KPI's response_id is not among the responses its "
    "query selects; add it to query.response_ids or omit response_ids.",
    "artifact_kpi_block_not_present": "block_label names no block the study declares; omit "
    "it for all blocks.",
    "artifact_kpi_range_unavailable": "This response has no range accounting; "
    "choose a descriptive statistic.",
    "artifact_source_unverified": "A selected series reads a source with no retained digest; "
    "leave that run out.",
    "artifact_narrative_too_large": "The narrative exceeds 16 KiB; shorten it.",
    "artifact_payload_too_large": "The evidence exceeds the payload ceiling; choose fewer "
    "runs, metrics or points.",
    "compare_capture_inputs_changed": "A run, the study design or the catalog changed after "
    "the comparison was reviewed; review it in Compare again and save the new one.",
    "artifact_too_many_inputs": "The comparison reads more acquisitions and sources than one "
    "artifact can pin; choose fewer runs or metrics.",
    "artifact_comparison_panel_unavailable": "display.panel_ids names a panel the comparison "
    "did not compute; use panel_id values from its treatment_grids.",
    "artifact_archived": "An archived artifact cannot be newly placed; place an active one.",
    "invalid_board_request": "The board breaks a rule checked across fields: a repeated "
    "item_key, a pinned item without exactly one pinned_materialization_id (or a current "
    "item with one), or one evidence_item_key cited twice by an item.",
    "board_item_evidence_missing": "An item's artifact has no rendered evidence; place only "
    "artifacts whose head_materialization_id is set.",
    "board_citations_not_narrative": "Only a markdown:v1 item carries citations.",
    "board_citation_evidence_unknown": "A citation's evidence_item_key names no item on this "
    "board.",
    "board_citation_not_evidence": "A citation names a narrative item; cite the chart, table "
    "or KPI item that shows the evidence.",
    "board_citation_evidence_mismatch": "A citation's materialization_id belongs to another "
    "artifact than the item its evidence_item_key names.",
    "board_citation_label_mismatch": "Two items show the cited artifact; use the "
    "evidence_item_key the narrative's citation label names.",
    "board_citation_mismatch": "A narrative item's citations must name exactly the "
    "materializations its narrative cites, each under the key of the item showing that "
    "artifact.",
    "precondition_failed": "The study changed after record_revision; read it again with "
    "find_experiments and find_study_design, then repeat the edit under a new draft_key at "
    "the record_revision now current.",
    "design_validation_failed": "Each entry in `errors` names an item by `pointer` and the "
    "rule it breaks by `code`; fix those items and repeat the batch under a new draft_key.",
    "response_validation_failed": "Each entry in `errors` names a response by `pointer` and "
    "the rule it breaks by `code`; fix those responses and repeat under a new draft_key.",
    "experiment_capacity_exceeded": "The study would hold more than `limit` of these items; "
    "retire some or add fewer.",
    "command_body_too_large": "The batch exceeds the command size limit; split it into "
    "smaller batches, each under its own draft_key.",
    "idempotency_key_mismatch": "This draft_key was already used with different arguments; "
    "choose a new draft_key.",
    "command_busy": "The same command is executing; call get_operation shortly.",
    "inputs_changed": "The data changed while the draft was prepared; preview again and retry "
    "with the same draft_key.",
}
CREDENTIAL_UNUSABLE = {
    "code": "credential_unusable",
    "repair": "The API answered 401 invalid_token once, so this adapter process discarded the "
    "credential and sends nothing further; ask the human for a new credential and restart it.",
}

ApiFailure = ApiRefusal | ApiUnreachable | CredentialUnusable


def tool_error(payload: dict[str, Any]) -> ToolError:
    """Return the error result whose text is the payload as sorted JSON."""
    return ToolError(json.dumps(payload, sort_keys=True))


def refusal_payload(exc: ApiRefusal) -> dict[str, Any]:
    """Return the API's code and detail with the fixed repair sentence for that code."""
    payload = {"code": exc.code or f"http_{exc.status_code}", "status": exc.status_code}
    if exc.detail is not None:
        payload["detail"] = exc.detail
    hint = REPAIR_HINTS.get(payload["code"])
    if hint is not None:
        payload["repair"] = hint
    return payload


def failure_payload(exc: ApiFailure) -> dict[str, Any]:
    """Return the payload for a refusal, an unreachable API or a discarded credential."""
    if isinstance(exc, ApiRefusal):
        return refusal_payload(exc)
    if isinstance(exc, ApiUnreachable):
        return {"code": "api_unreachable", "detail": str(exc)}
    return dict(CREDENTIAL_UNUSABLE)


def adapter_refusal(code: str, **detail: Any) -> ToolError:
    """Return a refusal the adapter raises itself, before or instead of a request."""
    return tool_error({"code": code, **detail})


def outcome_unsettled(exc: ApiRefusal) -> bool:
    """Return whether the refusal leaves it unknown if the command committed.

    ``command_busy`` means the same command was still executing when the API's lock wait
    ended, a 5xx may follow a commit whose acknowledgement was lost or come from a
    gateway that knows nothing about the command, and a 401 may be the API withholding
    the receipt of a command that committed while its credential was revoked; the only
    safe next step is to repeat the identical command under its key.
    """
    return exc.status_code == 401 or exc.status_code >= 500 or exc.code == "command_busy"


@contextmanager
def forwarding() -> Generator[None]:
    """Turn a refusal, an unreachable API or a discarded credential into the tool's error.

    Raises:
        ToolError: The API refused, no response arrived, or the credential is unusable.
    """
    try:
        yield
    except (ApiRefusal, ApiUnreachable, CredentialUnusable) as exc:
        raise tool_error(failure_payload(exc)) from None
