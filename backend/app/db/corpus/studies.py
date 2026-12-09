"""Designed-study sidecar (``studies.json``) beside a generated corpus manifest.

The generator writes one sidecar per corpus; ``app.db.adapt_demo_studies --studies`` authors
its contents through the HTTP command API. The loader ignores this file.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from app.core.analysis_event_choices import event_value_tolerance_by_source
from app.core.quality import SelectableQuality
from app.core.study_levels import FactorCoding
from app.core.study_limits import PLANNING_LIMITS, RESPONSE_DEFINITIONS
from app.db.corpus.study_design import (
    Label,
    StudyFactor,
    StudyReference,
    StudySidecarModel,
    StudyUnit,
    check_condition_value,
    condition_text,
)
from app.schemas.analysis_plans import EffectsModel
from app.schemas.common import FiniteNumber
from app.schemas.run_facts import CatalogCode
from app.schemas.scientific_specs import EventSelection, EventToleranceRule

STUDIES_SCHEMA_VERSION = 2
SIDECAR_FILENAME = "studies.json"

ExperimentType = Literal[
    "process_development", "optimization", "characterization", "comparison", "other"
]
ResponseObjective = Literal["maximize", "minimize", "target", "within_range", "descriptive"]
StudyStatus = Literal["active", "completed"]


class AllWindow(StudySidecarModel):
    """Every observation of the run."""

    kind: Literal["all"] = "all"


class PhaseWindow(StudySidecarModel):
    """Observations inside the run's single phase of this type."""

    kind: Literal["phase"]
    phase_type: Literal["batch", "feed", "production"]


class IntervalWindow(StudySidecarModel):
    """Observations inside a closed interval of source-relative hours."""

    kind: Literal["interval"]
    start_hours: float = Field(ge=0)
    end_hours: float = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> IntervalWindow:
        if self.start_hours > self.end_hours:
            raise ValueError("interval window must not end before it starts")
        return self


class EventWindow(StudySidecarModel):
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


class _Response(StudySidecarModel):
    label: Label
    position: int = Field(ge=1)
    objective: ResponseObjective = "descriptive"
    is_primary: bool = False
    target_value: float | None = None
    range_low: float | None = None
    range_high: float | None = None
    quality: list[SelectableQuality] = Field(
        default_factory=lambda: list[SelectableQuality](("good",))
    )

    @model_validator(mode="after")
    def _validate_definition(self) -> _Response:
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
        if "good" not in self.quality or len(set(self.quality)) != len(self.quality):
            raise ValueError(f"response {self.label!r}: quality must include good, once each")
        return self

    def _selection(self, window: ResponseWindow) -> dict[str, Any]:
        if isinstance(window, PhaseWindow):
            payload = {
                "kind": "phase",
                "phase": {"policy": "unique_phase_type:v1", "phase_type": window.phase_type},
            }
        elif isinstance(window, EventWindow):
            payload = {
                "kind": "event",
                "event": {"policy": "unique_event_kind:v1", "event_kind": window.event_kind},
            }
        else:
            payload = window.model_dump(mode="json")
        return {
            "window": payload,
            "quality": list(self.quality),
            "missing_policy": "no_result_with_reason",
        }

    def _upsert(self, spec: dict[str, Any]) -> dict[str, Any]:
        return {
            "label": self.label,
            "position": self.position,
            "objective": self.objective,
            "is_primary": self.is_primary,
            "target_value": _optional_text(self.target_value),
            "range_low": _optional_text(self.range_low),
            "range_high": _optional_text(self.range_high),
            "spec": spec,
        }


class StudyResponse(_Response):
    """One scalar response, expressed against the metric catalog by code and unit symbol."""

    metric_code: str = Field(min_length=1)
    unit: str | None = None
    dimensionless: bool = False
    source_kind: Literal["measurements", "assay_results"] = "measurements"
    window: ResponseWindow = Field(default_factory=AllWindow)
    method: Literal["min:v1", "max:v1", "sample_mean:v1", "last:v1", "event_value:v1"]

    @model_validator(mode="after")
    def _consistent(self) -> StudyResponse:
        if (self.unit is None) != self.dimensionless:
            raise ValueError(f"response {self.label!r}: give a unit or declare it dimensionless")
        is_event = self.method == "event_value:v1"
        if is_event != (self.window.kind == "event"):
            raise ValueError(
                f"response {self.label!r}: event_value:v1 pairs with an event window only"
            )
        return self

    def spec(self, metric_id: str, unit_id: str | None) -> dict[str, Any]:
        """Build the ``ScientificSpecV1`` payload once catalog identities are resolved."""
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
            "selection": self._selection(self.window),
            "calculation": calculation,
            "output": {"unit_id": unit_id, "dimensionless": self.dimensionless},
        }

    def upsert(self, metric_id: str, unit_id: str | None) -> dict[str, Any]:
        """The ``ResponseUpsert`` body for this response."""
        return self._upsert(self.spec(metric_id, unit_id))


