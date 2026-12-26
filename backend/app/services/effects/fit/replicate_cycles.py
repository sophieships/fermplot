"""Independent evidence of residual variation in replicated settings."""

from collections import defaultdict
from collections.abc import Sequence
from fractions import Fraction
from functools import cached_property

from app.services.effects.fit.design import Level
from app.services.effects.fit.measurements import UnitMeans

LOG_STEP = Fraction(1, 10**40)


def spanning_forest(
    ends: list[tuple[int, int]], blocks: int
) -> tuple[list[int], list[tuple[int, int, int]]]:
    """Join blocks to settings through their units.

    Returns the root block of each connected group, then the known node, new node
    and unit of each joining link in the order that reaches them.
    """
    links = defaultdict(list)
    for unit, (block, setting) in enumerate(ends):
        links[block].append((setting, unit))
        links[setting].append((block, unit))
    roots, forest, reached = [], [], set()
    for root in range(blocks):
        if root in reached:
            continue
        roots.append(root)
        reached.add(root)
        group = [root]
        for known in group:
            for node, unit in links[known]:
                if node not in reached:
                    reached.add(node)
                    group.append(node)
                    forest.append((known, node, unit))
    return roots, forest


def _cycle_sums(
    values: Sequence[Fraction], ends: list[tuple[int, int]], forest: list[tuple[int, int, int]]
) -> list[Fraction]:
    """Subtract one offset per block and setting, leaving zero on the forest.

    Each other unit closes one cycle and keeps its alternating sum. These sums are
    all zero only without replicate variation.
    """
    offsets: dict[int, Fraction] = defaultdict(Fraction)
    for known, node, unit in forest:
        offsets[node] = values[unit] - offsets[known]
    return [
        value - offsets[block] - offsets[setting]
        for value, (block, setting) in zip(values, ends, strict=True)
    ]


def replicate_differences(
    means: UnitMeans, ends: list[tuple[int, int]], forest: list[tuple[int, int, int]]
) -> tuple[list[Fraction], Fraction]:
    """Return exact cycle sums and their scale, or a zero scale for decimal closure."""
    # Unit logarithms are rounded to 40 places, so their sums can close only to that step.
    rounding = len(ends) * LOG_STEP if means.log_scale else Fraction(0)

    def largest(values: Sequence[Fraction]) -> tuple[list[Fraction], Fraction]:
        sums = _cycle_sums(values, ends, forest)
        size = max(map(abs, sums))
        return sums, size if size > rounding else Fraction(0)

    sums, scale = largest(means.represented)
    if scale and means.conversion is not None and not largest(means.recorded)[1]:
        scale = Fraction(0)
    return sums, scale


class Replicates:
    """Check for variation only when the fit would otherwise erase its residual."""

    def __init__(self, means: UnitMeans, cells: list[tuple[Level, ...]], offset: int) -> None:
        self.means, self.cells, self.offset = means, cells, offset

    @cached_property
    def variation(self) -> bool:
        settings = {}
        blocks = {}
        ends = []
        for cell in self.cells:
            block = blocks.setdefault(cell[: self.offset], len(blocks))
            setting = settings.setdefault(cell[self.offset :], len(settings))
            ends.append((block, -1 - setting))
        if len(settings) == len(self.cells):
            return False
        _, forest = spanning_forest(ends, len(blocks))
        return len(forest) < len(ends) and bool(replicate_differences(self.means, ends, forest)[1])
