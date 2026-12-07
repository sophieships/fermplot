"""The alpha pilot design regenerated with fresh seeds: variants, unit types and unit values.

Every unit is built by the generator's own recipe builder (``study_runs``), simulated and
sampled in memory exactly as ``simulator.simulate_campaign`` does before it writes the CSV,
and its titer and maximum acetate are the product's evaluator over the sampled series:
``last:v1`` and ``max:v1`` on every observation, as the study's responses declare.

The null variant is the same study with block 2's medium-lot override removed and U28's
``underperforming`` profile set to ``normal``, so a unit of block 2 is the same recipe as
its block 1 counterpart. The unused factor is assigned to units for the fit only and never
reaches a recipe; it is balanced within every cell and block.
"""

from __future__ import annotations

import copy
import dataclasses
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import IntEnum, StrEnum
from typing import Literal
from uuid import UUID

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.schemas.scientific_specs import (
    ParameterlessCalculation,
    ScalarSpecInput,
    ScientificSpecV1,
    SpecOutput,
    SpecSelection,
)
from app.services.scientific_methods import (
    Observation,
    Outcome,
    ResolvedAcquisition,
    RunEvaluationInput,
    evaluate,
)
from app.services.study_effects import StudyUnit
from scripts.synth_data.models import CampaignRun, RunRecipe, SamplePoint
from scripts.synth_data.observations import derive_observations, observation_aliases
from scripts.synth_data.organisms.registry import get_simulator
from scripts.synth_data.pathologies import apply_pathologies
from scripts.synth_data.simulator import _sample_series, _series_groups
from scripts.synth_data.studies.definitions import (
    BLOCK_TWO_OVERRIDES,
    ECOLI_INDUCTION_DOE,
    StudySpec,
    UnitSpec,
)
from scripts.synth_data.studies.recipes import study_runs

DEFAULT_BASE_SEED = 2_107_000_000
# Every corpus, study and holdout seed is below 10**7. The sensor streams reduce seed
# products modulo 2**32, so every seed stays below it to keep each stream distinct.
SEED_FLOOR = 1_000_000_000
SEED_CEILING = 4_000_000_000
MAX_INDEX = 1_000_000
SLOTS = 32
IDENTITY_FIELDS = frozenset({"name", "seed", "run_start_day", "tags"})
FACTORS = tuple(factor.name for factor in ECOLI_INDUCTION_DOE.factors)
CONTROL_LEVELS = {FACTORS[0]: "30"}
NUMERIC_FACTORS = frozenset(
    factor.name for factor in ECOLI_INDUCTION_DOE.factors if factor.kind == "numeric"
)
UNUSED_FACTOR = "Unused factor"
UNUSED_LEVELS = ("A", "B")
_SERIES = UUID(int=0)


class Variant(StrEnum):
    """The regenerated campaign: the pilot as defined, or with its block made null."""

    PLANTED = "planted"
    NULL = "null"


class Stream(IntEnum):
    """Which seeds a draw takes; each stream owns its own slots."""

    PLANTED = 0
    NULL = 1
    TRUTH = 2


@dataclass(frozen=True, slots=True)
class Response:
    """One study response: the column the product reads and the method it applies."""

    key: str
    column: str
    method: Literal["last:v1", "max:v1"]


RESPONSES = (
    Response("titer", "Product Concentration (g/L)", "last:v1"),
    Response("max_acetate", "Acetate (g/L)", "max:v1"),
)


@dataclass(frozen=True, slots=True)
class DesignUnit:
    """One unit as the fit and the estimands see it.

    ``kind`` names its unit type: units of one type run the same recipe and differ only
    in their seed. ``normal`` is false for a unit with an anomaly profile.
    """

    label: str
    block: str | None
    levels: Mapping[str, str]
    declared: bool
    kind: str
    normal: bool


@dataclass(frozen=True, slots=True)
class UnitValues:
    """One simulated run's response values, the evaluator's reason for each missing one."""

    values: dict[str, float | None]
    reasons: dict[str, str]
    simulate_seconds: float
    evaluate_seconds: float


