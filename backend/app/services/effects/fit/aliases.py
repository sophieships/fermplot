"""Check omitted main effects for confounding and report omitted term aliases."""

import math
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations, product

import numpy as np

from app.schemas.study_effects import EffectsNumericCoding
from app.schemas.study_effects_screening import (
    EffectsAlias,
    EffectsAliasDiagnostics,
    EffectsAliasProjection,
    EffectsAliasShift,
    EffectsOmittedInteraction,
    EffectsOmittedMainEffect,
    EffectsOmittedSquare,
)
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.matrix import Refusal, RefusalReason, design_matrix
from app.services.effects.fit.ols import ROUNDING

type _Column = tuple[list[str], list[Level]]


@dataclass(frozen=True)
class OmittedTerms:
    """Sensitivity to omitted terms on the same rows."""

    interactions: tuple[EffectsOmittedInteraction, ...] = ()
    mains: tuple[EffectsOmittedMainEffect, ...] = ()
    squares: tuple[EffectsOmittedSquare, ...] = ()


def _normalize(matrix: np.ndarray) -> np.ndarray:
    centered = matrix - matrix.mean(axis=0)
    norms = np.linalg.norm(centered, axis=0)
    return np.divide(centered, norms, out=np.zeros_like(centered), where=np.ptp(matrix, axis=0) > 0)


def _numeric_contrast(
    cells: list[tuple[Level, ...]], variable: int, coding: EffectsNumericCoding
) -> np.ndarray:
    origin = Fraction(coding.center)
    centered = [Fraction(str(cell[variable])) - origin for cell in cells]
    denominator = math.lcm(*(value.denominator for value in centered))
    return np.array([[int(value * denominator)] for value in centered], dtype=object)


class _Projection:
    """Project omitted columns on the full-rank coded model using one factorization."""

    def __init__(self, matrix: np.ndarray, columns: list[_Column]) -> None:
        self.columns = columns
        self.first = next(i for i, (factors, _) in enumerate(columns) if factors)
        self.u, s, vt = np.linalg.svd(matrix, full_matrices=False)
        cutoff = s[0] * max(matrix.shape) * np.finfo(float).eps
        full_rank = len(s) == matrix.shape[1] and s[-1] > cutoff
        self.solve = (vt.T / s) @ self.u.T if full_rank else None

    def project(
        self,
        levels: list[Level],
        coded: np.ndarray,
        correlations: np.ndarray | None,
    ) -> EffectsAliasProjection | None:
        if self.solve is None:
            return None
        coefficients = self.solve @ coded
        coefficients[np.abs(coefficients) <= ROUNDING] = 0
        report = coefficients != 0
        if correlations is not None:
            report[self.first :] |= correlations != 0
        residual = coded - self.u @ (self.u.T @ coded)
        shifts = []
        for index in np.flatnonzero(report):
            factors, column_levels = self.columns[index]
            shifts.append(
                EffectsAliasShift(
                    factor=factors[0] if factors else None,
                    level=column_levels[0],
                    second_factor=factors[1] if len(factors) == 2 else None,
                    second_level=column_levels[1] if len(factors) == 2 else None,
                    coefficient=float(coefficients[index]),
                    correlation=(
                        float(correlations[index - self.first])
                        if factors and correlations is not None
                        else None
                    ),
                )
            )
        return EffectsAliasProjection(
            levels=levels,
            exactly_confounded=bool(np.linalg.norm(residual) <= ROUNDING * np.linalg.norm(coded)),
            shifts=shifts,
        )


def omitted_mains(design: EffectsDesign, cells: list[tuple[Level, ...]]) -> dict[int, np.ndarray]:
    """Build excluded columns in the planned coding, on the supplied units."""
    included = {term[0] for term in design.terms if len(term) == 1}
    return {
        i: np.array([design.basis(i, {i: cell[i]}) for cell in cells])
        for i in range(design.offset, len(design.variables))
        if i not in included
    }


