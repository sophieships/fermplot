"""Typed recipe and artifact models for synthetic bioprocess data.

The manifest half lives in :mod:`app.db.corpus.manifest` (shipped in the image) and is
re-exported here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.corpus.manifest import (
    MANIFEST_SCHEMA_VERSION,
    AnomalyProfile,
    Event,
    EventType,
    OperationMode,
    Phase,
    PhaseType,
    SyntheticRunManifest,
)

SamplingProfile = Literal["standard", "company_history"]
GENERATOR_REVISION = "v4-mechanistic-10"
MIN_FEED_PHASE_FRACTION = 0.05

__all__ = [
    "GENERATOR_REVISION",
    "MANIFEST_SCHEMA_VERSION",
    "MIN_FEED_PHASE_FRACTION",
    "AnomalyProfile",
    "Artifact",
    "CampaignRecipe",
    "CampaignRun",
    "Event",
    "EventType",
    "ExpectedFlag",
    "OperationMode",
    "PathologySpec",
    "Phase",
    "PhaseType",
    "RunRecipe",
    "SamplePoint",
    "SamplingProfile",
    "SeriesGroup",
    "SyntheticRunManifest",
]


class PathologySpec(BaseModel):
    """Deterministic sensor pathology applied after clean simulation."""

    kind: Literal[
        "spike", "flatline", "warmup", "impossible", "range_excursion", "dropout", "offset"
    ]
    metric: str
    start_h: float
    duration_h: float = 0.0
    magnitude: float | None = None
    value: float | None = None
    expected_rule: str | None = None


class RunRecipe(BaseModel):
    """Single-run simulation recipe."""

    model_config = ConfigDict(extra="forbid")

    name: str = "ecoli_glucose_baseline"
    seed: int = 42
    model_key: str = "ecoli_glucose"
    organism: str = "E. coli K-12"
    product: str = "recombinant protein"
    operation_mode: OperationMode = "fed_batch"
    program: str | None = None
    site: str | None = None
    scale_l: float = 2.0
    run_start_day: int | None = None
    anomaly_profile: AnomalyProfile = "normal"
    sampling_profile: SamplingProfile = "standard"
    reported_productivity_g_l_h: float | None = None
    tags: list[str] = Field(default_factory=list)
    duration_h: float = 48.0
    dt_h: float = 0.05
    feed_start_h: float = 8.0
    induction_h: float = 12.0
    mu_max_1_per_h: float = 0.72
    ks_g_per_l: float = 0.05
    yxs_g_per_g: float = 0.50
    maintenance_g_per_g_h: float = 0.045
    alpha_g_per_g: float = 0.025
    beta_g_per_g_h: float = 0.004
    # Planned factor settings (designed-study inputs). None means the family default.
    # Semantics per family: state dir CONTRACT.md "RunRecipe planned-condition fields".
    temperature_c: float | None = None
    production_temperature_c: float | None = None
    temperature_shift_h: float | None = None
    inducer_mm: float | None = None
    feed_rate_g_l_h: float | None = None
    feed_bolus_percent_per_day: float | None = None
    methanol_setpoint_g_l: float | None = None
    ph_setpoint: float | None = None
    do_setpoint_percent: float | None = None
    inoculum_density: float | None = None
    clone: str | None = None
    medium: str | None = None
    pathologies: list[PathologySpec] = Field(default_factory=list)


class CampaignRun(BaseModel):
    """Run entry in a campaign recipe."""

    name: str
    seed: int
    corpus_run_key: str | None = None
    recipe: str = "ecoli_glucose_baseline"
    overrides: dict[str, Any] = Field(default_factory=dict)
    pathologies: list[PathologySpec] = Field(default_factory=list)


class CampaignRecipe(BaseModel):
    """Collection of related runs generated together."""

    name: str
    runs: list[CampaignRun]


class ExpectedFlag(BaseModel):
    """Expected validation rule output for a pathological fixture."""

    metric: str
    rule: str
    time_hours: float | None = None
    start_h: float | None = None
    end_h: float | None = None


class SamplePoint(BaseModel):
    """One sampled metric observation."""

    time_h: float
    value: float | None


class SeriesGroup(BaseModel):
    """One group of same-frequency CSV columns."""

    name: str
    time_column: str
    metrics: list[str] = Field(min_length=1)
    interval_h: float = Field(gt=0)
    noise_fraction: float = Field(ge=0, le=1)


class Artifact(BaseModel):
    """Generated artifact locations and truth metadata."""

    csv_path: Path
    truth_path: Path
    truth: dict[str, object]
    manifest: SyntheticRunManifest | None = None
