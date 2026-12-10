"""Validate explicit native-hour result relationships without inferring unit symbols."""

from collections.abc import Sequence
from time import monotonic
from uuid import UUID

from sqlalchemy import String, cast, func, select, text
from sqlalchemy.orm import Session

from app.db.transaction_budget import TransactionBudgetExceeded
from app.models.domain import AuditAction, ScientificRateUnit, TargetType, Unit
from app.schemas.catalogue_readiness import PilotMetricApproval, RateApproval, RateUnitPin
from app.schemas.scientific_specs import ScientificSpecV1, evaluator_input_basis
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.catalogue_validation import CatalogueTooLarge, chain_identity, conversion_ratio


def load_rate_units(db: Session) -> list[ScientificRateUnit]:
    """Bound the separate semantic relation without changing legacy catalogue snapshots."""
    model = ScientificRateUnit
    size = db.execute(
        select(
            func.coalesce(
                func.sum(
                    func.octet_length(cast(func.to_jsonb(model.__table__.table_valued()), String))
                ),
                0,
            )
        )
    ).scalar_one()
    if size > 512 * 1024:
        raise CatalogueTooLarge("rate unit relations exceed 524288 serialized bytes")
    return list(db.scalars(select(model).order_by(model.output_unit_id)))


def validate_rate_units(
    relations: Sequence[ScientificRateUnit | RateUnitPin],
    units: dict[UUID, Unit],
    *,
    deadline: float | None = None,
) -> None:
    """Require existing identity roots and prohibit self-reference and rates of rates.

    Raises:
        TransactionBudgetExceeded: The ``monotonic()`` deadline passed between relations.
    """
    outputs = {row.output_unit_id for row in relations}
    if len(outputs) != len(relations):
        raise ValueError("Rate output identities must be unique")
    for row in relations:
        if deadline is not None and monotonic() > deadline:
            raise TransactionBudgetExceeded()
        output = units.get(row.output_unit_id)
        if output is None or output.base_unit_id is not None:
            raise ValueError("Rate output must be an existing root unit")
        chain_identity(output.id, units)
        if row.numerator_unit_id is not None:
            if row.numerator_unit_id in outputs:
                raise ValueError("A rate numerator cannot itself be a rate")
            chain_identity(row.numerator_unit_id, units)


def log_chain_compatible(unit_id: UUID, units: dict[UUID, Unit]) -> bool:
    """Require positive factors at every edge and zero composed offset to the root."""
    _, factor, offset = chain_identity(unit_id, units)
    if factor <= 0 or offset != 0:
        return False
    current = units[unit_id]
    while current.base_unit_id is not None:
        step_factor = conversion_ratio(current, "factor")
        if step_factor is None or step_factor <= 0:
            return False
        current = units[current.base_unit_id]
    return True


def rate_approval_error(
    rate: RateApproval, approval: PilotMetricApproval, pin: RateUnitPin, units: dict[UUID, Unit]
) -> str | None:
    """Check independently approved observation basis and exact result numerator."""
    basis = rate.input_basis
    basis_unit_id = basis.unit_id
    approved_units = {approval.canonical_unit_id, *approval.source_unit_ids}
    if basis_unit_id is None or basis.dimensionless or basis_unit_id not in approved_units:
        return "rate_input_basis_not_approved"
    if (
        chain_identity(basis_unit_id, units)[0]
        != chain_identity(approval.canonical_unit_id, units)[0]
    ):
        return "rate_input_basis_not_approved"
    numerator = basis_unit_id if rate.fit == "linear" else None
    if pin.output_unit_id != rate.output_unit_id or pin.numerator_unit_id != numerator:
        return "rate_unit_incompatible"
    if rate.fit == "log_linear":
        if not all(
            log_chain_compatible(unit_id, units)
            for unit_id in (basis_unit_id, approval.canonical_unit_id)
        ):
            return "log_unit_incompatible"
    return None


def matching_rate_approval(
    spec: ScientificSpecV1,
    approval: PilotMetricApproval,
) -> RateApproval | None:
    """Find the exact reviewed fit, basis and result tuple without inherited authority."""
    if spec.calculation.method != "rate:v1":
        return None
    return next(
        (
            rate
            for rate in approval.rate_approvals or ()
            if rate.fit == spec.calculation.parameters.fit
            and rate.input_basis == evaluator_input_basis(spec)
            and rate.output_unit_id == spec.output.unit_id
        ),
        None,
    )


def lock_rate_catalogue_write(db: Session) -> None:
    """Serialize guarded relation and unit edits before reading affected catalogue facts."""
    db.execute(
        text("LOCK TABLE public.units, public.scientific_rate_units IN SHARE ROW EXCLUSIVE MODE")
    )


def set_rate_unit(db: Session, pin: RateUnitPin, *, operator: str, rationale: str) -> int:
    """Stage a reviewed operator relation after validating all affected unit meanings.

    The caller owns the review and transaction. Required audit shares the mutation's
    transaction; the existing statement trigger advances the global epoch. No plan is
    activated and no transaction is committed here.
    """
    if not operator.strip() or not rationale.strip():
        raise ValueError("A reviewed rate relationship needs an operator and rationale")
    lock_rate_catalogue_write(db)
    relations = load_rate_units(db)
    units = {unit.id: unit for unit in db.scalars(select(Unit))}
    replacement = [row for row in relations if row.output_unit_id != pin.output_unit_id]
    validate_rate_units([*replacement, pin], units)
    row = db.get(ScientificRateUnit, pin.output_unit_id)
    before = (
        None
        if row is None
        else {
            "output_unit_id": str(row.output_unit_id),
            "numerator_unit_id": str(row.numerator_unit_id) if row.numerator_unit_id else None,
        }
    )
    if row is None:
        db.add(ScientificRateUnit(**pin.model_dump()))
    else:
        row.numerator_unit_id = pin.numerator_unit_id
    db.flush()
    return stage_required_audit(
        db,
        ctx=AuditContext(actor_name=operator, source="system"),
        action=AuditAction.CREATE if before is None else AuditAction.UPDATE,
        target_type=TargetType.SCIENTIFIC_RATE_UNIT,
        target_id=str(pin.output_unit_id),
        before=before,
        after={**pin.model_dump(mode="json"), "rationale": rationale},
    )
