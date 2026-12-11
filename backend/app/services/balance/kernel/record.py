"""The inputs of a reactor balance: canonical time series (g, cells, L, h) and one run's record.

The working volume arrives in one of four forms, and the form is its declared source; a
density arrives in one of three. The balance kernel reads them
(``docs/contracts/reactor-balance.md``, "Inputs").
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from itertools import pairwise
from typing import Annotated, ClassVar, TypedDict
from uuid import UUID

from app.core.feed_rates import RateBasis
from app.core.sample_order import DEFAULT_SAMPLE_ORDER
from app.core.sample_order import SampleOrder as SampleOrder
from app.schemas.choice_coverage import NotAChoice
from app.schemas.run_opening_amounts import RunOpeningAmountRead
from app.schemas.run_volumes import GasAndEvaporation


def require_number(value: object, name: str) -> None:
    """Raise ``ValueError`` unless the value is an int or a float, never a bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, not {type(value).__name__}")


def _require_finite(value: float, name: str) -> None:
    require_number(value, name)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


@dataclass(frozen=True)
class Series:
    """One channel's finite readings on its own clock, times in hours and never decreasing.

    A repeated time is accepted here and refused by the call that reads it.
    """

    times_hours: Sequence[float]
    values: Sequence[float]

    def __post_init__(self) -> None:
        """Store tuples; reject non-numbers, non-finite numbers, unequal lengths and disorder."""
        times, values = tuple(self.times_hours), tuple(self.values)
        if len(times) != len(values):
            raise ValueError("a series has one value per time")
        for number in (*times, *values):
            _require_finite(number, "a series reading")
        if any(b < a for a, b in pairwise(times)):
            raise ValueError("series times must not decrease")
        object.__setattr__(self, "times_hours", times)
        object.__setattr__(self, "values", values)

    @cached_property
    def first_repeated_time(self) -> float | None:
        """Cache the first duplicate outside the fields serialized as retained evidence."""
        return next((b for a, b in pairwise(self.times_hours) if a == b), None)

    @classmethod
    def from_points(cls, points: Iterable[tuple[float, float]]) -> Series:
        """Collect numeric observations in elapsed-hour order."""
        ordered = sorted(points, key=lambda point: point[0])
        return cls([time for time, _ in ordered], [value for _, value in ordered])


class VolumeSource(StrEnum):
    """Where a working volume comes from, declared by the form it arrives in."""

    MEASURED = "measured"
    WEIGHT_OVER_DENSITY = "weight_over_density"
    CONTROLLER = "controller"
    RECONSTRUCTED = "reconstructed"


class VolumeReading(StrEnum):
    """What a volume probe reads: the broth alone, or a level that the gas bubbles raise."""

    UNGASSED_VOLUME = "ungassed_volume"
    GASSED_LEVEL = "gassed_level"


class WithdrawalSource(StrEnum):
    """How a record counts sampling: a cumulative channel, a list of samples, or not at all."""

    CHANNEL = "channel"
    SAMPLES = "samples"
    NOT_SUPPLIED = "not_supplied"


class SpeciesSort(StrEnum):
    """How a species with no concentration is balanced.

    A flow-only species has no amount in the vessel. An unassayed species was put in, and
    nobody measures what is left.
    """

    FLOW_ONLY = "flow_only"
    UNASSAYED = "unassayed"


@dataclass(frozen=True, slots=True)
class DensitySeries:
    """Measured broth density in g/L, linear between its readings."""

    g_per_l: Series


@dataclass(frozen=True, slots=True)
class DensityValue:
    """One measured broth density in g/L, holding from ``start_hours`` to ``end_hours``."""

    g_per_l: float
    start_hours: float
    end_hours: float

    def __post_init__(self) -> None:
        """Reject a number that is not finite and a range that ends before it starts."""
        for value, name in (
            (self.g_per_l, "g_per_l"),
            (self.start_hours, "start_hours"),
            (self.end_hours, "end_hours"),
        ):
            _require_finite(value, name)
        if self.start_hours > self.end_hours:
            raise ValueError("a density value's range must not end before it starts")


@dataclass(frozen=True, slots=True)
class DensityConstant:
    """A declared broth density in g/L, with ``source`` saying where the number comes from."""

    g_per_l: float
    source: str

    def __post_init__(self) -> None:
        """Reject a number that is not finite and a source with no text."""
        _require_finite(self.g_per_l, "g_per_l")
        if not self.source.strip():
            raise ValueError("a declared density states its source")


