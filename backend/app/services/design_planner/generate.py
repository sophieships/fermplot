"""Standard and exchange designs on the planner's coded factor levels."""

from itertools import combinations, combinations_with_replacement, product
from math import comb
from typing import NamedTuple

import numpy as np
from scipy.linalg import circulant, qr

from app.services.design_conditioning import column_normalized_svd
from app.services.design_planner.metrics import Blocks, Precision, Term, canonical, design_matrix

TARGET_WEIGHT = 0.85
# Refit near the cutoff, where rounding on the intact basis can change the decision.
CLEAR_RANK = 100


class _Choice(NamedTuple):
    criterion: float
    worst: float
    logdet: float
    integrated: float
    rows: np.ndarray


def _conference(order: int) -> np.ndarray:
    """Construct a Paley conference matrix of order 6, 8, 10 or 12."""
    values = np.arange(order - 1)
    if order == 10:
        # In GF(9) = GF(3)[i], i² = -1, the nonzero squares are ±1 and ±i.
        real, imag = np.divmod(values, 3)
        squares = (real[:, None] == real) | (imag[:, None] == imag)
    else:
        squares = np.isin((values[:, None] - values) % (order - 1), values**2 % (order - 1))
    matrix = np.ones((order, order))
    matrix[1:, 1:] = np.where(squares, 1, -1)
    np.fill_diagonal(matrix, 0)
    return matrix


