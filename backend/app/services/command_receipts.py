"""Atomic scoped commands with live authority, retained receipts and bounded contention."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel
from pydantic_core import to_jsonable_python
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    assert_command_credential_current,
    assert_live_system_authority,
    assert_live_workspace_authority,
    system_scope_refused,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.core.digests import canonical_request_hash, signed_lock_key
from app.core.system_identity import is_system_principal, system_principal
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.system_identity import SYSTEM_REFRESH_OPERATION
from app.models.domain import CommandReceipt, CommandReceiptExperiment
from app.schemas.auth import Principal
from app.schemas.capabilities import SwitchableCapability
from app.services.audit_context import AuditContext
from app.services.command_transactions import command_budget
from app.services.system_command_audit import audit_system_refusal

SYSTEM_OPERATIONS = frozenset({SYSTEM_REFRESH_OPERATION})

UNGATED_OPERATIONS = frozenset(
    {
        "delegated_credential.admin_revoke",
        "experiment.create",
        "experiment.duplicate",
        "experiment.update",
        "experiment.factors.edit",
        "experiment.units.edit",
        "experiment.conditions.edit",
        "experiment.analysis_plan.revise",
        "experiment.runs.bind",
        "experiment.runs.unassign",
        "experiment.runs.move",
        "experiment.references.add",
        "experiment.references.remove",
        "experiment.start",
        "experiment.complete",
        "experiment.reopen",
        "experiment.archive",
        "experiment.restore",
        "experiments.upload_destination",
        "experiment.responses.write",
        "experiment.responses.recompute",
        "experiment.responses.refresh",
        SYSTEM_REFRESH_OPERATION,
        "response_job.cancel",
        "run.update",
        "run.archive",
        "run.event.create",
        "run.event.update",
        "run.operation_mode.update",
        "run.phase.create",
        "run.phase.update",
        "run.calibration.declare",
        "run.opening_amount.declare",
        "run.opening_amount.remove",
        "experiment.opening_amount.declare",
        "experiment.opening_amount.remove",
        "run.ph_calibration.declare",
        "run.do_calibration.declare",
        "run.calibration.remove",
        "run.solution.declare",
        "run.solution.replace",
        "run.solution.remove",
        "run.solution.addition.add",
        "run.solution.addition.remove",
        "run.gas_source.declare",
        "run.vessel.set",
        "vessels.create",
        "vessels.update",
        "vessels.delete",
        "run.volume_source.declare",
        "run.volume_source.remove",
        "data_source.clock_alignment.declare",
        "data_source.clock_alignment.withdraw",
        "data_source.channel_rules.apply",
        "sample.create",
        "sample.correct",
        "assay_result.create",
        "assay_result.correct",
        "curation.mark_invalid",
        "curation.mark_suspect",
        "curation.restore_quality",
        "curation.deviation_note",
        "curation.edit_value",
        "curation.remap_mapping",
        "curation.remap_column",
        "curation.reverse",
        "metric_mapping.update",
        "metric_mapping.confirm",
        "uploads.create",
        "source_files.stage",
        "source_files.delete",
        "source_profiles.create",
        "source_profiles.import_library_entry",
        "source_profiles.propose_revision",
        "source_profiles.approve_revision",
        "source_profiles.reject_revision",
        "source_profiles.retire",
        "source_files.split",
        "source_files.batch",
        "ingestion.retry",
        "ingestion.reprocess",
    }
)


class IdempotencyKeyMismatchError(Refusal):
    """The scoped key was already committed for a different request."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(RefusalKind.CONFLICT, "idempotency_key_mismatch", text=message)


class PreconditionRequiredError(Refusal):
    """A versioned edit arrived without ``If-Match``."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.PRECONDITION_REQUIRED, "precondition_required")


class PreconditionFailedError(Refusal):
    """``If-Match`` did not name the current record revision."""

    def __init__(self, *, current_record_revision: int, etag: str) -> None:
        super().__init__(
            RefusalKind.PRECONDITION_FAILED,
            "precondition_failed",
            text="stale precondition",
            current_record_revision=str(current_record_revision),
            etag=etag,
        )
        self.current_record_revision = current_record_revision
        self.etag = etag


def command_body(body: BaseModel, *, partial: bool = False) -> dict[str, Any]:
    """Return a validated body in the form its receipt hashes, so equal requests hash equally.

    Defaults are filled and aware datetimes are converted to UTC. A ``partial`` body is one
    whose handler reads which fields were sent, so it keeps only those fields.
    """
    return to_jsonable_python(_in_utc(body.model_dump(exclude_unset=partial)))


def _in_utc(value: Any) -> Any:
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(UTC)
    if isinstance(value, dict):
        return {key: _in_utc(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_in_utc(item) for item in value]
    return value


def advisory_lock_key(*parts: object) -> int:
    """Return a stable signed 64-bit advisory-lock key for these parts."""
    # Length-prefixed so ("a|b", "c") and ("a", "b|c") cannot collide as a joined string would.
    payload = "".join(f"{len(part)}:{part}" for part in (str(item) for item in parts))
    return signed_lock_key(payload.encode())


@dataclass(frozen=True)
class CommandRequest:
    """Identity and canonical content of one command as the client sent it."""

    operation: str
    idempotency_key: str | None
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
    deadline: float | None = None
    """The command budget's ``monotonic()`` deadline, or ``None`` outside the kernel."""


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


