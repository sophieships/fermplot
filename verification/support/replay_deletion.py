"""Compare planner single-run losses with exact deleted Gram matrices and fresh SVDs."""

import math
from collections.abc import Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Literal
from unittest.mock import patch

import numpy as np
from checker import check_records

from app.services.design_planner import generate
from app.services.design_planner.metrics import (
    Blocks,
    Precision,
    design_matrix,
    model_terms,
    prediction_points,
)
from app.services.exact_design import adjugate, integer_rows

type Loss = Fraction | None


@dataclass(frozen=True)
class Case:
    name: str
    rows: np.ndarray
    existing: int
    target: int
    refits: int
    comparison: Literal["exact", "refit", "below cutoff"] = "exact"
    tolerance: float = 2e-12


def blocked_quadratic() -> Case:
    """Add a block of two centers and 12 other runs to six runs in two earlier blocks."""
    blocks = Blocks(("A", "B") * 3, "C")
    prior = prediction_points(3, "full_quadratic")[: len(blocks.prior)]
    additions = [
        [1, 1, 1],
        [-1, 0, -1],
        [0, 1, -1],
        [0, -1, -1],
        [-1, -1, 1],
        [0, 1, 0],
        [1, 1, 0],
        [0, 1, 1],
        [-1, 1, 0],
        [0, -1, 1],
        [1, -1, -1],
        [1, 0, 0],
    ]
    points = np.vstack((prior, np.zeros((2, 3)), additions))
    rows = blocks.combined(design_matrix(points, model_terms(3, "full_quadratic", ())))
    return Case("blocked quadratic", rows, len(prior), 7, 0)


def cases() -> list[Case]:
    def slope(*values: float) -> np.ndarray:
        return design_matrix(np.array(values)[:, None], [(0,)])

    def clustered(gap: float) -> np.ndarray:
        return slope(1, 1 - gap, 1, -1)

    quadratic = design_matrix(np.array([-1, -0.5, 0.25, 1, 0, 0, 0.25])[:, None], [(0,), (0, 0)])
    # Losing the last row leaves the target identifiable but destroys full rank.
    essential = design_matrix(np.array([[-1, 0], [1, 0], [0, 0], [1, 1]]), [(0,), (1,)])
    e = 2.0**-46
    two = design_matrix(
        np.array(
            [[-0.25, 0, 0], [0.25, 0, 0], [0, e, 0], [0, 0, e], [1, 0, 0], [0, 1, 0], [0, 0, 1]]
        ),
        [(0,), (1,), (2,)],
    )
    order = design_matrix(
        np.array(
            [
                [-1, -1],
                [-1, 0.7],
                [-1 + e, 0.3],
                [-1, -0.5],
                [1, 0.7],
                [-1, -0.5],
                [-1, 0.3],
                [-1, -1],
            ]
        ),
        [(0,), (1,)],
    )
    return [
        Case("quadratic", quadratic, 1, 2, 0),
        blocked_quadratic(),
        Case("saturated", slope(-1, 1), 0, 1, 0),
        Case("essential", essential, 2, 1, 1),
        Case("protected", slope(-1, 1, 1, 1), 1, 1, 0),
        Case("cancellation", clustered(2.0**-22), 2, 1, 0, tolerance=1e-7),
        Case("mixed", clustered(e), 2, 1, 1, "refit"),
        Case("below cutoff", clustered(2.0**-52), 2, 1, 1, "below cutoff"),
        Case("all refit", slope(1, 1 - e, 1, 1), 2, 1, 1, "refit"),
        Case("refit threshold", slope(1, 1 - 488 * 2.0**-50, 1, 1), 2, 1, 1, "refit"),
        Case("clear threshold", slope(1, 1 - 492 * 2.0**-50, 1, 1), 2, 1, 0, tolerance=1e-2),
        Case("row order", order, 2, 1, 1, "refit"),
        *(Case(f"two refits, target {t}", two, 4, t, 2, "refit") for t in (1, 2, 3)),
    ]


