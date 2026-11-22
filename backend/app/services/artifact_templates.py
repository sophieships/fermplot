"""Preview and instantiate one code-owned starter template.

Preview prepares bounded ephemeral evidence and writes nothing. Instantiate prepares
the complete set under one scientific snapshot and one aggregate budget, then publishes
every artifact, definition, materialization, board, item, citation, receipt and audit row
in one transaction, or publishes none of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Any

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.kernel.wire import NO_STORE
from app.db.database import SCIENTIFIC_READ_TIMEOUT_MS, engine, scientific_read_session
from app.models.domain import ARTIFACT_PAYLOAD_BYTES, Artifact
from app.schemas.artifact_templates import (
    TemplateBindings,
    TemplatePreviewItem,
    TemplatePreviewRead,
)
from app.schemas.artifacts import (
    ArtifactSpec,
    PAYLOAD_SCHEMA_BUILD,
    RENDERER_PROFILE,
    TimeseriesSpec,
)
from app.schemas.auth import Principal
from app.schemas.boards import BoardCitationWrite, BoardCreate, BoardItemWrite
from app.schemas.scientific_queries import (
    SERIES_DISCOVERED_LIMIT,
    SERIES_RETAINED_POINT_LIMIT,
)
from app.services import artifacts as artifact_service
from app.services import boards as board_service
from app.services.artifact_kinds import PreparedArtifact, prepare_artifact
from app.services.command_receipts import CommandContext, CommandResult
from app.services.scientific_queries import estimate_series
from app.services.starter_templates import NARRATIVE_KIND, StarterTemplate, TemplateItem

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


def _item_spec(item: TemplateItem, values: dict[str, Any]) -> ArtifactSpec:
    """Bind one template item's spec, refusing a binding the kind itself will not take.

    Raises:
        TemplateRefused: The bound spec is not a valid definition of that kind.
    """
    bound = _substitute(item.spec, values, values["title"])
    try:
        return _SPECS.validate_python(bound)
    except ValueError as exc:
        raise TemplateRefused("template_binding_invalid", item_key=item.item_key) from exc


def _narrative_bound_spec(
    item: TemplateItem, values: dict[str, Any], cited: dict[str, Artifact]
) -> ArtifactSpec:
    """Bind the narrative and append one citation per sibling item it declares."""
    bound = _substitute(item.spec, values, values["title"])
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
    specs: dict[str, ArtifactSpec]
    prepared: dict[str, PreparedArtifact]
    narrative_bytes: int
    payload_bytes: int
    retained_points: int
    discovered_series: int
    captured_at: datetime

    @property
    def evidence_keys(self) -> list[str]:
        """Name the generated items that carry prepared scientific evidence."""
        return [item.item_key for item in self.template.items if item.kind != NARRATIVE_KIND]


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


def prepare_template(
    actor: Principal, template: StarterTemplate, bindings: TemplateBindings
) -> PreparedTemplate:
    """Prepare every evidence item under one snapshot, one allowance and one deadline.

    Every series item is projected against what the items before it leave before any of
    them is prepared, so a template whose projected reads are unaffordable refuses without
    extracting a single observation for the items it could have afforded.

    Raises:
        HTTPException: A binding names a hidden or absent object, a kind refuses the
            bound selection, the aggregate points, series or payload ceiling is exceeded,
            or the shared deadline passed. Nothing is prepared beyond that point.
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
    for item in template.items:
        if item.kind == NARRATIVE_KIND:
            allowance.spend("payload_bytes", narrative_bytes, item_key=item.item_key)
    return PreparedTemplate(
        template=template,
        values=values,
        specs=specs,
        prepared=prepared,
        narrative_bytes=narrative_bytes,
        payload_bytes=allowance.spent["payload_bytes"],
        retained_points=allowance.spent["retained_points"],
        discovered_series=allowance.spent["discovered_series"],
        captured_at=utc_now(),
    )


def preview_template(prepared: PreparedTemplate) -> TemplatePreviewRead:
    """Report the whole prepared template; no artifact, board or domain row exists."""
    template = prepared.template
    items = []
    for item in template.items:
        if item.kind == NARRATIVE_KIND:
            items.append(
                TemplatePreviewItem(
                    item_key=item.item_key,
                    kind=item.kind,
                    title=f"{prepared.values['title']}: {item.title}",
                    payload=None,
                    payload_bytes=prepared.narrative_bytes,
                    warnings=[],
                    cites=list(item.cites),
                )
            )
            continue
        result = prepared.prepared[item.item_key]
        items.append(
            TemplatePreviewItem(
                item_key=item.item_key,
                kind=item.kind,
                title=prepared.specs[item.item_key].title,
                payload=result.payload,
                payload_bytes=result.payload_bytes,
                definition_hash=result.definition_hash,
                input_vector_hash=result.input_vector_hash,
                warnings=result.warnings,
                cites=list(item.cites),
            )
        )
    return TemplatePreviewRead(
        key=template.key,
        version=template.version,
        hash=template.hash,
        mode=template.mode,
        items=items,
        total_payload_bytes=prepared.payload_bytes,
        total_retained_points=prepared.retained_points,
        total_discovered_series=prepared.discovered_series,
        renderer_profile=RENDERER_PROFILE,
        renderer_build=PAYLOAD_SCHEMA_BUILD,
        captured_at=prepared.captured_at,
    )


def instantiate_template(
    db: Session, context: CommandContext, prepared: PreparedTemplate, bindings: TemplateBindings
) -> CommandResult:
    """Publish every artifact, its evidence, the board and its citations, or none of them.

    The whole prepared set is fenced under one pass of share locks, so the board's items
    are mutually coherent or the command publishes nothing. The narrative is prepared
    last, inside this transaction, because its citations name materializations that only
    exist once the evidence items are inserted.
    """
    template = prepared.template
    artifact_service.fence_prepared(
        db, context.workspace_id, list(prepared.prepared.values())
    )
    published: dict[str, Artifact] = {
        item_key: artifact_service.insert_artifact(
            db, context, prepared.specs[item_key], prepared.prepared[item_key]
        )
        for item_key in prepared.evidence_keys
    }
    db.flush()
    for item in template.items:
        if item.kind != NARRATIVE_KIND:
            continue
        spec = _narrative_bound_spec(item, prepared.values, published)
        published[item.item_key] = artifact_service.insert_artifact(
            db, context, spec, prepare_artifact(db, context.actor, spec)
        )
    db.flush()
    document = BoardCreate(
        title=prepared.values["title"],
        mode=template.mode,
        items=[
            BoardItemWrite(
                item_key=item.item_key,
                artifact_id=published[item.item_key].id,
                caption=item.title,
                citations=[
                    BoardCitationWrite(
                        evidence_item_key=key,
                        materialization_id=published[key].head_materialization_id,
                    )
                    for key in item.cites
                ],
            )
            for item in template.items
        ],
    )
    board = board_service.create_board(
        db,
        context,
        document,
        board_service.resolve_document(
            db,
            context.workspace_id,
            document,
            slots={item.item_key: item.item_key for item in template.items},
        ),
        template=board_service.TemplateOrigin(
            key=template.key,
            version=template.version,
            hash=template.hash,
            bindings=bindings.model_dump(mode="json", exclude_none=True),
        ),
    )
    return CommandResult(
        status_code=201,
        result_kind="board",
        result_id=board.id,
        record_revision=board.record_revision,
        context_revision=None,
    )
