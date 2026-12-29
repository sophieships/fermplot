"""Column-normalized SVD conditioning for design matrices."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class ColumnNormalizedSVD:
    """Thin SVD of a design matrix with nonzero columns scaled to unit Euclidean norm."""

    scales: np.ndarray
    u: np.ndarray
    singular: np.ndarray
    vt: np.ndarray
    cutoff: float
    rank: int

    @property
    def condition(self) -> float | None:
        """Condition number on the retained rank, or None when rank is zero."""
        if not self.rank:
            return None
        return float(self.singular[0] / self.singular[self.rank - 1])

    def ill_conditioned(self, limit: float) -> bool:
        """Return whether the active normalized condition number exceeds `limit`."""
        return self.rank > 0 and bool(self.singular[0] > limit * self.singular[self.rank - 1])


def column_scales(matrix: np.ndarray) -> np.ndarray:
    """Return Euclidean column norms, replacing zero norms with 1.0."""
    norms = np.hypot.reduce(matrix, axis=0)
    return np.where(norms > 0, norms, 1.0)


def column_normalized_svd(matrix: np.ndarray, *, full_vt: bool = False) -> ColumnNormalizedSVD:
    """Scale nonzero columns to unit Euclidean norm and compute the SVD.

    Args:
        matrix: Two-dimensional design matrix of shape ``(n, p)``.
        full_vt: When True, guarantee ``vt`` has shape ``(p, p)`` even when ``n < p``
            so ``vt[rank:]`` spans the full normalized null space.
    """
    scales = column_scales(matrix)
    normalized = matrix / scales
    u, singular, vt = np.linalg.svd(
        normalized, full_matrices=full_vt and matrix.shape[0] < matrix.shape[1]
    )
    cutoff = float(singular.max(initial=0.0) * max(matrix.shape) * np.finfo(float).eps)
    rank = int(np.count_nonzero(singular > cutoff))
    return ColumnNormalizedSVD(
        scales=scales,
        u=u,
        singular=singular,
        vt=vt,
        cutoff=cutoff,
        rank=rank,
    )
