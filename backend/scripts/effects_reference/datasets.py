"""Constructed truths, design units and PCG64 response draws."""

from decimal import Decimal
from itertools import product
from math import fsum
from string import ascii_uppercase

import numpy as np

from .designs import factorial, fraction, plackett_burman

FACTORS = (
    ("temperature", "°C", "30", "34"),
    ("pH", "1", "6.4", "7.0"),
    ("inducer", "mM", "0.2", "0.6"),
    ("D", "mM", "1.3", "4.1"),
    ("E", "mM", "0.45", "2.15"),
    ("F", "mM", "0.9", "3.7"),
    ("G", "mM", "1.4", "5.2"),
    ("H", "mM", "0.15", "0.95"),
    ("I", "mM", "2.3", "6.5"),
)
BASIC_MODELS = {"main": {"terms": "main"}, "two_factor": {"terms": "two_factor"}}
A1_TRUTH = {"intercept": 5.71, "A": 0.43, "B": -0.27, "C": 0.19, "A:B": 0.31, "A^2": -0.52}


Q1_TRUTH = {"intercept": 5.26, "A": 0.035}
J_TRUTH = {
    "intercept": 8.37,
    "A": 0.28,
    "B": 0.47,
    "C": -0.33,
    "A:C": 0.22,
    "B^2": -0.46,
    "block": 0.67,
}


def _data(
    rows,
    truth,
    seed,
    sigma,
    *,
    models,
    design="factorial",
    blocks=None,
    missing=(),
    factor_defs=FACTORS,
    categorical=None,
    scale="raw",
):
    width = rows.shape[1]
    categorical = categorical or {}
    factors, level_text, truth_columns = [], [], []
    for index, ((quantity, unit, lo, hi), name) in enumerate(
        zip(factor_defs, ascii_uppercase[:width], strict=False)
    ):
        steps = sorted(set(rows[:, index]))
        if name in categorical:
            levels = dict(enumerate(categorical[name]))
            axis = 1
        else:
            mid, half = (Decimal(lo) + Decimal(hi)) / 2, (Decimal(hi) - Decimal(lo)) / 2
            levels = {-1: lo, 0: str(mid), 1: hi}
            levels.update(
                {step: str(mid + half * Decimal(str(step))) for step in steps if step not in levels}
            )
            axis = max(abs(step) for step in steps)
        factors.append(
            {
                "name": name,
                "quantity": quantity,
                "kind": "categorical" if name in categorical else "numeric",
                "unit": unit,
                "levels": [levels[step] for step in steps],
            }
        )
        level_text.append(levels)
        truth_columns.append([float(step / axis) for step in rows[:, index]])

    blocks = blocks if blocks is not None else ["all"] * len(rows)
    coded = np.array(truth_columns).T
    contributions = [np.full(len(rows), truth["intercept"])]
    for term, coefficient in truth.items():
        if term == "intercept":
            continue
        if term == "block":
            column = np.array([block == "late" for block in blocks])
        else:
            column = np.ones(len(rows))
            for token in term.split(":"):
                column *= coded[:, ascii_uppercase.index(token[0])] ** (2 if "^2" in token else 1)
        contributions.append(coefficient * column)
    noise = np.random.Generator(np.random.PCG64(seed)).normal(0, sigma, len(rows))
    sampled = np.array([fsum(values) for values in zip(*contributions, noise, strict=True)])
    responses = np.round(np.exp(sampled) if scale == "log" else sampled, 3)
    units = [
        {
            "id": f"run-{index + 1:02d}",
            "levels": [levels[value] for levels, value in zip(level_text, row, strict=True)],
            "block": block,
            "response": None if index in missing else float(response),
        }
        for index, (row, block, response) in enumerate(zip(rows, blocks, responses, strict=True))
    ]
    inputs = {"design": design, "factors": factors, "units": units, "models": models}
    if scale == "log":
        inputs["scale"] = scale
    return inputs, {
        "coefficients": truth,
        "sigma": sigma,
        "seed": seed,
    }


