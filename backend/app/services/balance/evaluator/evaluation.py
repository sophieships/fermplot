"""Resolved inputs and method definitions for evaluating a balance spec."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from uuid import UUID

from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity
from app.schemas.balance_specs import (
    BalanceParameters,
    BalanceRole,
    ScientificSpecV2,
    SpecificRateCalculation,
)
from app.services.balance.evaluator.admission import one_run
from app.services.balance.evaluator.results import (
    BalanceReduction,
    BalanceResult,
    IntervalCovers,
    IntervalWithheld,
)
from app.services.balance.kernel import (
    ElementClosure,
    GasTotals,
    OpeningContext,
    ReactorRecord,
    Refusal,
    Series,
)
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

    def account_for_record(
        self,
        result: BalanceResult,
        record: ReactorRecord,
        reduced: BalanceReduction | ElementClosure | Refusal,
    ) -> BalanceResult:
        """Count event times once even when both volume and assay clocks hit them."""
        facts = self.facts
        volume = self.channels.get(facts.volume.metric_id) if facts.volume else None
        samples = set(facts.sample_hours.intersection(volume.times_hours)) if volume else set()
        additions: set[float] = set()
        if not isinstance(reduced, Refusal) and result.method != "viable_cell_integrals:v1":
            start = reduced.start_hours
            if isinstance(reduced, BalanceReduction):
                additions.update(reduced.fitted_addition_times)
                if reduced.opening_amount is not None:
                    start = reduced.opening_amount.time_hours
            bounds = {start, reduced.end_hours}
            samples.update(time for time, _ in record.withdrawals or () if time in bounds)
            # Productivity always closes before the final harvest, under either order.
            harvest_bounds = {start} if result.method == "volumetric_productivity:v1" else bounds
            samples.update(time for time, _ in record.harvested if time in harvest_bounds)
            for role, feed in record.delivered_g.items():
                if isinstance(feed, Series) or result.method == "growth_rate_on_amounts:v1":
                    continue
                if isinstance(self.spec.calculation, SpecificRateCalculation) and role != "species":
                    continue
                additions.update(time for time, _ in feed if time in bounds)
        return replace(
            result,
            volume_source=record.volume.source if record.volume is not None else None,
            withdrawal_source=record.withdrawal_source,
            deliveries={
                **dict.fromkeys(record.delivered_g, ()),
                **{key: delivery.evidence for key, delivery in record.solution_deliveries.items()},
            },
            ignored_delivered_species=record.ignored_delivered_species,
            sample_order_assumption=facts.order_assumption(len(samples), len(additions)),
        )