def seed_base(base_seed: int, index: int, stream: Stream) -> int:
    """Return the seed before slot 1 of one draw; a unit or type adds its slot, 1 to 31.

    Raises:
        ValueError: the base seed is outside its range or the index outside [0, MAX_INDEX).
    """
    if not SEED_FLOOR <= base_seed <= SEED_CEILING:
        raise ValueError(f"base seed {base_seed} is outside [{SEED_FLOOR}, {SEED_CEILING}]")
    if not 0 <= index < MAX_INDEX:
        raise ValueError(f"draw index {index} is outside [0, {MAX_INDEX})")
    return base_seed + (index * len(Stream) + stream) * SLOTS


def variant_spec(variant: Variant) -> StudySpec:
    """The pilot study, or the pilot with block 2 on block 1's lot and no anomalous unit."""
    if variant is Variant.PLANTED:
        return ECOLI_INDUCTION_DOE
    units = tuple(
        dataclasses.replace(
            unit,
            overrides={
                key: value
                for key, value in unit.overrides.items()
                if key not in BLOCK_TWO_OVERRIDES
            },
            anomaly_profile="normal",
            note=None,
        )
        for unit in ECOLI_INDUCTION_DOE.units
    )
    return dataclasses.replace(ECOLI_INDUCTION_DOE, units=units)


def campaign_runs(variant: Variant, base_seed: int, index: int) -> list[CampaignRun]:
    """The variant's runs for one campaign, each unit at its own fresh seed."""
    first = seed_base(base_seed, index, Stream[variant.name])
    runs = study_runs(dataclasses.replace(variant_spec(variant), seed_base=first))
    if len(runs) >= SLOTS:
        raise ValueError(f"{len(runs)} units do not fit in {SLOTS - 1} seed slots")
    return runs


def type_label(run: CampaignRun) -> str:
    """Name a run's unit type by the recipe fields that vary in the pilot design."""
    overrides = run.overrides
    return (
        f"{overrides['production_temperature_c']:g} C, {overrides['inducer_mm']:g} mM, "
        f"medium {overrides.get('medium', 'default')}, {overrides['anomaly_profile']}"
    )


def unit_types(runs: Sequence[CampaignRun]) -> dict[str, CampaignRun]:
    """The first run of each unit type, by type label, in run order.

    Raises:
        ValueError: one label names two recipes that differ in more than their identity.
    """
    recipes: dict[str, bytes] = {}
    first: dict[str, CampaignRun] = {}
    for run in runs:
        label = type_label(run)
        recipe = {key: value for key, value in run.overrides.items() if key not in IDENTITY_FIELDS}
        payload = {
            "model": run.recipe,
            "overrides": recipe,
            "pathologies": [spec.model_dump() for spec in run.pathologies],
        }
        key = canonical_bytes(payload, ASCII_COMPACT_FINITE)
        if recipes.setdefault(label, key) != key:
            raise ValueError(f"unit type {label!r} names two different recipes")
        first.setdefault(label, run)
    return first


def truth_runs(base_seed: int, index: int) -> dict[str, CampaignRun]:
    """One run of every unit type of either variant, each at its own fresh seed, by type."""
    templates = unit_types(
        [run for variant in Variant for run in study_runs(variant_spec(variant))]
    )
    if len(templates) >= SLOTS:
        raise ValueError(f"{len(templates)} unit types do not fit in {SLOTS - 1} seed slots")
    first = seed_base(base_seed, index, Stream.TRUTH)
    return {
        label: run.model_copy(
            update={"seed": first + slot, "overrides": {**run.overrides, "seed": first + slot}}
        )
        for slot, (label, run) in enumerate(templates.items(), start=1)
    }


def _level(value: float | int | str) -> str:
    if isinstance(value, str):
        return value
    return format(Decimal(str(value)).normalize(), "f")


