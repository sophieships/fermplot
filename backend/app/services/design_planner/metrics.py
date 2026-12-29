"""Prospective precision and power for coded experimental designs."""

import math
from dataclasses import dataclass
from itertools import combinations, product

import numpy as np
from scipy import stats

from app.schemas.design_planner import PlannerMetrics
from app.services.design_conditioning import column_normalized_svd

type Term = tuple[int, ...]
TOLERANCE = 1e-12
MAX_CONDITION = 100


def model_terms(factors: int, model: str, interaction: Term) -> list[Term]:
    """Return the factor terms in matrix order, excluding the intercept."""
    axes = range(factors)
    terms: list[Term] = [(i,) for i in axes]
    if model != "main_effects":
        terms.extend([tuple(sorted(interaction))] if interaction else combinations(axes, 2))
    if model == "full_quadratic":
        terms.extend((i, i) for i in axes)
    return terms


def design_matrix(x: np.ndarray, terms: list[Term]) -> np.ndarray:
    """Build the intercept and quantitative term columns from coded settings."""
    return np.column_stack([np.ones(len(x)), *(x[:, term].prod(axis=1) for term in terms)])


@dataclass(frozen=True)
class Blocks:
    """Use the proposed execution block as the reference for prediction and search."""

    prior: tuple[str, ...] = ()
    phase: str = ""

    @property
    def indicators(self) -> list[str]:
        return sorted(set(self.prior) - {self.phase})

    def additions(self, matrix: np.ndarray) -> np.ndarray:
        return np.pad(matrix, ((0, 0), (0, len(self.indicators))))

    def combined(self, matrix: np.ndarray) -> np.ndarray:
        rows = self.additions(matrix)
        for i, label in enumerate(self.indicators, matrix.shape[1]):
            rows[: len(self.prior), i] = np.asarray(self.prior) == label
        return rows


def prediction_points(factors: int, model: str) -> np.ndarray:
    """List corners, quadratic face centers, and the origin, in that order."""
    points = np.array(list(product((-1.0, 1.0), repeat=factors)))
    if model == "full_quadratic" and factors > 1:
        axes = np.eye(factors)
        points = np.vstack((points, axes, -axes))
    return np.vstack((points, np.zeros(factors)))


def _term_label(term: Term) -> str:
    if len(term) == 2 and term[0] == term[1]:
        return f"X{term[0] + 1}²"
    return " × ".join(f"X{i + 1}" for i in term)


def detection_power(df: int, delta: np.ndarray) -> np.ndarray:
    """Sum both noncentral t tails for a two-sided 5% test."""
    critical = stats.t.isf(0.025, df)
    # Beyond this bound, failing to reject requires a >10 SD normal error or
    # a residual SD over 10σ. Their combined probability is below half an ulp.
    rounds_to_one = np.isfinite(delta) & (np.abs(delta) >= 10 * (1 + critical))
    finite_tail = np.where(rounds_to_one, 0.0, delta)
    power = stats.nct.sf(critical, df, finite_tail) + stats.nct.sf(critical, df, -finite_tail)
    return np.where(rounds_to_one, 1.0, power)


def pointwise_power(df: int, effect: float, se: float) -> float | None:
    """Power for a single prespecified contrast when noise can be estimated."""
    if not df:
        return None
    power = float(detection_power(df, np.asarray(effect / se)))
    return power if math.isfinite(power) else None