type CommandHandler = Callable[[CommandContext], CommandResult]
type SystemCommandPreparation = Callable[[], tuple[str, CommandHandler]]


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
    if receipt.result_experiment_ids != [row.experiment_id for row in references]:
        raise workspace_not_found()
    return references


def _committed_receipt(
    db: Session, workspace_id: UUID, actor: Principal, request: CommandRequest
) -> CommandReceipt | None:
    """Return the retained receipt of this scoped key, or ``None`` when it is unused.

    Raises:
        IdempotencyKeyMismatchError: The key was committed for a different request.
        HTTPException: The credential that committed it no longer covers a replay.
    """
    if request.idempotency_key is None:
        return None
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
    assert_command_credential_current(db, actor)
    return existing


def _assert_command_scope(
    actor: Principal, operation: str, capability: SwitchableCapability | None
) -> None:
    system = is_system_principal(actor)
    if system != (operation in SYSTEM_OPERATIONS):
        raise system_scope_refused()
    if capability is None and operation not in UNGATED_OPERATIONS:
        raise ValueError(f"{operation} must name its capability gate")


def _assert_command_authority(db: Session, actor: Principal, minimum_role: str) -> None:
    if is_system_principal(actor):
        assert_live_system_authority(db, actor)
    else:
        assert_live_workspace_authority(db, actor, minimum_role)


def replay_command(
    db: Session,
    *,
    actor: Principal,
    minimum_role: str,
    capability: SwitchableCapability | None,
    request: CommandRequest,
    check_visibility: Callable[[], object] = lambda: None,
) -> CommandOutcome | None:
    """Return an already-committed outcome for this scoped key, before any preparation.

    A command whose preparation costs a scientific read resolves its capability gate and
    its retained receipt first, so a disabled capability or a repeated key never pays for
    work the command would discard. Its gates are the command's, in the command's order
    and under the command's budget, so a replay answers what the command would. Nothing is
    committed here and every gate is taken again inside the command transaction, which is
    what serializes two live callers. A null capability is only for
    ``UNGATED_OPERATIONS``.

    Raises:
        IdempotencyKeyMismatchError: The key was committed for a different request.
        CommandBusyError: A lock or statement timeout or a deadlock ended the transaction.
        HTTPException: Live authority no longer covers the command (403/404), the target
            is not visible (404), or the capability is disabled (404).
    """
    with audit_system_refusal(db, actor, request.operation, cause=request.body.get("cause")):
        try:
            _assert_command_scope(actor, request.operation, capability)
            workspace = active_workspace(actor)
            with command_budget(db, request.operation):
                _assert_command_authority(db, actor, minimum_role)
                check_visibility()
                if capability is not None:
                    require_capability_enabled(capability)
                existing = _committed_receipt(db, workspace.id, actor, request)
                if existing is None:
                    return None
                references = receipt_experiment_references(db, existing)
                db.expunge(existing)
        finally:
            db.rollback()
    return CommandOutcome(receipt=existing, replayed=True, experiments=references)


