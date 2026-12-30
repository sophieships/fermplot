"""Choose the Effects model terms and coding on the planned design."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

import numpy as np

from app.core.study_levels import FactorStratum
from app.schemas.analysis_plans import EffectsModel
from app.services.effects.fit.aliases import (
    OmittedTerms,
    confounded_mains,
    omitted_mains,
    omitted_terms,
)
from app.services.effects.fit.design import (
    EffectsDesign,
    EffectsDesignShape,
    Level,
    StudyUnit,
    check_study_units,
    effects_design_shape,
    numeric_coding_from_design,
)
from app.services.effects.fit.matrix import (
    Refusal,
    RefusalReason,
    interaction_refusal,
    model_matrix,
)
from app.services.effects.fit.screening import screening_basis
from app.services.effects.fit.split_plot import SplitPlot


class StudyEffectsDesign:
    """Select an Effects model on the declared units, independently of any response."""

    def __init__(
        self,
        units: Sequence[StudyUnit],
        factors: Sequence[str],
        model: EffectsModel | None = None,
        *,
        numeric_factors: Collection[str] = (),
        shape: EffectsDesignShape | None = None,
        factor_strata: Mapping[str, FactorStratum] | None = None,
        model_factors: Collection[str] = (),
        interaction_factors: Collection[str] = (),
    ) -> None:
        self.units = sorted(units, key=lambda unit: unit.unit_id)
        names = tuple(factors)
        split = factor_strata is not None or any(
            unit.whole_plot_label is not None for unit in self.units
        )
        check_study_units(self.units, names)
        if len(set(model_factors)) != len(model_factors) or not set(model_factors) <= set(names):
            raise ValueError("Select distinct factors from the planned design")
        if interaction_factors and (
            model != "two_factor_interactions"
            or len(interaction_factors) != 2
            or len(set(interaction_factors)) != 2
            or not set(interaction_factors) <= set(model_factors or names)
        ):
            raise ValueError("A selected interaction requires two distinct modeled factors")
        self.interaction_factors = tuple(interaction_factors)
        self.planned = [
            (unit.block, tuple(unit.levels[name] for name in names)) for unit in self.units
        ]
        self.shape = (
            shape
            if shape is not None
            else effects_design_shape(
                names, [levels for _, levels in self.planned], numeric_factors
            )
        )
        basis = self.shape.factorial_levels
        modeled = tuple(name for name in names if not model_factors or name in model_factors)
        self.uses_subset = modeled != names
        projected = (
            self.planned
            if not self.uses_subset
            else [(unit.block, tuple(unit.levels[name] for name in modeled)) for unit in self.units]
        )

        def make_design(
            *,
            full_factors: bool = False,
            interactions: bool = True,
            quadratic: bool = False,
            pair: Collection[str] = (),
        ) -> EffectsDesign:
            return EffectsDesign(
                self.planned if full_factors else projected,
                names if full_factors else modeled,
                numeric_factors,
                interactions=interactions,
                quadratic=quadratic,
                factorial_levels=basis,
                model_factors=modeled if full_factors else (),
                interaction_factors=pair,
            )

        self.full_design = full = make_design()
        cells = [full.values(block, levels) for block, levels in projected]
        matrix = model_matrix(full, cells)
        self.screening = isinstance(matrix, Refusal)
        self.suggestion: EffectsModel = (
            "main_effects"
            if not split and (self.screening or self.shape.definitive_screening)
            else "two_factor_interactions"
        )
        quadratic, quadratic_matrix = None, matrix
        if model == "full_quadratic" or (
            not split and model is None and numeric_factors and self.shape.response_surface
        ):
            quadratic = make_design(quadratic=True)
            quadratic_matrix = model_matrix(quadratic, cells)
            if not isinstance(quadratic_matrix, Refusal):
                self.suggestion = "full_quadratic"
        self.model = self.suggestion if model is None else model
        settings = (
            make_design(
                full_factors=True,
                interactions=self.model != "main_effects",
                quadratic=self.model == "full_quadratic",
                pair=interaction_factors,
            )
            if self.uses_subset
            else None
        )
        if settings is not None and model is None and not split and self.model != "main_effects":
            candidate = quadratic_matrix if self.model == "full_quadratic" else matrix
            assert not isinstance(candidate, Refusal)
            points = [settings.values(*point) for point in self.planned]
            if confounded_mains(settings, candidate, omitted_mains(settings, points)):
                self.suggestion = self.model = "main_effects"
                settings = make_design(
                    full_factors=True, interactions=False, pair=interaction_factors
                )
        self.default_quadratic = model is None and self.model == "full_quadratic"
        self.design = full
        if self.model == "main_effects" or interaction_factors:
            self.design = make_design(
                interactions=self.model != "main_effects", pair=interaction_factors
            )
            matrix = model_matrix(self.design, cells)
        elif self.model == "full_quadratic":
            assert quadratic is not None
            self.design = quadratic
            matrix = quadratic_matrix
        self.settings_design = settings if settings is not None else self.design
        self.interaction_refusal: Refusal | None = None
        self.deferred_interaction_refusal: Refusal | None = None
        if (
            not split
            and model == "two_factor_interactions"
            and isinstance(matrix, Refusal)
            and matrix.reason is not RefusalReason.COLLINEAR_DESIGN
        ):
            refusal = interaction_refusal(self.design, cells)
            if (
                matrix.reason is RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM
                and screening_basis(self.design, cells) is not None
            ):
                self.deferred_interaction_refusal = refusal
            else:
                self.interaction_refusal = refusal
        self.matrix = matrix
        self.cells = cells
        self.split_plot: SplitPlot | Refusal | None = None
        if split:
            self.screening = False
            if self.uses_subset:
                self.split_plot = Refusal(RefusalReason.SPLIT_PLOT_REQUIRES_ALL_FACTORS)
                return
            self.split_plot = SplitPlot.validate(
                self.design,
                factor_strata or {},
                [u.whole_plot_label for u in self.units],
                [levels for _, levels in projected],
                [u.unit_id for u in self.units],
            )
            collinear = (
                isinstance(matrix, Refusal) and matrix.reason is RefusalReason.COLLINEAR_DESIGN
            )
            if (
                self.model == "full_quadratic"
                and not collinear
                and (isinstance(matrix, Refusal) or not self.design.codes)
            ):
                self.matrix = Refusal(RefusalReason.SPLIT_PLOT_QUADRATIC_NOT_ESTIMABLE)

    @property
    def estimability_refused(self) -> bool:
        """Whether the selected model cannot be estimated on the planned points."""
        return isinstance(self.matrix, Refusal) and self.matrix.reason in {
            RefusalReason.EMPTY_CELL,
            RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM,
            RefusalReason.RANK_DEFICIENT,
            RefusalReason.COLLINEAR_DESIGN,
        }

    def aliases(
        self, cells: list[tuple[Level, ...]], matrix: np.ndarray | None
    ) -> OmittedTerms | Refusal:
        """Compare omitted terms on planned and contributing units."""
        if not self.uses_subset and self.model != "main_effects" and not self.interaction_factors:
            return OmittedTerms()
        planned = (
            cells
            if len(cells) == len(self.planned)
            else [self.settings_design.values(*point) for point in self.planned]
        )
        return omitted_terms(self.settings_design, planned, cells, matrix)


def effects_coding_defaults(
    units: Sequence[StudyUnit],
    names: Sequence[str],
    numeric: Collection[str],
    model: EffectsModel | None,
) -> tuple[EffectsDesignShape, frozenset[str]]:
    """Identify the planned quantitative layout and choose default factor codings."""
    units = [u for u in units if all(name in u.levels for name in names)]
    points = [tuple(u.levels[name] for name in names) for u in units]
    shape = effects_design_shape(names, points, numeric)
    if shape.response_surface or shape.definitive_screening:
        return shape, frozenset(numeric)
    non_center = [p for u, p in zip(units, points, strict=True) if not u.center]
    grid = [{point[i] for point in non_center} for i in range(len(names))]
    admitted = [
        u
        for u, p in zip(units, points, strict=True)
        if not u.center or all(level in allowed for level, allowed in zip(p, grid, strict=True))
    ]
    return shape, numeric_coding_from_design(
        names,
        non_center,
        numeric,
        categorical_refused=lambda: StudyEffectsDesign(admitted, names, model).estimability_refused,
    )
