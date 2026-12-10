"""Read and declare a run's composition and flow inputs."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    MeasurementChannel,
    MeasurementType,
    Run,
    RunGasSource,
    TargetType,
)
from app.schemas.balance_roles import MetricIdentity, gas_input_problems
from app.schemas.gas_specs import CompositionGas, gas_inputs
from app.schemas.run_gas import GAS_SOURCE_INVALID, GAS_SOURCE_MISSING, RunGasSourceDeclare
from app.schemas.scientific_specs import SpecInput
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.balance.evaluator import unused_gas_inputs
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run, visible_run
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_catalog import balance_unit_check, metric_identity


def read_gas_source(db: Session, workspace_id: UUID, run_id: UUID) -> RunGasSourceDeclare:
    """Return the visible run's declaration without resolving its inputs."""
    declaration = find_gas_source(db, workspace_id, run_id)
    if declaration is None:
        raise Refusal(
            RefusalKind.INVALID,
            GAS_SOURCE_MISSING,
            message="This run is missing a gas source declaration.",
        )
    return declaration


def find_gas_source(db: Session, workspace_id: UUID, run_id: UUID) -> RunGasSourceDeclare | None:
    """Read the visible run's optional gas declaration."""
    run = visible_run(db, workspace_id, run_id)
    row = db.get(RunGasSource, run.id)
    if row is None:
        return None
    try:
        return RunGasSourceDeclare.model_validate(row.declaration)
    except ValidationError as error:
        first = error.errors(include_input=False)[0]
        field = ".".join(map(str, first["loc"]))
        raise invalid_source(field, first["msg"]) from error


def invalid_source(field: str, message: str) -> Refusal:
    """Refuse an unusable part of the source declaration."""
    return Refusal(RefusalKind.INVALID, GAS_SOURCE_INVALID, field=field, message=message)


def invalid_gas_acquisition(field: str) -> Refusal:
    """Refuse a gas input without a readable acquisition."""
    return invalid_source(
        field, "Expected one eligible acquisition with compatible units and distinct times."
    )


def acquisition_for(given: SpecInput, field: str, run_id: UUID) -> UUID | None:
    """Return the input's explicit acquisition, or select by eligibility on this run."""
    if given.source_kind != "measurements":
        raise invalid_source(field, "A run's gas source uses measurement channels.")
    selector = given.acquisition_selection
    if selector.policy == "unique_eligible_acquisition:v1":
        return None
    if len(selector.bindings) != 1 or selector.bindings[0].run_id != run_id:
        raise invalid_source(field, "An explicit acquisition must bind this run.")
    return selector.bindings[0].acquisition_id


def gas_identities(
    db: Session, gas: CompositionGas, metrics: dict[UUID, MeasurementType]
) -> dict[UUID, MetricIdentity]:
    """Check the catalog roles that the run read and closure composition share."""
    identities = {metric.id: metric_identity(db, metric) for metric in metrics.values()}
    if problems := gas_input_problems(gas, identities, unit_check=balance_unit_check(db, metrics)):
        field, problem = next(iter(problems.items()))
        raise invalid_source(field, problem)
    return identities


def validate_gas_source(
    db: Session, workspace_id: UUID, run_id: UUID, gas: CompositionGas, *, reading: bool = False
) -> None:
    """Validate catalog roles and run-local acquisition bindings for a declared rig."""
    inputs = gas_inputs(gas)
    metrics = {
        metric.id: metric
        for metric in db.scalars(
            select(MeasurementType).where(
                MeasurementType.id.in_({item.spec_input.metric_id for item in inputs.values()})
            )
        )
    }
    gas_identities(db, gas, metrics)
    unused = unused_gas_inputs(gas)
    for field, item in inputs.items():
        given = item.spec_input
        acquisition = acquisition_for(given, field, run_id)
        if field in unused:
            continue
        channels = select(MeasurementChannel.id).where(
            MeasurementChannel.workspace_id == workspace_id,
            MeasurementChannel.run_id == run_id,
            MeasurementChannel.measurement_type_id == given.metric_id,
        )
        if acquisition is not None:
            channels = channels.where(MeasurementChannel.acquisition_id == acquisition)
        if db.scalar(select(channels.exists())) is not True:
            if reading:
                raise invalid_gas_acquisition(field)
            raise invalid_source(
                field, "No channel with this acquisition selection and metric is on the run."
            )


def declare_gas_source_command(
    db: Session, context: CommandContext, run_id: UUID, declaration: RunGasSourceDeclare
) -> CommandResult:
    """Lock the command's run and return the revision of its gas declaration."""
    run = locked_run(db, context, run_id)
    revision = declare_gas_source(db, run, declaration, context.audit)
    return CommandResult(
        status_code=200,
        result_kind="run",
        result_id=run_id,
        record_revision=revision,
        context_revision=None,
    )


def declare_gas_source(
    db: Session, run: Run, declaration: RunGasSourceDeclare, audit: AuditContext
) -> int:
    """Set or correct the gas source for a locked or newly created run."""
    run_id = run.id
    row = db.get(RunGasSource, run_id)
    before = None if row is None else row.declaration
    after = declaration.model_dump(mode="json")
    revision = run.data_revision
    if before != after:
        validate_gas_source(db, run.workspace_id, run_id, declaration.gas)
        if row is None:
            db.add(RunGasSource(run_id=run_id, workspace_id=run.workspace_id, declaration=after))
        else:
            row.declaration = after
        stage_required_audit(
            db,
            ctx=audit,
            action=AuditAction.CREATE if row is None else AuditAction.UPDATE,
            target_type=TargetType.RUN_GAS_SOURCE,
            target_id=str(run_id),
            before=before,
            after=after,
            workspace_id=run.workspace_id,
        )
        (updated,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run_id])
        revision = updated.data_revision
    return revision
