"""Designed-study sidecar (``studies.json``) beside a generated corpus manifest.

The generator writes one sidecar per corpus; ``app.db.adapt_demo_studies --studies`` authors
its contents through the HTTP command API. The loader ignores this file.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.analysis_event_choices import event_value_tolerance_by_source
from app.core.quality import SelectableQuality
from app.core.study_levels import FactorCoding
from app.core.study_limits import PLANNING_LIMITS, RESPONSE_DEFINITIONS
from app.schemas.analysis_plans import EffectsModel
from app.schemas.run_facts import CatalogCode
from app.schemas.scientific_specs import EventSelection, EventToleranceRule

STUDIES_SCHEMA_VERSION = 2
SIDECAR_FILENAME = "studies.json"

FactorKind = Literal["numeric", "categorical"]
ExperimentType = Literal[
    "process_development", "optimization", "characterization", "comparison", "other"
]
SampleRole = Literal["treatment", "control", "blank"]
DesignRole = Literal["factorial", "center_point", "validation", "unspecified"]
ReplicateKind = Literal["independent", "grouped", "unspecified"]
ResponseObjective = Literal["maximize", "minimize", "target", "within_range", "descriptive"]
StudyStatus = Literal["active", "completed"]
ConditionValue = float | int | str

Label = Annotated[str, Field(min_length=1, max_length=120)]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StudyFactor(_Closed):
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


class StudyUnit(_Closed):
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

    @model_validator(mode="after")
    def _recorded_needs_a_run(self) -> StudyUnit:
        if self.corpus_run_key is None and self.recorded is not None:
            raise ValueError(f"unit {self.label!r} has recorded values but no run")
        if (self.recorded is None) != (self.recorded_provenance is None):
            raise ValueError(f"unit {self.label!r}: recorded values and provenance go together")
        if self.sample_role == "blank" and self.corpus_run_key is not None:
            raise ValueError(f"blank unit {self.label!r} must not bind a run")
        return self


class StudyReference(_Closed):
    """A labelled reference run outside the study's own units."""

    corpus_run_key: str = Field(min_length=1)
    label: Label
    position: int = Field(ge=1)


class AllWindow(_Closed):
    """Every observation of the run."""

    kind: Literal["all"] = "all"


class PhaseWindow(_Closed):
    """Observations inside the run's single phase of this type."""

    kind: Literal["phase"]
    phase_type: Literal["batch", "feed", "production"]


class IntervalWindow(_Closed):
    """Observations inside a closed interval of source-relative hours."""

    kind: Literal["interval"]
    start_hours: float = Field(ge=0)
    end_hours: float = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> IntervalWindow:
        if self.start_hours > self.end_hours:
            raise ValueError("interval window must not end before it starts")
        return self


class EventWindow(_Closed):
    """The run's single event of this kind, for ``event_value:v1``."""

    kind: Literal["event"]
    event_kind: CatalogCode
    selection: EventSelection = "nearest"
    tolerance_hours: float | None = Field(default=None, exclude_if=lambda value: value is None)
    tolerance_rule: EventToleranceRule | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _one_tolerance(self) -> EventWindow:
        if self.tolerance_rule is not None and self.tolerance_hours is not None:
            raise ValueError("event window takes either a tolerance rule or tolerance_hours")
        return self


ResponseWindow = Annotated[
    AllWindow | PhaseWindow | IntervalWindow | EventWindow, Field(discriminator="kind")
]


