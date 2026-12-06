"""Design generators and the input conventions shared by the reference fits."""

from decimal import Decimal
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
    """Develop a quadratic-residue generator row by cyclic shifts and append its pole."""
    if runs not in (12, 20):
        raise ValueError("The reference includes the 12- and 20-run Plackett–Burman designs")
    order = runs - 1
    residues = {value * value % order for value in range(1, order)}
    row = np.array([-1 if value in residues else 1 for value in range(order)])
    return np.vstack([*(np.roll(row, shift) for shift in range(order)), -np.ones(order, int)])


def monomial_columns(values, terms):
    """Evaluate monomials with exponent vectors as keys."""
    return np.column_stack([(values**powers).prod(axis=1) for powers in terms])


def divides(divisor, dividend):
    """Report whether a monomial divides another monomial."""
    return all(a <= b for a, b in zip(divisor, dividend, strict=True))


def alias_rows(pairs):
    """Index nonzero alias entries by their row and column terms."""
    rows = {}
    for (left, right), value in pairs.items():
        rows.setdefault(left, {})[right] = value
    return rows


class Design:
    """One fixture model in natural and coded coordinates."""

    def __init__(self, inputs, model):
        self.family = inputs["design"]
        self.level = inputs["test_level"]
        self.power = inputs["power"]
        self.factors = [factor["name"] for factor in inputs["factors"]]
        self.categorical = np.array(
            [
                name in model.get("categorical", []) or factor["kind"] == "categorical"
                for name, factor in zip(self.factors, inputs["factors"], strict=True)
            ]
        )
        units = inputs["units"]
        planned = [tuple(map(Decimal, unit["levels"])) for unit in units]
        fitted = [unit["response"] is not None for unit in units]
        self.points = [point for point, keep in zip(planned, fitted, strict=True) if keep]
        self.y = np.array([unit["response"] for unit in units if unit["response"] is not None])
        self.missing = [unit["id"] for unit in units if unit["response"] is None]
        self.blocks = [unit["block"] for unit in units if unit["response"] is not None]
        block_levels = sorted(set(self.blocks))
        self.block = np.array([label == block_levels[-1] for label in self.blocks], dtype=float)
        blocked = len(block_levels) > 1
        if len(block_levels) > 2:
            raise ValueError("The reference models support up to two blocks")

        natural, coded, midpoints, half_ranges = [], [], [], []
        for index, levels in enumerate(zip(*planned, strict=True)):
            lower, upper = min(levels), max(levels)
            midpoint, half_range = (lower + upper) / 2, (upper - lower) / 2
            values = [point[index] for point in self.points]
            if self.categorical[index]:
                if len(set(levels)) != 2:
                    raise ValueError("The reference models support two-level categorical factors")
                values = [Decimal(value == upper) for value in values]
                midpoint, half_range = Decimal(0), Decimal(1)
            natural.append([float(value) for value in values])
            coded.append([float((value - midpoint) / half_range) for value in values])
            midpoints.append(float(midpoint))
            half_ranges.append(float(half_range))
        if blocked:
            natural.append(self.block)
            coded.append(self.block)
            midpoints.append(0.0)
            half_ranges.append(1.0)
        self.natural, self.coded = np.array(natural).T, np.array(coded).T
        self.midpoints, self.half_ranges = np.array(midpoints), np.array(half_ranges)
        numeric = np.flatnonzero(~self.categorical)
        self.centers = (
            (self.coded[:, numeric] == 0).all(axis=1)
            if numeric.size
            else np.zeros(len(self.y), bool)
        )
        self.curvature = self.centers.any() and all(
            set(self.coded[~self.centers, index]) == {-1, 1} for index in numeric
        )

        basis = [tuple(row) for row in np.eye(self.coded.shape[1], dtype=int)]
        self.main = dict(zip(self.factors, basis[: len(self.factors)], strict=True))
        self.interactions = {
            f"{a}:{b}": tuple(i + j for i, j in zip(self.main[a], self.main[b], strict=True))
            for a, b in combinations(self.main, 2)
        }
        self.terms = {"intercept": (0,) * len(basis)}
        if blocked:
            self.terms["block"] = basis[-1]
        self.terms.update(self.main)
        if model["terms"] != "main":
            for name in model.get("interactions", self.interactions):
                self.terms[name] = self.interactions[name]
        if model["terms"] == "quadratic":
            for index in numeric:
                self.terms[f"{self.factors[index]}^2"] = tuple(2 * power for power in basis[index])

    def effect_points(self):
        """Return coded endpoint pairs for numeric ranges and categorical marginal effects."""
        middle = np.zeros(self.coded.shape[1])
        middle[: len(self.factors)] = self.categorical * 0.5
        if middle.size > len(self.factors):
            middle[-1] = 0.5
        for index, name in enumerate(self.factors):
            endpoints = np.tile(middle, (2, 1))
            endpoints[:, index] = (0 if self.categorical[index] else -1, 1)
            yield name, endpoints

    def alias_pairs(self):
        """Return the alias pairs relevant to the screening and regular fraction designs."""
        if self.family == "plackett_burman":
            return list(product(self.main, self.interactions))
        if self.family == "regular_fraction":
            return list(combinations([*self.main, *self.interactions], 2))
        return []
