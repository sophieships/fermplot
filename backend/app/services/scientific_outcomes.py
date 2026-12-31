"""Outcome codes shared by scalar scientific evaluation and its evidence."""

from collections.abc import Mapping
from enum import StrEnum

from app.services.balance.kernel import RefusalReason


class Outcome(StrEnum):
    """What one evaluation produced; only ``VALUE`` carries a number."""

    VALUE = "value"
    MISSING = "missing"
    INCOMPATIBLE = "incompatible"
    AMBIGUOUS = "ambiguous"


class ReasonCode(StrEnum):
    """Closed stable codes explaining every non-value outcome."""

    THRESHOLD_NOT_REACHED = "threshold_not_reached"
    CALCULATION_GAP = "calculation_gap"
    INCOMPLETE_SEQUENCE = "incomplete_sequence"
    ENDPOINT_MISSING = "endpoint_missing"
    POSITIVE_ENDPOINTS_REQUIRED = "positive_endpoints_required"
    SERIES_LIMIT = "series_limit"
    CALCULATION_CENSORED = "calculation_censored"
    ZERO_DIVISOR = "zero_divisor"
    INSUFFICIENT_RATE_OBSERVATIONS = "insufficient_rate_observations"
    DEGENERATE_RATE_TIME = "degenerate_rate_time"
    OUTPUT_UNIT_INCOMPATIBLE = "output_unit_incompatible"
    ACQUISITION_NONE_ELIGIBLE = "acquisition_none_eligible"
    ACQUISITION_AMBIGUOUS = "acquisition_ambiguous"
    ACQUISITION_BINDING_MISSING = "acquisition_binding_missing"
    PHASE_MISSING = "phase_missing"
    PHASE_REPEATED = "phase_repeated"
    PHASE_OPEN = "phase_open"
    PHASE_BINDING_MISSING = "phase_binding_missing"
    EVENT_MISSING = "event_missing"
    HARVEST_CONTINUOUS_RUN = "harvest_continuous_run"
    TITER_PARTNER_MISSING = "titer_partner_missing"
    TITER_PARTNER_AMBIGUOUS = "titer_partner_ambiguous"
    EVENT_REPEATED = "event_repeated"
    EVENT_UNTIMED = "event_untimed"
    EVENT_BINDING_MISSING = "event_binding_missing"
    EVENT_KIND_MISMATCH = "event_kind_mismatch"
    EVENT_SPAN_REVERSED = "event_span_reversed"
    NATIVE_TIME_FRAME_INCOMPATIBLE = "native_time_frame_incompatible"
    NO_ELIGIBLE_OBSERVATIONS = "no_eligible_observations"
    ENDPOINT_UNREADABLE = "endpoint_unreadable"
    ASSAY_NOT_DETECTED = "assay_not_detected"
    RESULT_CENSORED = "result_censored"
    NO_CANDIDATE_WITHIN_TOLERANCE = "no_candidate_within_tolerance"
    NON_FINITE_VALUE = "non_finite_value"
    UNTIMED_OBSERVATION = "untimed_observation"
    TIED_WINNING_TIME = "tied_winning_time"
    TIED_WINNING_CANDIDATE = "tied_winning_candidate"
    NO_VOLUME_CHANNEL = RefusalReason.NO_VOLUME_CHANNEL
    NO_ONLINE_BRACKET = RefusalReason.NO_ONLINE_BRACKET
    BRACKET_TOO_WIDE = RefusalReason.BRACKET_TOO_WIDE
    INSUFFICIENT_OBSERVATIONS = RefusalReason.INSUFFICIENT_OBSERVATIONS
    NO_SHARED_INTERVAL = RefusalReason.NO_SHARED_INTERVAL
    INOCULATION_EVENT_MISSING = RefusalReason.INOCULATION_EVENT_MISSING
    OPENING_AMOUNT_MISSING = RefusalReason.OPENING_AMOUNT_MISSING
    NON_POSITIVE_CONSUMPTION = RefusalReason.NON_POSITIVE_CONSUMPTION
    NON_POSITIVE_AMOUNT = RefusalReason.NON_POSITIVE_AMOUNT
    NON_POSITIVE_VOLUME = RefusalReason.NON_POSITIVE_VOLUME
    REPEATED_TIME = RefusalReason.REPEATED_TIME
    DECREASING_COUNTER = RefusalReason.DECREASING_COUNTER
    GASSED_LEVEL = RefusalReason.GASSED_LEVEL
    NO_OFFLINE_BRACKET = RefusalReason.NO_OFFLINE_BRACKET
    OUT_OF_RANGE = RefusalReason.OUT_OF_RANGE
    GAS_BASIS_UNRESOLVED = RefusalReason.GAS_BASIS_UNRESOLVED
    NON_POSITIVE_OUTLET_INERT = RefusalReason.NON_POSITIVE_OUTLET_INERT
    NON_POSITIVE_INPUT = RefusalReason.NON_POSITIVE_INPUT
    TOO_LITTLE_CONSUMED_TO_JUDGE = RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE
    END_MASS_NOT_INDEPENDENT = RefusalReason.END_MASS_NOT_INDEPENDENT
    BROTH_DENSITY_MISSING = RefusalReason.BROTH_DENSITY_MISSING
    DELIVERED_TWICE = RefusalReason.DELIVERED_TWICE
    BOTTLE_REVERSAL = RefusalReason.BOTTLE_REVERSAL
    SOLUTION_DELIVERIES_DISJOINT = "solution_deliveries_disjoint"
    PARTIAL_COVERAGE = "partial_coverage"
    CALIBRATION_MISSING = "calibration_missing"
    RESIDUAL_BELOW_QUANTIFICATION_LIMIT = "residual_below_quantification_limit"
    OUTPUT_UNIT_MISSING = "output_unit_missing"
    REPEATS_DISAGREE = "repeats_disagree"


