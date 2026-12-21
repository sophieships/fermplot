"""Integer arithmetic for small design-matrix checks."""

import numpy as np


def integer_rows(matrix: np.ndarray) -> tuple[np.ndarray, int]:
    """Express finite binary64 entries exactly with a common power-of-two denominator."""
    ratios = [value.as_integer_ratio() for value in matrix.ravel().tolist()]
    scale = max(d for _, d in ratios)
    integers = np.array([n * (scale // d) for n, d in ratios], dtype=object)
    return integers.reshape(matrix.shape), scale


def adjugate(information: np.ndarray) -> tuple[np.ndarray, int] | None:
    """Compute the adjugate and determinant of an integer Gram matrix.

    Fraction-free Gauss-Jordan elimination needs no row swaps here. A nonpositive
    leading principal minor rules out positive definiteness.
    """
    p = len(information)
    augmented = np.column_stack((information, np.eye(p, dtype=object)))
    previous = 1
    for i in range(p):
        pivot = augmented[i, i]
        if pivot <= 0:
            return None
        row = augmented[i].copy()
        augmented = (pivot * augmented - augmented[:, [i]] * row) // previous
        augmented[i] = row
        previous = pivot
    return augmented[:, p:], previous
