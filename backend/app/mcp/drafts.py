"""The draft tools: commands sent under the caller's key and recovered by replaying it.

Each draft operation is one ``DraftKind``: its tool, the routes it calls, how it is sent
and what its committed result reports. A draft tool records its command in the process
journal before sending it, with the caller's ``draft_key`` as the API ``Idempotency-Key``.
``get_operation`` repeats the identical command through the kind the journal recorded, so
the API replays its retained receipt and one key yields one write.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import Field

from app.mcp.client import (
    ARTIFACT,
    ARTIFACT_CREATE,
    BOARD,
    BOARD_CREATE,
    TEMPLATE_INSTANTIATE,
    ApiRefusal,
    ApiResponse,
    ApiUnreachable,
    FermplotApi,
    Route,
)
from app.mcp.journal import CommandJournal, DraftCommand, DraftKeyReused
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
    DraftKey,
    TemplateKey,
)
from app.mcp.settings import AdapterSettings, CredentialUnusable
from app.schemas.artifact_templates import TemplateBindings
from app.schemas.artifacts import ArtifactSpec
from app.schemas.boards import BoardCreate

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


@dataclass(frozen=True)
class DraftKind:
    """One draft operation: its tool, its routes, how it is sent and what it reports."""

    operation: str
    tool: str
    routes: tuple[Route, ...]
    send: Callable[[FermplotApi, DraftCommand], ApiResponse]
    created: Callable[[FermplotApi, AdapterSettings, dict[str, Any]], dict[str, Any]]


def best_effort(
    read: Callable[[UUID], ApiResponse], identity: UUID
) -> tuple[Any, dict[str, Any] | None]:
    """Read what a committed draft created, returning the refusal beside it instead."""
    try:
        return read(identity).body, None
    except (ApiRefusal, ApiUnreachable, CredentialUnusable) as exc:
        return None, failure_payload(exc)


def _artifact(
    api: FermplotApi, settings: AdapterSettings, receipt: dict[str, Any]
) -> dict[str, Any]:
    created = UUID(receipt["result"]["id"])
    artifact, refusal = best_effort(api.artifact, created)
    head = artifact["artifact"]["head_materialization_id"] if artifact else None
    return {
        "artifact_id": str(created),
        "head_materialization_id": head,
        "artifact": artifact,
        "artifact_refusal": refusal,
    }


def _board(api: FermplotApi, settings: AdapterSettings, receipt: dict[str, Any]) -> dict[str, Any]:
    created = UUID(receipt["result"]["id"])
    board, refusal = best_effort(api.board, created)
    return {
        "board_id": str(created),
        "human_link": settings.board_link(created),
        "board": board,
        "board_refusal": refusal,
    }


TEMPLATE_DRAFT = DraftKind(
    "templates.instantiate",
    "create_draft_evidence",
    (TEMPLATE_INSTANTIATE, BOARD),
    lambda api, entry: api.instantiate_template(
        entry.arguments["template_key"], entry.arguments["bindings"], idempotency_key=entry.key
    ),
    _board,
)
ARTIFACT_DRAFT = DraftKind(
    "artifacts.create",
    "create_draft_artifact",
    (ARTIFACT_CREATE, ARTIFACT),
    lambda api, entry: api.create_artifact(entry.arguments["spec"], idempotency_key=entry.key),
    _artifact,
)
BOARD_DRAFT = DraftKind(
    "boards.create",
    "create_draft_board",
    (BOARD_CREATE, BOARD),
    lambda api, entry: api.create_board(entry.arguments["board"], idempotency_key=entry.key),
    _board,
)
DRAFT_KINDS = (TEMPLATE_DRAFT, ARTIFACT_DRAFT, BOARD_DRAFT)


class Drafts:
    """The journaled draft commands of one adapter process, dispatched by operation."""

    def __init__(
        self,
        api: FermplotApi,
        settings: AdapterSettings,
        journal: CommandJournal,
        kinds: Sequence[DraftKind],
    ) -> None:
        self._api = api
        self._settings = settings
        self._journal = journal
        self._kinds = {kind.operation: kind for kind in kinds}

    def _restart_repair(self, entry: DraftCommand) -> str:
        return (
            "Whether this draft committed is unknown, and this adapter process holds no usable "
            "credential to ask: restart it with a new credential from the same human and "
            f"repeat {self._kinds[entry.operation].tool} with this draft_key and the same "
            "arguments; the API replays its receipt if the draft committed."
        )

    def _result(
        self, entry: DraftCommand, receipt: dict[str, Any], *, recovered: bool, replayed: bool
    ) -> dict[str, Any]:
        """Return the committed draft; the read of what it created is best effort."""
        return {
            "status": "committed",
            "operation": entry.operation,
            "operation_id": entry.key,
            "recovered": recovered,
            "replayed": replayed,
            "attempts": entry.attempts,
            "receipt": receipt,
            **self._kinds[entry.operation].created(self._api, self._settings, receipt),
        }

    def _submit(self, entry: DraftCommand, *, recovered: bool) -> dict[str, Any]:
        """Send the command and settle the entry only on an answer that settles it.

        A refusal proves the command did not commit only on its first attempt. Once an
        attempt ended without an answer, a later refusal may come from a gate the API
        checks before it looks up the receipt (admission, live authority), so the entry
        stays open and the same command can be repeated.
        """
        try:
            response = self._kinds[entry.operation].send(self._api, entry)
        except ApiRefusal as exc:
            payload = refusal_payload(exc)
            if entry.attempts == 1 and not outcome_unsettled(exc):
                self._journal.refuse(entry, payload)
                raise tool_error(payload) from None
            if exc.status_code == 401:
                payload["repair"] = self._restart_repair(entry)
            elif outcome_unsettled(exc) or "repair" not in payload:
                payload["repair"] = RECOVERY_REPAIR
            raise tool_error({**payload, "operation_id": entry.key}) from None
        except ApiUnreachable as exc:
            raise adapter_refusal(
                "response_lost", operation_id=entry.key, detail=str(exc), repair=RECOVERY_REPAIR
            ) from None
        except CredentialUnusable:
            if entry.attempts == 1:
                self._journal.refuse(entry, dict(CREDENTIAL_UNUSABLE))
                raise tool_error(dict(CREDENTIAL_UNUSABLE)) from None
            raise tool_error(
                {
                    **CREDENTIAL_UNUSABLE,
                    "operation_id": entry.key,
                    "repair": self._restart_repair(entry),
                }
            ) from None
        self._journal.commit(entry, response.body, replayed=response.replayed)
        return self._result(entry, response.body, recovered=recovered, replayed=response.replayed)

    def draft(self, key: str, kind: DraftKind, arguments: dict[str, Any]) -> dict[str, Any]:
        """Send a draft command under the caller's key, or answer from its kept receipt.

        Raises:
            ToolError: The key names another command, or the API refused or did not answer.
        """
        try:
            entry = self._journal.open(key, kind.operation, arguments)
        except DraftKeyReused:
            raise adapter_refusal(
                "draft_key_reused",
                operation_id=key,
                repair="This draft_key already names a different draft in this session; "
                "choose a new draft_key or call get_operation to read the first one.",
            ) from None
        if entry.receipt is not None:
            return self._result(entry, entry.receipt, recovered=False, replayed=entry.replayed)
        return self._submit(entry, recovered=False)

    def recover(self, key: str) -> dict[str, Any]:
        """Return a draft's kept outcome, or repeat its identical command to settle it.

        Raises:
            ToolError: This process did not issue the key, or the repeat was refused or lost.
        """
        entry = self._journal.get(key)
        if entry is None:
            raise adapter_refusal(
                "unknown_operation",
                operation_id=key,
                repair="This adapter process did not issue that draft; repeat the create "
                "call with the same draft_key and arguments and the API replays its receipt "
                "instead of committing it twice.",
            )
        if entry.receipt is not None:
            return self._result(entry, entry.receipt, recovered=False, replayed=entry.replayed)
        if entry.status == "refused":
            return {
                "status": "refused",
                "operation": entry.operation,
                "operation_id": entry.key,
                "attempts": entry.attempts,
                "refusal": entry.refusal,
            }
        entry.attempts += 1
        return self._submit(entry, recovered=True)


def register_draft_tools(server: MCPServer, drafts: Drafts) -> None:
    """Add the three artifact and board create tools to the server, in that order."""

    def create_draft_evidence(
        template_key: Annotated[TemplateKey, Field(description=TEMPLATE_KEY_DESCRIPTION)],
        bindings: Annotated[TemplateBindings, Field(description=BINDINGS_DESCRIPTION)],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        arguments = {
            "template_key": template_key,
            "bindings": bindings.model_dump(mode="json", exclude_none=True),
        }
        return drafts.draft(draft_key, TEMPLATE_DRAFT, arguments)

    def create_draft_artifact(
        spec: Annotated[ArtifactSpec, Field(description=SPEC_DESCRIPTION)],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return drafts.draft(draft_key, ARTIFACT_DRAFT, {"spec": spec.model_dump(mode="json")})

    def create_draft_board(
        board: Annotated[
            BoardCreate,
            Field(description="Title and the ordered items; position is list order."),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return drafts.draft(draft_key, BOARD_DRAFT, {"board": board.model_dump(mode="json")})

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


def register_recovery(server: MCPServer, drafts: Drafts) -> None:
    """Add get_operation, which recovers every draft operation the journal records."""

    def get_operation(
        operation_id: Annotated[
            DraftKey,
            Field(description="The draft_key of a draft call this adapter process issued."),
        ],
    ) -> dict[str, Any]:
        return drafts.recover(operation_id)

    server.add_tool(
        get_operation,
        name="get_operation",
        title="Recover a draft operation",
        description=(
            "Read the outcome of a create_draft_* or edit_study_* call this adapter process "
            "issued, by its draft_key. A committed draft is answered from the receipt kept in "
            "memory and what it created is re-read; a lost or unsettled response replays the "
            "retained receipt: the same command is repeated with the same key and the API "
            "answers with its receipt instead of committing it twice. A study edit that never "
            "reached the API is applied by that repeat, including any retirement it names. "
            "After a restart the key is unknown_operation; repeat the draft call with the same "
            "key and arguments."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )
