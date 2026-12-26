"""Exact natural settings and reproducible run order for experimental designs."""

from collections.abc import Collection
from decimal import Decimal
from fractions import Fraction
from random import Random

from app.core.numeric_coding import coded_coordinate
from app.core.study_levels import study_level_label
from app.schemas.design_planner import PlannerDesign, PlannerFactor, PlannerRun
from app.schemas.experiment_design import stored_decimal


def allowed(axis: PlannerFactor, value: Decimal) -> bool:
    """Check the declared grid and the exact database representation."""
    if not Decimal(axis.low) <= value <= Decimal(axis.high):
        return False
    if axis.step is not None and (value - Decimal(axis.low)) % Decimal(axis.step):
        return False
    try:
        stored_decimal(study_level_label(value), "Design settings")
    except ValueError:
        return False
    return True


def middle(axis: PlannerFactor) -> Decimal:
    """Return the exact midpoint before testing its representability."""
    return (Decimal(axis.low) + Decimal(axis.high)) / 2


def coded_value(axis: PlannerFactor, value: Decimal) -> float:
    """Center and scale the stored decimal exactly before conversion to binary64."""
    low, high = Fraction(axis.low), Fraction(axis.high)
    return coded_coordinate(value, (low + high) / 2, (high - low) / 2)


def interior_levels(axis: PlannerFactor, *, single_axis: bool) -> dict[float, Decimal]:
    """Keep a quadratic search on the exact equipment grid and honor reserved centers."""
    low, high = Decimal(axis.low), Decimal(axis.high)
    center = middle(axis)
    if not single_axis and allowed(axis, center):
        return {0.0: center}
    if axis.step is None:
        offset = (high - low) / 4
    else:
        step = Decimal(axis.step)
        intervals = (high - low) // step
        # Take the nearest noncentral pair, including on a grid with an odd interval count.
        offset = ((intervals - 1) // 2) * step
    return {
        coded_value(axis, value): value
        for value in (low + offset, high - offset)
        if low < value < high and allowed(axis, value)
    }


def run_sheet(
    request: PlannerDesign, rows: list[tuple[Decimal, ...]], center_orders: Collection[int]
) -> list[PlannerRun]:
    """Space designated centers separately from treatments repeated at the same values."""
    result = []
    for index, row in enumerate(rows, 1):
        result.append(
            PlannerRun(
                standard_order=index,
                settings={
                    axis.factor_id: study_level_label(value)
                    for axis, value in zip(request.factors, row, strict=True)
                },
                center=index in center_orders,
            )
        )
    Random(request.seed).shuffle(result)
    if request.placement == "spaced":
        centers = [row for row in result if row.center]
        rest = [row for row in result if not row.center]
        for i, center in enumerate(centers):
            position = ((2 * i + 1) * len(rows)) // (2 * len(centers))
            rest.insert(position, center)
        return rest
    return result