REASON_OUTCOME: Mapping[ReasonCode, Outcome] = {
    ReasonCode.THRESHOLD_NOT_REACHED: Outcome.MISSING,
    ReasonCode.CALCULATION_GAP: Outcome.INCOMPATIBLE,
    ReasonCode.INCOMPLETE_SEQUENCE: Outcome.MISSING,
    ReasonCode.ENDPOINT_MISSING: Outcome.MISSING,
    ReasonCode.POSITIVE_ENDPOINTS_REQUIRED: Outcome.INCOMPATIBLE,
    ReasonCode.SERIES_LIMIT: Outcome.INCOMPATIBLE,
    ReasonCode.CALCULATION_CENSORED: Outcome.MISSING,
    ReasonCode.ZERO_DIVISOR: Outcome.INCOMPATIBLE,
    ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS: Outcome.MISSING,
    ReasonCode.DEGENERATE_RATE_TIME: Outcome.INCOMPATIBLE,
    ReasonCode.OUTPUT_UNIT_INCOMPATIBLE: Outcome.INCOMPATIBLE,
    ReasonCode.ACQUISITION_NONE_ELIGIBLE: Outcome.MISSING,
    ReasonCode.ACQUISITION_AMBIGUOUS: Outcome.AMBIGUOUS,
    ReasonCode.ACQUISITION_BINDING_MISSING: Outcome.INCOMPATIBLE,
    ReasonCode.PHASE_MISSING: Outcome.MISSING,
    ReasonCode.PHASE_REPEATED: Outcome.AMBIGUOUS,
    ReasonCode.PHASE_OPEN: Outcome.INCOMPATIBLE,
    ReasonCode.PHASE_BINDING_MISSING: Outcome.INCOMPATIBLE,
    ReasonCode.EVENT_MISSING: Outcome.MISSING,
    ReasonCode.HARVEST_CONTINUOUS_RUN: Outcome.MISSING,
    ReasonCode.TITER_PARTNER_MISSING: Outcome.MISSING,
    ReasonCode.TITER_PARTNER_AMBIGUOUS: Outcome.AMBIGUOUS,
    ReasonCode.EVENT_REPEATED: Outcome.AMBIGUOUS,
    ReasonCode.EVENT_UNTIMED: Outcome.INCOMPATIBLE,
    ReasonCode.EVENT_BINDING_MISSING: Outcome.INCOMPATIBLE,
    ReasonCode.EVENT_KIND_MISMATCH: Outcome.MISSING,
    ReasonCode.EVENT_SPAN_REVERSED: Outcome.INCOMPATIBLE,
    ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE: Outcome.INCOMPATIBLE,
    ReasonCode.NO_ELIGIBLE_OBSERVATIONS: Outcome.MISSING,
    ReasonCode.ENDPOINT_UNREADABLE: Outcome.MISSING,
    ReasonCode.ASSAY_NOT_DETECTED: Outcome.MISSING,
    ReasonCode.RESULT_CENSORED: Outcome.MISSING,
    ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE: Outcome.MISSING,
    ReasonCode.NON_FINITE_VALUE: Outcome.INCOMPATIBLE,
    ReasonCode.UNTIMED_OBSERVATION: Outcome.INCOMPATIBLE,
    ReasonCode.TIED_WINNING_TIME: Outcome.AMBIGUOUS,
    ReasonCode.INSUFFICIENT_OBSERVATIONS: Outcome.MISSING,
    ReasonCode.REPEATED_TIME: Outcome.AMBIGUOUS,
    ReasonCode.TIED_WINNING_CANDIDATE: Outcome.AMBIGUOUS,
}

UNIT_REASONS = frozenset({ReasonCode.OUTPUT_UNIT_INCOMPATIBLE})
ACQUISITION_REASONS = frozenset(
    {
        ReasonCode.ACQUISITION_NONE_ELIGIBLE,
        ReasonCode.ACQUISITION_AMBIGUOUS,
        ReasonCode.ACQUISITION_BINDING_MISSING,
    }
)
PHASE_REASONS = frozenset(
    {
        ReasonCode.PHASE_MISSING,
        ReasonCode.PHASE_REPEATED,
        ReasonCode.PHASE_OPEN,
        ReasonCode.PHASE_BINDING_MISSING,
        ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE,
    }
)
EVENT_REASONS = frozenset(
    {
        ReasonCode.EVENT_MISSING,
        ReasonCode.HARVEST_CONTINUOUS_RUN,
        ReasonCode.EVENT_REPEATED,
        ReasonCode.EVENT_UNTIMED,
        ReasonCode.EVENT_BINDING_MISSING,
        ReasonCode.EVENT_KIND_MISMATCH,
        ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE,
    }
)
