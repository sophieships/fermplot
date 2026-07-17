"""Typed recipe and artifact models for synthetic bioprocess data."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AnomalyProfile = Literal["normal", "process_development", "underperforming", "pathology"]
# Only fed_batch is emitted today; the other modes are reserved descriptive
# metadata (no code branches on operation_mode) for future programs.
OperationMode = Literal["batch", "fed_batch", "continuous", "perfusion"]
SamplingProfile = Literal["standard", "company_history"]
PhaseType = Literal["batch", "feed", "production"]
EventType = Literal["inoculation", "feed_start", "induction", "harvest"]
MANIFEST_SCHEMA_VERSION = 2
GENERATOR_REVISION = "v3-corpus-2"
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class PathologySpec(BaseModel):
    """Deterministic sensor pathology applied after clean simulation."""

    kind: Literal["spike", "flatline", "warmup", "impossible", "range_excursion", "dropout"]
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
    tags: list[str] = Field(default_factory=list)
    duration_h: float = 48.0
    dt_h: float = 0.05
    feed_start_h: float = 8.0
    induction_h: float = 12.0
    mu_max_1_per_h: float = 0.72
    ks_g_per_l: float = 0.05
    yxs_g_per_g: float = 0.50
    maintenance_g_per_g_h: float = 0.025
    alpha_g_per_g: float = 0.025
    beta_g_per_g_h: float = 0.004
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


class Phase(BaseModel):
    """One relative-time process phase emitted by a simulator."""

    model_config = ConfigDict(extra="forbid")

    phase_type: PhaseType
    start_time_hours: float = Field(ge=0)
    end_time_hours: float = Field(ge=0)

    @model_validator(mode="after")
    def _ordered_interval(self) -> Phase:
        # A phase is an interval, so end may not precede start.
        if self.end_time_hours < self.start_time_hours:
            raise ValueError(
                f"phase {self.phase_type!r} ends ({self.end_time_hours}) "
                f"before it starts ({self.start_time_hours})"
            )
        return self


class Event(BaseModel):
    """One relative-time process event anchor emitted by a simulator."""

    model_config = ConfigDict(extra="forbid")

    event_type: EventType
    description: str = Field(min_length=1)
    time_hours: float = Field(ge=0)


class SeriesGroup(BaseModel):
    """One group of same-frequency CSV columns."""

    name: str
    time_column: str
    metrics: list[str] = Field(min_length=1)
    interval_h: float = Field(gt=0)
    noise_fraction: float = Field(ge=0, le=1)


class SyntheticRunManifest(BaseModel):
    """Run-level manifest entry for generated demo corpora."""

    model_config = ConfigDict(extra="forbid")

    manifest_schema_version: Literal[2] = MANIFEST_SCHEMA_VERSION
    corpus_name: str = Field(min_length=1)
    corpus_run_key: str = Field(min_length=1)
    corpus_fingerprint: str = Field(pattern=SHA256_PATTERN.pattern)
    entry_fingerprint: str = Field(pattern=SHA256_PATTERN.pattern)
    expected_run_count: int = Field(gt=0)
    campaign: str = Field(min_length=1)
    generator_revision: str = Field(min_length=1)
    run_name: str
    seed: int
    model_key: str
    organism: str
    product: str
    operation_mode: OperationMode
    program: str | None
    site: str | None
    scale_l: float
    anomaly_profile: AnomalyProfile
    run_start_day: int | None
    csv_path: str
    truth_path: str | None
    csv_sha256: str = Field(pattern=SHA256_PATTERN.pattern)
    truth_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN.pattern)
    expected_measurement_count: int | None = Field(default=None, ge=0)
    tags: list[str]
    phases: list[Phase]
    events: list[Event]
    expected_demo_tags: list[str]


class Artifact(BaseModel):
    """Generated artifact locations and truth metadata."""

    csv_path: Path
    truth_path: Path
    truth: dict[str, object]
    manifest: SyntheticRunManifest | None = None
