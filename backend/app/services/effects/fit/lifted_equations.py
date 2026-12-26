"""Solve large normal equations exactly by p-adic lifting (Dixon 1982)."""

import math
from functools import cached_property

import numpy as np
from scipy import sparse

# A sum of 8,192 products of two residues is still an exact binary64 integer.
_PRIMES = (1048573, 1048571, 1048559, 1048549)
_MAX_TERMS = 8192
_LIMB_BITS = 28
# Each of these limits allows about one second for a solve.
_WORK = 2**23
_MAX_STEPS = 4096
_RATIO_WORK = 2**33
# A random residue rarely has a quotient this large, so a short ratio is worth checking.
_QUOTIENT = 2**40


class _WorkLimit(Exception):
    """The coefficients have too many unrelated long denominators."""


def _inverse(matrix: np.ndarray, prime: int) -> np.ndarray:
    """Invert a symmetric matrix of residues.

    Raises:
        ValueError: The prime divides a leading principal minor.
    """
    if len(matrix) == 1:
        return np.array([[float(pow(int(matrix[0, 0]), -1, prime))]])
    k = len(matrix) // 2
    head = _inverse(matrix[:k, :k], prime)
    side = head @ matrix[:k, k:] % prime
    tail = _inverse((matrix[k:, k:] - matrix[k:, :k] @ side) % prime, prime)
    cross = side @ tail % prime
    return np.vstack(
        (
            np.hstack(((head + cross @ side.T) % prime, -cross % prime)),
            np.hstack((-cross.T % prime, tail)),
        )
    )