def standard_designs(
    corners: np.ndarray, runs: int, centers: int, center_allowed: bool, *, followup: bool = False
) -> dict[str, np.ndarray]:
    """Return catalog layouts for a fixed number of non-center runs."""
    factors = corners.shape[1]
    options = {}
    if runs == len(corners):
        options["full_factorial"] = corners
    signs = {
        4: "++-",
        8: "+++-+--",
        12: "++-+++---+-",
        16: "++++-+-++--+---",
        20: "++--++++-+-+----++-",
    }
    if runs in signs and factors < runs and runs != len(corners):
        first = [1 if sign == "+" else -1 for sign in signs[runs]]
        rows = np.vstack((circulant(first).T, -np.ones(runs - 1)))
        options["plackett_burman"] = rows[:, :factors]
    if not center_allowed or factors == 1:
        return options
    axes = np.eye(factors)
    if followup and runs == 2 * factors:
        options["surface_points"] = np.vstack((axes, -axes))
    if runs == len(corners) + 2 * factors:
        options["face_centered_ccd"] = np.vstack((corners, axes, -axes))
    if factors == 3 and runs == 12 and centers:
        options["box_behnken"] = np.array(
            [row for row in product((-1, 0, 1), repeat=3) if row.count(0) == 1]
        )
    if runs in (12, 16, 20, 24) and centers and 4 <= factors <= runs // 2:
        base = _conference(runs // 2)[:, :factors]
        options["definitive_screening"] = np.vstack((base, -base))
    return options


def _start(fixed: np.ndarray, pool: np.ndarray, runs: int) -> np.ndarray:
    """Choose independent additions in the directions missing from fixed rows."""
    _, values, vectors = np.linalg.svd(fixed, full_matrices=len(fixed) < fixed.shape[1])
    rank = np.sum(values > values.max(initial=0) * max(fixed.shape) * np.finfo(float).eps)
    _, pivots = qr((pool @ vectors[rank:].T).T, mode="r", pivoting=True)
    return pivots[:runs]


def _gains(
    pool: np.ndarray,
    selected: np.ndarray,
    covariance: np.ndarray,
    weight: np.ndarray | int | None,
    terms: int,
) -> np.ndarray:
    """Score all one-row exchanges by the determinant lemma and Woodbury identity."""
    projected = pool @ covariance
    leverage = np.sum(projected * pool, axis=1)
    cross = projected[selected] @ pool.T
    keep = 1 - leverage[selected, None]
    add = 1 + leverage
    ratio = keep * add + cross**2
    if weight is None:
        return ratio - 1

    def reduction(weighted: np.ndarray, directions: np.ndarray) -> np.ndarray:
        variance = np.sum(weighted * directions, axis=1)
        gain = keep * variance + 2 * cross * (weighted[selected] @ directions.T)
        gain -= variance[selected, None] * add
        return np.divide(gain, ratio, out=np.full_like(gain, -np.inf), where=ratio > 1e-10)

    if isinstance(weight, int):
        column = projected[:, [weight]]
        target_gain = reduction(column, column) / covariance[weight, weight]
        factor = projected[:, 1:terms]
        full_gain = reduction(factor, factor) / np.trace(covariance[1:terms, 1:terms])

        # Cancellation on a nearly singular start can suggest a nonpositive variance.
        def log_ratio(gain: np.ndarray) -> np.ndarray:
            return np.log1p(-gain, out=np.full_like(gain, np.inf), where=gain < 1)

        return -TARGET_WEIGHT * log_ratio(target_gain) - (1 - TARGET_WEIGHT) * log_ratio(full_gain)
    return reduction(projected @ weight, projected)


def _repair_start(fixed: np.ndarray, pool: np.ndarray, selected: np.ndarray) -> np.ndarray:
    """Keep viable random rows and replace redundant ones with independent candidates."""
    rows = np.vstack((fixed, pool[selected]))
    missing = pool.shape[1] - np.linalg.matrix_rank(rows)
    if not missing:
        return selected
    keep = _start(fixed, pool[selected], len(selected) - missing)
    partial = selected[keep]
    additions = _start(np.vstack((fixed, pool[partial])), pool, missing)
    return np.concatenate((partial, additions))


def worst_variance(
    rows: np.ndarray,
    basis: np.ndarray,
    normalized_weights: np.ndarray,
    scales: np.ndarray,
    target: int,
    *,
    existing: int,
    cutoff: float,
) -> float:
    """Find the target variance after the worst loss of a proposed row, or infinity without rank.

    `basis` is U and `normalized_weights` is V/S from the column-normalized SVD of `rows`,
    `scales` holds the column norms used to normalize `rows`, and `cutoff` decided their rank.
    Losing run i with leverage h adds |z|²/(1 − h) to the trace of the inverse normalized
    information, for z = V/S uᵢ. The smallest singular value left is at least the inverse root of
    that trace. A run whose bound does not clear the cutoff is refitted with the rows ordered as
    they are scored.
    """
    width = rows.shape[1]
    if len(rows) == width:
        return np.inf
    proposed = basis[existing:]
    predicted = proposed @ basis.T
    own = np.arange(len(proposed)), np.arange(existing, len(basis))
    leverage = predicted[own]
    # Summing h(1 - h) over the other runs keeps the digits that 1 - h cancels.
    predicted[own] = 0
    others = np.sum(predicted**2, axis=1)
    coefficients = proposed @ normalized_weights.T
    scaled_trace = np.sum(normalized_weights**2) * others + leverage * np.sum(
        coefficients**2, axis=1
    )
    clear = others > (CLEAR_RANK * cutoff) ** 2 * scaled_trace
    target_scale = scales[target]
    target_weights = normalized_weights[target] / target_scale
    increase = leverage[clear] * (coefficients[clear, target] / target_scale) ** 2 / others[clear]
    # Near the cutoff a refit can round below the intact variance. Compare only losses.
    worst = target_weights @ target_weights + increase.max(initial=-np.inf)
    if not clear.all():
        ordered = canonical(rows, existing)
        for row in np.unique(rows[existing:][~clear], axis=0):
            index = existing + np.argmax((ordered[existing:] == row).all(axis=1))
            lost = Precision(np.delete(ordered, index, axis=0))
            if lost.rank < width:
                return np.inf
            worst = max(worst, lost.weights[target] @ lost.weights[target])
    return float(worst)


def _search(
    fixed: np.ndarray,
    pool: np.ndarray,
    runs: int,
    target: int,
    *,
    existing: int,
    terms: int,
    noncenters: np.ndarray,
    moment: np.ndarray | None,
    standards: list[np.ndarray],
) -> dict[str, np.ndarray]:
    """Compare exchange finalists, restricting repeat and foldover remainders to distinct rows."""
    size, width = pool.shape
    rng = np.random.default_rng(1)
    permutation = rng.permutation(size)
    first = np.resize(permutation[_start(fixed, pool[permutation], min(runs, size))], runs)
    if np.linalg.matrix_rank(np.vstack((fixed, pool[first]))) < width:
        return {"targeted": first}
    replicated = moment is not None
    criteria: list[tuple[np.ndarray | int | None, int]]
    if replicated:
        criteria = [(target, 48), (None, 5), (moment, 5)]
    else:
        contrast = np.zeros((width, width))
        contrast[target, target] = 1
        criteria = [(contrast, 48)]

    budget = max(12, 80_000_000 // (size * width * (width + runs)))
    limit = min(1024, 8_000_000 // ((len(fixed) + runs) * width**2))
    exhaustive = comb(size + runs - 1 if replicated else size, runs) <= limit
    choices = []
    for weight, starts in criteria:
        if exhaustive:
            subsets = combinations_with_replacement if replicated else combinations
            initial = (np.array(ids) for ids in subsets(range(size), runs))
            steps = 0
            batch = runs
        else:
            trials = min(starts, max(3, budget // (4 * runs)))
            # Spread the same number of removal candidates across at least one step per run.
            batch = min(runs, budget // trials)
            steps = min(4 * runs, max(runs, budget // trials))
            initial = [first.copy(), *(sheet.copy() for sheet in standards)]
            initial.extend(
                _repair_start(fixed, pool, rng.choice(size, runs, replace=runs > size))
                for _ in range(trials - 1)
            )
        for selected in initial:
            stale = 0
            for step in range(steps + 1):
                rows = np.vstack((fixed, pool[selected]))
                svd = column_normalized_svd(rows)
                if svd.rank < width:
                    break
                normalized_weights = svd.vt.T / svd.singular
                weights = normalized_weights / svd.scales[:, None]
                covariance = weights @ weights.T
                if step < steps:
                    indices = np.arange(step * batch, (step + 1) * batch) % runs
                    gains = _gains(pool, selected[indices], covariance, weight, terms)
                    if not replicated:
                        gains[:, selected] = -np.inf
                    remove, add = np.unravel_index(np.argmax(gains), gains.shape)
                    if gains[remove, add] > 1e-10:
                        selected[indices[remove]] = add
                        stale = 0
                        continue
                    stale += batch
                    if stale < runs:
                        continue
                variance = covariance[target, target]
                # Every choice of a single run leaves the same rows after its loss.
                worst = 0.0
                if len(rows) > existing + 1:
                    worst = worst_variance(
                        rows,
                        svd.u,
                        normalized_weights,
                        svd.scales,
                        target,
                        existing=existing,
                        cutoff=svd.cutoff,
                    )
                logdet = 2 * (np.log(svd.singular).sum() + np.log(svd.scales).sum())
                integrated = np.sum(covariance * moment) if moment is not None else 0
                trace = np.trace(covariance[1:terms, 1:terms])
                criterion = (
                    variance**TARGET_WEIGHT * trace ** (1 - TARGET_WEIGHT)
                    if replicated
                    else variance
                )
                choices.append(_Choice(criterion, worst, logdet, integrated, selected))
                break
        if exhaustive:
            break

    if not choices:
        return {"targeted": first}
    # A center can restore rank without supplying a second non-center factor value.
    if not len(noncenters) or not np.ptp(noncenters, axis=0).all():
        covered = []
        for item in choices:
            levels = pool[item.rows, 1 : 1 + noncenters.shape[1]]
            if np.ptp(np.vstack((noncenters, levels)), axis=0).all():
                covered.append(item)
        choices = covered or choices
    targeted = choices
    if replicated:
        targeted = [item for item in choices if np.isfinite(item.worst)] or choices
    threshold = (1.01 if replicated else 1.001) * min(item.criterion for item in targeted)
    near = (item for item in targeted if item.criterion <= threshold)
    winner = min(near, key=lambda item: (item.worst, item.criterion, -item.logdet))
    if not replicated:
        return {"targeted": winner.rows}
    return {
        "targeted": winner.rows,
        "d_optimal": max(choices, key=lambda item: item.logdet).rows,
        "i_optimal": min(choices, key=lambda item: item.integrated).rows,
    }


def generate(
    grid: np.ndarray,
    terms: list[Term],
    column: int,
    count: int,
    centers: int,
    center_allowed: bool,
    interior: list[tuple[float, ...]],
    prior: np.ndarray,
    blocks: Blocks,
    noncenters: np.ndarray,
    alternatives: dict[str, np.ndarray],
    *,
    followup: bool,
) -> tuple[dict[str, np.ndarray], np.ndarray, dict[str, np.ndarray]]:
    """Return standard and search points plus exact source indices for historical settings."""
    factors = grid.shape[1]
    runs = count - centers
    if not runs:
        return {"targeted": np.empty((0, factors))}, np.empty((0, factors)), {}
    corners = grid[: 2**factors]
    options = standard_designs(corners, runs, centers, center_allowed, followup=followup)
    levels = [(-1.0, *values, 1.0) for values in interior]
    pool = np.asarray([row for row in product(*levels) if any(row)])
    origin = np.zeros((centers, factors))
    predictions = blocks.additions(design_matrix(grid, terms))
    standards = []
    if options:
        index = {tuple(row): i for i, row in enumerate(pool)}
        for sheet in options.values():
            points = list(map(tuple, sheet))
            if all(point in index for point in points):
                standards.append(np.array([index[point] for point in points]))
    fixed = blocks.combined(design_matrix(np.vstack((prior, origin)), terms))
    selections = _search(
        fixed,
        blocks.additions(design_matrix(pool, terms)),
        runs,
        column,
        existing=len(prior),
        terms=len(terms) + 1,
        noncenters=noncenters,
        moment=predictions.T @ predictions / len(predictions),
        standards=standards,
    )
    options.update({name: pool[ids] for name, ids in selections.items()})
    historical = {}
    for name, points in alternatives.items():
        copies, remainder = divmod(runs, len(points))
        indices = np.tile(np.arange(len(points)), copies)
        if remainder:
            candidates = blocks.additions(design_matrix(points, terms))
            selected = _search(
                np.vstack((fixed, candidates[indices])),
                candidates,
                remainder,
                column,
                existing=len(prior),
                terms=len(terms) + 1,
                noncenters=np.vstack((noncenters, points[indices])),
                moment=None,
                standards=[],
            )
            indices = np.concatenate((indices, selected["targeted"]))
        historical[name] = indices
    return options, pool, historical