@dataclass(frozen=True)
class Record:
    design: list[int]
    weights: list[int]
    divisor: int
    maximum: int
    existing: int
    target: int
    losses: list[Loss]
    worst: Loss

    def line(self) -> str:
        tokens = [
            *self.design,
            *self.weights,
            self.divisor,
            self.maximum,
            self.existing,
            self.target,
        ]
        for value in [*self.losses, self.worst]:
            tokens.extend([0] if value is None else [1, *value.as_integer_ratio()])
        return " ".join(str(int(token)) for token in tokens)


def record(case: Case) -> Record:
    """Recompute each inverse from the retained rows, independently of the update formula."""
    rows, scale = integer_rows(case.rows)
    intact = adjugate(rows.T @ rows)
    if intact is None:
        raise AssertionError(f"{case.name}: deficient intact design")
    weights, divisor = intact
    maximum = max(((rows @ weights) * rows).sum(axis=1))
    design = [*rows.shape, scale]
    for code, value in zip(rows.flat, case.rows.flat, strict=True):
        design.extend([code, *float(value).as_integer_ratio()])
    losses = []
    for i in range(len(rows)):
        kept = np.delete(rows, i, axis=0)
        inverse = adjugate(kept.T @ kept)
        losses.append(
            None
            if inverse is None
            else Fraction(scale**2 * inverse[0][case.target, case.target], inverse[1])
        )
    proposed = losses[case.existing :]
    finite = [v for v in proposed if v is not None]
    worst = max(finite) if len(finite) == len(proposed) else None
    return Record(
        design, list(weights.flat), divisor, maximum, case.existing, case.target, losses, worst
    )


def check_exact(good: dict[str, Record]) -> None:
    regular = good["quadratic"]
    changed = regular.design.copy()
    changed[2] *= 2
    bad = {
        "changed divisor": replace(regular, divisor=regular.divisor + 1),
        "changed scale": replace(regular, design=changed),
        "wrong nonmaximum": replace(regular, losses=[*regular.losses[:-1], Fraction(1, 2)]),
        "false rank loss at a replicate": replace(regular, losses=[*regular.losses[:-1], None]),
        "attained nonmaximum": replace(regular, worst=regular.losses[1]),
        "unattained upper bound": replace(regular, worst=Fraction(100)),
        "ignored rank loss": replace(good["essential"], worst=good["essential"].losses[2]),
        "deleted prior": replace(good["protected"], existing=0),
        "numerical cutoff as exact": replace(good["below cutoff"], worst=None),
    }
    check_records(
        "deletion",
        {name: row.line() for name, row in good.items()},
        {name: row.line() for name, row in bad.items()},
    )
    print(f"Lean accepted {len(good)} exact records and rejected {len(bad)} damaged records")


@dataclass(frozen=True)
class Observation:
    variance: float
    refits: list[np.ndarray]

    def mismatch(self, reference: "Observation", case: Case) -> str | None:
        if len(self.refits) != case.refits:
            return f"expected {case.refits} refits, got {len(self.refits)}"
        # Some SVD implementations give identical results for different row orders.
        for i, matrix in enumerate(self.refits):
            if not any(np.array_equal(matrix, kept) for kept in reference.refits):
                return f"refit {i + 1} does not match any canonical single-row loss"
        if not math.isclose(self.variance, reference.variance, rel_tol=case.tolerance):
            return f"planner {self.variance}, direct SVD {reference.variance}"
        return None


def refit(case: Case) -> Observation:
    """Refit every proposed deletion, including repeats, in scoring order."""
    rows = np.array(
        case.rows[: case.existing].tolist() + sorted(case.rows[case.existing :].tolist())
    )
    kept = [np.delete(rows, i, axis=0) for i in range(case.existing, len(rows))]
    variances = []
    for matrix in kept:
        lost = Precision(matrix)
        if lost.rank < rows.shape[1]:
            return Observation(math.inf, kept)
        column = lost.weights[case.target]
        variances.append(float(column @ column))
    return Observation(max(variances), kept)