Density = DensitySeries | DensityValue | DensityConstant


@dataclass(frozen=True, slots=True)
class MeasuredVolume:
    """Working volume in litres from a level or volume probe, with what the probe reads."""

    source: ClassVar[VolumeSource] = VolumeSource.MEASURED
    litres: Series
    reading: VolumeReading

    def __post_init__(self) -> None:
        """Store the reading as its enum, so a misspelt reading fails here."""
        object.__setattr__(self, "reading", VolumeReading(self.reading))


@dataclass(frozen=True, slots=True)
class WeightOverDensity:
    """Working volume as the broth mass in grams on a tared scale over the broth density."""

    source: ClassVar[VolumeSource] = VolumeSource.WEIGHT_OVER_DENSITY
    broth_mass_g: Series
    density: Density

    def __post_init__(self) -> None:
        """Reject a density that is not one of the three forms; none is assumed."""
        if not isinstance(self.density, Density):
            raise ValueError("a density is a series, a value with its range or a declared constant")


@dataclass(frozen=True, slots=True)
class ControllerVolume:
    """Working volume in litres as the controller calculated it."""

    source: ClassVar[VolumeSource] = VolumeSource.CONTROLLER
    litres: Series


@dataclass(frozen=True, slots=True)
class ReconstructedVolume:
    """Rebuilt working volume with the inputs for any missing gas and evaporation terms.

    Evaporation is a cumulative gram series or a rate in g/h since elapsed hour zero.
    None means a declared channel is unavailable.
    """

    source: ClassVar[VolumeSource] = VolumeSource.RECONSTRUCTED
    litres: Series
    gas_and_evaporation: GasAndEvaporation
    carbon_dioxide_out_g: Series | None = None
    oxygen_in_g: Series | None = None
    density: Density | None = None
    broth_density: DensitySeries | None = None
    evaporation: Series | float | None = 0.0


WorkingVolume = MeasuredVolume | WeightOverDensity | ControllerVolume | ReconstructedVolume
Pairs = Sequence[tuple[float, float]]


def _pairs(pairs: Pairs) -> tuple[tuple[float, float], ...]:
    stored = tuple((time, amount) for time, amount in pairs)
    for number in (number for pair in stored for number in pair):
        _require_finite(number, "a time or an amount of a pair")
    return tuple(sorted(stored, key=lambda pair: pair[0]))


class SampleOrderAssumption(TypedDict):
    """Evidence that sample order was assumed for a run with coincident readings."""

    coincident_sample_times: Annotated[int, NotAChoice("Counts distinct recorded sample times.")]
    rule_id: Annotated[str, NotAChoice("Identifies the default rule that was applied.")]
    rule_version: Annotated[int, NotAChoice("Identifies the version of the applied rule.")]


@dataclass(frozen=True, slots=True)
class OpeningContext:
    """A run and its inoculation time, declarations, assay origins and substrate codes."""

    run_id: UUID
    inoculation_hours: float | None = None
    declarations: Mapping[str, RunOpeningAmountRead] = field(default_factory=dict)
    assay_origins: Mapping[str, Mapping[float, str]] = field(default_factory=dict)
    substrates: frozenset[str] = frozenset()
    inoculation_event_count: int = 0


@dataclass(frozen=True, slots=True)
class RateDeliveryEvidence:
    """The basis of a solution's integrated rate and initial volume used, if any."""

    solution: str
    rate_basis: RateBasis
    initial_volume_l: float | None = None


@dataclass(frozen=True, slots=True)
class SolutionDelivery:
    """Cumulative grams of a species, its source channels and any rate evidence."""

    grams: Series
    channels: Mapping[str, Series]
    evidence: tuple[RateDeliveryEvidence, ...] = ()


