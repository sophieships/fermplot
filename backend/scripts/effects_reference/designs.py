"""Design generators and input conventions for the reference fits."""

from decimal import Decimal, InvalidOperation
from itertools import combinations, product

import numpy as np


def factorial(factors):
    """Return the corners of a two-level factorial in lexicographic order."""
    return np.array(list(product((-1, 1), repeat=factors)))


def fraction(independent, *generators):
    """Append generated columns given zero-based indices of independent factors."""
    base = factorial(independent)
    return np.column_stack([base, *(base[:, indices].prod(axis=1) for indices in generators)])


def plackett_burman(runs):
    """Develop the published generator by right cyclic shifts and append the minus row."""
    signs = {12: "++-+++---+-", 20: "++--++++-+-+----++-"}[runs]
    row = np.array([1 if sign == "+" else -1 for sign in signs])
    return np.vstack([*(np.roll(row, shift) for shift in range(runs - 1)), -np.ones(runs - 1, int)])


def composite(factors, alpha, centers):
    """Build a central composite design in factorial-step units."""
    axial = np.eye(factors, dtype=int).astype(object) * alpha
    return np.vstack([factorial(factors), axial, -axial, np.zeros((centers, factors), int)])


def box_behnken():
    """Return the twelve edge midpoints of the three-factor cube and three centers."""
    edges = [row for row in product((-1, 0, 1), repeat=3) if row.count(0) == 1]
    return np.array(edges + [(0, 0, 0)] * 3)


def definitive_screening(factors, extra_centers=0):
    """Fold a symmetric Paley conference matrix of order six and retain the used columns."""
    residues = {value**2 % 5 for value in range(1, 5)}
    conference = np.ones((6, 6), int)
    np.fill_diagonal(conference, 0)
    for i, j in combinations(range(5), 2):
        conference[i + 1, j + 1] = conference[j + 1, i + 1] = 1 if (i - j) % 5 in residues else -1
    return np.vstack([conference, -conference, np.zeros((1 + extra_centers, 6), int)])[:, :factors]


def monomial_columns(values, terms):
    """Evaluate monomials with exponent vectors as keys."""
    return np.column_stack([np.repeat(values, powers, axis=1).prod(axis=1) for powers in terms])


def divides(divisor, dividend):
    """Report whether a monomial divides another monomial."""
    return all(a <= b for a, b in zip(divisor, dividend, strict=True))


def alias_rows(pairs):
    """Index nonzero alias entries by their row and column terms."""
    rows = {}
    for (left, right), value in pairs.items():
        rows.setdefault(left, {})[right] = value
    return rows


def ordered_labels(levels):
    """Order levels numerically when all labels represent finite decimals."""
    texts = sorted(set(levels))
    try:
        decimals = [Decimal(text) for text in texts]
    except InvalidOperation:
        return texts
    if all(value.is_finite() for value in decimals):
        return sorted(texts, key=Decimal)
    return texts


def _indicators(values, levels):
    return np.array([[value == level for level in levels] for value in values], dtype=float)