class StudyResponse(_Closed):
    """One scalar response, expressed against the metric catalog by code and unit symbol."""

    label: Label
    position: int = Field(ge=1)
    objective: ResponseObjective = "descriptive"
    is_primary: bool = False
    target_value: float | None = None
    range_low: float | None = None
    range_high: float | None = None
    metric_code: str = Field(min_length=1)
    unit: str | None = None
    dimensionless: bool = False
    source_kind: Literal["measurements", "assay_results"] = "measurements"
    window: ResponseWindow = Field(default_factory=AllWindow)
    # The frozen sidecar cannot express a rate input basis or fit parameters.
    method: Literal["min:v1", "max:v1", "sample_mean:v1", "last:v1", "event_value:v1"]
    quality: list[SelectableQuality] = Field(
        default_factory=lambda: list[SelectableQuality](("good",))
    )

    @model_validator(mode="after")
    def _consistent(self) -> StudyResponse:
        if (self.unit is None) != self.dimensionless:
            raise ValueError(f"response {self.label!r}: give a unit or declare it dimensionless")
        # The responses API requires both bounds for within_range and none otherwise.
        bounded = self.range_low is not None or self.range_high is not None
        if self.objective == "within_range":
            if self.range_low is None or self.range_high is None:
                raise ValueError(f"response {self.label!r}: within_range needs both bounds")
            if self.range_low > self.range_high:
                raise ValueError(f"response {self.label!r}: range_low exceeds range_high")
        elif bounded:
            raise ValueError(f"response {self.label!r}: only within_range carries a range")
        if self.objective == "target" and self.target_value is None:
            raise ValueError(f"response {self.label!r}: target objective needs target_value")
        if self.objective == "within_range" and self.range_low is None and self.range_high is None:
            raise ValueError(f"response {self.label!r}: within_range needs a bound")
        if self.range_low is not None and self.range_high is not None:
            if self.range_low > self.range_high:
                raise ValueError(f"response {self.label!r}: range_low exceeds range_high")
        is_event = self.method == "event_value:v1"
        if is_event != (self.window.kind == "event"):
            raise ValueError(
                f"response {self.label!r}: event_value:v1 pairs with an event window only"
            )
        if "good" not in self.quality or len(set(self.quality)) != len(self.quality):
            raise ValueError(f"response {self.label!r}: quality must include good, once each")
        return self

    def spec(self, metric_id: str, unit_id: str | None) -> dict[str, Any]:
        """Build the ``ScientificSpecV1`` payload once catalog identities are resolved."""
        window: dict[str, Any]
        if self.window.kind == "all":
            window = {"kind": "all"}
        elif self.window.kind == "phase":
            window = {
                "kind": "phase",
                "phase": {"policy": "unique_phase_type:v1", "phase_type": self.window.phase_type},
            }
        elif self.window.kind == "interval":
            window = {
                "kind": "interval",
                "start_hours": self.window.start_hours,
                "end_hours": self.window.end_hours,
            }
        else:
            window = {
                "kind": "event",
                "event": {"policy": "unique_event_kind:v1", "event_kind": self.window.event_kind},
            }
        calculation: dict[str, Any] = {"method": self.method, "parameters": {}}
        if self.window.kind == "event":
            parameters: dict[str, Any] = {"selection": self.window.selection}
            if self.window.tolerance_rule is None:
                parameters["tolerance_hours"] = self.window.tolerance_hours or 0.0
            else:
                parameters["tolerance_hours"] = event_value_tolerance_by_source(
                    self.source_kind, self.metric_code
                )
                parameters["tolerance_rule"] = self.window.tolerance_rule
            calculation["parameters"] = parameters
        return {
            "schema_version": 1,
            "input": {
                "metric_id": metric_id,
                "source_kind": self.source_kind,
                "acquisition_selection": {"policy": "unique_eligible_acquisition:v1"},
            },
            "selection": {
                "window": window,
                "quality": list(self.quality),
                "missing_policy": "no_result_with_reason",
            },
            "calculation": calculation,
            "output": {"unit_id": unit_id, "dimensionless": self.dimensionless},
        }

    def upsert(self, metric_id: str, unit_id: str | None) -> dict[str, Any]:
        """The ``ResponseUpsert`` body for this response."""
        return {
            "label": self.label,
            "position": self.position,
            "objective": self.objective,
            "is_primary": self.is_primary,
            "target_value": _optional_text(self.target_value),
            "range_low": _optional_text(self.range_low),
            "range_high": _optional_text(self.range_high),
            "spec": self.spec(metric_id, unit_id),
        }


class StudyLifecycle(_Closed):
    """Target lifecycle state after authoring; ``completed`` freezes a conclusion."""

    status: StudyStatus = "active"
    conclusion: str | None = Field(default=None, max_length=20000)
    acknowledge_incomplete_reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _completed_has_conclusion(self) -> StudyLifecycle:
        if self.status == "completed" and not (self.conclusion or "").strip():
            raise ValueError("a completed study needs a conclusion")
        if self.status != "completed" and self.acknowledge_incomplete_reason is not None:
            raise ValueError("acknowledge_incomplete_reason applies to completed studies only")
        return self


class StudyAnalysisPlan(_Closed):
    """Effects declarations keyed by the sidecar's factor and response names."""

    effects_model: EffectsModel
    factor_codings: dict[str, FactorCoding]
    candidate_upper_limit_response: str | None = None