def confounded_mains(
    design: EffectsDesign, matrix: np.ndarray, omitted: dict[int, np.ndarray]
) -> Refusal | None:
    """Identify exact dependencies between excluded mains and fitted factor terms."""
    varying = [i for i, values in omitted.items() if np.any(np.ptp(values, axis=0))]
    if not varying:
        return None
    z = _normalize(np.column_stack([omitted[i] for i in varying]))
    first = design.ends[0] if design.blocked else 1
    q, _ = np.linalg.qr(matrix)
    nuisance, factors = q[:, :first], q[:, first:]
    adjusted = z - nuisance @ (nuisance.T @ z)
    residual = adjusted - factors @ (factors.T @ adjusted)
    _, s, vt = np.linalg.svd(adjusted, full_matrices=False)
    _, r, rt = np.linalg.svd(residual, full_matrices=False)
    before, after = vt[s > ROUNDING], rt[r > ROUNDING]
    if len(after) >= len(before):
        return None
    # Remove dependencies internal to the excluded columns and directions still
    # identifiable after fitting. The lost row space names the affected columns.
    lost = before - (before @ after.T) @ after
    indices = np.repeat(varying, [omitted[i].shape[1] for i in varying])
    involved = np.unique(indices[np.linalg.norm(lost, axis=0) > ROUNDING])
    return Refusal(RefusalReason.OMITTED_FACTOR_CONFOUNDED, factors=design.names(involved.tolist()))


