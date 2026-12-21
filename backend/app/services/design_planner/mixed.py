"""Cross standard numeric layouts with one categorical factor and score fixed contrasts."""

from decimal import Decimal
from itertools import combinations, product
from math import prod
from uuid import UUID

import numpy as np
from pydantic import MISSING

from app.schemas.design_planner import (
    ContrastPoint,
    MixedAssessment,
    MixedComparison,
    MixedMetrics,
    PlannerCategory,
    PlannerProposal,
    PlannerRequest,
    PlannerRun,
    PointSupport,
    SettingLoss,
)
from app.services.design_planner.generate import standard_designs
from app.services.design_planner.metrics import Precision, Term, pointwise_power, prediction_points
from app.services.design_planner.settings import middle, run_sheet
from app.services.effects.fit import TOLERANCE as SUPPORT_TOLERANCE
from app.services.effects.fit import EffectsDesign


def _layouts(request: PlannerRequest, center_allowed: bool) -> dict[str, np.ndarray]:
    q = len(request.factors)
    corners = prediction_points(q, "main_effects")[:-1]
    layouts = {}
    if q == 1 or request.model != "full_quadratic":
        layouts["crossed_factorial"] = corners
    if q > 1 and center_allowed:
        size = len(corners) + 2 * q
        layouts["crossed_face_centered_ccd"] = standard_designs(corners, size, 0, True)[
            "face_centered_ccd"
        ]
        if q == 3 and request.centers:
            layouts["crossed_box_behnken"] = standard_designs(corners, 12, 1, True)["box_behnken"]
    return layouts


def _comparisons(
    request: PlannerRequest, category: PlannerCategory, terms: list[Term]
) -> list[MixedComparison]:
    """Name every fitted term and the conditional comparisons at each axis endpoint."""
    ids = request.factor_ids()
    pairs = [
        category.pair if category.pair is not None and set(category.pair) == {a, b} else [b, a]
        for a, b in combinations(category.levels, 2)
    ]
    comparisons = []
    for indices in terms:
        term = [ids[i] for i in indices]
        if category.factor_id in term:
            for pair in pairs:
                comparisons.append(MixedComparison(term=term, levels=pair, at={}))
                if len(term) == 1:
                    for axis in request.factors:
                        for endpoint in ("low", "high"):
                            comparisons.append(
                                MixedComparison(
                                    term=term, levels=pair, at={axis.factor_id: endpoint}
                                )
                            )
        else:
            comparisons.append(MixedComparison(term=term, levels=[], at={}))
            if len(term) == 1:
                comparisons.extend(
                    MixedComparison(term=term, levels=[level], at={}) for level in category.levels
                )
    target = MixedComparison(
        term=[ids[i] for i in request.term_indices(request.term)], levels=category.pair or [], at={}
    )
    comparisons.remove(target)
    comparisons.insert(0, target)
    return comparisons


def _points(
    comparison: MixedComparison, axes: list[UUID], category: PlannerCategory
) -> list[ContrastPoint]:
    """Expand an estimand into signed fitted means before looking at replication or loss."""
    choices = []
    for axis in axes:
        if axis in comparison.at:
            choices.append([(1 if comparison.at[axis] == "high" else -1, 1.0)])
        elif comparison.term.count(axis) == 2:
            choices.append([(-1, 0.5), (1, 0.5), (0, -1.0)])
        elif axis in comparison.term:
            choices.append([(-1, -1.0), (1, 1.0)])
        else:
            choices.append([(0, 1.0)])
    labels = comparison.levels or category.levels
    weights = [1.0, -1.0] if len(comparison.levels) == 2 else [1 / len(labels)] * len(labels)
    return [
        ContrastPoint(
            level=label,
            codes={axis: code for axis, (code, _) in zip(axes, row, strict=True)},
            weight=weight * prod(multiplier for _, multiplier in row),
        )
        for label, weight in zip(labels, weights, strict=True)
        for row in product(*choices)
    ]


def _support(fit: Precision, matrix: np.ndarray, points: np.ndarray) -> list[PointSupport]:
    """Apply the Effects leverage check to estimable means under the original coding."""
    # A full crossing leaves every label and both global endpoints after any one cell loss.
    maximum = np.sum(fit.fitted_space**2, axis=1).max()
    leverage = np.sum((points @ fit.weights) ** 2, axis=1)
    result: list[PointSupport] = []
    for row, estimable, h in zip(points, fit.estimable(points), leverage, strict=True):
        if not estimable:
            result.append("not_estimable")
        elif h > maximum * (1 + SUPPORT_TOLERANCE):
            result.append("hidden_extrapolation")
        elif np.any(np.all(matrix == row, axis=1)):
            result.append("tested")
        else:
            result.append("untested")
    return result


