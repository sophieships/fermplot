"""Manifest identity models for generated synthetic corpora, shared by generator and loader."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AnomalyProfile = Literal["normal", "process_development", "underperforming", "pathology"]

OperationMode = Literal["batch", "fed_batch", "continuous", "perfusion"]
PhaseType = Literal["batch", "feed", "production"]
EventType = Literal[
    "inoculation", "feed_start", "induction", "temperature_shift", "production_start", "harvest"
]
MANIFEST_SCHEMA_VERSION = 2
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
# Read by the generator and by ``app.db.backfill_corpus_timestamps``; both must agree.
MIN_FEED_PHASE_FRACTION = 0.05


class Phase(BaseModel):
    """One relative-time process phase emitted by a simulator."""

    model_config = ConfigDict(extra="forbid")

    phase_type: PhaseType
    start_time_hours: float = Field(ge=0)
    end_time_hours: float = Field(ge=0)

    @model_validator(mode="after")
    def _ordered_interval(self) -> Phase:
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
