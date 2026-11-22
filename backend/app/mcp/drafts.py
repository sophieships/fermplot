"""The draft tools: commands sent under the caller's key and recovered by replaying it.

Each create tool records its command in the process journal before sending it, with the
caller's ``draft_key`` as the API ``Idempotency-Key``. ``get_operation`` dispatches on the
operation the journal recorded and repeats the identical command, so the API replays its
retained receipt and one key yields one artifact or one board.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import Field

from app.mcp.client import ApiRefusal, ApiResponse, ApiUnreachable, FermplotApi
from app.mcp.journal import CommandJournal, DraftCommand, DraftKeyReused, DraftOperation
from app.mcp.refusals import (
    CREDENTIAL_UNUSABLE,
    adapter_refusal,
    failure_payload,
    outcome_unsettled,
    refusal_payload,
    tool_error,
)
from app.mcp.schemas import (
    BINDINGS_DESCRIPTION,
    SPEC_DESCRIPTION,
    TEMPLATE_KEY_DESCRIPTION,
    ArtifactSpec,
    BoardCreate,
    DraftKey,
    TemplateBindings,
    TemplateKey,
)
from app.mcp.settings import AdapterSettings, CredentialUnusable

DRAFT_TOOLS: dict[DraftOperation, str] = {
    "templates.instantiate": "create_draft_evidence",
    "artifacts.create": "create_draft_artifact",
    "boards.create": "create_draft_board",
}
DRAFT_KEY_DESCRIPTION = (
    "Idempotency key for this draft, 8-128 characters of A-Z a-z 0-9 . _ ~ : -; use a fresh "
    "UUID. Repeating it with the same arguments returns the same draft."
)
DRAFT_KEY_SCOPE = (
    "Use a fresh UUID: keys are scoped to the human who minted the credential, not to this "
    "process, so two agents acting for the same human must never share a key prefix."
)
RECOVERY_REPAIR = (
    "Call get_operation with this operation_id: the same command is repeated under the same "
    "draft_key and the API replays its retained receipt instead of committing it twice."
)
DRAFT_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)


def _restart_repair(operation: DraftOperation) -> str:
    return (
        "Whether this draft committed is unknown, and this adapter process holds no usable "
        "credential to ask: restart it with a new credential from the same human and repeat "
        f"{DRAFT_TOOLS[operation]} with this draft_key and the same arguments; the API "
        "replays its receipt if the draft committed."
    )


def _send(api: FermplotApi, entry: DraftCommand) -> ApiResponse:
    arguments = entry.arguments
    if entry.operation == "templates.instantiate":
        return api.instantiate_template(
            arguments["template_key"], arguments["bindings"], idempotency_key=entry.key
        )
    if entry.operation == "artifacts.create":
        return api.create_artifact(arguments["spec"], idempotency_key=entry.key)
    return api.create_board(arguments["board"], idempotency_key=entry.key)


def register_draft_tools(
    server: MCPServer, api: FermplotApi, settings: AdapterSettings, journal: CommandJournal
) -> None:
    """Add the three create tools and get_operation to the server, in that order."""

    def _read(
        read: Callable[[UUID], ApiResponse], identity: UUID
    ) -> tuple[Any, dict[str, Any] | None]:
        try:
            return read(identity).body, None
        except (ApiRefusal, ApiUnreachable, CredentialUnusable) as exc:
            return None, failure_payload(exc)

    def _result(entry: DraftCommand, receipt: dict[str, Any], *, recovered: bool) -> dict[str, Any]:
        """Return the committed draft; the read of what it created is best effort."""
        created = UUID(receipt["result"]["id"])
        result = {
            "status": "committed",
            "operation": entry.operation,
            "operation_id": entry.key,
            "recovered": recovered,
            "replayed": entry.replayed,
            "attempts": entry.attempts,
            "receipt": receipt,
        }
        if entry.operation == "artifacts.create":
            artifact, refusal = _read(api.artifact, created)
            head = artifact["artifact"]["head_materialization_id"] if artifact else None
            return {
                **result,
                "artifact_id": str(created),
                "head_materialization_id": head,
                "artifact": artifact,
                "artifact_refusal": refusal,
            }
        board, refusal = _read(api.board, created)
        return {
            **result,
            "board_id": str(created),
            "human_link": settings.board_link(created),
            "board": board,
            "board_refusal": refusal,
        }

    def _submit(entry: DraftCommand, *, recovered: bool) -> dict[str, Any]:
        try:
            response = _send(api, entry)
        except ApiRefusal as exc:
            payload = refusal_payload(exc)
            if outcome_unsettled(exc):
                if exc.status_code == 401:
                    payload["repair"] = _restart_repair(entry.operation)
                payload.setdefault("repair", RECOVERY_REPAIR)
                raise tool_error({**payload, "operation_id": entry.key}) from None
            journal.refuse(entry.key, payload)
            raise tool_error(payload) from None
        except ApiUnreachable as exc:
            raise adapter_refusal(
                "response_lost", operation_id=entry.key, detail=str(exc), repair=RECOVERY_REPAIR
            ) from None
        except CredentialUnusable:
            if entry.attempts == 1:
                journal.refuse(entry.key, dict(CREDENTIAL_UNUSABLE))
                raise tool_error(dict(CREDENTIAL_UNUSABLE)) from None
            raise tool_error(
                {
                    **CREDENTIAL_UNUSABLE,
                    "operation_id": entry.key,
                    "repair": _restart_repair(entry.operation),
                }
            ) from None
        journal.commit(entry.key, response.body, replayed=response.replayed)
        return _result(entry, response.body, recovered=recovered)

    def _draft(key: str, operation: DraftOperation, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            entry = journal.open(key, operation, arguments)
        except DraftKeyReused:
            raise adapter_refusal(
                "draft_key_reused",
                operation_id=key,
                repair="This draft_key already names a different draft in this session; "
                "choose a new draft_key or call get_operation to read the first one.",
            ) from None
        if entry.receipt is not None:
            return _result(entry, entry.receipt, recovered=False)
        return _submit(entry, recovered=False)

    def create_draft_evidence(
        template_key: Annotated[TemplateKey, Field(description=TEMPLATE_KEY_DESCRIPTION)],
        bindings: Annotated[TemplateBindings, Field(description=BINDINGS_DESCRIPTION)],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        arguments = {
            "template_key": template_key,
            "bindings": bindings.model_dump(mode="json", exclude_none=True),
        }
        return _draft(draft_key, "templates.instantiate", arguments)

    def create_draft_artifact(
        spec: Annotated[ArtifactSpec, Field(description=SPEC_DESCRIPTION)],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return _draft(draft_key, "artifacts.create", {"spec": spec.model_dump(mode="json")})

    def create_draft_board(
        board: Annotated[
            BoardCreate,
            Field(description="Title, mode and the ordered items; position is list order."),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return _draft(draft_key, "boards.create", {"board": board.model_dump(mode="json")})

    def get_operation(
        operation_id: Annotated[
            DraftKey,
            Field(description="The draft_key of a create call this adapter process issued."),
        ],
    ) -> dict[str, Any]:
        entry = journal.get(operation_id)
        if entry is None:
            raise adapter_refusal(
                "unknown_operation",
                operation_id=operation_id,
                repair="This adapter process did not issue that draft; repeat the create "
                "call with the same draft_key and arguments and the API replays its receipt "
                "instead of committing it twice.",
            )
        if entry.receipt is not None:
            return _result(entry, entry.receipt, recovered=False)
        if entry.status == "refused":
            return {
                "status": "refused",
                "operation": entry.operation,
                "operation_id": entry.key,
                "attempts": entry.attempts,
                "refusal": entry.refusal,
            }
        entry.attempts += 1
        return _submit(entry, recovered=True)

    server.add_tool(
        create_draft_evidence,
        name="create_draft_evidence",
        title="Create a draft board from a template",
        description=(
            "Instantiate a starter template as one draft board with its artifacts and "
            "narrative, all or nothing, under your draft_key. " + DRAFT_KEY_SCOPE + " The "
            "board and every item are attributed to that human, with credential kind "
            "`delegated`. Repeating the same draft_key and bindings returns the same board; a "
            "different body under a used key is refused. Returns the receipt, board_id and the "
            "human link where the scientist reviews and publishes it, then reads the board "
            "with its attribution as best effort: a refused read (for example without "
            "artifacts:read) is reported beside them as board_refusal, never instead of them. "
            "No tool publishes."
        ),
        annotations=DRAFT_ANNOTATIONS,
    )
    server.add_tool(
        create_draft_artifact,
        name="create_draft_artifact",
        title="Create a draft artifact",
        description=(
            "Create one draft artifact and its first materialization, prepared inline, all or "
            "nothing, under your draft_key; preview the same spec with preview_artifact first. "
            + DRAFT_KEY_SCOPE
            + " The artifact is attributed to that human, with credential kind `delegated`. "
            "Repeating the same draft_key and spec returns the same artifact; a different spec "
            "under a used key is refused. Returns the receipt and artifact_id, then reads the "
            "artifact as best effort: head_materialization_id is what a markdown:v1 citation "
            "node and a board citation name. A refused read is reported as artifact_refusal. "
            "No tool publishes."
        ),
        annotations=DRAFT_ANNOTATIONS,
    )
    server.add_tool(
        create_draft_board,
        name="create_draft_board",
        title="Create a draft board",
        description=(
            "Create one draft board, grid or document, with its ordered items, layout and "
            "narrative citations, all or nothing, under your draft_key. " + DRAFT_KEY_SCOPE + " "
            "Every item places an artifact that already has rendered evidence. A markdown:v1 "
            "item lists one citation per materialization its narrative cites, no more and no "
            "fewer, each naming the item_key of the item on this board that shows that "
            "artifact. Boards are not edited through this adapter: revise by drafting a new "
            "board. Returns the receipt, board_id and the human link where the scientist "
            "reviews and publishes it, then reads the board as best effort, as "
            "create_draft_evidence does. No tool publishes."
        ),
        annotations=DRAFT_ANNOTATIONS,
    )
    server.add_tool(
        get_operation,
        name="get_operation",
        title="Recover a draft operation",
        description=(
            "Read the outcome of a create_draft_evidence, create_draft_artifact or "
            "create_draft_board call this adapter process issued, by its draft_key. A "
            "committed draft is answered from the receipt kept in memory and what it created "
            "is re-read; a lost or unsettled response replays the retained receipt: the same "
            "command is repeated with the same key and the API answers with its receipt "
            "instead of committing it twice. After a restart the key is unknown_operation; "
            "repeat the create call with the same key and arguments."
        ),
        annotations=DRAFT_ANNOTATIONS,
    )
