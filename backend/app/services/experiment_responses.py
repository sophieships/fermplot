from collections.abc import Mapping
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.analysis_event_choices import event_value_tolerance_by_source
from app.core.choice_records import person_origin
from app.core.clock import utc_now
from app.core.digests import ASCII_COMPACT_FINITE, canonical_digest
from app.core.response_quantities import ResponseQuantity
from app.core.study_limits import RESPONSE_DEFINITIONS
from app.kernel.refusals import BatchRefusal, RefusalKind
from app.models.domain import (
    ExperimentResponseDefinition,
    ExperimentResponseSpecMetric,
    ExperimentResponseSpecVersion,
    MeasurementType,
    Run,
    RunEvent,
    Unit,
)
from app.models.run_events import EventKind
from app.schemas.experiment_responses import RESPONSE_SPEC, ResponseSpec
from app.schemas.response_templates import HARVEST_TITER, quantity_issue
from app.schemas.scientific_specs import (
    EventSelector,
    ScientificSpecV1,
    dimensionless_pointer,
    event_selectors,
)
from app.services.analysis_plans import ensure_analysis_plan
from app.services.balance.retained import balance_output, balance_response_metrics
from app.services.command_receipts import CommandContext, CommandResult
from app.services.effects.fit import Scale
from app.services.experiment_design import (
    _batch_error,
    _capacity,
    _json_value,
    _locked_experiment,
    _unique_ids,
    _visible_rows,
)
from app.services.experiments import publish_experiment_change, visible_experiment
from app.services.formula_units import valid_declaration
from app.services.response_spec_choices import specification_choices, version_choices
from app.services.response_spec_versions import latest_spec_version
from app.services.scientific_catalog import harvest_titer_metric

DEFINITION_FIELDS = (
    "label",
    "position",
    "objective",
    "target_value",
    "range_low",
    "range_high",
    "is_primary",
    "analysis_scale",
    "quantity",
)
CONTEXT_FIELDS = frozenset({"objective", "target_value", "range_low", "range_high", "is_primary"})
_NEW_DEFAULTS = {
    "objective": "descriptive",
    "target_value": None,
    "range_low": None,
    "range_high": None,
    "is_primary": False,
    "analysis_scale": Scale.RAW.value,
    "quantity": None,
}


def canonical_spec_digest(spec: Mapping[str, object]) -> str:
    return canonical_digest(spec, ASCII_COMPACT_FINITE)


def check_response_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, body: Mapping[str, Any]
) -> None:
    """Raise 404 on foreign or unknown experiment/response IDs before role checks and replay."""
    visible_experiment(db, workspace_id, experiment_id)
    ids = {item["id"] for item in body.get("responses", ()) if item.get("id") is not None}
    _visible_rows(db, ExperimentResponseDefinition, workspace_id, experiment_id, ids)


def _definition_content(row: ExperimentResponseDefinition) -> dict[str, Any]:
    return {field: _json_value(getattr(row, field)) for field in DEFINITION_FIELDS}


def _validate_objective(index: int, content: Mapping[str, Any]) -> None:
    objective = content["objective"]
    has_target = content["target_value"] is not None
    has_range = content["range_low"] is not None or content["range_high"] is not None
    if (objective == "target") != has_target:
        _batch_error(f"/responses/{index}/target_value", "target_value_objective_mismatch")
    if objective == "within_range":
        if content["range_low"] is None or content["range_high"] is None:
            _batch_error(f"/responses/{index}/range_low", "range_required")
        if Decimal(content["range_low"]) > Decimal(content["range_high"]):
            _batch_error(f"/responses/{index}/range_high", "range_order")
    elif has_range:
        _batch_error(f"/responses/{index}/range_low", "range_objective_mismatch")


def _validate_spec_references(
    db: Session, index: int, spec: Mapping[str, Any], quantity: ResponseQuantity | None
) -> None:
    metric_id = UUID(spec["input"]["metric_id"])
    metric = select(harvest_titer_metric()).where(MeasurementType.id == metric_id)
    if quantity == HARVEST_TITER.quantity:
        # Lock metric FOR SHARE through commit so concurrent role removal sees this response.
        metric = metric.with_for_update(read=True)
    is_titer = db.scalar(metric)
    metric_pointer = f"/responses/{index}/spec/input/metric_id"
    if is_titer is None:
        _batch_error(metric_pointer, "metric_unknown")
    if quantity == HARVEST_TITER.quantity and not is_titer:
        _batch_error(
            metric_pointer,
            "response_quantity_mismatch",
            message="A harvest titer requires a product titer metric.",
        )
    unit_id = spec["output"]["unit_id"]
    if unit_id is not None and db.get(Unit, UUID(unit_id)) is None:
        _batch_error(f"/responses/{index}/spec/output/unit_id", "unit_unknown")
    if spec["calculation"]["method"] == "rate:v1":
        unit_id = spec["calculation"]["parameters"]["input_basis"]["unit_id"]
        if unit_id is not None and db.get(Unit, UUID(unit_id)) is None:
            _batch_error(
                f"/responses/{index}/spec/calculation/parameters/input_basis/unit_id",
                "unit_unknown",
            )