class StudyDefinition(_Closed):
    """One designed study: factors, the unit grid, references, responses and lifecycle."""

    key: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=1, max_length=255)
    experiment_type: ExperimentType
    program: str | None = Field(default=None, max_length=120)
    objective: str | None = Field(default=None, max_length=10000)
    description: str | None = Field(default=None, max_length=10000)
    factors: list[StudyFactor] = Field(default_factory=list, max_length=PLANNING_LIMITS["factors"])
    units: list[StudyUnit] = Field(min_length=1, max_length=PLANNING_LIMITS["planned_units"])
    references: list[StudyReference] = Field(
        default_factory=list, max_length=PLANNING_LIMITS["reference_runs"]
    )
    responses: list[StudyResponse] = Field(default_factory=list, max_length=RESPONSE_DEFINITIONS)
    lifecycle: StudyLifecycle = Field(default_factory=StudyLifecycle)
    analysis_plan: StudyAnalysisPlan | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _consistent(self) -> StudyDefinition:
        factors = {factor.name: factor for factor in self.factors}
        if len(factors) != len(self.factors):
            raise ValueError(f"study {self.key!r}: factor names must be unique")
        _unique(self.key, "factor positions", [f.position for f in self.factors])
        _unique(self.key, "unit labels", [unit.label for unit in self.units])
        _unique(self.key, "unit positions", [unit.position for unit in self.units])
        _unique(
            self.key,
            "corpus_run_keys",
            [unit.corpus_run_key for unit in self.units if unit.corpus_run_key is not None],
        )
        _unique(self.key, "reference positions", [r.position for r in self.references])
        _unique(self.key, "reference run keys", [r.corpus_run_key for r in self.references])
        _unique(self.key, "response positions", [r.position for r in self.responses])
        _unique(self.key, "response labels", [r.label for r in self.responses])
        unit_keys = {unit.corpus_run_key for unit in self.units}
        for reference in self.references:
            if reference.corpus_run_key in unit_keys:
                raise ValueError(
                    f"study {self.key!r}: reference {reference.corpus_run_key} is also a unit"
                )
        # The responses API admits a batch only with exactly one primary response.
        if self.responses and sum(response.is_primary for response in self.responses) != 1:
            raise ValueError(f"study {self.key!r}: exactly one primary response")
        if self.analysis_plan is not None:
            unknown = self.analysis_plan.factor_codings.keys() - factors.keys()
            if unknown:
                raise ValueError(
                    f"study {self.key!r}: analysis plan names unknown factors {sorted(unknown)}"
                )
            limit = self.analysis_plan.candidate_upper_limit_response
            if limit is not None and not any(
                r.label == limit and r.range_high is not None for r in self.responses
            ):
                raise ValueError(f"study {self.key!r}: response {limit!r} has no upper limit")
        for unit in self.units:
            for kind, values in (("planned", unit.planned), ("recorded", unit.recorded or {})):
                for name, value in values.items():
                    factor = factors.get(name)
                    if factor is None:
                        raise ValueError(
                            f"study {self.key!r} unit {unit.label!r}: unknown factor {name!r}"
                        )
                    _check_value(self.key, unit.label, factor, kind, value)
        return self

    def run_keys(self) -> list[str]:
        """Corpus run keys bound by units, in unit order."""
        return [unit.corpus_run_key for unit in self.units if unit.corpus_run_key is not None]


class StudiesSidecar(_Closed):
    """The ``studies.json`` document."""

    schema_version: Literal[2] = STUDIES_SCHEMA_VERSION
    corpus_name: str = Field(min_length=1)
    generator_revision: str = Field(min_length=1)
    studies: list[StudyDefinition] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_keys(self) -> StudiesSidecar:
        _unique("sidecar", "study keys", [study.key for study in self.studies])
        _unique("sidecar", "study names", [study.name for study in self.studies])
        return self

    def all_run_keys(self) -> set[str]:
        """Every corpus run key any study binds or references."""
        keys: set[str] = set()
        for study in self.studies:
            keys.update(study.run_keys())
            keys.update(reference.corpus_run_key for reference in study.references)
        return keys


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


def _optional_text(value: float | None) -> str | None:
    return None if value is None else condition_text(value)


def _unique(key: str, what: str, values: list[Any]) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"study {key!r}: {what} must be unique")


def _check_value(
    key: str, label: str, factor: StudyFactor, kind: str, value: ConditionValue
) -> None:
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