class _Limbs:
    """Multiply an integer matrix of any width by residues exactly."""

    def __init__(self, matrix: np.ndarray) -> None:
        i, j = np.nonzero(matrix)
        left = matrix[i, j]
        signs = np.where(left < 0, -1, 1)
        left, parts = abs(left), []
        while len(left):
            digits = (left & (2**_LIMB_BITS - 1)).astype(np.int64) * signs
            kept = digits != 0
            parts.append((digits[kept], i[kept], j[kept], np.full(kept.sum(), len(parts))))
            left = left >> _LIMB_BITS
            more = left != 0
            left, signs, i, j = left[more], signs[more], i[more], j[more]
        values, i, j, limb = (np.concatenate(part) for part in zip(*parts, strict=True))
        # A binary64 code fills few limbs, so skip the empty ones between distant exponents.
        keys, row = np.unique(i * len(parts) + limb, return_inverse=True)
        self.matrix = sparse.csr_array((values, (row, j)), shape=(len(keys), matrix.shape[1]))
        self.height = len(matrix)
        self.filled, self.starts = np.unique(keys // len(parts), return_index=True)
        self.shifts = (keys % len(parts) * _LIMB_BITS).astype(object)

    def __matmul__(self, residues: np.ndarray) -> np.ndarray:
        parts = (self.matrix @ residues).astype(object) << self.shifts
        product = np.zeros(self.height, dtype=object)
        product[self.filled] = np.add.reduceat(parts, self.starts)
        return product


def _ratio(residue: int, modulus: int, largest: int) -> tuple[int, int] | None:
    """Return the fraction at the largest quotient of the Euclidean algorithm (Monagan 2004)."""
    found, best = None, _QUOTIENT
    old, new, before, after = modulus, residue, 0, 1
    if not residue:
        return 0, 1
    while new and old > best and abs(after) <= largest:
        quotient, rest = divmod(old, new)
        if quotient > best:
            found, best = (new, after), quotient
        old, new, before, after = new, rest, after, before - quotient * after
    if found is None:
        return None
    return found if found[1] > 0 else (-found[0], -found[1])


def _ratios(residues: list[int], modulus: int) -> tuple[np.ndarray, int] | None:
    """Write residues as fractions over one denominator, if they all have short ones.

    Raises:
        _WorkLimit: Too many of the denominators need a full search.
    """
    pairs, shared = [], 1
    searches = _RATIO_WORK // modulus.bit_length() ** 2
    for residue in residues:
        # Most denominators divide the determinant, so little is left after the first few.
        ratio = _ratio(residue * shared % modulus, modulus, 2**64)
        if ratio is not None:
            shared *= ratio[1]
            pairs.append((ratio[0], shared))
            continue
        if not searches:
            raise _WorkLimit
        searches -= 1
        if (ratio := _ratio(residue, modulus, modulus)) is None:
            return None
        pairs.append(ratio)
        joint = math.lcm(shared, ratio[1])
        shared = joint if 2 * joint.bit_length() < modulus.bit_length() else ratio[1]
    common = math.lcm(*(d for _, d in pairs))
    return np.array([n * (common // d) for n, d in pairs], dtype=object), common


class LiftedEquations:
    """Solve XᵀNXb = XᵀT − g for integer rows X and unit counts N.

    Each step fixes the next base-p digit of e = T − NXb and b from a residue system. The digits
    only propose fractions. A solution is returned after it satisfies the integer equations.
    """

    def __init__(self, rows: np.ndarray, counts: np.ndarray) -> None:
        self.rows, self.counts = rows, counts

    @cached_property
    def _residues(self) -> tuple[int, np.ndarray, np.ndarray, np.ndarray] | None:
        if max(self.rows.shape) > _MAX_TERMS:
            return None
        for prime in _PRIMES:
            rows = (self.rows % prime).astype(float)
            weighted = (self.rows * self.counts[:, None] % prime).astype(float)
            try:
                inverse = _inverse(rows.T @ weighted % prime, prime)
            except ValueError:
                continue
            return prime, rows.T, weighted, inverse
        return None

    @cached_property
    def _limbs(self) -> tuple[_Limbs, _Limbs]:
        return _Limbs(self.rows), _Limbs(self.rows.T)

    def _steps(self) -> int:
        settings, columns = self.rows.shape
        # One operation on Python integers takes as long as about 256 machine products.
        machine = columns * (2 * settings + columns) + 2 * self._limbs[0].matrix.nnz
        exact = settings + columns + sum(len(limbs.shifts) for limbs in self._limbs)
        return min(_MAX_STEPS, _WORK // (150 + exact + machine // 256))

    def solve(self, totals: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, int] | None:
        """Return the numerators of b and their denominator, or nothing past the work limit."""
        if self._residues is None:
            return None
        prime, transposed, weighted, inverse = self._residues
        forward, backward = self._limbs
        left, right = totals, target
        solution, modulus = np.zeros(len(target), dtype=object), 1
        steps, done, goal = self._steps(), 0, 8
        while done < steps:
            digits = []
            for _ in range(min(goal, steps) - done):
                e, g = (left % prime).astype(float), (right % prime).astype(float)
                b = inverse @ ((transposed @ e - g) % prime) % prime
                e = (e - weighted @ b) % prime
                step, rest = b.astype(np.int64), e.astype(np.int64)
                left = (left - rest.astype(object) - self.counts * (forward @ step)) // prime
                right = (right - backward @ rest) // prime
                digits.append(step.astype(object))
            done, base = done + len(digits), prime
            power = prime ** len(digits)
            while len(digits) > 1:
                if len(digits) % 2:
                    digits.append(np.zeros_like(digits[0]))
                digits = [a + base * b for a, b in zip(digits[::2], digits[1::2], strict=True)]
                base *= base
            solution, modulus, goal = solution + modulus * digits[0], modulus * power, goal * 3 // 2
            try:
                ratios = _ratios(solution.tolist(), modulus)
            except _WorkLimit:
                return None
            if ratios is not None:
                numerators, common = ratios
                defect = totals * common - self.counts * (self.rows @ numerators)
                if np.array_equal(self.rows.T @ defect, target * common):
                    return ratios
        return None
