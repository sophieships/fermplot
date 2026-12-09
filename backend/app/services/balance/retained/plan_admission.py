"""Resolve the scope of balance admission and result digests."""

from collections.abc import Mapping
from functools import cached_property, lru_cache
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.experiment_responses import ResponseSpec
from app.schemas.run_gas import RunGasSourceDeclare
from app.schemas.scientific_specs import ScientificSpecV1, SpecInput
from app.services.balance.evaluator import REPORTED_IVCD_INPUT, effective_spec
from app.services.balance.retained.run_channels import (
    balance_identities,
    run_fact_channels,
)
from app.services.balance.run_facts import RunFacts, read_run_facts
from app.services.pilot_catalogue_plans import plan_admission_refusal
from app.services.run_gas_sources import find_gas_source


def _missing_balance_approval(inputs: Mapping[str, SpecInput], approved: set[UUID]) -> str | None:
    key = next((key for key, given in inputs.items() if given.metric_id not in approved), None)
    return key.replace("~", "~0").replace("/", "~1") if key is not None else None


class BalanceRunInputs:
    """Reuse catalogue and run facts across the pairs checked in one read."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.run = lru_cache(maxsize=512)(self._run)

    @cached_property
    def metrics(self) -> dict[UUID, MeasurementType]:
        """Load the physical metric definitions only when checking a balance."""
        return {item.id: item for item in self.db.scalars(select(MeasurementType))}

    def _run(self, workspace_id: UUID, run_id: UUID) -> tuple[RunFacts, RunGasSourceDeclare | None]:
        return read_run_facts(self.db, run_id), find_gas_source(self.db, workspace_id, run_id)

    def inputs(
        self, workspace_id: UUID, run_id: UUID, spec: ScientificSpecV2
    ) -> tuple[dict[str, SpecInput], RunFacts, set[str]]:
        """Return run channels and the recipe and species evidence for this spec."""
        facts, gas = self.run(workspace_id, run_id)
        metrics, species = balance_identities(self.db, effective_spec(spec, gas), self.metrics, gas)
        channels = run_fact_channels(self.db, spec, facts, gas, metrics, species)
        return channels, facts, set(species)


class ResponsePlanAdmission:
    """Check the active plan against authored inputs and the run channels they use."""

    def __init__(self, db: Session, plan: dict[str, Any]) -> None:
        self.plan = plan
        self.approved = {UUID(entry["metric_id"]) for entry in plan["metrics"]}
        self.balance = BalanceRunInputs(db)

    def spec_refusal(self, spec: ResponseSpec) -> tuple[str, str | None] | None:
        """Check approvals that apply to a version across all its selected runs."""
        if isinstance(spec, ScientificSpecV1):
            code = plan_admission_refusal(self.plan, spec=spec)
            return (code, None) if code is not None else None
        key = _missing_balance_approval(spec_inputs(spec), self.approved)
        return ("metric_not_approved", key) if key is not None else None

    def run_refusal(self, workspace_id: UUID, run_id: UUID, spec: ResponseSpec) -> str | None:
        """Identify an unapproved run channel consumed by a balance."""
        if isinstance(spec, ScientificSpecV1):
            return None
        channels, _, _ = self.balance.inputs(workspace_id, run_id, spec)
        channels.pop(REPORTED_IVCD_INPUT, None)
        return _missing_balance_approval(channels, self.approved)


def balance_approvals(
    inputs: Mapping[str, UUID], approvals: Mapping[UUID, PilotMetricApproval]
) -> dict[str, PilotMetricApproval]:
    """Select approvals by their input key, including each role of a repeated metric."""
    return {key: approvals[metric] for key, metric in inputs.items() if metric in approvals}
