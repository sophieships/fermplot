"""Input digests and design facts attached to Effects fits."""

from collections import Counter
from collections.abc import Mapping, Sequence
from uuid import UUID

from pydantic import JsonValue

from app.core.analysis_choice_types import FactName
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_levels import FactorStratum, ordered_study_levels
from app.schemas.prepared_study import PreparedResponse, PreparedStudy
from app.services.effects.fit import Scale, StudyEffectsDesign
from app.services.effects.retained.confirmations import confirmation_inputs
from app.services.effects.retained.prepared_design import (
    ActiveFactor,
    EffectsDesignUnit,
    PreparedEffectsDesign,
)
from app.services.prepared_matrix_values import cell_inputs, response_cell


def effects_inputs_digest(
    design: PreparedEffectsDesign,
    units: list[EffectsDesignUnit],
    factors: Sequence[ActiveFactor],
    response: PreparedResponse,
    scale: Scale,
    *,
    model_version: int,
    factor_strata: Mapping[UUID, FactorStratum],
    plan_revision: int,
    convention_version: int,
    controls: Mapping[str, str],
) -> str:
    """Digest the design, response inputs and conventions consumed by the fit."""
    return canonical_digest(
        {
            "model_version": model_version,
            **(
                {"factor_strata": {str(k): v for k, v in factor_strata.items()}}
                if design.split_plot
                else {}
            ),
            "analysis_plan_revision": plan_revision,
            "convention_version": convention_version,
            "response_objective": response.objective,
            "control_levels": dict(controls),
            "scale": scale.value,
            "design_shape": {
                "response_surface": design.shape.response_surface,
                "definitive_screening": design.shape.definitive_screening,
            },
            "factors": [
                {
                    "id": factor.id,
                    "version": factor.version,
                    "unit": design.factor_units.get(factor.name),
                    "numeric": factor.name in design.numeric_factors,
                    "factorial_levels": design.shape.factorial_levels.get(factor.name),
                }
                for factor in factors
            ],
            "units": [
                {
                    "id": unit.unit_id,
                    "block": unit.block,
                    **({"whole_plot_label": unit.whole_plot_label} if design.split_plot else {}),
                    "replicates_declared": unit.declared,
                    "center": unit.center,
                    "levels": {
                        str(factor.id): level
                        for factor, level in zip(factors, unit.levels, strict=True)
                    },
                    "cells": {
                        str(run.id): cell_inputs(response_cell(run, response.id))
                        for run in unit.runs
                    },
                }
                for unit in units
            ],
            "validation": {
                "runs": confirmation_inputs(design.validation, response.id),
                "fitted_preparations": sorted(
                    {unit.replicate_group for unit in units if unit.replicate_group is not None}
                ),
            }
            if design.validation
            else None,
        },
        ARTIFACT_V1,
    )


def effects_design_facts(
    study: PreparedStudy,
    design: PreparedEffectsDesign,
    factors: Sequence[ActiveFactor],
    selection: StudyEffectsDesign | None,
) -> dict[FactName, JsonValue]:
    """Describe the factors, blocks, levels and replicates used for Effects."""
    facts: dict[FactName, JsonValue] = {
        "factor_kinds": {factor.name: factor.kind for factor in factors},
        "run_cohort_membership": {
            "home_runs": study.totals.home_runs,
            "references": study.totals.references,
        },
    }
    if (units := design.units) is not None:
        blocks = {unit.block for unit in units}
        facts["design_blocks_and_factors"] = {
            "blocks": sorted(blocks, key=lambda block: (block is not None, block)),
            "factors": [factor.name for factor in factors],
            "screening": selection.screening if selection is not None else None,
        }
        levels: dict[str, JsonValue] = {
            factor.name: list[JsonValue](
                ordered_study_levels({unit.levels[index] for unit in units})
            )
            for index, factor in enumerate(factors)
        }
        facts["design_levels"] = levels
        facts["replicate_membership"] = {
            "units": len(units),
            "runs_per_unit": dict(Counter(str(len(unit.runs)) for unit in units)),
        }
    return facts
