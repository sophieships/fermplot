"""Measurement quality vocabulary, reading classification and validation flags."""

import math
from collections.abc import Mapping, Sequence
from typing import Any, Literal, TypedDict, get_args, overload

from app.kernel.refusals import Refusal, RefusalKind

MeasurementQuality = Literal["good", "suspect", "bad"]
# Widening this set changes every default plot and reduction at once
# (`docs/contracts/run-data.md`, "Quality selection").
SelectableQuality = Literal["good", "suspect"]
QUALITY_VALUES: tuple[MeasurementQuality, ...] = get_args(MeasurementQuality)
DEFAULT_QUALITY_FILTER: tuple[SelectableQuality, ...] = get_args(SelectableQuality)
ReadingClass = Literal["missing", "nonfinite", "finite"]
FLAGGED_QUALITIES = ("suspect", "bad")
INVALID_QUALITY_FILTER = "invalid_quality_filter"
VALIDATION_FLAG_SEVERITIES = ("info", "warn", "error")
ASSAY_QUALITY_BEFORE_RULES = "quality_before_metric_rules"


def classify_reading(value: float | None) -> ReadingClass:
    """Classify a stored number; None and NaN (the stored "no reading" marker) are missing."""
    if value is None or math.isnan(value):
        return "missing"
    if math.isinf(value):
        return "nonfinite"
    return "finite"


class ValidationFlag(TypedDict):
    """Structured validation flag payload recorded on channel rows and assay results."""

    rule: str
    severity: str
    message: str
    params: dict[str, Any]


def build_validation_flag(
    *,
    rule: str,
    severity: str,
    message: str,
    params: Mapping[str, Any] | None = None,
) -> ValidationFlag:
    """Build a contract-shaped validation flag after validating its fields."""
    return validate_validation_flag(
        {
            "rule": rule,
            "severity": severity,
            "message": message,
            "params": dict(params or {}),
        }
    )


def validate_quality_value(value: str | None) -> MeasurementQuality:
    """Validate a persisted measurement quality value."""
    if value is None:
        raise ValueError("quality must not be None")
    for quality in QUALITY_VALUES:
        if value == quality:
            return quality
    allowed = ", ".join(QUALITY_VALUES)
    raise ValueError(f"quality must be one of: {allowed} (got '{value}')")


def validate_validation_flag(flag: Mapping[str, Any]) -> ValidationFlag:
    """Validate a single validation flag object."""
    expected_keys = {"rule", "severity", "message", "params"}
    actual_keys = set(flag.keys())
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)
        extra = sorted(actual_keys - expected_keys)
        details = []
        if missing:
            details.append(f"missing keys: {', '.join(missing)}")
        if extra:
            details.append(f"unexpected keys: {', '.join(extra)}")
        suffix = f" ({'; '.join(details)})" if details else ""
        raise ValueError(
            f"validation_flags entries must use {{rule, severity, message, params}}{suffix}"
        )

    rule = flag["rule"]
    severity = flag["severity"]
    message = flag["message"]
    params = flag["params"]

    if not isinstance(rule, str) or not rule.strip():
        raise ValueError("validation_flags[].rule must be a non-empty string")
    if severity not in VALIDATION_FLAG_SEVERITIES:
        allowed = ", ".join(VALIDATION_FLAG_SEVERITIES)
        raise ValueError(f"validation_flags[].severity must be one of: {allowed}")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("validation_flags[].message must be a non-empty string")
    if not isinstance(params, dict):
        raise ValueError("validation_flags[].params must be an object")

    return {
        "rule": rule,
        "severity": severity,
        "message": message,
        "params": params,
    }


def validate_validation_flags(
    value: Sequence[Mapping[str, Any]] | None,
) -> list[ValidationFlag] | None:
    """Validate the normalized-row validation_flags payload."""
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(
            "validation_flags must be a list of {rule, severity, message, params} objects"
        )

    return [validate_validation_flag(flag) for flag in value]


def parse_quality_filter(value: str | None) -> tuple[MeasurementQuality, ...] | None:
    """Parse a comma-separated quality filter string."""
    if value is None:
        return None

    qualities = []
    for raw_quality in value.split(","):
        quality = raw_quality.strip()
        if not quality:
            continue
        validate_quality_value(quality)
        if quality not in qualities:
            qualities.append(quality)

    if not qualities:
        raise ValueError("quality filter must include at least one of good, suspect, bad")
    return normalize_quality_filter(qualities)


def requested_quality_filter(value: str | None) -> tuple[MeasurementQuality, ...] | None:
    """Parse a request's comma-separated ``quality`` filter.

    Raises:
        Refusal: ``422 invalid_quality_filter`` whose message names the refused value.
    """
    try:
        return parse_quality_filter(value)
    except ValueError as exc:
        message = str(exc)
        raise Refusal(RefusalKind.INVALID, INVALID_QUALITY_FILTER, message=message) from exc


@overload
def normalize_quality_filter(
    allowed_qualities: Sequence[str],
    *,
    default: Sequence[str] | None = None,
) -> tuple[MeasurementQuality, ...]: ...


@overload
def normalize_quality_filter(
    allowed_qualities: Sequence[str] | None,
    *,
    default: Sequence[str],
) -> tuple[MeasurementQuality, ...]: ...


@overload
def normalize_quality_filter(
    allowed_qualities: Sequence[str] | None,
    *,
    default: Sequence[str] | None = None,
) -> tuple[MeasurementQuality, ...] | None: ...


def normalize_quality_filter(
    allowed_qualities: Sequence[str] | None,
    *,
    default: Sequence[str] | None = None,
) -> tuple[MeasurementQuality, ...] | None:
    """Return a validated quality filter in canonical vocabulary order."""
    if allowed_qualities is None:
        if default is None:
            return None
        allowed_qualities = default

    qualities = []
    for quality in allowed_qualities:
        validate_quality_value(quality)
        if quality not in qualities:
            qualities.append(quality)

    if not qualities:
        raise ValueError("quality filter must include at least one of good, suspect, bad")
    return tuple(quality for quality in QUALITY_VALUES if quality in qualities)


def quality_matches_filter(
    quality: str | None,
    allowed_qualities: Sequence[str] | None,
) -> bool:
    """Return whether a row should be included for the requested quality filter."""
    if allowed_qualities is None:
        return True
    return quality in allowed_qualities
