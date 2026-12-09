"""Resolved inputs and method definitions for evaluating a balance spec."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity
from app.schemas.balance_specs import BalanceParameters, BalanceRole, ScientificSpecV2
from app.services.balance.evaluator.admission import one_run
from app.services.balance.evaluator.results import (
    BalanceReduction,
    BalanceResult,
    IntervalCovers,
    IntervalWithheld,
)
from app.services.balance.kernel import GasTotals, OpeningContext, ReactorRecord, Refusal, Series
from app.services.balance.run_facts import RunFacts
from app.services.scientific_methods import (
    Outcome,
    ResolvedEventInstant,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
)


@dataclass(frozen=True, slots=True)
class BalanceMethodDefinition:
    """A method's version, evaluator, and rules for admission and reduction."""

    version: int
    evaluate: Callable[[BalanceEvaluation, BalanceMethodDefinition], BalanceResult]
    reduce: (
        Callable[[ReactorRecord, float, float, BalanceParameters], BalanceReduction | Refusal]
        | None
    ) = None
    opening_role: BalanceRole | None = None
    species_keyed: bool = False
    opens_at_inoculation: bool = False
    censored_role: (
        Callable[[ScientificSpecV2, OpeningContext, Mapping[str, str | None]], BalanceRole | None]
        | None
    ) = None
    logged_role: BalanceRole | None = None
    interval_covers: IntervalCovers | None = None
    interval_withheld: IntervalWithheld | None = None


@dataclass(frozen=True, slots=True)
class BalanceEvaluation:
    """The inputs available to a method evaluating one run."""

    spec: ScientificSpecV2
    inputs: Mapping[str, RunEvaluationInput]
    identities: Mapping[UUID, MetricIdentity]
    species: Mapping[str, SpeciesIdentity]
    facts: RunFacts
    channels: Mapping[UUID, Series]
    gas_totals: GasTotals | None
    run_window: ResolvedInterval | None
    harvest: ResolvedEventInstant | Unresolved | None

    def empty_result(
        self, definition: BalanceMethodDefinition, *, run_id: UUID | None = None
    ) -> BalanceResult:
        """Check the input roles and run, then start a result for this method."""
        return BalanceResult(
            run_id=one_run(self.spec, self.inputs, run_id=run_id),
            method=self.spec.calculation.method,
            outcome=Outcome.MISSING,
            accounting={},
            interval_covers=definition.interval_covers,
            interval_withheld=definition.interval_withheld,
            operation_mode=self.facts.operation_mode,
        )