@dataclass(frozen=True, slots=True)
class ReactorRecord:
    """Everything one run contributes to a balance, keyed by the caller's species identity.

    ``volume`` is the working volume in the form that declares its source, ``None`` for a
    run without one. Analytical sampling is a cumulative ``sampled_volume_l`` channel
    or a list of ``withdrawals``. The ``harvested`` pairs hold partial and final harvests.
    ``withdrawal_source_override`` preserves the run's reported analytical sampling source
    when the only listed withdrawals are harvests.
    The ``final_harvest_hours`` bounds the balance window. ``sample_order`` places a
    reading relative to withdrawals and additions at its time.
    ``delivered_g`` holds per species the cumulative mass delivered or one (time, grams)
    pair per addition. ``charges_g`` holds the initial (time, grams) pairs per species, and
    ``removed_g`` the signed cumulative mass that left other than in samples; a species
    without one received or lost nothing. ``liquid_fractions`` puts a species'
    concentration per litre of liquid, and ``sorts`` declares a species with no
    concentration flow-only or unassayed.
    ``cell_densities_per_l`` holds count concentrations for viable-cell biomass.
    """

    volume: WorkingVolume | None
    concentrations_g_per_l: Mapping[str, Series]
    sampled_volume_l: Series | None = None
    withdrawals: Pairs | None = None
    delivered_g: Mapping[str, Series | Pairs] = field(default_factory=dict)
    removed_g: Mapping[str, Series] = field(default_factory=dict)
    liquid_fractions: Mapping[str, Series] = field(default_factory=dict)
    sorts: Mapping[str, SpeciesSort] = field(default_factory=dict)
    sample_order: SampleOrder = DEFAULT_SAMPLE_ORDER
    charges_g: Mapping[str, Pairs] = field(default_factory=dict)
    harvested: Pairs = ()
    final_harvest_hours: float | None = None
    sample_order_assumption: Annotated[
        SampleOrderAssumption | None, NotAChoice("Records why the run used the default order.")
    ] = None

    opening: OpeningContext | None = None
    solution_deliveries: Mapping[str, SolutionDelivery] = field(default_factory=dict)
    ignored_delivered_species: tuple[str, ...] = ()
    operation_mode: str | None = None
    cell_densities_per_l: Mapping[str, Series] = field(default_factory=dict)
    withdrawal_source_override: WithdrawalSource | None = None

    def __post_init__(self) -> None:
        """Store pairs in time order, normalize enum values and reject contradictions.

        Raises:
            ValueError: the volume declares no source, sampling is given both ways, a pair is
                not two finite numbers, a liquid fraction belongs to a species with no
                concentration, or a sort to a species with one.
        """
        if self.volume is not None and not isinstance(self.volume, WorkingVolume):
            raise ValueError("a working volume is one of the forms that declare its source")
        if self.sampled_volume_l is not None and self.withdrawals is not None:
            raise ValueError("sampling is a channel or a list of samples, not both")
        if self.withdrawals is not None:
            object.__setattr__(self, "withdrawals", _pairs(self.withdrawals))
        object.__setattr__(self, "harvested", _pairs(self.harvested))
        if self.final_harvest_hours is not None:
            _require_finite(self.final_harvest_hours, "final harvest time")
        delivered = {
            species: amounts if isinstance(amounts, Series) else _pairs(amounts)
            for species, amounts in self.delivered_g.items()
        }
        object.__setattr__(self, "delivered_g", delivered)
        charges = {species: _pairs(amounts) for species, amounts in self.charges_g.items()}
        object.__setattr__(self, "charges_g", charges)
        object.__setattr__(self, "sample_order", SampleOrder(self.sample_order))
        sorts = {species: SpeciesSort(sort) for species, sort in self.sorts.items()}
        object.__setattr__(self, "sorts", sorts)
        concentrations = self.concentrations_g_per_l
        if any(species not in concentrations for species in self.liquid_fractions):
            raise ValueError("a liquid fraction belongs to a species with a concentration")
        if any(species in concentrations for species in sorts):
            raise ValueError("only a species with no concentration is flow-only or unassayed")

    @property
    def withdrawal_source(self) -> WithdrawalSource:
        """How this record counts sampling."""
        if self.sampled_volume_l is not None:
            return WithdrawalSource.CHANNEL
        if self.withdrawal_source_override is not None:
            return self.withdrawal_source_override
        if self.withdrawals is None and not self.harvested:
            return WithdrawalSource.NOT_SUPPLIED
        return WithdrawalSource.SAMPLES

    @property
    def missing_outflow_terms(self) -> tuple[str, ...]:
        """Return the closure term needed for a declared continuous liquid outflow."""
        return ("liquid_outflow",) if self.operation_mode in {"continuous", "perfusion"} else ()