class StudyBalanceInput(StudySidecarModel):
    """One balance input identified by catalog metric and acquisition source."""

    metric_code: str = Field(min_length=1)
    source_kind: Literal["measurements", "assay_results"]


class StudyYieldInputs(StudySidecarModel):
    """The concentration, delivery, and sampling roles for a product yield."""

    formed_concentration: StudyBalanceInput
    consumed_concentration: StudyBalanceInput
    sampled_volume: StudyBalanceInput | None = None
    consumed_delivered: StudyBalanceInput | None = None
    formed_delivered: StudyBalanceInput | None = None


class _StudyBalanceResponse(_Response):
    max_bracket_gap_hours: FiniteNumber = Field(ge=0)

    def _balance_upsert(
        self,
        metric_id: Callable[[str], str],
        roles: StudySidecarModel,
        window: AllWindow | PhaseWindow | IntervalWindow,
        method: str,
        **parameters: Any,
    ) -> dict[str, Any]:
        inputs = {
            role: {
                "metric_id": metric_id(entry["metric_code"]),
                "source_kind": entry["source_kind"],
                "acquisition_selection": {"policy": "unique_eligible_acquisition:v1"},
            }
            for role, entry in roles.model_dump(exclude_none=True).items()
        }
        return self._upsert(
            {
                "schema_version": 2,
                "inputs": inputs,
                "selection": self._selection(window),
                "calculation": {
                    "method": method,
                    "parameters": {
                        "max_bracket_gap_hours": self.max_bracket_gap_hours,
                        **parameters,
                    },
                },
            }
        )


class StudyYieldResponse(_StudyBalanceResponse):
    """Net formed product per gram of consumed substrate over one shared window."""

    method: Literal["yield:v1"]
    inputs: StudyYieldInputs
    unit: Literal["g/g"]
    window: Annotated[AllWindow | PhaseWindow | IntervalWindow, Field(discriminator="kind")]

    def upsert(self, metric_id: Callable[[str], str]) -> dict[str, Any]:
        """Build the yield response command with catalog identities for its inputs."""
        return self._balance_upsert(metric_id, self.inputs, self.window, self.method)


class StudyProductivityInputs(StudySidecarModel):
    """The assay and analytical sample counter used by headline productivity."""

    concentration: StudyBalanceInput
    sampled_volume: StudyBalanceInput


class StudyProductivityResponse(_StudyBalanceResponse):
    """Product delivered to the final harvest per pre-harvest liter and elapsed hour."""

    method: Literal["volumetric_productivity:v1"]
    inputs: StudyProductivityInputs
    unit: Literal["g/(L·h)"]

    def upsert(self, metric_id: Callable[[str], str]) -> dict[str, Any]:
        """Build the headline productivity command with catalog identities for its inputs."""
        return self._balance_upsert(
            metric_id, self.inputs, AllWindow(), self.method, variant="final_pre_harvest"
        )


ResponseDeclaration = Annotated[
    StudyResponse | StudyYieldResponse | StudyProductivityResponse, Field(discriminator="method")
]


class StudyLifecycle(StudySidecarModel):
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


class StudyAnalysisPlan(StudySidecarModel):
    """Effects declarations keyed by the sidecar's factor and response names."""

    effects_model: EffectsModel
    factor_codings: dict[str, FactorCoding]
    candidate_upper_limit_response: str | None = None


class StudyDefinition(StudySidecarModel):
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
    responses: list[ResponseDeclaration] = Field(
        default_factory=list, max_length=RESPONSE_DEFINITIONS
    )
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
                    check_condition_value(self.key, unit.label, factor, kind, value)
        return self

    def run_keys(self) -> list[str]:
        """Corpus run keys bound by units, in unit order."""
        return [unit.corpus_run_key for unit in self.units if unit.corpus_run_key is not None]


class StudiesSidecar(StudySidecarModel):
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


def _optional_text(value: float | None) -> str | None:
    return None if value is None else condition_text(value)


def _unique(key: str, what: str, values: list[Any]) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"study {key!r}: {what} must be unique")