def event_window_authoring_issue(
    db: Session, workspace_id: UUID, spec: ResponseSpec, spec_pointer: str
) -> dict[str, str] | None:
    """Return the first event-window issue dict, or None; raises 404 on unknown bound events."""
    window = spec.selection.window
    if isinstance(spec, ScientificSpecV1) and spec.calculation.method == "event_value:v1":
        params = spec.calculation.parameters
        if params.tolerance_rule is not None:
            metric = db.get(MeasurementType, spec.input.metric_id)
            if (
                metric is None
                or params.selection == "exact"
                or params.tolerance_hours
                != event_value_tolerance_by_source(spec.input.source_kind, metric.code)
            ):
                return {
                    "pointer": f"{spec_pointer}/calculation/parameters/tolerance_hours",
                    "code": "event_tolerance_default_mismatch",
                    "message": "Use the default tolerance for the selected source and metric.",
                }
    for key, selector in event_selectors(window):
        issue = _event_selector_issue(
            db, workspace_id, selector, f"{spec_pointer}/selection/window/{key}"
        )
        if issue is not None:
            return issue
    return None


def _event_selector_issue(
    db: Session, workspace_id: UUID, selector: EventSelector, pointer: str
) -> dict[str, str] | None:
    if selector.policy == "unique_event_kind:v1":
        if db.get(EventKind, selector.event_kind) is None:
            return {"pointer": f"{pointer}/event_kind", "code": "event_kind_unknown"}
        return None

    events = {
        (row.run_id, row.id): row.event_kind
        for row in db.execute(
            select(RunEvent.run_id, RunEvent.id, RunEvent.event_kind)
            .join(Run, Run.id == RunEvent.run_id)
            .where(
                Run.workspace_id == workspace_id,
                RunEvent.id.in_([binding.event_id for binding in selector.bindings]),
            )
        )
    }
    for index, binding in enumerate(selector.bindings):
        actual = events.get((binding.run_id, binding.event_id))
        if actual is None:
            raise workspace_not_found()
        binding_pointer = f"{pointer}/bindings/{index}/event_kind"
        if binding.event_kind is None:
            return {"pointer": binding_pointer, "code": "event_kind_required"}
        if binding.event_kind != actual:
            return {"pointer": binding_pointer, "code": "event_kind_mismatch"}
    return None