def planner(case: Case, weights_scale: float = 1.0) -> Observation:
    fit = Precision(case.rows)
    if fit.rank != case.rows.shape[1]:
        raise AssertionError(f"{case.name}: numerical rank loss before deletion")
    with patch.object(generate, "Precision", wraps=Precision) as refits:
        actual = generate.worst_variance(
            case.rows,
            fit.fitted_space,
            fit.normalized_weights * weights_scale,
            fit.scales,
            case.target,
            existing=case.existing,
            cutoff=fit.cutoff,
        )
    return Observation(actual, [call.args[0] for call in refits.call_args_list])


def check_numerical(case: Case, exact: Record) -> None:
    reference = refit(case)
    actual = planner(case)
    if error := actual.mismatch(reference, case):
        raise AssertionError(f"{case.name}: {error}")
    if case.comparison == "below cutoff":
        if exact.worst is None or reference.variance != math.inf:
            raise AssertionError("expected exact rank but numerical rank loss")
    elif case.comparison == "refit":
        if exact.worst is None or not math.isfinite(reference.variance):
            raise AssertionError("expected a full-rank refit near the cutoff")
    else:
        expected = math.inf if exact.worst is None else float(exact.worst)
        if not math.isclose(actual.variance, expected, rel_tol=case.tolerance):
            raise AssertionError(f"{case.name}: planner {actual.variance}, exact {expected}")
    if case.name == "all refit":
        # A perturbed intact variance must not set a floor when every deletion was refitted.
        if planner(case, 1 + 2.0**-40).variance != reference.variance:
            raise AssertionError("all-refit result depends on the intact variance")


def faults(examples: dict[str, Case]) -> Iterator[tuple[str, Case, Observation]]:
    """Exercise the production calculation with one fault at a time."""
    case = examples["quadratic"]
    yield "damaged fast-path weights", case, planner(case, 0.99)

    case = examples["two refits, target 1"]
    with patch.object(generate, "max", lambda previous, refit: refit, create=True):
        replaced = planner(case)
    yield "refit replaces fast maximum", case, replaced

    unique = np.unique
    for label, index, target in (("first", 0, 2), ("last", -1, 3)):
        case = examples[f"two refits, target {target}"]

        def select(rows: np.ndarray, axis: int, index: int = index) -> np.ndarray:
            return unique(rows, axis=axis)[[index]]

        with patch.object(generate.np, "unique", select):
            partial = planner(case)
        yield f"only {label} uncertain row refitted", case, partial

    for multiplier, name in ((99, "refit threshold"), (101, "clear threshold")):
        case = examples[name]
        with patch.object(generate, "CLEAR_RANK", multiplier):
            shifted = planner(case)
        yield f"rank margin {multiplier}", case, shifted

    case = examples["row order"]
    with patch.object(generate, "canonical", lambda rows, existing: rows):
        unordered = planner(case)
    yield "refit without canonical order", case, unordered

    def reversed_order(rows: np.ndarray, existing: int) -> np.ndarray:
        return np.array(rows[:existing].tolist() + sorted(rows[existing:].tolist(), reverse=True))

    with patch.object(generate, "canonical", reversed_order):
        reversed_fit = planner(case)
    yield "reversed proposal order", case, reversed_fit


def main() -> None:
    examples = {case.name: case for case in cases()}
    good = {name: record(case) for name, case in examples.items()}
    check_exact(good)
    for name, case in examples.items():
        check_numerical(case, good[name])
    rejected = 0
    for label, case, actual in faults(examples):
        if actual.mismatch(refit(case), case) is None:
            raise AssertionError(f"{label} went undetected")
        rejected += 1
    print(
        f"Compared {len(examples)} cases with canonical SVD refits and rejected {rejected} faults"
    )


if __name__ == "__main__":
    main()