class Precision:
    """Identify estimable contrasts and their standard errors from the column-normalized SVD."""

    def __init__(self, matrix: np.ndarray) -> None:
        svd = column_normalized_svd(matrix, full_vt=True)
        self.cutoff = svd.cutoff
        self.rank = svd.rank
        # Counting discarded directions would reject estimable contrasts in aliased designs.
        self.ill_conditioned = svd.ill_conditioned(MAX_CONDITION)
        self.df = len(matrix) - self.rank
        self.scales = svd.scales
        basis = svd.vt[: self.rank]
        self.fitted_space = svd.u[:, : self.rank]
        self.normalized_weights = basis.T / svd.singular[: self.rank]
        self.weights = self.normalized_weights / self.scales[:, None]
        # A coefficient is identifiable only when all null vectors leave it unchanged.
        self._null = svd.vt[self.rank :]
        self.confounded = np.linalg.norm(self._null, axis=0) > TOLERANCE

    def coefficient(
        self, column: int, noise: float, effect: float
    ) -> tuple[float | None, float | None]:
        """Return the assumed coefficient SE and power of a two-sided 5% t test."""
        if self.confounded[column]:
            return None, None
        se = noise * float(np.linalg.norm(self.weights[column]))
        if not se:
            return None, None
        return se, pointwise_power(self.df, effect, se)

    def estimable(self, rows: np.ndarray) -> np.ndarray:
        """Check contrasts against the null space even when the full fit is deficient."""
        if not self.confounded.any():
            return np.ones(len(rows), dtype=bool)
        scaled = rows[:, self.confounded] / self.scales[self.confounded]
        residual = np.linalg.norm(scaled @ self._null[:, self.confounded].T, axis=1)
        return residual <= TOLERANCE * np.maximum(1.0, np.linalg.norm(scaled, axis=1))

    def aliases(
        self, x: np.ndarray, terms: list[Term], column: int
    ) -> tuple[float | None, str | None, int | None]:
        """Project each omitted interaction onto the full model."""
        pairs = [pair for pair in combinations(range(x.shape[1]), 2) if pair not in terms]
        if not pairs or self.rank < len(self.weights):
            return None, None, None
        omitted = np.column_stack([x[:, i] * x[:, j] for i, j in pairs])
        coordinates = self.fitted_space.T @ omitted
        residuals = omitted - self.fitted_space @ coordinates
        exact = np.linalg.norm(residuals, axis=0) <= TOLERANCE * np.linalg.norm(omitted, axis=0)
        shifts = np.abs(self.weights[column] @ coordinates)
        shifts[shifts <= TOLERANCE] = 0
        largest = float(shifts.max())
        count = int(np.count_nonzero(exact))
        if largest == 0:
            return 0.0, None, count
        first = np.flatnonzero(largest - shifts <= TOLERANCE)[0]
        return largest, _term_label(pairs[first]), count

    def prediction_errors(
        self, rows: np.ndarray, noise: float
    ) -> tuple[float | None, float | None, float | None, float | None, float | None]:
        """Summarize the mean-response SE only over a fully estimable planning grid."""
        errors = noise * np.linalg.norm(rows @ self.weights, axis=1)
        reportable = (errors > 0) & self.estimable(rows)
        if not reportable.all():
            return None, None, None, None, float(errors[-1]) if reportable[-1] else None
        median, p90 = np.quantile(errors, (0.5, 0.9), method="linear")
        return (
            float(errors.mean()),
            float(median),
            float(p90),
            float(errors.max()),
            float(errors[-1]),
        )

    def max_vif(self, matrix: np.ndarray, terms: int) -> float | None:
        """Return the largest factor-term variance inflation."""
        if self.confounded.any():
            return None
        x = matrix[:, 1 : terms + 1]
        sums = ((x - x.mean(axis=0)) ** 2).sum(axis=0)
        variances = (self.weights[1 : terms + 1] ** 2).sum(axis=1)
        return float((sums * variances).max(initial=1))


def canonical(rows: np.ndarray, existing: int) -> np.ndarray:
    """Sort the proposed rows so SVD roundoff cannot change with the execution order."""
    additions = rows[existing:]
    return np.vstack((rows[:existing], additions[np.lexsort(additions.T[::-1])]))


def _loss(
    matrix: np.ndarray, column: int, noise: float, effect: float, existing: int
) -> tuple[bool | None, bool | None, float | None]:
    """Refit every distinct single-row loss with the same coding."""
    if len(matrix) == existing:
        return None, None, None
    survives = True
    full_rank = True
    powers = []
    _, indices = np.unique(matrix[existing:], axis=0, return_index=True)
    for index in indices:
        lost = Precision(np.delete(matrix, existing + index, axis=0))
        full_rank &= lost.rank == matrix.shape[1]
        if lost.ill_conditioned:
            survives = None
            continue
        if lost.confounded[column]:
            return False, False, None
        if lost.rank < matrix.shape[1]:
            continue
        _, power = lost.coefficient(column, noise, effect)
        if power is not None:
            powers.append(power)
    return survives, full_rank, min(powers) if len(powers) == len(indices) else None


def score(
    x: np.ndarray,
    terms: list[Term],
    column: int,
    predictions: np.ndarray,
    noise: float,
    effect: float,
    blocks: Blocks = Blocks(),
) -> PlannerMetrics | None:
    """Score a numeric design, returning None outside the conditioning limit."""
    existing = len(blocks.prior)
    x = canonical(x, existing)
    unseen = len(x) == existing and blocks.phase not in blocks.prior
    if unseen:
        blocks = Blocks(blocks.prior, min(blocks.prior))
    matrix = blocks.combined(design_matrix(x, terms))
    precision = Precision(matrix)
    if precision.ill_conditioned:
        return None
    se, power = precision.coefficient(column, noise, effect)
    survives, full_rank, worst_power = _loss(matrix, column, noise, effect, existing)
    mean = median = p90 = worst = center = None
    if not unseen:
        mean, median, p90, worst, center = precision.prediction_errors(
            blocks.additions(predictions), noise
        )
    shift, strongest, exact = precision.aliases(x, terms, column)
    labels = ["Intercept", *map(_term_label, terms)]
    labels.extend(f"Block {label or 'unlabeled'}" for label in blocks.indicators)
    return PlannerMetrics(
        rank=precision.rank,
        columns=matrix.shape[1],
        residual_df=precision.df,
        estimable=not precision.confounded[column],
        standard_error=se,
        power=power,
        worst_loss_estimable=survives,
        worst_loss_full_rank=full_rank,
        worst_loss_power=worst_power,
        max_vif=precision.max_vif(matrix, len(terms)),
        max_alias_shift=shift,
        strongest_alias=strongest,
        exact_alias_count=exact,
        mean_prediction_se=mean,
        median_prediction_se=median,
        p90_prediction_se=p90,
        worst_prediction_se=worst,
        center_prediction_se=center,
        confounded_terms=[labels[i] for i in np.flatnonzero(precision.confounded)],
    )