def edit_responses(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    experiment = _locked_experiment(db, context, experiment_id)
    items = context.request.body["responses"]
    _unique_ids(items, "responses")
    rows = _visible_rows(
        db,
        ExperimentResponseDefinition,
        context.workspace_id,
        experiment_id,
        {item["id"] for item in items if item.get("id") is not None},
    )
    before, after, changes = {}, {}, []
    added = retired = 0
    context_changed = False
    for index, item in enumerate(items):
        row = rows.get(item.get("id"))
        if item.get("retire"):
            row = cast(ExperimentResponseDefinition, row)
            if row.retired_at is None:
                before[str(row.id)] = {"retired_at": None, "is_primary": row.is_primary}
                changes.append((row, None, None, None, {}, None))
                retired += 1
                context_changed = True
            continue
        if row is None:
            row = ExperimentResponseDefinition(
                id=uuid4(), workspace_id=context.workspace_id, experiment_id=experiment_id
            )
            previous, old = None, dict(_NEW_DEFAULTS)
        elif row.retired_at is not None:
            _batch_error(f"/responses/{index}/id", "response_retired", kind=RefusalKind.CONFLICT)
        else:
            previous, old = latest_spec_version(db, row.id), _definition_content(row)
        content = {**old, **{field: item[field] for field in DEFINITION_FIELDS if field in item}}
        if previous is not None and content["analysis_scale"] != old["analysis_scale"]:
            _batch_error(f"/responses/{index}/analysis_scale", "response_scale_immutable")
        if previous is not None and content["quantity"] != old["quantity"]:
            _batch_error(
                f"/responses/{index}/quantity",
                "response_quantity_immutable",
                message="An existing response keeps its named quantity.",
            )
        _validate_objective(index, content)
        metrics = {}
        balance_identity = None
        spec_pointer = f"/responses/{index}/spec"
        quantity = cast(ResponseQuantity | None, content["quantity"])
        # request.body omits unset fields; re-validate spec so stored JSON and digest
        # include defaults.
        if item.get("spec") is not None:
            parsed = RESPONSE_SPEC.validate_python(item["spec"])
            declared_basis = (
                previous.spec["input"]["titer_basis"]
                if previous is not None and quantity is not None
                else None
            )
            issue = quantity_issue(quantity, parsed, spec_pointer, declared_basis)
            if issue is not None:
                raise BatchRefusal("design_validation_failed", [issue], error_total=1)
            if isinstance(parsed, ScientificSpecV1):
                if (pointer := dimensionless_pointer(parsed)) is not None:
                    _batch_error(f"{spec_pointer}{pointer}", "dimensionless_unsupported")
                if not valid_declaration(db, parsed):
                    _batch_error(
                        f"{spec_pointer}/formula",
                        "output_unit_incompatible",
                        message="Check the metrics and choose compatible units.",
                    )
            else:
                metrics = balance_response_metrics(db, parsed, spec_pointer)
                balance_identity = balance_output(db, parsed, spec_pointer)
            if (
                issue := event_window_authoring_issue(
                    db, context.workspace_id, parsed, spec_pointer
                )
            ) is not None:
                raise BatchRefusal("design_validation_failed", [issue], error_total=1)
            spec = parsed.model_dump(mode="json")
        else:
            assert previous is not None, "a new response carries its spec"
            spec = previous.spec
        if spec["schema_version"] == 1:
            _validate_spec_references(db, index, spec, quantity)
        digest = canonical_spec_digest(spec)
        if previous is None:
            added += 1
            before[str(row.id)] = None
            context_changed = True
        else:
            if old == content and previous.spec_digest == digest:
                continue
            before[str(row.id)] = {
                **old,
                "spec_version_id": str(previous.id),
                "spec_digest": previous.spec_digest,
            }
            if previous.spec_digest != digest or any(
                old[field] != content[field] for field in CONTEXT_FIELDS
            ):
                context_changed = True
        changes.append((row, content, spec, digest, metrics, balance_identity))
    _capacity(db, ExperimentResponseDefinition, experiment, added, retired, RESPONSE_DEFINITIONS)
    changed_ids = {row.id for row, *_ in changes}
    untouched = [
        definition
        for definition in db.execute(
            select(ExperimentResponseDefinition).where(
                ExperimentResponseDefinition.experiment_id == experiment_id,
                ExperimentResponseDefinition.workspace_id == context.workspace_id,
                ExperimentResponseDefinition.retired_at.is_(None),
            )
        ).scalars()
        if definition.id not in changed_ids
    ]
    labels = [row.label for row in untouched] + [
        content["label"] for _, content, *_ in changes if content is not None
    ]
    if len(labels) != len(set(labels)):
        _batch_error("/responses", "duplicate_label")
    primaries = sum(row.is_primary for row in untouched) + sum(
        content["is_primary"] for _, content, *_ in changes if content is not None
    )
    active = len(untouched) + sum(content is not None for _, content, *_ in changes)
    if active and primaries != 1:
        _batch_error(
            "/responses",
            "primary_response_required" if not primaries else "multiple_primary_responses",
        )
    change_id = uuid4()
    now = utc_now()
    authored = person_origin(context.audit.actor_name, context.actor.id, now, "response")
    # Partial unique indexes on label and is_primary are non-deferrable; temporarily retire
    # rewritten rows and flush so one batch can swap labels or move is_primary.
    for row, *_ in changes:
        if row in db:
            row.retired_at, row.is_primary = now, False
    db.flush()
    for row, content, spec, digest, metrics, balance_identity in changes:
        if content is None:
            after[str(row.id)] = {"retired_at": now.isoformat(), "is_primary": False}
            continue
        previous = latest_spec_version(db, row.id) if row in db else None
        row.retired_at = None
        for field, value in content.items():
            setattr(row, field, value)
        db.add(row)
        db.flush()
        if previous is not None and previous.spec_digest == digest:
            version = previous
        else:
            if balance_identity is not None:
                unit_id, dimensionless = balance_identity
                metric_id = metric_code = None
            else:
                metric_id = UUID(spec["input"]["metric_id"])
                metric_code = db.get_one(MeasurementType, metric_id).code
                output = spec["output"]
                unit_id = UUID(output["unit_id"]) if output["unit_id"] else None
                dimensionless = output["dimensionless"]
            version = ExperimentResponseSpecVersion(
                id=uuid4(),
                workspace_id=context.workspace_id,
                experiment_id=experiment_id,
                response_id=row.id,
                version=previous.version + 1 if previous is not None else 1,
                spec=spec,
                choices=[
                    choice.model_dump(mode="json")
                    for choice in specification_choices(
                        spec,
                        authored,
                        version_choices(previous) if previous is not None else (),
                        metric_code=metric_code,
                    )
                ],
                spec_digest=digest,
                method=spec["calculation"]["method"],
                metric_id=metric_id,
                output_unit_id=unit_id,
                output_dimensionless=dimensionless,
                change_id=change_id,
            )
            db.add(version)
            db.flush()
            db.add_all(
                ExperimentResponseSpecMetric(
                    spec_version_id=version.id,
                    workspace_id=context.workspace_id,
                    input_key=key,
                    metric_id=metric,
                )
                for key, metric in metrics.items()
            )
        after[str(row.id)] = {
            **content,
            "spec_version_id": str(version.id),
            "spec_digest": version.spec_digest,
        }
    if after:
        ensure_analysis_plan(db, experiment, context.request.operation, change_id=change_id)
    return publish_experiment_change(
        db,
        context,
        experiment,
        {"responses": before},
        {"responses": after} if after else {},
        change_id=change_id,
        context_changed=context_changed,
    )