def replay_retry(
    db: Session,
    *,
    actor: Principal,
    minimum_role: str,
    capability: SwitchableCapability | None,
    operation: str,
    idempotency_key: str,
    request: Callable[[], CommandRequest],
    check_visibility: Callable[[], object] = lambda: None,
) -> CommandOutcome | None:
    """Return the committed outcome of a retry before a preparation its request depends on.

    ``request`` is built only once the scoped key is taken, so a new key never pays for
    it. A key that is unused, or was committed for another request, returns None and goes
    through the preparation to the command, which answers it.

    Raises:
        CommandBusyError: A lock or statement timeout or a deadlock ended the transaction.
        HTTPException: Live authority no longer covers the command (403/404), the target
            is not visible (404), or the capability is disabled (404).
    """
    with audit_system_refusal(db, actor, operation):
        try:
            _assert_command_scope(actor, operation, capability)
            committed = (
                db.query(CommandReceipt.request_hash)
                .filter(
                    CommandReceipt.workspace_id == active_workspace(actor).id,
                    CommandReceipt.principal_id == actor.id,
                    CommandReceipt.operation == operation,
                    CommandReceipt.idempotency_key == idempotency_key,
                )
                .scalar()
            )
        finally:
            db.rollback()
    if committed is None:
        return None
    retried = request()
    if retried.request_hash != committed:
        return None
    return replay_command(
        db,
        actor=actor,
        minimum_role=minimum_role,
        capability=capability,
        request=retried,
        check_visibility=check_visibility,
    )


def run_system_command(
    db: Session,
    *,
    workspace_id: UUID,
    request: CommandRequest,
    prepare: SystemCommandPreparation,
    check_visibility: Callable[[], object],
) -> CommandOutcome:
    """Run a system command whose locked preparation determines its receipt key."""
    return _execute_command(
        db,
        actor=system_principal(workspace_id),
        audit=AuditContext.system(),
        minimum_role="scientist",
        capability=None,
        request=replace(request, idempotency_key=request.request_hash),
        check_visibility=check_visibility,
        prepare=prepare,
    )


def _execute_command(
    db: Session,
    *,
    actor: Principal,
    audit: AuditContext,
    minimum_role: str,
    capability: SwitchableCapability | None,
    request: CommandRequest,
    check_visibility: Callable[[], object],
    handler: CommandHandler | None = None,
    prepare: SystemCommandPreparation | None = None,
) -> CommandOutcome:
    """Run ``handler`` exactly once per scoped key and commit it with its receipt.

    ``handler`` stages every domain, history and audit row for the command and returns
    the result reference. Any failure, including an unstaged audit, aborts publication.
    The command is refused while ``capability`` is disabled. A null capability is only
    for ``UNGATED_OPERATIONS``, which includes ``delegated_credential.admin_revoke`` so
    an admin can revoke credentials even while ``agent_access`` is off.
    Each keeps every other gate, including live authority, visibility, receipt replay,
    precondition and the final credential check.

    A request sent without a key runs under one the runner mints.

    Raises:
        IdempotencyKeyMismatchError: The key was committed for a different request.
        CommandBusyError: A lock or statement timeout or a deadlock ended the transaction.
        HTTPException: Live authority no longer covers the command (403/404).
    """
    if request.idempotency_key is None:
        request = replace(request, idempotency_key=str(uuid4()))
    with (
        audit_system_refusal(db, actor, request.operation, cause=request.body.get("cause")),
        command_budget(db, request.operation) as deadline,
    ):
        _assert_command_scope(actor, request.operation, capability)
        workspace = active_workspace(actor)
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {
                "key": advisory_lock_key(
                    workspace.id, actor.id, request.operation, request.idempotency_key
                )
            },
        )
        _assert_command_authority(db, actor, minimum_role)
        check_visibility()
        if capability is not None:
            require_capability_enabled(capability)
        if prepare is not None:
            idempotency_key, handler = prepare()
            request = replace(request, idempotency_key=idempotency_key)
        if handler is None:
            raise ValueError(f"{request.operation} must name its handler")
        existing = _committed_receipt(db, workspace.id, actor, request)
        if existing is not None:
            references = receipt_experiment_references(db, existing)
            db.expunge(existing)
            db.rollback()
            return CommandOutcome(receipt=existing, replayed=True, experiments=references)

        receipt_id = uuid4()
        context = CommandContext(
            receipt_id=receipt_id,
            workspace_id=workspace.id,
            actor=actor,
            audit=replace(audit, principal_id=actor.id, receipt_id=receipt_id),
            request=request,
            deadline=deadline,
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
            delegated_credential_id=(
                actor.delegated.credential_id if actor.delegated is not None else None
            ),
        )
        db.add(receipt)
        db.add_all(
            CommandReceiptExperiment(
                receipt_id=receipt.id,
                experiment_id=row.experiment_id,
                workspace_id=workspace.id,
                record_revision=row.record_revision,
                context_revision=row.context_revision,
            )
            for row in result.experiments
        )
        db.flush()
        assert_command_credential_current(db, actor)
        db.expunge(receipt)
        db.commit()
    return CommandOutcome(receipt=receipt, replayed=False, experiments=result.experiments)
