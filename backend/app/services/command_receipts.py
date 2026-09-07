"""Atomic scoped commands with live authority, retained receipts and bounded contention."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    assert_command_credential_current,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.models.domain import CommandReceipt, CommandReceiptExperiment
from app.schemas.auth import Principal
from app.schemas.capabilities import CapabilityName
from app.services.audit_context import AuditContext

DEFAULT_LOCK_TIMEOUT_MS = 5_000
DEFAULT_STATEMENT_TIMEOUT_MS = 15_000
_TIMEOUT_SQLSTATES = frozenset({"55P03", "57014"})


class CommandError(Exception):
    """Base class for command outcomes that map to one stable HTTP response."""


class CommandBusyError(CommandError):
    """The command hit its lock or statement timeout and was rolled back."""


class IdempotencyKeyMismatchError(CommandError):
    """The scoped key was already committed for a different request."""


class PreconditionRequiredError(CommandError):
    """A versioned edit arrived without ``If-Match``."""


class PreconditionFailedError(CommandError):
    """``If-Match`` did not name the current record revision."""

    def __init__(self, *, current_record_revision: int, etag: str) -> None:
        super().__init__("stale precondition")
        self.current_record_revision = current_record_revision
        self.etag = etag


def _timeout_ms(variable: str, default: int) -> int:
    value = os.getenv(variable)
    if value is None or value == "":
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RuntimeError(f"{variable} must be an integer number of milliseconds") from exc
    if parsed <= 0:
        raise RuntimeError(f"{variable} must be positive")
    return parsed


def command_lock_timeout_ms() -> int:
    """Return the per-command ``lock_timeout`` from ``COMMAND_LOCK_TIMEOUT_MS``."""
    return _timeout_ms("COMMAND_LOCK_TIMEOUT_MS", DEFAULT_LOCK_TIMEOUT_MS)


def command_statement_timeout_ms() -> int:
    """Return the total command budget from ``COMMAND_STATEMENT_TIMEOUT_MS``."""
    return _timeout_ms("COMMAND_STATEMENT_TIMEOUT_MS", DEFAULT_STATEMENT_TIMEOUT_MS)


def canonical_request_hash(
    *,
    path: Mapping[str, Any],
    body: Mapping[str, Any],
    precondition: str | None,
) -> str:
    """Return the SHA-256 of the canonical JSON form of a command's request."""
    payload = json.dumps(
        {"path": dict(path), "body": dict(body), "precondition": precondition},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def advisory_lock_key(*parts: object) -> int:
    """Return a stable signed 64-bit advisory-lock key for these parts."""
    # Length-prefixed so ("a|b", "c") and ("a", "b|c") cannot collide as a joined string would.
    payload = "".join(f"{len(part)}:{part}" for part in (str(item) for item in parts))
    digest = hashlib.sha256(payload.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def is_bounded_wait_error(exc: BaseException) -> bool:
    """Return whether a database error is a lock or statement timeout."""
    origin = getattr(exc, "orig", exc)
    return getattr(origin, "sqlstate", None) in _TIMEOUT_SQLSTATES


@dataclass(frozen=True)
class CommandRequest:
    """Identity and canonical content of one command as the client sent it."""

    operation: str
    idempotency_key: str
    path: Mapping[str, Any]
    body: Mapping[str, Any]
    precondition: str | None = None

    @property
    def request_hash(self) -> str:
        """Return the canonical request hash the receipt is compared against."""
        return canonical_request_hash(
            path=self.path, body=self.body, precondition=self.precondition
        )


@dataclass(frozen=True)
class CommandContext:
    """What a handler needs to write its domain, history and audit rows."""

    receipt_id: UUID
    workspace_id: UUID
    actor: Principal
    audit: AuditContext
    request: CommandRequest


@dataclass(frozen=True)
class ExperimentResultReference:
    """One parent's original result revisions within a multi-experiment command."""

    experiment_id: UUID
    record_revision: int
    context_revision: int


@dataclass(frozen=True)
class CommandResult:
    """Reference to the committed result, as the receipt will retain it."""

    status_code: int
    result_kind: str
    result_id: UUID
    record_revision: int | None
    context_revision: int | None
    experiment_id: UUID | None = None
    experiments: tuple[ExperimentResultReference, ...] = ()


@dataclass(frozen=True)
class CommandOutcome:
    """Original reference-only receipt and whether it was replayed."""

    receipt: CommandReceipt
    replayed: bool
    experiments: tuple[ExperimentResultReference, ...] = ()


def receipt_experiment_references(
    db: Session, receipt: CommandReceipt
) -> tuple[ExperimentResultReference, ...]:
    """Freeze multi-parent result references before the transaction is released."""
    if receipt.result_kind != "experiment_move":
        return ()
    references = tuple(
        ExperimentResultReference(row.experiment_id, row.record_revision, row.context_revision)
        for row in db.query(CommandReceiptExperiment)
        .filter(
            CommandReceiptExperiment.receipt_id == receipt.id,
            CommandReceiptExperiment.workspace_id == receipt.workspace_id,
        )
        .order_by(CommandReceiptExperiment.experiment_id)
        .limit(1000)
        .all()
    )
    if {row.experiment_id for row in references} != set(receipt.result_experiment_ids):
        raise workspace_not_found("Experiment not found")
    return references


def execute_command(
    db: Session,
    *,
    actor: Principal,
    audit: AuditContext,
    minimum_role: str,
    capability: CapabilityName,
    request: CommandRequest,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
) -> CommandOutcome:
    """Run ``handler`` exactly once per scoped key and commit it with its receipt.

    ``handler`` stages every domain, history and audit row for the command and returns
    the result reference. Any failure, including an unstaged audit, aborts publication.
    The command is refused while ``capability`` is disabled.

    Raises:
        IdempotencyKeyMismatchError: The key was committed for a different request.
        CommandBusyError: A lock or statement timeout ended the transaction.
        HTTPException: Live authority no longer covers the command (403/404).
    """
    return _execute_scoped(
        db,
        actor=actor,
        audit=audit,
        minimum_role=minimum_role,
        request=request,
        handler=handler,
        check_visibility=check_visibility,
        gate=lambda: require_capability_enabled(capability),
    )


def _committed_receipt(
    db: Session, workspace_id: UUID, actor: Principal, request: CommandRequest
) -> CommandReceipt | None:
    """Return the retained receipt of this scoped key, or ``None`` when it is unused.

    Raises:
        IdempotencyKeyMismatchError: The key was committed for a different request.
        HTTPException: The credential that committed it no longer covers a replay.
    """
    existing = (
        db.query(CommandReceipt)
        .filter(
            CommandReceipt.workspace_id == workspace_id,
            CommandReceipt.principal_id == actor.id,
            CommandReceipt.operation == request.operation,
            CommandReceipt.idempotency_key == request.idempotency_key,
        )
        .first()
    )
    if existing is None:
        return None
    if existing.request_hash != request.request_hash:
        raise IdempotencyKeyMismatchError(request.idempotency_key)
    assert_command_credential_current(actor)
    return existing


def replay_command(
    db: Session,
    *,
    actor: Principal,
    minimum_role: str,
    capability: CapabilityName,
    request: CommandRequest,
) -> CommandOutcome | None:
    """Return an already-committed outcome for this scoped key, before any preparation.

    A command whose preparation costs a scientific read resolves its capability gate and
    its retained receipt first, so a disabled capability or a repeated key never pays for
    work the command would discard. Nothing is committed here and every gate is taken
    again inside the command transaction, which is what serializes two live callers.

    Raises:
        IdempotencyKeyMismatchError: The key was committed for a different request.
        HTTPException: Live authority no longer covers the command (403/404), or the
            capability is disabled (404).
    """
    workspace = active_workspace(actor)
    try:
        assert_live_workspace_authority(db, actor, minimum_role)
        require_capability_enabled(capability)
        existing = _committed_receipt(db, workspace.id, actor, request)
        if existing is None:
            return None
        references = receipt_experiment_references(db, existing)
        db.expunge(existing)
    finally:
        db.rollback()
    return CommandOutcome(receipt=existing, replayed=True, experiments=references)


def execute_response_job_cancellation(
    db: Session,
    *,
    actor: Principal,
    audit: AuditContext,
    request: CommandRequest,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
) -> CommandOutcome:
    """Run the one control command that stays available while responses are disabled.

    Cancelling queued or running scalar work keeps every other gate: scoped key, live
    scientist authority, visibility, receipt replay, precondition, deadline and the
    final credential check. No other command may use this entry point.
    """
    if request.operation != "response_job.cancel":
        raise ValueError("only response_job.cancel may run without its capability gate")
    return _execute_scoped(
        db,
        actor=actor,
        audit=audit,
        minimum_role="scientist",
        request=request,
        handler=handler,
        check_visibility=check_visibility,
        gate=lambda: None,
    )


def execute_credential_command(
    db: Session,
    *,
    actor: Principal,
    audit: AuditContext,
    request: CommandRequest,
    handler: Callable[[CommandContext], CommandResult],
) -> CommandOutcome:
    """Run the credential command that exists independently of every workbench capability.

    Minting a delegated credential is identity work, not workbench work, so it keeps
    every other gate — scoped key, live scientist authority, receipt replay, deadline and
    the final credential check — without a capability flag. No other command may use
    this entry point.

    Raises:
        ValueError: A caller passed an operation this entry point does not own.
    """
    if request.operation != "delegated_credential.create":
        raise ValueError("only delegated_credential.create may run without a capability gate")
    return _execute_scoped(
        db,
        actor=actor,
        audit=audit,
        minimum_role="scientist",
        request=request,
        handler=handler,
        check_visibility=lambda: None,
        gate=lambda: None,
    )


def _execute_scoped(
    db: Session,
    *,
    actor: Principal,
    audit: AuditContext,
    minimum_role: str,
    request: CommandRequest,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
    gate: Callable[[], None],
) -> CommandOutcome:
    workspace = active_workspace(actor)
    try:
        with transaction_budget(
            db.connection(),
            timeout_ms=command_statement_timeout_ms(),
            lock_timeout_ms=command_lock_timeout_ms(),
        ):
            db.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {
                    "key": advisory_lock_key(
                        workspace.id, actor.id, request.operation, request.idempotency_key
                    )
                },
            )
            assert_live_workspace_authority(db, actor, minimum_role)
            check_visibility()
            gate()
            existing = _committed_receipt(db, workspace.id, actor, request)
            if existing is not None:
                references = receipt_experiment_references(db, existing)
                db.expunge(existing)
                db.rollback()
                return CommandOutcome(receipt=existing, replayed=True, experiments=references)

            context = CommandContext(
                receipt_id=uuid4(),
                workspace_id=workspace.id,
                actor=actor,
                audit=audit,
                request=request,
            )
            result = handler(context)
            receipt = CommandReceipt(
                id=context.receipt_id,
                workspace_id=workspace.id,
                principal_id=actor.id,
                principal_type=actor.principal_type,
                operation=request.operation,
                idempotency_key=request.idempotency_key,
                request_hash=request.request_hash,
                status_code=result.status_code,
                result_kind=result.result_kind,
                result_id=result.result_id,
                result_record_revision=result.record_revision,
                result_context_revision=result.context_revision,
                experiment_id=result.experiment_id,
                result_experiment_ids=(
                    [row.experiment_id for row in result.experiments]
                    if result.result_kind == "experiment_move"
                    else None
                ),
            )
            db.add(receipt)
            references = result.experiments
            if result.result_kind == "experiment":
                references = (
                    ExperimentResultReference(
                        result.experiment_id, result.record_revision, result.context_revision
                    ),
                )
            db.add_all(
                CommandReceiptExperiment(
                    receipt_id=receipt.id,
                    experiment_id=row.experiment_id,
                    workspace_id=workspace.id,
                    record_revision=row.record_revision,
                    context_revision=row.context_revision,
                )
                for row in references
            )
            db.flush()
            assert_command_credential_current(actor)
            db.expunge(receipt)
            db.commit()
    except DBAPIError as exc:
        db.rollback()
        if is_bounded_wait_error(exc):
            raise CommandBusyError(request.operation) from exc
        raise
    except TransactionBudgetExceeded as exc:
        db.rollback()
        raise CommandBusyError(request.operation) from exc
    except BaseException:
        db.rollback()
        raise
    return CommandOutcome(receipt=receipt, replayed=False, experiments=result.experiments)
