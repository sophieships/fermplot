"""Integer arithmetic for small design-matrix checks."""

import numpy as np

# Larger integer systems take seconds.
GRAM_BITS = 150_000


def gram_bits(rows: np.ndarray, units: int) -> int:
    """Bound the total bit length of the Gram matrix of integer rows repeated over some units."""
    return rows.shape[1] ** 2 * (2 * int(abs(rows).max()).bit_length() + units.bit_length())


def integer_rows(matrix: np.ndarray) -> tuple[np.ndarray, int]:
    """Express finite binary64 entries exactly with a common power-of-two denominator."""
    ratios = [value.as_integer_ratio() for value in matrix.ravel().tolist()]
    scale = max(d for _, d in ratios)
    integers = np.array([n * (scale // d) for n, d in ratios], dtype=object)
    return integers.reshape(matrix.shape), scale


def integer_columns(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Keep the denominators of continuous factors out of indicator columns."""
    columns, scales = zip(*(integer_rows(column) for column in matrix.T), strict=True)
    return np.column_stack(columns), np.array(scales, dtype=object)


def solve_gram(information: np.ndarray, right: np.ndarray) -> tuple[np.ndarray, int] | None:
    """Solve an integer Gram system. Return the solution times the determinant, and the determinant.

    Fraction-free Gauss-Jordan elimination needs no row swaps here. A nonpositive
    leading principal minor rules out positive definiteness.
    """
    p = len(information)
    augmented = np.column_stack((information, right))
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


def adjugate(information: np.ndarray) -> tuple[np.ndarray, int] | None:
    """Compute the adjugate and determinant of an integer Gram matrix."""
    return solve_gram(information, np.eye(len(information), dtype=object))