def _unused_levels(units: Sequence[UnitSpec]) -> dict[str, str]:
    cells: dict[tuple[object, ...], list[str]] = {}
    for unit in units:
        cell = (unit.block_label, *(unit.planned[name] for name in FACTORS))
        cells.setdefault(cell, []).append(unit.label)
    levels: dict[str, str] = {}
    for parity, block in enumerate(dict.fromkeys(unit.block_label for unit in units)):
        singles = 0
        for (cell_block, *_), labels in cells.items():
            if cell_block != block:
                continue
            if len(labels) == 1:
                levels[labels[0]] = UNUSED_LEVELS[(singles + parity) % 2]
                singles += 1
                continue
            for position, label in enumerate(labels):
                levels[label] = UNUSED_LEVELS[position % 2]
    return levels


def design_units(variant: Variant) -> tuple[DesignUnit, ...]:
    """The variant's units with their block, levels (the unused factor's too) and type."""
    spec = variant_spec(variant)
    executed = spec.executed_units()
    unused = _unused_levels(executed)
    runs = study_runs(spec)
    unit_types(runs)
    return tuple(
        DesignUnit(
            label=unit.label,
            block=unit.block_label,
            levels={
                **{name: _level(unit.planned[name]) for name in FACTORS},
                UNUSED_FACTOR: unused[unit.label],
            },
            declared=unit.replicate_kind == "independent",
            kind=type_label(run),
            normal=unit.anomaly_profile == "normal",
        )
        for unit, run in zip(executed, runs, strict=True)
    )


def study_units(
    units: Sequence[DesignUnit], factors: Sequence[str], values: Mapping[str, float | None]
) -> list[StudyUnit]:
    """The fit's units, one value each, built as the study read builds independent units."""
    return [
        StudyUnit(
            unit.label,
            unit.block,
            {name: unit.levels[name] for name in factors},
            [values[unit.label]],
            unit.declared,
        )
        for unit in units
    ]


def run_recipe(run: CampaignRun) -> RunRecipe:
    """The recipe ``simulate_campaign`` builds for a run from the generator's base recipe."""
    data = RunRecipe().model_dump()
    data.update(run.overrides)
    data.update(
        name=run.name,
        seed=run.seed,
        model_key=run.recipe,
        pathologies=[copy.deepcopy(spec) for spec in run.pathologies],
    )
    return RunRecipe.model_validate(data)


def sampled_series(recipe: RunRecipe) -> dict[str, list[SamplePoint]]:
    """The series ``simulate_recipe`` writes to the CSV, kept in memory."""
    clean = get_simulator(recipe.model_key)(recipe)
    series = _sample_series(clean, recipe, _series_groups(clean))
    apply_pathologies(series, recipe.pathologies)
    derive_observations(series, observation_aliases(recipe.model_key))
    return series


def evaluate_response(
    points: Sequence[SamplePoint], response: Response
) -> tuple[float | None, str | None]:
    """The product's value of one response over a sampled series, or its reason for none."""
    spec = ScientificSpecV1(
        input=ScalarSpecInput(metric_id=_SERIES, source_kind="measurements"),
        selection=SpecSelection(),
        calculation=ParameterlessCalculation(method=response.method),
        output=SpecOutput(unit_id=_SERIES),
    )
    # Neither column has a quality rule or valid range in the metric catalogue, so
    # ingestion keeps every reading good and the response's good-only filter drops none.
    observations = [
        Observation(str(index), _SERIES, "good", point.value, point.time_h)
        for index, point in enumerate(points)
    ]
    result = evaluate(
        spec,
        RunEvaluationInput(
            run_id=_SERIES,
            acquisition=ResolvedAcquisition(_SERIES),
            values_unit_id=_SERIES,
            observations=observations,
        ),
    )
    if result.outcome is Outcome.VALUE:
        return result.value, None
    return None, str(result.reason)


def simulate(run: CampaignRun) -> UnitValues:
    """Simulate one run in memory and evaluate every response on it."""
    started = time.perf_counter()
    series = sampled_series(run_recipe(run))
    simulated = time.perf_counter()
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for response in RESPONSES:
        value, reason = evaluate_response(series[response.column], response)
        values[response.key] = value
        if reason is not None:
            reasons[response.key] = reason
    return UnitValues(values, reasons, simulated - started, time.perf_counter() - simulated)