def _diagnostics(
    design: EffectsDesign,
    cells: list[tuple[Level, ...]],
    x: np.ndarray,
    omitted: dict[int, np.ndarray],
) -> dict[tuple[str, ...], EffectsAliasDiagnostics]:
    """Compute correlations and shifts in the same centered factor coordinates."""
    exact, contrasts, labels = [], [], []
    columns: list[_Column] = [([], [None])]
    if design.blocked:
        columns.extend(([], [level]) for level in design.variables[0][1:])
    model = [x[:, : len(columns)]]
    mains = {term[0]: i for i, term in enumerate(design.terms) if len(term) == 1}
    for index, name in enumerate(design.factors, start=design.offset):
        coding = design.coding[name]
        values = design.variables[index]
        basis = omitted[index] if index in omitted else x[:, design.columns(mains[index])]
        if isinstance(coding, EffectsNumericCoding):
            exact.append(_numeric_contrast(cells, index, coding))
            contrasts.append(basis)
            labels.append((None,))
        else:
            # Center over planned levels so missing responses cannot redefine an interaction.
            indicators = basis.astype(int) * len(values) - 1
            exact.append(indicators)
            contrasts.append(indicators)
            labels.append(values[1:])
        if index not in omitted:
            model.append(contrasts[-1])
            columns.extend(([name], [level]) for level in labels[-1])
    included = set()
    for term in design.terms:
        if len(term) == 2:
            a, b = (v - design.offset for v in term)
            included.add((a, b))
            names = list(design.names(term))
            columns.extend((names, list(levels)) for levels in product(labels[a], labels[b]))
            pair_columns = contrasts[a][:, :, None] * contrasts[b][:, None, :]
            model.append(pair_columns.reshape(len(x), -1))
    coded = np.column_stack(model)
    projection = _Projection(coded, columns)
    fitted = _normalize(coded[:, projection.first :])
    groups: dict[tuple[int, ...], list[tuple[tuple[str, str], list[Level], int]]] = defaultdict(
        list
    )
    results: dict[tuple[str, ...], EffectsAliasDiagnostics] = {}

    def excluded(names: tuple[str, ...], values: np.ndarray, levels: list[list[Level]]) -> None:
        diagnostics = results[names] = EffectsAliasDiagnostics(aliases=[])
        correlations = fitted.T @ _normalize(values)
        correlations[np.abs(correlations) <= ROUNDING] = 0
        for i, column_levels in enumerate(levels):
            column = values[:, i]
            result = projection.project(
                column_levels, column, correlations[:, i] if np.ptp(column) > 0 else None
            )
            if result is not None:
                diagnostics.projections.append(result)

    quadratic = any(a == b for a, b in included)
    for index in omitted:
        a = index - design.offset
        name = design.factors[a]
        if labels[a]:
            excluded((name,), contrasts[a], [[level] for level in labels[a]])
        if quadratic and index in design.codes and len(design.variables[index]) >= 3:
            excluded((name, name), contrasts[a] ** 2, [[None, None]])
    for a, b in combinations(range(len(design.factors)), 2):
        if (a, b) in included or not labels[a] or not labels[b]:
            continue
        names = (design.factors[a], design.factors[b])
        interaction = results[names] = EffectsAliasDiagnostics(aliases=[])
        for i, level_a in enumerate(labels[a]):
            products = contrasts[a][:, i, None] * contrasts[b]
            correlations = fitted.T @ _normalize(products)
            correlations[np.abs(correlations) <= ROUNDING] = 0
            full = np.abs(correlations) >= 1 - ROUNDING
            correlations[full] = np.sign(correlations[full])
            exact_products = exact[a][:, i, None] * exact[b]
            for j, level_b in enumerate(labels[b]):
                pair = [level_a, level_b]
                for index in np.flatnonzero(correlations[:, j]):
                    with_factors, with_levels = columns[projection.first + index]
                    interaction.aliases.append(
                        EffectsAlias(
                            levels=pair,
                            with_factors=with_factors,
                            with_levels=with_levels,
                            correlation=float(correlations[index, j]),
                            kind="full" if full[index, j] else "partial",
                        )
                    )
                result = projection.project(
                    pair,
                    products[:, j],
                    correlations[:, j] if np.ptp(products[:, j]) > 0 else None,
                )
                if result is not None:
                    interaction.projections.append(result)
                column = exact_products[:, j]
                centered = len(column) * column - column.sum()
                nonzero = np.flatnonzero(centered)
                if nonzero.size == 0:
                    continue
                sign = int(np.sign(centered[nonzero[0]]))
                key = tuple(centered // (sign * math.gcd(*centered)))
                for other, other_pair, other_sign in groups[key]:
                    if other != names:
                        results[other].aliases.append(
                            EffectsAlias(
                                levels=other_pair,
                                with_factors=list(names),
                                with_levels=pair,
                                correlation=float(sign * other_sign),
                                kind="full",
                            )
                        )
                groups[key].append((names, pair, sign))
    return results


def omitted_terms(
    design: EffectsDesign,
    planned: list[tuple[Level, ...]],
    fitted: list[tuple[Level, ...]],
    matrix: np.ndarray | None,
) -> OmittedTerms | Refusal:
    """Check excluded factors on contributing units and compare aliases with the plan."""
    if len(design.factors) < 2:
        return OmittedTerms()
    x = design_matrix(design, fitted) if matrix is None else matrix
    omitted = omitted_mains(design, fitted)
    if refusal := confounded_mains(design, x, omitted):
        return refusal
    observed = _diagnostics(design, fitted, x, omitted)
    baseline = {}
    if len(planned) != len(fitted):
        baseline = _diagnostics(
            design, planned, design_matrix(design, planned), omitted_mains(design, planned)
        )
    return OmittedTerms(
        interactions=tuple(
            EffectsOmittedInteraction(
                factors=list(names),
                aliases=diagnostics.aliases,
                projections=diagnostics.projections,
                planned=baseline.get(names),
            )
            for names, diagnostics in observed.items()
            if len(names) == 2 and names[0] != names[1]
        ),
        squares=tuple(
            EffectsOmittedSquare(
                factors=list(names),
                aliases=[],
                projections=diagnostics.projections,
                planned=baseline.get(names),
            )
            for names, diagnostics in observed.items()
            if len(names) == 2 and names[0] == names[1]
        ),
        mains=tuple(
            EffectsOmittedMainEffect(
                factors=list(names),
                aliases=[],
                projections=diagnostics.projections,
                planned=baseline.get(names),
            )
            for names, diagnostics in observed.items()
            if len(names) == 1
        ),
    )
