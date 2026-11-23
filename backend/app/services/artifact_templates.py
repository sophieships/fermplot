"""Prepare one code-owned starter template's evidence for its preview or instantiation.

Every evidence item is prepared under one scientific snapshot, one aggregate budget and
one deadline, and nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Any

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from app.core.board_limits import BOARD_ITEM_LIMIT
from app.core.clock import utc_now
from app.kernel.wire import NO_STORE
from app.db.database import SCIENTIFIC_READ_TIMEOUT_MS, engine, scientific_read_session
from app.models.domain import ARTIFACT_PAYLOAD_BYTES, Artifact
from app.schemas.artifact_templates import TemplateBindings
from app.schemas.artifacts import ArtifactSpec, KpiSpec, TimeseriesSpec
from app.schemas.auth import Principal
from app.schemas.scientific_queries import (
    SERIES_DISCOVERED_LIMIT,
    SERIES_RETAINED_POINT_LIMIT,
)
from app.schemas.study_summary import SummaryOptions
from app.services.artifact_kinds import PreparedArtifact, prepare_artifact
from app.services.scientific_queries import build_prepared_study_and_cohort, estimate_series
from app.services.starter_templates import NARRATIVE_KIND, StarterTemplate, TemplateItem
from app.services.study_summary import summarize_study

_SPECS = TypeAdapter(ArtifactSpec)

# One template is admitted under one query's allowance, not one per generated item: a
# three-item template may not read three times what a single chart may.
AGGREGATE_RETAINED_POINTS = SERIES_RETAINED_POINT_LIMIT
AGGREGATE_DISCOVERED_SERIES = SERIES_DISCOVERED_LIMIT
AGGREGATE_PAYLOAD_BYTES = ARTIFACT_PAYLOAD_BYTES
AGGREGATE_SECONDS = SCIENTIFIC_READ_TIMEOUT_MS / 1000


class TemplateRefused(HTTPException):
    """One template binding, slot or aggregate ceiling refused the whole operation."""

    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(422, detail={"code": code, **detail}, headers=NO_STORE)


class TemplateUnavailable(HTTPException):
    """The whole template spent the wall clock one interactive read is allowed."""

    def __init__(self) -> None:
        super().__init__(
            503,
            detail={"code": "template_deadline_exceeded"},
            headers={**NO_STORE, "Retry-After": "1"},
        )


def _bound_values(template: StarterTemplate, bindings: TemplateBindings) -> dict[str, Any]:
    """Check that exactly the declared slots are bound, and return their values.

    Raises:
        TemplateRefused: A required slot is missing, a slot this template does not
            declare was supplied, or a bounded selection is outside its declared size.
    """
    declared = {slot.name: slot for slot in template.slots}
    supplied = {
        name: value for name, value in bindings.model_dump().items() if value is not None
    }
    unknown = sorted(set(supplied) - set(declared))
    if unknown:
        raise TemplateRefused("template_slot_unknown", slots=unknown)
    missing = sorted(
        name for name, slot in declared.items() if slot.required and name not in supplied
    )
    if missing:
        raise TemplateRefused("template_binding_incomplete", slots=missing)
    for name, value in supplied.items():
        slot = declared[name]
        if not isinstance(value, list):
            continue
        if slot.minimum is not None and len(value) < slot.minimum:
            raise TemplateRefused("template_slot_too_small", slot=name, allowed=slot.minimum)
        if slot.maximum is not None and len(value) > slot.maximum:
            raise TemplateRefused("template_slot_too_large", slot=name, allowed=slot.maximum)
    return supplied


def _substitute(node: Any, values: dict[str, Any], title: str) -> Any:
    """Replace every slot and titled placeholder in one template spec."""
    if isinstance(node, dict):
        if set(node) == {"$slot"}:
            return values.get(node["$slot"])
        if set(node) == {"$titled"}:
            return f"{title}: {node['$titled']}"
        return {key: _substitute(item, values, title) for key, item in node.items()}
    if isinstance(node, list):
        return [_substitute(item, values, title) for item in node]
    return node


def _block_phrase(label: str | None) -> str:
    return "unblocked runs" if label is None else f"block {label}"


def _item_spec(
    item: TemplateItem,
    values: dict[str, Any],
    block: tuple[str, str | None] | None = None,
) -> ArtifactSpec:
    """Bind one template item's spec, refusing a binding the kind itself will not take.

    ``block`` names the generated item key and the block label of one KPI a per-block
    item expands into.

    Raises:
        TemplateRefused: The bound spec is not a valid definition of that kind.
    """
    bound = _substitute(item.spec, values, values["title"])
    item_key = item.item_key
    if block is not None:
        item_key, label = block
        bound |= {"title": f"{bound['title']}, {_block_phrase(label)}", "block_label": label}
    try:
        return _SPECS.validate_python(bound)
    except ValueError as exc:
        raise TemplateRefused("template_binding_invalid", item_key=item_key) from exc


@dataclass(frozen=True)
class PlacedItem:
    """One board item a prepared template places and the template item it came from."""

    item_key: str
    source: TemplateItem
    caption: str
    cites: tuple[str, ...]
    column_span: int = 12

    @property
    def kind(self) -> str:
        """Return the artifact kind of the template item this one came from."""
        return self.source.kind


def narrative_spec(
    item: PlacedItem, values: dict[str, Any], cited: dict[str, Artifact]
) -> ArtifactSpec:
    """Bind the narrative and append one citation per sibling item it cites."""
    bound = _substitute(item.source.spec, values, values["title"])
    bound["blocks"][0]["content"].extend(
        {
            "type": "citation",
            "materialization_id": str(cited[key].head_materialization_id),
            "label": key,
        }
        for key in item.cites
    )
    return _SPECS.validate_python(bound)


@dataclass(frozen=True)
class PreparedTemplate:
    """Every evidence item of one template, prepared together under one budget."""

    template: StarterTemplate
    values: dict[str, Any]
    items: tuple[PlacedItem, ...]
    specs: dict[str, ArtifactSpec]
    prepared: dict[str, PreparedArtifact]
    narrative_bytes: int
    payload_bytes: int
    retained_points: int
    discovered_series: int
    captured_at: datetime

    @property
    def evidence_keys(self) -> list[str]:
        """Name the placed items that carry prepared scientific evidence."""
        return [item.item_key for item in self.items if item.kind != NARRATIVE_KIND]


@dataclass
class TemplateAllowance:
    """One interactive query's ceilings and wall clock, spent across a whole template.

    Every item is charged against the same running total and every step shares one
    deadline, so a template of N items can neither read N times what one interactive
    query may nor run for N times as long.
    """

    ceilings: dict[str, int]
    deadline: float
    spent: dict[str, int]

    @classmethod
    def interactive(cls) -> "TemplateAllowance":
        """Open the allowance and the deadline the whole template shares."""
        ceilings = {
            "retained_points": AGGREGATE_RETAINED_POINTS,
            "discovered_series": AGGREGATE_DISCOVERED_SERIES,
            "payload_bytes": AGGREGATE_PAYLOAD_BYTES,
        }
        return cls(ceilings, monotonic() + AGGREGATE_SECONDS, dict.fromkeys(ceilings, 0))

    def projection(self) -> "TemplateAllowance":
        """Return the same ceilings and deadline for the estimate pass to spend first."""
        return TemplateAllowance(self.ceilings, self.deadline, dict.fromkeys(self.ceilings, 0))

    def spend(self, name: str, amount: int | None, *, item_key: str) -> None:
        """Charge one item against what the items before it left.

        Raises:
            TemplateRefused: The aggregate ceiling is exceeded; the whole template is
                refused and nothing further is read or prepared.
        """
        total = self.spent[name] + (amount or 0)
        if total > self.ceilings[name]:
            raise TemplateRefused(
                "template_budget_exceeded",
                limit=name,
                item_key=item_key,
                requested=total,
                allowed=self.ceilings[name],
            )
        self.spent[name] = total

    def assert_time_remains(self) -> None:
        """Refuse the whole template once the shared wall clock is spent.

        Raises:
            TemplateUnavailable: The aggregate deadline passed.
        """
        if monotonic() >= self.deadline:
            raise TemplateUnavailable()


def _project(
    snapshot: Session,
    actor: Principal,
    specs: dict[str, ArtifactSpec],
    allowance: TemplateAllowance,
) -> None:
    """Charge every discoverable item's projected read before any item is prepared.

    Only a series selection carries a cost the aggregate ceilings measure, and its
    discovery count reads no observation. A prepared-study item is not projected: its
    estimate would read the whole cohort a second time and reports nothing the aggregate
    charges.

    Raises:
        HTTPException: The projected reads exceed the aggregate allowance, or the shared
            deadline passed. Nothing has been prepared.
    """
    projection = allowance.projection()
    for item_key, spec in specs.items():
        if not isinstance(spec, TimeseriesSpec):
            continue
        projection.assert_time_remains()
        estimate = estimate_series(snapshot, actor, spec.query).series
        if estimate is None:
            continue
        projection.spend("discovered_series", estimate.discovered_series, item_key=item_key)
        projection.spend(
            "retained_points", estimate.projected_retained_points, item_key=item_key
        )


def _reported_blocks(snapshot: Session, actor: Principal, spec: KpiSpec) -> list[str | None]:
    """Return every block label the KPI's study summary reports for its response.

    The labels come in the summary's order, with the unblocked cohort last under a null
    label, so each names exactly the scope a ``block_label`` would. A response the study
    does not select reports none, and the KPI's own preparation then refuses it.
    """
    study, _ = build_prepared_study_and_cohort(snapshot, actor, spec.query)
    for entry in summarize_study(study, SummaryOptions()).responses:
        if entry.response.id == spec.response_id:
            return [block.block_label for block in entry.blocks]
    return []


def _place(
    snapshot: Session,
    actor: Principal,
    template: StarterTemplate,
    values: dict[str, Any],
    specs: dict[str, ArtifactSpec],
    allowance: TemplateAllowance,
) -> tuple[tuple[PlacedItem, ...], dict[str, ArtifactSpec]]:
    """Place every item, expanding a per-block KPI into one KPI per reported block.

    The expanded KPIs take the item's place in order, keyed by their position in the
    summary's block order, sharing one grid row's width, and every item that cites the
    declared KPI cites each of them instead.

    Raises:
        TemplateRefused: An expanded definition is invalid, or the template would place
            more items than one board holds. Nothing has been prepared.
        HTTPException: The study refused the selection, or the shared deadline passed.
    """
    blocks: dict[str, list[tuple[str, str | None]]] = {}
    for item in template.items:
        spec = specs.get(item.item_key)
        if not (item.per_block and isinstance(spec, KpiSpec)):
            continue
        allowance.assert_time_remains()
        labels = _reported_blocks(snapshot, actor, spec)
        if any(label is not None for label in labels):
            blocks[item.item_key] = [
                (f"{item.item_key}-{position}", label)
                for position, label in enumerate(labels, start=1)
            ]
    placed: list[PlacedItem] = []
    placed_specs: dict[str, ArtifactSpec] = {}
    for item in template.items:
        cites = tuple(
            key for cited in item.cites for key, _ in blocks.get(cited, [(cited, None)])
        )
        if item.item_key not in blocks:
            placed.append(PlacedItem(item.item_key, item, item.title, cites))
            if item.item_key in specs:
                placed_specs[item.item_key] = specs[item.item_key]
            continue
        span = max(3, 12 // len(blocks[item.item_key]))
        for key, label in blocks[item.item_key]:
            placed_specs[key] = _item_spec(item, values, (key, label))
            placed.append(
                PlacedItem(key, item, f"{item.title}, {_block_phrase(label)}", cites, span)
            )
    if len(placed) > BOARD_ITEM_LIMIT:
        raise TemplateRefused(
            "template_item_limit_exceeded", requested=len(placed), allowed=BOARD_ITEM_LIMIT
        )
    return tuple(placed), placed_specs


def prepare_template(
    actor: Principal, template: StarterTemplate, bindings: TemplateBindings
) -> PreparedTemplate:
    """Prepare every evidence item under one snapshot, one allowance and one deadline.

    Every series item is projected against what the items before it leave before any of
    them is prepared, so a template whose projected reads are unaffordable refuses without
    extracting a single observation for the items it could have afforded. A per-block KPI
    reads its study's summary once more, after the projection, to learn its blocks.

    Raises:
        HTTPException: A binding names a hidden or absent object, a kind refuses the
            bound selection, the aggregate points, series or payload ceiling is exceeded,
            the blocks would place more items than a board holds, or the shared deadline
            passed. Nothing is prepared beyond that point.
        ExperimentRefused: The prepared study refused a bound selection.
    """
    values = _bound_values(template, bindings)
    specs = {
        item.item_key: _item_spec(item, values)
        for item in template.items
        if item.kind != NARRATIVE_KIND
    }
    allowance = TemplateAllowance.interactive()
    prepared: dict[str, PreparedArtifact] = {}
    with scientific_read_session(engine) as snapshot:
        _project(snapshot, actor, specs, allowance)
        items, specs = _place(snapshot, actor, template, values, specs, allowance)
        for item_key, spec in specs.items():
            allowance.assert_time_remains()
            result = prepare_artifact(snapshot, actor, spec)
            allowance.spend("retained_points", result.retained_point_count, item_key=item_key)
            allowance.spend(
                "discovered_series", result.discovered_series_count, item_key=item_key
            )
            allowance.spend("payload_bytes", result.payload_bytes, item_key=item_key)
            prepared[item_key] = result
    narrative_bytes = len(values["narrative"].encode())
    for item in items:
        if item.kind == NARRATIVE_KIND:
            allowance.spend("payload_bytes", narrative_bytes, item_key=item.item_key)
    return PreparedTemplate(
        template=template,
        values=values,
        items=items,
        specs=specs,
        prepared=prepared,
        narrative_bytes=narrative_bytes,
        payload_bytes=allowance.spent["payload_bytes"],
        retained_points=allowance.spent["retained_points"],
        discovered_series=allowance.spent["discovered_series"],
        captured_at=utc_now(),
    )
