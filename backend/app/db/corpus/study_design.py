"""Factors, units, and references in a designed-study sidecar."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import FiniteNumber
from app.schemas.run_opening_amounts import RunOpeningAmountDeclare

FactorKind = Literal["numeric", "categorical"]
SampleRole = Literal["treatment", "control", "blank"]
DesignRole = Literal["factorial", "center_point", "validation", "unspecified"]
ReplicateKind = Literal["independent", "grouped", "unspecified"]
ConditionValue = float | int | str
Label = Annotated[str, Field(min_length=1, max_length=120)]


class StudySidecarModel(BaseModel):
    """Reject fields the study sidecar does not declare."""

    model_config = ConfigDict(extra="forbid")


class StudyFactor(StudySidecarModel):
    """One designed factor; ``levels`` bound every planned value of that factor."""

    name: Label
    kind: FactorKind
    unit: str | None = None
    dimensionless: bool = False
    position: int = Field(ge=1)
    levels: list[ConditionValue] | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def _consistent(self) -> StudyFactor:
        if (self.unit is None) != self.dimensionless:
            raise ValueError(f"factor {self.name!r}: give a unit or declare it dimensionless")
        if self.kind == "categorical":
            if self.levels is None:
                raise ValueError(f"categorical factor {self.name!r} needs levels")
            if any(not isinstance(level, str) for level in self.levels):
                raise ValueError(f"categorical factor {self.name!r} levels must be text")
        elif self.levels is not None and any(isinstance(level, str) for level in self.levels):
            raise ValueError(f"numeric factor {self.name!r} levels must be numbers")
        if self.levels is not None and len(set(map(str, self.levels))) != len(self.levels):
            raise ValueError(f"factor {self.name!r} levels must be unique")
        return self

    def level_strings(self) -> list[str] | None:
        """Levels as the API's text form (``30`` not ``30.0``)."""
        if self.levels is None:
            return None
        return [condition_text(level) for level in self.levels]


class StudyProductivityRun(StudySidecarModel):
    """The harvest record and any zero opening declaration for one execution."""

    harvest_hours: FiniteNumber = Field(gt=0)
    harvest_volume_l: FiniteNumber = Field(gt=0)
    opening: RunOpeningAmountDeclare | None = None


class StudyUnit(StudySidecarModel):
    """One design unit; ``corpus_run_key`` is null for blank or never-executed units."""

    label: Label
    position: int = Field(ge=1)
    corpus_run_key: str | None = None
    sample_role: SampleRole
    design_role: DesignRole = "unspecified"
    replicate_kind: ReplicateKind = "unspecified"
    replicate_group: str | None = Field(default=None, max_length=120)
    block_label: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=10000)
    planned: dict[str, ConditionValue] = Field(default_factory=dict)
    recorded: dict[str, ConditionValue] | None = None
    recorded_provenance: str | None = Field(default=None, min_length=1, max_length=2000)
    productivity: StudyProductivityRun | None = None

    @model_validator(mode="after")
    def _recorded_needs_a_run(self) -> StudyUnit:
        if self.corpus_run_key is None and self.recorded is not None:
            raise ValueError(f"unit {self.label!r} has recorded values but no run")
        if self.corpus_run_key is None and self.productivity is not None:
            raise ValueError(f"unit {self.label!r} has productivity inputs but no run")
        if (self.recorded is None) != (self.recorded_provenance is None):
            raise ValueError(f"unit {self.label!r}: recorded values and provenance go together")
        if self.sample_role == "blank" and self.corpus_run_key is not None:
            raise ValueError(f"blank unit {self.label!r} must not bind a run")
        return self


class StudyReference(StudySidecarModel):
    """A labelled reference run outside the study's own units."""

    corpus_run_key: str = Field(min_length=1)
    label: Label
    position: int = Field(ge=1)


def condition_text(value: ConditionValue) -> str:
    """Render a planned or recorded value the way the condition API stores it."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        raise TypeError("boolean condition values are not allowed")
    if isinstance(value, int):
        return str(value)
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def check_condition_value(
    key: str, label: str, factor: StudyFactor, kind: str, value: ConditionValue
) -> None:
    """Validate the value of a unit condition against the named factor."""
    if factor.kind == "categorical":
        if not isinstance(value, str):
            raise ValueError(f"study {key!r} unit {label!r}: {kind} {factor.name!r} must be text")
    elif isinstance(value, str) or isinstance(value, bool):
        raise ValueError(f"study {key!r} unit {label!r}: {kind} {factor.name!r} must be numeric")
    if kind == "planned":
        levels = factor.level_strings()
        if levels is not None and condition_text(value) not in levels:
            raise ValueError(
                f"study {key!r} unit {label!r}: planned {factor.name!r}={value!r} "
                f"is not one of the declared levels {factor.levels}"
            )
