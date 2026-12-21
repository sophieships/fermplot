"""Refusal codes and input context for reactor balances."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class RefusalReason(StrEnum):
    """Closed stable codes for every way the balance declines to give a value."""

    NO_VOLUME_CHANNEL = "no_volume_channel"
    BROTH_DENSITY_MISSING = "broth_density_missing"
    NO_ONLINE_BRACKET = "no_online_bracket"
    BRACKET_TOO_WIDE = "bracket_too_wide"
    INSUFFICIENT_OBSERVATIONS = "insufficient_observations"
    NO_SHARED_INTERVAL = "no_shared_interval"
    INOCULATION_EVENT_MISSING = "inoculation_event_missing"
    OPENING_AMOUNT_MISSING = "opening_amount_missing"
    PRODUCTIVITY_OUTFLOW_MISSING = "productivity_outflow_missing"
    FINAL_HARVEST_WITHDRAWAL_MISSING = "final_harvest_withdrawal_missing"
    ANALYTICAL_WITHDRAWAL_MISSING = "analytical_withdrawal_missing"
    LIQUID_FRACTION_MISSING = "liquid_fraction_missing"
    NON_POSITIVE_CONSUMPTION = "non_positive_consumption"
    NON_POSITIVE_AMOUNT = "non_positive_amount"
    NON_POSITIVE_VOLUME = "non_positive_volume"
    REPEATED_TIME = "repeated_time"
    DECREASING_COUNTER = "decreasing_counter"
    GASSED_LEVEL = "gassed_level"
    NO_OFFLINE_BRACKET = "no_offline_bracket"
    OUT_OF_RANGE = "out_of_range"
    GAS_BASIS_UNRESOLVED = "gas_basis_unresolved"
    NON_POSITIVE_OUTLET_INERT = "non_positive_outlet_inert"
    NON_POSITIVE_INPUT = "non_positive_input"
    TOO_LITTLE_CONSUMED_TO_JUDGE = "too_little_consumed_to_judge"
    END_MASS_NOT_INDEPENDENT = "end_mass_not_independent"
    DELIVERED_TWICE = "delivered_twice"
    BOTTLE_REVERSAL = "bottle_reversal"


class Channel(StrEnum):
    """The kind of input series a refusal points at."""

    VOLUME = "volume"
    SAMPLED_VOLUME = "sampled_volume"
    CONCENTRATION = "concentration"
    DELIVERED = "delivered"
    REMOVED = "removed"
    LIQUID_FRACTION = "liquid_fraction"
    DENSITY = "density"


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why a quantity has no value, with the input and time that decided it when known.

    A segment wider than the cap is named by the two readings that bound it in place of a
    time.
    """

    reason: RefusalReason | str
    channel: Channel | None = None
    species: str | None = None
    time_hours: float | None = None
    segment_start_hours: float | None = None
    segment_end_hours: float | None = None
    run_id: UUID | None = None
    solution: str | None = None
    inoculation_event_count: int | None = None
    sources: tuple[str, ...] = ()
    size_g: float | None = None
