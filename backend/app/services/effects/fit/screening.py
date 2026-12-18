"""Screen saturated two-level fits using Lenth's pseudo standard error."""

import math
from statistics import median
from typing import Literal

import numpy as np
from scipy.stats import norm, t

from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects_screening import (
    EffectsOmittedInteraction,
    EffectsScreeningEffect,
    EffectsScreeningFit,
)
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.matrix import design_matrix
from app.services.effects.fit.ols import ROUNDING


def screening_basis(design: EffectsDesign, cells: list[tuple[Level, ...]]) -> np.ndarray | None:
    """Return orthogonal effect columns adjusted for the intercept and block."""
    terms = design.terms[design.offset :]
    if (
        len(cells) != design.ends[-1]
        or len(terms) < 7
        or any(len(levels) != 2 for levels in design.levels)
        or any(len(set(term)) != len(term) for term in terms)
    ):
        return None

    levels = np.array(
        [
            [
                1.0 if level == planned[1] else -1.0
                for level, planned in zip(cell[design.offset :], design.levels, strict=True)
            ]
            for cell in cells
        ]
    )
    contrasts = np.column_stack(
        [np.prod(levels[:, np.array(term) - design.offset], axis=1) for term in terms]
    )
    block = design_matrix(design, cells, through=design.offset)
    q, _ = np.linalg.qr(block)
    adjusted = contrasts - q @ (q.T @ contrasts)
    gram = adjusted.T @ adjusted
    length = gram[0, 0]
    if length <= ROUNDING * len(cells) or not np.allclose(
        gram, length * np.eye(len(terms)), rtol=0, atol=ROUNDING * length
    ):
        return None
    return adjusted


def fit_screening(
    design: EffectsDesign,
    basis: np.ndarray,
    y: np.ndarray,
    *,
    model: EffectsModel,
    model_version: int,
    scale: Literal["raw", "log"],
    test_level: float,
    omitted_interactions: tuple[EffectsOmittedInteraction, ...],
    planned_units: int,
) -> EffectsScreeningFit:
    """Report the half-normal positions and Lenth margins on the response scale."""
    effects = 2 * ((y - y.mean()) @ basis) / np.sum(basis**2, axis=0)
    floor = ROUNDING * float(np.linalg.norm(y)) / math.sqrt(len(y))
    effects[np.abs(effects) <= floor] = 0
    ordered = sorted(
        zip(design.terms[design.offset :], effects.tolist(), strict=True),
        key=lambda item: abs(item[1]),
    )
    magnitudes = [abs(effect) for _, effect in ordered]
    count = len(magnitudes)
    s0 = 1.5 * median(magnitudes)
    pse = 1.5 * median(value for value in magnitudes if value < 2.5 * s0) if s0 else 0.0
    df = count / 3
    me = float(t.isf(test_level / 2, df)) * pse
    sme = float(t.isf(-math.expm1(math.log1p(-test_level) / count) / 2, df)) * pse
    log = scale == "log"
    report = math.exp if log else float
    return EffectsScreeningFit(
        kind="exploratory",
        model_version=model_version,
        model=model,
        scale=scale,
        test_level=test_level,
        residual_df=0,
        effect_count=count,
        planned_units=planned_units,
        fitted_units=len(y),
        pseudo_df=df,
        pse=report(pse),
        me=report(me),
        sme=report(sme),
        log_pse=pse if log else None,
        log_me=me if log else None,
        log_sme=sme if log else None,
        effects=[
            EffectsScreeningEffect(
                term=" × ".join(design.names(term)),
                effect=report(effect),
                abs_effect=report(abs(effect)),
                plotting_position=float(norm.ppf(0.5 + 0.5 * (index + 0.5) / count)),
                beyond_me=abs(effect) > me,
                beyond_sme=abs(effect) > sme,
                log_effect=effect if log else None,
                log_abs_effect=abs(effect) if log else None,
            )
            for index, (term, effect) in enumerate(ordered)
        ],
        omitted_interactions=list(omitted_interactions),
    )