def datasets(test_level=0.05, power=0.80):
    """Yield named fixture inputs and their planted truths."""
    cube = factorial(3)
    a = np.vstack([cube, np.zeros((4, 3), int)])
    a3 = np.vstack([cube, cube, np.zeros((3, 3), int)])
    a2_truth = {term: value for term, value in A1_TRUTH.items() if term != "A^2"}
    square = factorial(2)
    h1 = np.vstack([square, square[-1:], square[-1:], np.zeros((3, 2), int)])
    j = np.vstack([cube, np.zeros((4, 3), int)])
    j_blocks = ["late" if sign == 1 else "early" for sign in cube.prod(axis=1)]
    j_blocks += ["early", "early", "late", "late"]
    corners_models = {
        "numeric": BASIC_MODELS["two_factor"],
        "categorical": {"terms": "two_factor", "categorical": ["A", "B", "C"]},
    }
    a3_truth = {"intercept": 7.23, "A": -0.36, "B": 0.24, "C": 0.11, "B:C": -0.29, "C^2": 0.41}
    data = {
        "A1": _data(a, A1_TRUTH, 47123, 0.073, models=BASIC_MODELS),
        "A2": _data(a, a2_truth, 47123, 0.073, models=BASIC_MODELS),
        "A3": _data(a3, a3_truth, 47129, 0.097, models=BASIC_MODELS),
        "A-corners": _data(a3[:16], a3_truth, 47129, 0.097, models=corners_models),
        "H1": _data(
            h1,
            {"intercept": 4.26, "A": 0.64, "B": -0.38, "A^2": -0.61},
            47261,
            0.089,
            models=BASIC_MODELS,
        ),
        "I": _data(a, A1_TRUTH, 47123, 0.073, models=BASIC_MODELS, missing=(6,)),
        "J": _data(j, J_TRUTH, 47293, 0.079, models=BASIC_MODELS, blocks=j_blocks),
        "J-confounded": _data(
            j,
            J_TRUTH,
            47317,
            0.079,
            models=BASIC_MODELS,
            blocks=["early"] * 8 + ["late"] * 4,
        ),
        "J-unequal": _data(
            j,
            J_TRUTH,
            47333,
            0.079,
            models=BASIC_MODELS,
            blocks=[*j_blocks[:8], "early", "late", "late", "late"],
        ),
        "Q1-center": _data(
            np.r_[np.tile(factorial(1), (4, 1)), [[0], [0]]],
            Q1_TRUTH,
            58231,
            0.092,
            models={"quadratic": {"terms": "quadratic"}, "main": BASIC_MODELS["main"]},
        ),
        "Saturated": _data(
            square,
            {"intercept": 3.61, "A": 0.26, "B": -0.14},
            47347,
            0.036,
            models=BASIC_MODELS,
        ),
        "Exact": _data(
            np.tile(square, (2, 1)),
            {"intercept": 5.42, "A": 0.34},
            47351,
            0,
            models=BASIC_MODELS,
        ),
        "Three-level": _data(
            np.tile(list(product((-1, 1), (0, 1, 2))), (2, 1)),
            {"intercept": 6.27, "A": 0.39, "B": 0.31, "A:B": -0.26},
            47357,
            0.063,
            models=BASIC_MODELS,
            categorical={"B": ("9", "10", "12")},
        ),
    }

    for name, corners, truth, seed in (
        (
            "B4",
            fraction(3, (0, 1, 2)),
            {"intercept": 6.17, "A": 0.26, "D": -0.44, "A:B": 0.59, "A^2": 0.37},
            47147,
        ),
        (
            "B5",
            fraction(3, (0, 1), (0, 2)),
            {"intercept": 9.31, "A": -0.37, "C": 0.23, "D": 0.18, "A:B": -0.53, "C^2": 0.42},
            47159,
        ),
    ):
        models = dict(BASIC_MODELS)
        if name == "B4":
            models |= {
                "ab": {"terms": "two_factor", "interactions": ["A:B"]},
                "cd": {"terms": "two_factor", "interactions": ["C:D"]},
                "ab_and_cd": {"terms": "two_factor", "interactions": ["A:B", "C:D"]},
            }
        centers = np.zeros((2, corners.shape[1]), int)
        for suffix, rows in (("", corners), ("-center", np.vstack([corners, centers]))):
            data[name + suffix] = _data(
                rows,
                truth,
                seed,
                0.082,
                models=models,
                design="regular_fraction",
            )

    for runs, width, truth, seed in (
        (12, 6, {"intercept": 6.92, "A": 0.32, "D": -0.17, "B:F": 0.58}, 47207),
        (20, 9, {"intercept": 7.64, "C": 0.39, "H": -0.24, "A:E": -0.63}, 47237),
    ):
        data[f"C{runs}"] = _data(
            plackett_burman(runs)[:, :width],
            truth,
            seed,
            0.094,
            models={"main": BASIC_MODELS["main"]},
            design="plackett_burman",
        )

    inputs, truth = data["C12"]
    data["C12-level-power"] = (inputs | {"test_level": 0.10, "power": 0.90}, truth)

    for name, (inputs, truth) in sorted(data.items()):
        yield name, {"test_level": test_level, "power": power, **inputs}, truth
