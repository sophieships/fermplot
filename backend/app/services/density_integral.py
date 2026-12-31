"""Conditional trapezoids on recorded times, with no estimated crossing times."""

from itertools import pairwise

from app.schemas.retained_inputs import CalculationEvidence
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import AcquisitionRead
from app.services.calculated_series import index_readings
from app.services.scientific_outcomes import ReasonCode
from app.services.timed_calculations import concentration_area, meets, timed_rows


def gated_area(
    spec: ScientificSpecV1,
    evidence: CalculationEvidence,
    acquisition: AcquisitionRead,
    partner: AcquisitionRead,
) -> float | ReasonCode:
    """Admit whole intervals with an observed qualifying percent at both ends."""
    formula = spec.formula
    assert formula and formula.right and formula.comparison
    assert formula.threshold is not None and formula.gap_hours is not None
    first, second = acquisition.native_origin, partner.native_origin
    by_sample = spec.input.source_kind == formula.right.input.source_kind == "assay_results"
    if not by_sample and first != second and "source_relative" in {first.kind, second.kind}:
        return ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE
    utc = acquisition.id != partner.id and "absolute_utc" in {first.kind, second.kind}
    rule = "same sample" if by_sample else "same UTC instant" if utc else "exact time"
    evidence.formula += f" · {rule}"
    a = index_readings(evidence.left, by_sample, utc)
    b = index_readings(evidence.right, by_sample, utc)
    qualifying: set[float] = set()
    for key in a.keys() | b.keys():
        xs, ys = a[key], b[key]
        if len(xs) != 1 or len(ys) != 1:
            reason = "ambiguous_partner" if max(len(xs), len(ys)) > 1 else "unmatched"
            for row in (*xs, *ys):
                row.reason = reason
            continue
        x, y = xs[0], ys[0]
        if y.value is None or not 0 <= y.value <= 100:
            y.reason = "invalid_viability_percent"
        elif x.hours is not None and meets(y.value, formula.threshold, formula.comparison):
            qualifying.add(x.hours)
    data = timed_rows(evidence.left)
    if isinstance(data, ReasonCode):
        return data
    if any(row.reason is not None for row in evidence.right):
        return ReasonCode.INCOMPLETE_SEQUENCE
    total = concentration_area(evidence.left, formula.gap_hours, True, qualifying=qualifying)
    if isinstance(total, ReasonCode):
        return total
    included = 0
    for (start, _), (end, _) in pairwise(data):
        if start in qualifying and end in qualifying:
            included += 1
    evidence.formula += f" · integrated {included} of {len(data) - 1} intervals"
    if not included:
        return ReasonCode.THRESHOLD_NOT_REACHED
    for row in evidence.left:
        if row.hours not in qualifying:
            row.reason = "viability_condition_not_met"
    return total
