"""Principal components of a complete rectangle of run summaries."""

import numpy as np

from app.schemas.comparison_pca import PcaFit, PcaGap, PcaRequest, PcaVariable
from app.services.effects.fit.tolerances import ZERO_VARIANCE_RATIO


def principal_components(
    request: PcaRequest,
    options: dict[str, PcaVariable],
    values: dict[tuple[str, str], float],
    gaps: list[PcaGap],
) -> tuple[PcaFit | None, str | None]:
    """Fit the first two directions and reconstruct their displacement in input units."""
    excluded_runs = {gap.run_id for gap in gaps} if request.missing == "drop_runs" else set()
    excluded = {gap.variable for gap in gaps} if request.missing == "drop_variables" else set()
    runs = [str(key) for key in request.run_ids if str(key) not in excluded_runs]
    variables = [key for key in request.variables if key not in excluded]
    if gaps and request.missing == "review":
        return (
            None,
            "Values are missing. Remove the affected runs or variables, or choose what to drop.",
        )
    if len(runs) < 3:
        return (
            None,
            "PCA needs at least three complete runs. Add runs or remove incomplete variables.",
        )
    if len(variables) < 2:
        return None, "Select at least two complete numeric variables."
    matrix = np.array([[values[run, key] for key in variables] for run in runs], dtype=float)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            means = matrix.mean(axis=0)
            deviations = matrix.std(axis=0, ddof=1)
            # Averaging identical setpoints over different run lengths can leave rounding noise.
            constant = np.flatnonzero(deviations <= ZERO_VARIANCE_RATIO * abs(matrix).max(axis=0))
            if constant.size:
                labels = ", ".join(options[variables[i]].label for i in constant)
                return None, f"Remove constant variables or add runs where they vary ({labels})."
            scales = deviations if request.scaling == "unit_variance" else np.ones(len(variables))
            centered = (matrix - means) / scales
            _, singular, vectors = np.linalg.svd(centered, full_matrices=False)
            if singular[1] <= singular[0] * max(matrix.shape) * np.finfo(float).eps:
                return None, "Only one direction varies. Add a variable that changes independently."
            axes = vectors[:2].T
            # Two standardized variables tie in absolute loading up to SVD roundoff.
            magnitude = abs(axes)
            anchors = np.argmax(magnitude >= magnitude.max(axis=0) - 1e-12, axis=0)
            axes *= np.sign(axes[anchors, [0, 1]])
            scores = centered @ axes
            variance = (singular / singular[0]) ** 2
            reconstruction = scores @ axes.T
            residuals = np.linalg.norm(centered - reconstruction, axis=1)
            terms = centered * reconstruction
            projected = reconstruction * scales
            if not np.isfinite(projected).all() or not np.isfinite(terms).all():
                raise FloatingPointError
    except (FloatingPointError, np.linalg.LinAlgError):
        return None, "PCA could not resolve this range of values. Check units and extreme readings."
    return PcaFit(
        run_ids=runs,
        variables=variables,
        values=matrix.tolist(),
        means=means.tolist(),
        scales=scales.tolist(),
        explained=(variance[: min(len(runs) - 1, len(variables))] / variance.sum()).tolist(),
        scores=scores.tolist(),
        loadings=axes.tolist(),
        residual_distances=residuals.tolist(),
        distance_terms=terms.tolist(),
        projected_differences=projected.tolist(),
    ), None
