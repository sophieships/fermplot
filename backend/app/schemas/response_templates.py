"""Server-owned named quantities a response can be authored as, and their fixed fields."""

from typing import Literal

from app.core.analysis_event_choices import EVENT_VALUE_TOLERANCES, SourceTolerance
from app.core.response_quantities import ResponseQuantity
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.common import ClosedStrict
from app.schemas.scientific_specs import (
    EventSelection,
    EventToleranceRule,
    EventValueCalculation,
    EventWindow,
    ScientificSpecV1,
    SourceKind,
    TiterBasis,
    UniqueEventKind,
)


class EventToleranceRuleRead(ClosedStrict):
    """The hours an event-value draft takes when it keeps the default tolerance."""

    rule: EventToleranceRule
    assay_results: SourceTolerance
    measurements: SourceTolerance


class HarvestTiterTemplate(ClosedStrict):
    """Harvest titer fixes the metric role, method, event, selection and tolerance rule.

    The label, source kind and titer basis are defaults for a new draft.
    """

    quantity: ResponseQuantity
    label: str
    metric_role: Literal["product"]
    method: Literal["event_value:v1"]
    window: EventWindow
    selection: EventSelection
    tolerance_rule: EventToleranceRule
    source_kind: SourceKind
    titer_basis: TiterBasis


class ResponseAuthoringRead(ClosedStrict):
    """Named response quantities and the event tolerance rule drafts default to."""

    templates: list[HarvestTiterTemplate]
    event_tolerance: EventToleranceRuleRead


_TOLERANCE_RULE: EventToleranceRule = "event_value_tolerance_by_source:v1"

HARVEST_TITER = HarvestTiterTemplate(
    quantity="harvest_titer",
    label="Harvest titer",
    metric_role="product",
    method="event_value:v1",
    window=EventWindow(
        kind="event",
        event=UniqueEventKind(policy="unique_event_kind:v1", event_kind="final_harvest"),
    ),
    selection="prior",
    tolerance_rule=_TOLERANCE_RULE,
    source_kind="assay_results",
    titer_basis="concentration",
)


RESPONSE_AUTHORING = ResponseAuthoringRead(
    templates=[HARVEST_TITER],
    event_tolerance=EventToleranceRuleRead(
        rule=_TOLERANCE_RULE,
        assay_results=EVENT_VALUE_TOLERANCES["assay_results"],
        measurements=EVENT_VALUE_TOLERANCES["measurements"],
    ),
)


def quantity_issue(
    quantity: ResponseQuantity | None,
    spec: ScientificSpecV1 | ScientificSpecV2,
    spec_pointer: str,
    declared_basis: TiterBasis | None = None,
) -> dict[str, str] | None:
    """Return the refusal item for the first spec field that departs from a named quantity."""
    departure = (
        _harvest_titer_departure(spec, declared_basis)
        if quantity == HARVEST_TITER.quantity
        else None
    )
    if departure is None:
        return None
    pointer, reason = departure
    return {
        "pointer": f"{spec_pointer}{pointer}",
        "code": "response_quantity_mismatch",
        "message": reason,
    }


def _harvest_titer_departure(
    spec: ScientificSpecV1 | ScientificSpecV2, declared_basis: TiterBasis | None
) -> tuple[str, str] | None:
    template = HARVEST_TITER
    if not isinstance(spec, ScientificSpecV1) or not isinstance(
        spec.calculation, EventValueCalculation
    ):
        return "/calculation/method", f"A harvest titer uses {template.method}."
    if spec.selection.window != template.window:
        return "/selection/window", "A harvest titer reads the single final harvest event."
    parameters = spec.calculation.parameters
    if parameters.selection != template.selection:
        return (
            "/calculation/parameters/selection",
            "A harvest titer takes the last eligible value at or before harvest.",
        )
    if parameters.tolerance_rule != template.tolerance_rule:
        return (
            "/calculation/parameters/tolerance_rule",
            "A harvest titer uses the default tolerance for its source.",
        )
    if spec.input.titer_basis is None:
        return "/input/titer_basis", "A harvest titer declares its titer basis."
    if declared_basis is not None and spec.input.titer_basis != declared_basis:
        return "/input/titer_basis", "A harvest titer keeps its declared titer basis."
    return None
