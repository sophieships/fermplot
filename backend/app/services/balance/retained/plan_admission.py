"""Resolve the scope of balance admission and result digests."""

from collections.abc import Mapping
from functools import cached_property, lru_cache, partial
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, PilotCatalogueRegistration
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.experiment_responses import ResponseSpec
from app.schemas.scientific_specs import ScientificSpecV1, SpecInput
from app.services.balance.evaluator import REPORTED_IVCD_INPUT, effective_spec
from app.services.balance.retained.run_channels import (
    balance_gas_source,
    balance_identities,
    run_fact_channels,
    run_gas_policy,
)
from app.services.balance.run_facts import RunFacts, read_run_facts
from app.services.pilot_catalogue_plans import approval_refusal, plan_admission_refusal
from app.services.pilot_plan_selection import plan_changes


def _missing_balance_approval(inputs: Mapping[str, SpecInput], approved: set[UUID]) -> str | None:
    key = next((key for key, given in inputs.items() if given.metric_id not in approved), None)
    return key.replace("~", "~0").replace("/", "~1") if key is not None else None


class BalanceRunInputs:
    """Reuse catalogue and run facts across the pairs checked in one read."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.run = lru_cache(maxsize=512)(partial(read_run_facts, db))
        self.gas = lru_cache(maxsize=512)(partial(balance_gas_source, db))

    @cached_property
    def metrics(self) -> dict[UUID, MeasurementType]:
        """Load the physical metric definitions only when checking a balance."""
        return {item.id: item for item in self.db.scalars(select(MeasurementType))}

    def inputs(
        self, workspace_id: UUID, run_id: UUID, spec: ScientificSpecV2
    ) -> tuple[dict[str, SpecInput], RunFacts, set[str]]:
        """Return run channels and the recipe and species evidence for this spec."""
        gas, _ = self.gas(workspace_id, run_id, run_gas_policy(spec))
        facts = self.run(run_id)
        metrics, species = balance_identities(self.db, effective_spec(spec, gas), self.metrics, gas)
        channels = run_fact_channels(self.db, spec, facts, gas, metrics, species)
        return channels, facts, set(species)


class ResponsePlanAdmission:
    """Check the active plan against authored inputs and the run channels they use."""

    def __init__(
        self,
        db: Session,
        registration: PilotCatalogueRegistration,
        epoch: int,
        *,
        strict: bool = False,
    ) -> None:
        self.plan = registration.plan
        self.changes = plan_changes(db, registration, epoch)
        self.strict = strict
        self.missing_code: str | None = None
        self.approved = {
            UUID(entry["metric_id"]) for entry in self.plan["metrics"]
        } - self.changes.keys()
        self.balance = BalanceRunInputs(db)

    def _check(self, inputs: Mapping[str, SpecInput]) -> str | None:
        self.missing_code = None
        if self.strict:
            for given in inputs.values():
                if (rows := self.changes.get(given.metric_id)) is not None:
                    raise approval_refusal(
                        self.balance.db, given.metric_id, "pilot_plan_stale", changed_rows=rows
                    )
                if given.metric_id not in self.approved:
                    if (
                        metric := self.balance.db.get(MeasurementType, given.metric_id)
                    ) is not None:
                        self.missing_code = metric.code
                    break
        return _missing_balance_approval(inputs, self.approved)

    def spec_refusal(self, spec: ResponseSpec) -> tuple[str, str | None] | None:
        """Check approvals that apply to a version across all its selected runs."""
        if isinstance(spec, ScientificSpecV1):
            code = (
                "metric_not_approved"
                if self._check({"input": spec.input}) is not None
                else plan_admission_refusal(self.plan, spec=spec)
            )
            return (code, None) if code is not None else None
        key = self._check(spec_inputs(spec))
        return ("metric_not_approved", key) if key is not None else None

    def run_refusal(self, workspace_id: UUID, run_id: UUID, spec: ResponseSpec) -> str | None:
        """Identify an unapproved run channel consumed by a balance."""
        if isinstance(spec, ScientificSpecV1):
            return None
        channels, _, _ = self.balance.inputs(workspace_id, run_id, spec)
        channels.pop(REPORTED_IVCD_INPUT, None)
        return self._check(channels)


def balance_approvals(
    inputs: Mapping[str, UUID], approvals: Mapping[UUID, PilotMetricApproval]
) -> dict[str, PilotMetricApproval]:
    """Select approvals by their input key, including each role of a repeated metric."""
    return {key: approvals[metric] for key, metric in inputs.items() if metric in approvals}
