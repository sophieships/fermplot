"""Constructed truths, design units and PCG64 response draws."""

from decimal import Decimal
from itertools import product
from math import fsum
from string import ascii_uppercase

import numpy as np

from .designs import (
    box_behnken,
    composite,
    definitive_screening,
    factorial,
    fraction,
    plackett_burman,
)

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
        inputs.update(scale=scale, response_scale="response", factor_scale="natural")
    return inputs, {
        **({"scale": "log"} if scale == "log" else {}),
        "coefficients": truth,
        "sigma": sigma,
        "seed": seed,
    }


def _surfaces():
    factors = (
        ("A", "1", "0.65", "3.25"),
        ("B", "1", "-1.45", "2.15"),
        ("C", "1", "1.35", "6.15"),
        *FACTORS[3:],
    )
    quadratic = {"quadratic": {"terms": "quadratic"}}
    maximum = {
        "intercept": 3.49,
        "A": 0.39,
        "B": -0.28,
        "C": 0.16,
        "A^2": -0.77,
        "B^2": -0.53,
        "C^2": -0.46,
        "A:B": 0.13,
        "B:C": -0.07,
    }
    cube = composite(3, 1, 6)
    octagon = composite(2, Decimal("1.414213562373095"), 5)
    blocked = np.vstack([octagon[:4], octagon[8:11], octagon[4:8], octagon[8:11]])
    e_truth = {"intercept": 4.67, "A": 1.36, "B": -0.04, "A^2": -0.71, "B^2": -0.62, "A:B": 0.09}
    for name, rows, truth, seed, family, probes, settings in (
        ("D1", cube, maximum, 58109, "cube", [[1, 1, 1], [1.01, 0, 0]], {}),
        ("D2", cube, maximum | {"A": 2.09, "B": 0.31}, 58117, "cube", [[1, 1, 1]], {}),
        (
            "D3",
            cube,
            maximum | {"A": -0.07, "A^2": 0.69},
            58129,
            "cube",
            [[1, 1, 1]],
            {"objective": "minimize"},
        ),
        ("E", octagon, e_truth, 58141, "octagon", [[1, 0], [1, 1]], {}),
        (
            "E2",
            blocked,
            e_truth | {"block": 0.83},
            58153,
            "octagon",
            [[1, 0], [1, 1], {"coded": [0, 0], "block": "late"}],
            {"blocks": ["early"] * 7 + ["late"] * 7},
        ),
        ("E3", octagon, e_truth, 58141, "octagon", [[1, 0], [0.7, 0], [1, 1]], {"missing": (4,)}),
        (
            "F",
            box_behnken(),
            {
                "intercept": 5.39,
                "A": 0.82,
                "B": 0.73,
                "C": 0.66,
                "A^2": -0.37,
                "B^2": -0.46,
                "C^2": -0.31,
                "A:C": 0.12,
            },
            58169,
            "cuboctahedron",
            [
                [1, 1, 1],
                [1, 1, 0],
                [1, 0.784, 1],
                {"coded": [23 / 26, 23 / 36, 23 / 24], "runs": 3},
            ],
            {},
        ),
        ("K", cube, maximum, 58219, "cube", [[1, 1, 1]], {"scale": "log"}),
    ):
        objective = settings.pop("objective", "maximize")
        inputs, planted = _data(
            rows,
            truth,
            seed,
            0.051,
            models=quadratic,
            design=family,
            factor_defs=factors,
            **settings,
        )
        extra = {"probes": probes, "objective": objective}
        if name == "E2":
            extra["limits"] = [
                {"name": label, "kind": kind, "bounds": bounds, "coded": [0, 0]}
                for label, kind, bounds in (
                    ("minimum_4.9", "minimum", [4.9]),
                    ("minimum_5.3", "minimum", [5.3]),
                    ("minimum_5.0", "minimum", [5.0]),
                    ("maximum_5.3", "maximum", [5.3]),
                    ("maximum_4.9", "maximum", [4.9]),
                    ("maximum_5.2", "maximum", [5.2]),
                    ("range_4.9_to_5.3", "range", [4.9, 5.3]),
                    ("range_5.3_to_5.8", "range", [5.3, 5.8]),
                    ("range_5.0_to_5.3", "range", [5.0, 5.3]),
                )
            ]
        yield name, (inputs | extra, planted)

    for name, width, extra, seed in (("G", 6, 0, 58187), ("G2", 4, 2, 58199)):
        yield (
            name,
            _data(
                definitive_screening(width, extra),
                {"intercept": 6.13, "A": 0.37, "C": -0.29, "A:C": 0.51, "D^2": -0.38},
                seed,
                0.087,
                models={"main": BASIC_MODELS["main"], **quadratic},
                design="definitive_screening",
                factor_defs=factors,
            ),
        )
    square = np.vstack([factorial(2), np.zeros((1, 2), int)])
    h2, planted = _data(
        np.column_stack([np.tile(square, (2, 1)), np.repeat([0, 1], 5)]),
        {
            "intercept": 4.94,
            "A": 0.31,
            "B": -0.47,
            "C": 0.74,
            "A:C": 0.24,
            "B:C": -0.19,
            "A:B": 0.13,
            "A^2": 0.22,
        },
        58211,
        0.064,
        models={"two_factor": BASIC_MODELS["two_factor"], **quadratic},
        factor_defs=(*factors[:2], ("strain", "1", "", "")),
        categorical={"C": ("red", "slate")},
    )
    yield "H2", (h2 | {"probes": [[1, 1, 0], [1, 1, 1], [1.02, 0, 1]]}, planted)

    for name, seed, truth, sigma, margins in (
        ("Q1", 58231, {"intercept": 5.26, "A": 0.035}, 0.092, [-0.36, 0.42]),
        ("Q2", 58243, {"intercept": 4.19, "A": 0.061}, 0.19, [-0.17, 0.21]),
        (
            "Q3",
            58267,
            {"intercept": 2.17, "A": 0.039, "B": -0.17, "block": 0.24},
            0.077,
            [0.80, 1.25],
        ),
    ):
        rows = np.tile(factorial(2 if name == "Q3" else 1), (4, 1))
        inputs, planted = _data(
            rows,
            truth,
            seed,
            sigma,
            models={"main": BASIC_MODELS["main"]},
            factor_defs=FACTORS if name == "Q1" else factors,
            blocks=["early"] * 8 + ["late"] * 8 if name == "Q3" else None,
            scale="log" if name == "Q3" else "raw",
        )
        margin_scale = "ratio" if inputs.get("scale") == "log" else "difference"
        yield (
            name,
            (
                inputs | {"equivalence_margins": margins, "equivalence_margin_scale": margin_scale},
                planted,
            ),
        )

    strain_ccd = composite(2, 1, 3)
    mixed, planted = _data(
        np.column_stack([np.tile(strain_ccd, (2, 1)), np.repeat([0, 1], len(strain_ccd))]),
        {
            "intercept": 5.13,
            "A": -0.49,
            "B": 0.38,
            "C": 0.57,
            "A:C": 1.08,
            "B:C": -0.71,
            "A^2": -0.73,
            "B^2": -0.67,
            "A:B": 0.16,
        },
        58303,
        0.062,
        models=quadratic,
        factor_defs=(*factors[:2], ("strain", "1", "", "")),
        categorical={"C": ("red", "slate")},
    )
    yield (
        "H3",
        (
            mixed
            | {
                "probes": [[1, 1, 0], [1, 1, 1]],
                "objective": "maximize",
            },
            planted,
        ),
    )

    missing, planted = _data(
        cube,
        maximum | {"A:B": 0.27},
        58321,
        0.058,
        models=quadratic,
        design="cube",
        factor_defs=factors,
        missing=(0,),
    )
    yield "D4", (missing | {"probes": [[-1, -1, -1]], "objective": "maximize"}, planted)

    for name, width, seed in (("D5", 4, 58337), ("D6", 6, 58351)):
        truth = {
            "intercept": 5.72,
            "A": 0.24,
            "B": -0.31,
            "C": 0.19,
            "D": 0.36,
            "A^2": -0.63,
            "B^2": -0.47,
            "C^2": -0.59,
            "D^2": -0.72,
            "A:B": 0.14,
            "C:D": -0.11,
        }
        if width == 6:
            truth |= {"E": -0.23, "F": 0.18, "E^2": -0.43, "F^2": -0.54}
        inputs, planted = _data(
            composite(width, 1, 6),
            truth,
            seed,
            0.059,
            models=quadratic,
            design="cube",
            factor_defs=factors,
        )
        yield name, (inputs | {"probes": [[1] * width], "objective": "maximize"}, planted)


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
        "Lost-corner": _data(
            np.tile(square, (2, 1)),
            {"intercept": 5.71, "A": 0.43, "B": -0.27},
            47361,
            0.073,
            models={"main": BASIC_MODELS["main"]},
            missing=(3, 7),
        ),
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
        extra_models = (
            {
                "ab": {"terms": "two_factor", "interactions": ["A:B"]},
                "cd": {"terms": "two_factor", "interactions": ["C:D"]},
                "ab_and_cd": {"terms": "two_factor", "interactions": ["A:B", "C:D"]},
            }
            if name == "B4"
            else {}
        )
        models = BASIC_MODELS | extra_models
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
    data["C12"] = (inputs | {"probes": [[1] * 6, [0] * 6]}, truth)
    data["C12-level-power"] = (inputs | {"test_level": 0.10, "power": 0.90}, truth)

    inputs, truth = data["Lost-corner"]
    data["Lost-corner"] = (inputs | {"probes": [[1, 1]]}, truth)

    inputs, truth = data["Q1-center"]
    data["Q1-center"] = (
        inputs
        | {
            "equivalence_margins": [-0.36, 0.42],
            "equivalence_margin_scale": "difference",
        },
        truth,
    )

    center_square = np.vstack([square, np.zeros((2, 2), int)])
    three, truth = _data(
        np.tile(center_square, (3, 1)),
        {"intercept": 6.74, "A": 0.44, "B": -0.36, "A:B": 0.15, "A^2": -0.31, "block": 0.58},
        61339,
        0.087,
        models={"two_factor": BASIC_MODELS["two_factor"]},
        blocks=["early"] * 6 + ["late"] * 6 + ["middle"] * 6,
    )
    data["J-three-blocks"] = (three | {"probes": [[0, 0], [1, 1]]}, truth)
    data["H2-replicated"] = _data(
        np.column_stack([np.tile(center_square, (2, 1)), np.repeat([0, 1], 6)]),
        {
            "intercept": 4.87,
            "A": 0.29,
            "B": -0.41,
            "C": 0.75,
            "A:C": -0.19,
            "B:C": 0.17,
            "A^2": 0.25,
        },
        61351,
        0.073,
        models={"two_factor": BASIC_MODELS["two_factor"]},
        factor_defs=(*FACTORS[:2], ("strain", "1", "", "")),
        categorical={"C": ("red", "slate")},
    )

    for name, (inputs, truth) in sorted((data | dict(_surfaces())).items()):
        yield name, {"test_level": test_level, "power": power, **inputs}, truth
