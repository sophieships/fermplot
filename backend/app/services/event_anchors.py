"""Helpers for deterministic run event anchor resolution."""

from collections import defaultdict
from typing import Sequence, get_args
from uuid import UUID

from sqlalchemy import SQLColumnExpression, func
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.analysis_choice_types import ChoiceKey
from app.core.analysis_view_choices import VIEW_CHOICES
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import RunEvent
from app.models.run_events import EventKind
from app.schemas.analysis_choice_records import ChoiceFact, DefaultOrigin
from app.schemas.runs import ComparisonRequestOrigin
from app.schemas.series import EventAlignment, EventAnchorResolution, EventOccurrence

# PostgreSQL `trim` strips spaces only; both sides strip this set so SQL and Python agree.
_EVENT_TYPE_WHITESPACE = " \t\n\r\f\v"
_OCCURRENCES = get_args(get_args(EventOccurrence)[0])
_CARDINALS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
_TEENS = (
    "eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def _default_origin(key: ChoiceKey, *facts: ChoiceFact) -> DefaultOrigin:
    rule = VIEW_CHOICES[key].rule
    assert rule is not None
    return DefaultOrigin(
        kind="default", rule_id=rule.id, rule_version=rule.version, facts=list(facts)
    )


def comparison_anchor_origins(
    growth_metrics: tuple[str, ...], occurrence: EventOccurrence | None
) -> tuple[ComparisonRequestOrigin | DefaultOrigin, ComparisonRequestOrigin | DefaultOrigin]:
    """Attribute the anchor and occurrence of a live comparison."""
    requested = ComparisonRequestOrigin()
    anchor_origin = (
        _default_origin(
            "growth_anchor_inoculation",
            ChoiceFact(name="metric_kinds", value=dict.fromkeys(growth_metrics, "biomass")),
        )
        if growth_metrics
        else requested
    )
    occurrence_origin = (
        _default_origin("compare_event_occurrence_label") if occurrence is None else requested
    )
    return anchor_origin, occurrence_origin


def _number_words(number: int, *, ordinal: bool) -> str:
    for scale, label in ((1_000_000, "million"), (1000, "thousand"), (100, "hundred")):
        if number >= scale:
            quotient, remainder = divmod(number, scale)
            prefix = f"{_number_words(quotient, ordinal=False)} {label}"
            if remainder:
                return f"{prefix} {_number_words(remainder, ordinal=ordinal)}"
            return f"{prefix}th" if ordinal else prefix
    if number >= 20:
        tens, units = divmod(number, 10)
        prefix = _TENS[tens - 2]
        if units:
            return f"{prefix}-{_number_words(units, ordinal=ordinal)}"
        return f"{prefix[:-1]}ieth" if ordinal else prefix
    if not ordinal:
        return _CARDINALS[number]
    return _OCCURRENCES[number - 1] if number <= 10 else _TEENS[number - 11]


def _resolution(
    run_id: str, selector: str, event: RunEvent | None, label: str | None = None
) -> EventAnchorResolution:
    event_ts = event.event_ts_utc if event is not None else None
    return EventAnchorResolution(
        run_id=UUID(run_id),
        event_type=selector,
        status="missing" if event is None else "missing_timestamp" if event_ts is None else "found",
        event_id=event.id if event is not None else None,
        event_ts_utc=event_ts,
        label=label,
    )


def resolve_event_kind_alignment(
    db: Session, run_ids: Sequence[str], event_kind: str, occurrence: EventOccurrence
) -> EventAlignment:
    """Resolve each run's selected occurrence of a closed catalog kind."""
    kind = db.get(EventKind, event_kind)
    if kind is None:
        raise Refusal(
            RefusalKind.INVALID, "invalid_event_anchor_kind", event_anchor_kind=event_kind
        )
    events_by_run: dict[str, list[RunEvent]] = defaultdict(list)
    for event in (
        db.query(RunEvent)
        .filter(RunEvent.run_id.in_(run_ids), RunEvent.event_kind == event_kind)
        .order_by(RunEvent.event_ts_utc.asc().nullslast(), RunEvent.id)
        .all()
    ):
        events_by_run[str(event.run_id)].append(event)

    index = occurrence - 1 if isinstance(occurrence, int) else _OCCURRENCES.index(occurrence)
    if occurrence == "last":
        index = -1
    ordinal = _number_words(occurrence, ordinal=True) if isinstance(occurrence, int) else occurrence
    repeated_label = f"{ordinal.capitalize()} {kind.label[:1].lower()}{kind.label[1:]}"
    anchors = []
    for run_id in run_ids:
        events = events_by_run[run_id]
        event = events[index] if events and index < len(events) else None
        label = (repeated_label if len(events) > 1 else kind.label) if event is not None else None
        anchors.append(_resolution(run_id, event_kind, event, label))
    return EventAlignment(
        rule="event_kind_occurrence",
        event_kind=event_kind,
        occurrence=occurrence,
        label=repeated_label
        if any(len(events) > 1 for events in events_by_run.values())
        else kind.label,
        anchors=anchors,
    )


def event_type_matches(column: SQLColumnExpression[str], event_type: str) -> ColumnElement[bool]:
    """Match an event type trimmed of whitespace and lower-cased, as every event lookup does."""
    stored = func.lower(func.btrim(column, _EVENT_TYPE_WHITESPACE))
    return stored == _normalize_event_type(event_type)


def _normalize_event_type(event_type: str) -> str:
    return event_type.strip(_EVENT_TYPE_WHITESPACE).lower()


def resolve_event_anchor_alignment_inputs(
    db: Session,
    run_ids: Sequence[str],
    event_type: str,
) -> list[EventAnchorResolution]:
    """Resolve the earliest matching event per run, in input order, with explicit misses."""
    normalized_run_ids = list(dict.fromkeys(str(run_id) for run_id in run_ids))
    normalized_event_type = _normalize_event_type(event_type)
    if not normalized_run_ids:
        return []

    events = (
        db.query(RunEvent)
        .filter(
            RunEvent.run_id.in_(normalized_run_ids),
            event_type_matches(RunEvent.event_type, normalized_event_type),
        )
        .order_by(
            RunEvent.run_id,
            RunEvent.event_ts_utc.asc().nullslast(),
            RunEvent.created_at.asc(),
            RunEvent.id.asc(),
        )
        .all()
    )

    first_event_by_run: dict[str, RunEvent] = {}
    for event in events:
        run_id = str(event.run_id)
        first_event_by_run.setdefault(run_id, event)

    return [
        _resolution(run_id, normalized_event_type, first_event_by_run.get(run_id))
        for run_id in normalized_run_ids
    ]