class Design:
    """One fixture model in natural and coded coordinates."""

    def __init__(self, inputs, model):
        self.family = inputs["design"]
        self.level = inputs["test_level"]
        self.power = inputs["power"]
        self.log_scale = inputs.get("scale") == "log"
        self.factors = [factor["name"] for factor in inputs["factors"]]
        self.factor_categories = [
            factor["kind"] == "categorical" or factor["name"] in model.get("categorical", ())
            for factor in inputs["factors"]
        ]
        units = sorted(inputs["units"], key=lambda unit: unit["id"])
        fitted = [unit for unit in units if unit["response"] is not None]
        values = np.array([unit["response"] for unit in fitted], dtype=float)
        self.origin = values[0]
        self.y = values - self.origin
        if self.log_scale:
            reference = Decimal.from_float(self.origin)
            self.y = np.array([float((Decimal.from_float(v) / reference).ln()) for v in values])
            self.origin = float(reference.ln())
        self.missing = [unit["id"] for unit in units if unit["response"] is None]
        self.blocks = [unit["block"] for unit in fitted]
        self.block_levels = sorted(set(self.blocks))
        self.block = _indicators(self.blocks, self.block_levels[1:])

        natural, coded = [], []
        midpoints, half_ranges = [], []
        flags, parts, values_by_factor = [], [], []
        for index, name in enumerate(self.factors):
            values = [unit["levels"][index] for unit in fitted]
            levels = [unit["levels"][index] for unit in units]
            category = self.factor_categories[index]
            if category:
                labels = ordered_labels(levels)
                columns = _indicators(values, labels[1:])
                natural.extend(columns.T)
                coded.extend(columns.T)
                width = len(labels) - 1
                midpoints.extend([0.0] * width)
                half_ranges.extend([1.0] * width)
                parts.append([name] if width == 1 else [f"{name}[{level}]" for level in labels[1:]])
                values_by_factor.append(values)
            else:
                lower, upper = min(map(Decimal, levels)), max(map(Decimal, levels))
                midpoint, half_range = (lower + upper) / 2, (upper - lower) / 2
                decimals = list(map(Decimal, values))
                natural.append([float(value) for value in decimals])
                coded.append([float((value - midpoint) / half_range) for value in decimals])
                midpoints.append(float(midpoint))
                half_ranges.append(float(half_range))
                parts.append([name])
                values_by_factor.append(decimals)
            flags.extend([category] * len(parts[-1]))
        self.points = list(zip(*values_by_factor, strict=True))
        self.categorical = np.array(flags)
        self.numeric = np.flatnonzero(~self.categorical)
        self.factor_width = len(flags)
        block_width = self.block.shape[1]
        self.blocked = bool(block_width)
        natural.extend(self.block.T)
        coded.extend(self.block.T)
        midpoints.extend([0.0] * block_width)
        half_ranges.extend([1.0] * block_width)
        self.natural, self.coded = np.array(natural).T, np.array(coded).T
        self.midpoints, self.half_ranges = np.array(midpoints), np.array(half_ranges)
        numeric = self.numeric
        self.centers = (
            (self.coded[:, numeric] == 0).all(axis=1)
            if numeric.size
            else np.zeros(len(self.y), bool)
        )
        self.curvature = self.centers.any() and all(
            set(self.coded[~self.centers, index]) == {-1, 1} for index in numeric
        )

        basis = np.eye(self.coded.shape[1], dtype=int)
        self.parts = dict(zip(self.factors, parts, strict=True))
        axes = dict(zip([part for group in parts for part in group], basis, strict=False))
        self.main = {part: tuple(axis) for part, axis in axes.items()}
        pairs = {
            f"{a}:{b}": {
                f"{left}:{right}": tuple(axes[left] + axes[right])
                for left, right in product(self.parts[a], self.parts[b])
            }
            for a, b in combinations(self.factors, 2)
        }
        self.interactions = {name: power for pair in pairs.values() for name, power in pair.items()}
        self.squares = {
            f"{name}^2": tuple(2 * axes[name])
            for name, category in zip(self.factors, self.factor_categories, strict=True)
            if not category
        }
        width = len(self.factors) + 1
        factors = {
            name: row for name, row in zip(self.factors, np.eye(width, dtype=int), strict=False)
        }
        groups = {"intercept": (np.zeros(width), {"intercept": (0,) * len(basis)})}
        if self.blocked:
            labels = (
                ["block"]
                if block_width == 1
                else [f"block[{label}]" for label in self.block_levels[1:]]
            )
            groups["block"] = (
                np.eye(width)[-1],
                {
                    label: tuple(axis)
                    for label, axis in zip(labels, basis[self.factor_width :], strict=True)
                },
            )
        groups.update(
            {
                name: (factors[name], {part: self.main[part] for part in group})
                for name, group in self.parts.items()
            }
        )
        self.two_factor = monomial_columns(
            self.coded,
            [
                *(power for _, group in groups.values() for power in group.values()),
                *self.interactions.values(),
            ],
        )
        if model["terms"] != "main":
            for name in model.get("interactions", pairs):
                a, b = name.split(":")
                groups[name] = (factors[a] + factors[b], pairs[name])
        if model["terms"] == "quadratic":
            for term, power in self.squares.items():
                groups[term] = (2 * factors[term[:-2]], {term: power})

        self.groups, self.terms = {}, {}
        for name, (powers, columns) in groups.items():
            start = len(self.terms)
            self.terms.update(columns)
            self.groups[name] = (powers, list(range(start, len(self.terms))))

    def comparison(self, name):
        """Return Type II column sets with and without a term and its strict multiples."""
        term, tested = self.groups[name]
        lower = [
            i
            for powers, columns in self.groups.values()
            if not divides(term, powers)
            for i in columns
        ]
        return [*lower, *tested], lower, len(tested)

    def admission(self, x, rank):
        """Apply df before rank and retain an aliased interaction diagnostic."""
        result = {"n": len(x), "columns": x.shape[1], "family": self.family}
        dependent = next(
            (
                name
                for name, (_, group) in self.groups.items()
                if rank(x[:, : group[-1] + 1]) <= group[-1]
            ),
            None,
        )
        if len(x) <= x.shape[1]:
            result["refusal"] = "no_residual_degrees_of_freedom"
        elif dependent:
            result.update(refusal="rank_deficient", term=dependent)
        if dependent and ":" in dependent:
            result["aliased_interaction"] = dependent
        return result

    def screening(self):
        """Report whether the full two-factor model lacks estimability or residual df."""
        rows, columns = self.two_factor.shape
        return rows <= columns or bool(np.linalg.matrix_rank(self.two_factor) < columns)

    def effect_points(self):
        """Return range endpoints and high-versus-reference categorical contrasts."""
        middle = np.zeros(self.coded.shape[1])
        start = 0
        for name, category in zip(self.factors, self.factor_categories, strict=True):
            width = len(self.parts[name])
            if category:
                middle[start : start + width] = 1 / (width + 1)
            start += width
        middle[self.factor_width :] = 1 / len(self.block_levels)
        for name, category in zip(self.factors, self.factor_categories, strict=True):
            indices = [list(self.main).index(part) for part in self.parts[name]]
            for part, index in zip(self.parts[name], indices, strict=True):
                endpoints = np.tile(middle, (2, 1))
                endpoints[:, indices] = 0 if category else np.array([[-1], [1]])
                endpoints[1, index] = 1
                yield part, endpoints

    def curve_basis(self):
        """Keep an independent mean at every corner and use their mean at the center."""
        points = np.unique(self.coded[~self.centers, : self.factor_width], axis=0)
        rows = self.coded[:, : self.factor_width]
        weights = (rows[:, None, :] == points).all(axis=2).astype(float)
        same_category = (
            rows[self.centers][:, None, self.categorical] == points[:, self.categorical]
        ).all(axis=2)
        weights[self.centers] = same_category / same_category.sum(axis=1, keepdims=True).clip(min=1)
        return np.column_stack([weights, self.block])

    def alias_pairs(self):
        """Return the alias pairs relevant to the screening and regular fraction designs."""
        if self.family == "plackett_burman":
            return list(product(self.main, self.interactions))
        if self.family == "regular_fraction":
            return list(combinations([*self.main, *self.interactions], 2))
        if self.family == "definitive_screening":
            return [
                *product(self.main, self.interactions | self.squares),
                *combinations(self.squares, 2),
            ]
        return []

    def prediction_rows(self, points, *, natural=False, block=None):
        """Evaluate model rows for the named block or the equal-weight block mean."""
        points = np.atleast_2d(points)
        levels = self.block_levels
        indicators = np.full(len(levels) - 1, 1 / len(levels))
        if block is not None:
            indicators = np.asarray([level == block for level in levels[1:]], dtype=float)
            if block not in levels:
                raise ValueError(f"Unknown fitted block {block!r}")
        rows = np.column_stack(
            [points, np.broadcast_to(indicators, (len(points), len(indicators)))]
        )
        if natural:
            rows = self.midpoints + rows * self.half_ranges
        return monomial_columns(rows, self.terms.values())