def _assess(
    request: PlannerRequest,
    fit: Precision,
    matrix: np.ndarray,
    contrasts: np.ndarray,
    target_points: np.ndarray,
) -> MixedAssessment:
    se = request.noise * np.linalg.norm(contrasts @ fit.weights, axis=1)
    errors = [
        float(error) if ok else None for error, ok in zip(se, fit.estimable(contrasts), strict=True)
    ]
    power = None
    if fit.rank == matrix.shape[1] and errors[0] is not None:
        assert request.contrast_size is not MISSING
        power = pointwise_power(fit.df, request.contrast_size, errors[0])
    return MixedAssessment(
        rank=fit.rank,
        residual_df=fit.df,
        standard_errors=errors,
        target_estimable=errors[0] is not None,
        target_pointwise_power=power,
        target_support=_support(fit, matrix, target_points),
    )


def _score(
    request: PlannerRequest, category: PlannerCategory, runs: list[PlannerRun]
) -> MixedMetrics:
    """Use the actual sheet in standard order and retain its Effects basis for every refit."""
    ids = request.factor_ids()
    names = tuple(map(str, ids))
    settings = [run.settings for run in sorted(runs, key=lambda r: r.standard_order)]
    cells = [tuple(row[identity] for identity in ids) for row in settings]
    design = EffectsDesign(
        [(None, cell) for cell in cells],
        names,
        names[:-1],
        interactions=request.model != "main_effects",
        quadratic=request.model == "full_quadratic",
    )
    selected = request.term_indices(request.interaction_factor_ids)
    columns = [0]
    terms = []
    for i, term in enumerate(design.terms):
        if len(term) == 1 or not selected or term == selected:
            columns.extend(design.columns(i))
            terms.append(term)
    matrix = np.array([design.row(dict(enumerate(cell))) for cell in cells])[:, columns]
    comparisons = _comparisons(request, category, terms)

    def rows(points: list[ContrastPoint]) -> np.ndarray:
        return np.array(
            [design.row(dict(enumerate((*point.codes.values(), point.level)))) for point in points]
        )[:, columns]

    target = _points(comparisons[0], ids[:-1], category)
    target_rows = rows(target)
    contrasts = [np.array([point.weight for point in target]) @ target_rows]
    for comparison in comparisons[1:]:
        points = _points(comparison, ids[:-1], category)
        contrasts.append(np.array([point.weight for point in points]) @ rows(points))
    vectors = np.array(contrasts)

    def assess(retained: np.ndarray) -> MixedAssessment:
        return _assess(request, Precision(retained), retained, vectors, target_rows)

    groups: dict[tuple[str, ...], list[int]] = {}
    for i, cell in enumerate(cells):
        groups.setdefault(cell, []).append(i)
    losses = []
    for group in groups.values():
        first = group[0]
        retained = np.delete(matrix, group, axis=0)
        fit = Precision(retained)
        all_runs = _assess(request, fit, retained, vectors, target_rows)
        losses.append(
            SettingLoss(
                settings=settings[first],
                replicates=len(group),
                one_run=all_runs if len(group) == 1 else assess(np.delete(matrix, first, axis=0)),
                all_runs=all_runs,
                support_after_all_runs_lost=_support(fit, retained, matrix[[first]])[0],
            )
        )
    return MixedMetrics(
        columns=len(columns),
        comparisons=comparisons,
        target_points=target,
        intact=assess(matrix),
        losses=losses,
    )


def mixed_proposals(
    request: PlannerRequest, category: PlannerCategory, center_allowed: bool
) -> list[PlannerProposal]:
    """Cycle complete crossings and distribute additional centers across real labels."""
    axes = [(Decimal(a.low), middle(a), Decimal(a.high)) for a in request.factors]
    treatments = request.count - request.centers
    proposals = []
    labels = category.levels
    for key, base in _layouts(request, center_allowed).items():
        if treatments < len(base) * len(labels):
            continue
        points = [
            tuple(axis[int(code) + 1] for axis, code in zip(axes, row, strict=True)) for row in base
        ]
        rows = [points[i // len(labels) % len(points)] for i in range(treatments)]
        rows.extend([tuple(axis[1] for axis in axes)] * request.centers)
        runs = run_sheet(request, rows, request.center_orders())
        for run in runs:
            index = run.standard_order - 1 - (treatments if run.center else 0)
            run.settings[category.factor_id] = labels[index % len(labels)]
        metrics = _score(request, category, runs)
        warnings = []
        if not metrics.intact.residual_df:
            warnings.append("No residual degrees of freedom remain for estimating noise.")
        elif metrics.intact.target_pointwise_power is None:
            warnings.append("Power is unavailable at this numerical scale.")
        proposals.append(
            PlannerProposal(
                key=key,
                runs=runs,
                metrics=None,
                mixed=metrics,
                shared_settings=0,
                alternative_phase=None,
                alternative_label=None,
                warnings=warnings,
                algorithm_version=1,
            )
        )
    return proposals
