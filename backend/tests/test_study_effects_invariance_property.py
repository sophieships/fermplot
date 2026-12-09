"""Property coverage: Effects verdicts do not depend on the response's unit or origin.

A response in g/L and the same response in mg/L describe one experiment, and so do a
response and the same response less a blank. Every verdict an Effects fit reports
(term and contrast resolution, best levels, fit-check warnings, the outlier call, the
canonical classification and stationary point, the supported optimum, the block spread
warning, equivalence and limit verdicts) must therefore be the same for ``y`` and
``c * y`` with ``c > 0``, and on the raw scale for ``y + d``. On the log scale a
multiple is a shift of the analysis response, so the block spread ratio is unchanged.

Set ``FERMPLOT_PROPERTY_MAX_EXAMPLES`` for an extended, randomized search.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from itertools import product
from uuid import uuid4

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.services.effects.fit import (
    ComparisonPlan,
    EffectsPredictor,
    EquivalenceContrast,
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    fit_effects_design,
)
from app.services.effects.fit.canonical import canonical_analysis
from app.services.effects.fit.optimum import search_optima
from app.services.effects.fit.predictions import block_spread, limit_verdict

_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_settings = settings(
    max_examples=int(_EXTENDED or "40"), deadline=None, derandomize=_EXTENDED is None
)

_FACTORS = ("temperature", "ph", "feed")
_CENTERS = (30.0, 6.5, 2.0)
_STEPS = (4.0, 0.5, 0.75)


@dataclass(frozen=True)
class _Spec:
    """The drawn parameters of one study; its repr rebuilds the study with ``_build``."""

    scale: Scale
    width: int
    layout: str
    center_repeats: int
    categorical: bool
    blocked: bool
    level: float
    linear: tuple[float, ...]
    curvature: tuple[float, ...]
    block_effect: float
    strain_effect: float
    noise: float
    seed: int
    margin: float


@dataclass(frozen=True)
class _Study:
    spec: _Spec
    design: StudyEffectsDesign = field(repr=False)
    analysis: np.ndarray = field(repr=False)
    equivalence: tuple[EquivalenceContrast, ...] = field(repr=False)
    margin: float = field(repr=False)

    @property
    def scale(self) -> Scale:
        return self.spec.scale

    @property
    def categorical(self) -> bool:
        return self.spec.categorical

    def values(self, transform) -> list[list[float]]:
        response = np.exp(self.analysis) if self.scale is Scale.LOG else self.analysis
        return [[float(transform(value))] for value in response]


def _level(index: int, offset: int) -> str:
    return f"{_CENTERS[index] + offset * _STEPS[index]:g}"


def _build(spec: _Spec) -> _Study:
    width = spec.width
    corners = list(product((-1, 1), repeat=width))
    if spec.layout == "factorial":
        points = list(product((-1, 0, 1), repeat=width))
    else:
        axial = [
            tuple(sign if axis == i else 0 for axis in range(width))
            for i in range(width)
            for sign in (-1, 1)
        ]
        points = corners + axial + [(0,) * width]
    points += [(0,) * width] * spec.center_repeats
    names = _FACTORS[:width] + (("strain",) if spec.categorical else ())
    cells = [
        (block, point, strain)
        for block in (("day 1", "day 2") if spec.blocked else (None,))
        for point in points
        for strain in (("wild type", "mutant") if spec.categorical else (None,))
    ]
    size = 0.4 if spec.scale is Scale.LOG else spec.level
    linear = np.array(spec.linear)
    curvature = np.array(spec.curvature).reshape(width, width)
    curvature = (curvature + curvature.T) / 2
    rng = np.random.default_rng(spec.seed)
    units, analysis = [], []
    for index, (block, point, strain) in enumerate(cells):
        x = np.array(point, dtype=float)
        value = spec.level + size * (
            linear @ x
            + x @ curvature @ x
            + spec.block_effect * (block == "day 2")
            + spec.strain_effect * (strain == "mutant")
            + spec.noise * rng.standard_normal()
        )
        levels = {_FACTORS[i]: _level(i, offset) for i, offset in enumerate(point)}
        if strain is not None:
            levels["strain"] = strain
        units.append(StudyUnit(f"u{index:03d}", block, levels, [0.0], True, center=not any(point)))
        analysis.append(value)
    design = StudyEffectsDesign(
        units, names, "full_quadratic", numeric_factors=set(_FACTORS[:width])
    )
    order = {unit.unit_id: i for i, unit in enumerate(units)}
    analysis_by_design = np.array([analysis[order[unit.unit_id]] for unit in design.units])
    margin = spec.margin * size
    target = AnalysisPlanEquivalenceTarget(
        response_id=uuid4(),
        factor_id=uuid4(),
        level=_level(0, 1),
        reference_level=_level(0, -1),
        **(
            {"ratio_low": math.exp(-margin), "ratio_high": math.exp(margin)}
            if spec.scale is Scale.LOG
            else {"low": -margin, "high": margin}
        ),
    )
    equivalence = (EquivalenceContrast(target, _FACTORS[0], after_results=False),)
    return _Study(spec, design, analysis_by_design, equivalence, margin)


@st.composite
def _studies(draw: st.DrawFn, *, scale: Scale) -> _Study:
    width = draw(st.sampled_from((2, 3)))
    return _build(
        _Spec(
            scale=scale,
            width=width,
            layout=draw(st.sampled_from(("factorial", "face_centred"))),
            center_repeats=draw(st.integers(min_value=1, max_value=3)),
            categorical=draw(st.booleans()),
            blocked=draw(st.booleans()),
            level=draw(
                st.floats(min_value=-2.0, max_value=8.0)
                if scale is Scale.LOG
                else st.floats(min_value=0.05, max_value=5_000.0)
            ),
            linear=tuple(draw(st.lists(st.floats(-0.5, 0.5), min_size=width, max_size=width))),
            curvature=tuple(
                draw(st.lists(st.floats(-0.6, 0.6), min_size=width**2, max_size=width**2))
            ),
            block_effect=draw(st.floats(-0.3, 0.3)),
            strain_effect=draw(st.floats(-0.3, 0.3)),
            noise=draw(st.floats(min_value=0.002, max_value=0.2)),
            seed=draw(st.integers(min_value=0, max_value=2**32 - 1)),
            margin=draw(st.floats(min_value=0.01, max_value=1.0)),
        )
    )


def _fit(study: _Study, transform, *, margin_scale: float = 1.0, objective=None) -> StudyEffects:
    equivalence = study.equivalence
    if study.scale is Scale.RAW and margin_scale != 1.0:
        target = equivalence[0].target.model_copy(
            update={"low": -study.margin * margin_scale, "high": study.margin * margin_scale}
        )
        equivalence = (EquivalenceContrast(target, _FACTORS[0], after_results=False),)
    result = fit_effects_design(
        study.design,
        study.values(transform),
        study.scale,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=set(study.design.design.factors) - {"strain"},
        equivalence=equivalence,
        comparisons=ComparisonPlan(objective=objective),
    )
    assert isinstance(result, StudyEffects), result
    return result


def _location_verdicts(result: StudyEffects) -> dict[str, object]:
    canonical = result.canonical_analysis
    assert canonical is not None
    outlier = result.outlier_test
    return {
        "terms": [(term.factors, term.resolved) for term in result.terms],
        "effects": [
            (effect.factor, effect.level, effect.reference, effect.resolved, effect.best_call)
            for effect in result.effects
        ],
        "best_levels": result.best_levels,
        "warnings": result.warnings,
        "fit_check_reasons": (
            result.fit_checks.pure_error.reason,
            result.fit_checks.lack_of_fit.reason,
            result.fit_checks.curvature.reason,
        ),
        "outlier": (outlier.unit_id, outlier.flagged) if hasattr(outlier, "flagged") else outlier,
        "equivalence": [
            item.result.verdict if item.result is not None else None for item in result.equivalence
        ],
        "classification": canonical.classification,
        "in_range": [
            [coordinate.in_range for coordinate in surface.stationary_point]
            if surface.stationary_point is not None
            else None
            for surface in canonical.surfaces
        ],
    }


def _stationary_points(result: StudyEffects) -> list[list[float] | None]:
    assert result.canonical_analysis is not None
    return [
        [coordinate.coded for coordinate in surface.stationary_point]
        if surface.stationary_point is not None
        else None
        for surface in result.canonical_analysis.surfaces
    ]


def _predictor(result: StudyEffects) -> EffectsPredictor:
    predictor = result.predictor
    assert predictor is not None
    return predictor


def _optima(result: StudyEffects, objective: ResponseObjective):
    predictor = _predictor(result)
    return search_optima(
        predictor.design,
        predictor.fit,
        predictor.settings,
        model="full_quadratic",
        objective=objective,
    )


def _assert_same_optima(original, transformed) -> None:
    assert original.keys() == transformed.keys()
    for category, optimum in original.items():
        other = transformed[category]
        assert other["label"] == optimum["label"]
        assert other["on_box_face"] == optimum["on_box_face"]
        assert other["on_leverage_boundary"] == optimum["on_leverage_boundary"]
        for name, value in optimum["coded"].items():
            if isinstance(value, str):
                assert other["coded"][name] == value
            else:
                # SLSQP stops on the objective, which is flat to second order at an
                # optimum on a box face; the coordinates agree to about 3e-5.
                assert other["coded"][name] == pytest.approx(value, abs=1e-4)


def _assert_same_locations(original: StudyEffects, transformed: StudyEffects) -> None:
    assert _location_verdicts(transformed) == _location_verdicts(original)
    for point, other in zip(
        _stationary_points(original), _stationary_points(transformed), strict=True
    ):
        assert (point is None) == (other is None)
        if point is not None:
            assert other == pytest.approx(point, rel=1e-6, abs=1e-9)
    for objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE):
        _assert_same_optima(_optima(original, objective), _optima(transformed, objective))
    predictor, other_predictor = _predictor(original), _predictor(transformed)
    spread = block_spread(predictor.design, predictor.fit)
    other_spread = block_spread(other_predictor.design, other_predictor.fit)
    assert (spread is None) == (other_spread is None)
    if spread is not None and other_spread is not None:
        assert other_spread["residual_sd_multiple"] == pytest.approx(
            spread["residual_sd_multiple"], rel=1e-6
        )


_multiples = st.floats(min_value=1e-6, max_value=1e6).filter(lambda c: c != 1.0)


@given(study=_studies(scale=Scale.RAW), multiple=_multiples)
@_settings
def test_raw_effects_verdicts_do_not_depend_on_the_response_unit(study, multiple):
    original = _fit(study, lambda y: y)
    scaled = _fit(study, lambda y: multiple * y, margin_scale=multiple)

    _assert_same_locations(original, scaled)
    assert scaled.residual_sd == pytest.approx(multiple * original.residual_sd, rel=1e-6)
    for effect, other in zip(original.effects, scaled.effects, strict=True):
        assert other.estimate == pytest.approx(multiple * effect.estimate, rel=1e-6, abs=1e-9)


@given(study=_studies(scale=Scale.RAW), shift=st.floats(min_value=-1.0, max_value=1.0))
@_settings
def test_raw_effects_verdicts_do_not_depend_on_the_response_origin(study, shift):
    size = float(np.abs(study.analysis).max())
    original = _fit(study, lambda y: y)
    shifted = _fit(study, lambda y: y + shift * size)

    _assert_same_locations(original, shifted)
    for effect, other in zip(original.effects, shifted.effects, strict=True):
        assert other.estimate == pytest.approx(effect.estimate, rel=1e-6, abs=1e-9 * size)


@given(study=_studies(scale=Scale.LOG), multiple=_multiples)
@_settings
def test_log_effects_verdicts_and_block_ratio_do_not_depend_on_the_response_unit(study, multiple):
    original = _fit(study, lambda y: y)
    scaled = _fit(study, lambda y: multiple * y)

    _assert_same_locations(original, scaled)
    predictor, scaled_predictor = _predictor(original), _predictor(scaled)
    spread = block_spread(predictor.design, predictor.fit)
    other = block_spread(scaled_predictor.design, scaled_predictor.fit)
    if spread is not None and other is not None:
        assert other["ratio"] == pytest.approx(spread["ratio"], rel=1e-9)
    for effect, scaled_effect in zip(original.effects, scaled.effects, strict=True):
        assert scaled_effect.estimate == pytest.approx(effect.estimate, rel=1e-9)
    for margin, scaled_margin in zip(original.margins, scaled.margins, strict=True):
        assert scaled_margin.estimate == pytest.approx(multiple * margin.estimate, rel=1e-9)


@given(study=_studies(scale=Scale.RAW), multiple=_multiples)
@_settings
def test_optimizing_comparisons_pick_the_same_best_levels_in_any_unit(study, multiple):
    for objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE):
        original = _fit(study, lambda y: y, objective=objective)
        scaled = _fit(study, lambda y: multiple * y, margin_scale=multiple, objective=objective)

        assert _location_verdicts(scaled) == _location_verdicts(original)


@given(
    study=_studies(scale=Scale.RAW),
    multiple=_multiples,
    quantiles=st.tuples(st.floats(0.0, 1.0), st.floats(0.0, 1.0)),
)
@_settings
def test_limit_verdicts_do_not_depend_on_the_response_unit(study, multiple, quantiles):
    original = _fit(study, lambda y: y)
    scaled = _fit(study, lambda y: multiple * y)
    low, high = float(study.analysis.min()), float(study.analysis.max())
    lower, upper = sorted(low + q * (high - low) for q in quantiles)
    setting: dict[str, str | float] = {name: 0.0 for name in study.design.design.factors}
    if study.categorical:
        setting["strain"] = "mutant"
    prediction = _predictor(original).predict(setting)
    scaled_prediction = _predictor(scaled).predict(setting)

    for limits in ({"lower": lower}, {"upper": upper}, {"lower": lower, "upper": upper}):
        if limits.get("lower", -math.inf) >= limits.get("upper", math.inf):
            continue
        verdict = limit_verdict(prediction, **limits)["verdict"]
        scaled_limits = {key: multiple * value for key, value in limits.items()}
        assert limit_verdict(scaled_prediction, **scaled_limits)["verdict"] == verdict


@given(
    study=_studies(scale=Scale.RAW),
    multiple=_multiples,
    data=st.data(),
)
@_settings
def test_canonical_classification_does_not_depend_on_the_coefficient_unit(study, multiple, data):
    design = study.design.design
    width = len(design.codes)
    beta = np.array(
        data.draw(
            st.lists(st.floats(-100.0, 100.0), min_size=design.ends[-1], max_size=design.ends[-1])
        )
    )
    flat = data.draw(st.booleans())
    if flat:
        for index, term in enumerate(design.terms):
            if all(variable in design.codes for variable in term) and len(term) == 2:
                beta[design.columns(index)] = 0.0
        quadratic_term = design.terms.index((min(design.codes), min(design.codes)))
        beta[design.columns(quadratic_term)] = data.draw(st.floats(0.5, 5.0))
    cells = sorted({cell[design.offset + width :] for cell in study.design.cells})
    floor = 1e-12 * float(np.abs(beta).max())
    original = canonical_analysis(design, beta, cells, floor=floor)
    scaled = canonical_analysis(design, multiple * beta, cells, floor=multiple * floor)

    assert original is not None and scaled is not None
    assert scaled.classification == original.classification
    if flat:
        assert original.classification == "ridge"
    for surface, other in zip(original.surfaces, scaled.surfaces, strict=True):
        assert (surface.stationary_point is None) == (other.stationary_point is None)
        for coordinate, scaled_coordinate in zip(
            surface.stationary_point or (), other.stationary_point or (), strict=True
        ):
            assert scaled_coordinate.coded == pytest.approx(coordinate.coded, rel=1e-6)
            assert scaled_coordinate.in_range == coordinate.in_range
