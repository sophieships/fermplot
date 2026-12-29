"""Adopt a reviewed proposal, retaining the previous design and Effects in the same command."""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic_core import to_jsonable_python
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.auth import active_workspace, assert_live_workspace_authority
from app.db.database import scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Experiment, ExperimentResponseDefinition, FactorDefinition
from app.schemas.analysis_plans import AnalysisPlanRevisionInput, AnalysisPlanV1
from app.schemas.auth import Principal
from app.schemas.design_adoption import PlannerApply, PlannerSelection, SizingApply
from app.schemas.design_planner import PlannerDesign, PlannerPreview, PlannerRequest, PlannerRun
from app.schemas.design_sizing import SizingRequest, SizingSelection
from app.services.analysis_plan_capture_scope import design_capture_scope
from app.services.analysis_plan_documents import analysis_plan_document
from app.services.analysis_plans import (
    RevisionEvidence,
    current_analysis_plan,
    read_analysis_plan_update,
    stage_plan_revision,
)
from app.services.command_receipts import CommandContext, CommandResult
from app.services.command_transactions import InputsChanged
from app.services.design_planner.preview import compare_designs, comparison_digest
from app.services.design_planner.sizing import size_design, sizing_digest, sizing_selection
from app.services.design_planner.snapshot import PlanningSnapshot, invalid_design, load_snapshot
from app.services.effects.retained import (
    RevisionOutcomes,
    capture_revision_effects,
    load_revision_batches,
)
from app.services.experiment_conditions import stage_conditions
from app.services.experiment_design import _locked_experiment, _visible_rows, stage_units
from app.services.experiments import (
    assert_experiment_editable,
    publish_experiment_change,
    visible_experiment,
)
from app.services.scientific_catalog import CatalogueEpochChanged, fence_catalog_epoch


@dataclass(frozen=True, slots=True)
class PreparedAdoption:
    preview: PlannerPreview | SizingSelection
    outcomes: RevisionOutcomes


def check_design_references(
    db: Session, workspace_id: UUID, experiment_id: UUID, request: PlannerDesign
) -> None:
    visible_experiment(db, workspace_id, experiment_id)
    _visible_rows(
        db,
        FactorDefinition,
        workspace_id,
        experiment_id,
        {str(identity) for identity in request.factor_ids()},
    )
    if request.response_id is not None:
        _visible_rows(
            db,
            ExperimentResponseDefinition,
            workspace_id,
            experiment_id,
            {str(request.response_id)},
        )


def _stale_review() -> Refusal:
    return Refusal(RefusalKind.CONFLICT, "inputs_changed")


def _reload(
    db: Session, experiment: Experiment, actor_id: UUID, request: PlannerRequest | SizingRequest
) -> tuple[str, PlanningSnapshot]:
    try:
        return load_snapshot(db, experiment.workspace_id, experiment.id, request, actor_id)
    except Refusal as exc:
        if exc.kind != RefusalKind.INVALID:
            raise
        # A previously reviewable design can lose currency or exceed its budget.
        raise _stale_review() from exc


def prepare_adoption(
    bind: Engine | Connection,
    actor: Principal,
    experiment_id: UUID,
    command: PlannerApply | SizingApply,
    precondition: str | None,
    admit: Callable[[], None],
) -> PreparedAdoption:
    """Regenerate the comparison and fit the prior plan outside the transaction."""
    with scientific_read_session(bind) as db:
        experiment = visible_experiment(db, active_workspace(actor).id, experiment_id)
        assert_experiment_editable(experiment, precondition)
        admit()
        etag, inputs = _reload(db, experiment, actor.id, command.request)
        batches = load_revision_batches(
            db, experiment, design_capture_scope(db, experiment), admit, design_change=True
        )
    if isinstance(command, SizingApply):
        preview = sizing_selection(size_design(command.request, inputs), command.policy)
        if preview is None:
            raise _stale_review()
    else:
        preview = compare_designs(command.request, etag, inputs)
    _checked_selection(command, preview, etag, inputs)
    return PreparedAdoption(preview, batches.fit())


def _checked_selection(
    command: PlannerApply | SizingApply,
    preview: PlannerPreview | SizingSelection,
    etag: str,
    inputs: PlanningSnapshot,
) -> PlannerSelection | SizingSelection:
    if isinstance(command, SizingApply):
        assert isinstance(preview, SizingSelection)
        if sizing_digest(preview, etag, inputs) != command.digest:
            raise _stale_review()
        return preview

    assert isinstance(preview, PlannerPreview)
    if comparison_digest(command.request, etag, inputs, preview.proposals) != command.digest:
        raise _stale_review()
    proposal = next((item for item in preview.proposals if item.key == command.key), None)
    if proposal is None or not proposal.full_rank():
        raise invalid_design("Select a scored sheet that separates all model terms.")
    return PlannerSelection(
        request=command.request,
        proposal=proposal,
        **preview.model_dump(exclude={"proposals", "digest"}),
    )


def _analysis_plan(previous: AnalysisPlanV1, request: PlannerDesign) -> AnalysisPlanV1:
    return AnalysisPlanV1.model_validate(
        {
            **previous.model_dump(),
            "effects_model": request.model,
            "model_factor_ids": [],
            "interaction_factor_ids": request.interaction_factor_ids,
            "factor_codings": [axis.coding() for axis in request.all_factors()],
        }
    )


def _stage_sheet(
    db: Session,
    context: CommandContext,
    experiment: Experiment,
    change_id: UUID,
    request: PlannerRequest | SizingRequest,
    runs: list[PlannerRun],
    start: int,
) -> tuple[dict[str, object], dict[str, object]]:
    if start + len(runs) - 1 > 2147483647:
        raise invalid_design("Move the last planned unit to a lower position first.")
    _, units = stage_units(
        db,
        context,
        experiment,
        change_id,
        [
            {
                "label": f"Run {position}",
                "position": position,
                "sample_role": "treatment",
                "design_role": "center_point" if run.center else "factorial",
                "replicate_kind": "independent",
                "block_label": request.block_label if isinstance(request, PlannerRequest) else None,
            }
            for position, run in enumerate(runs, start)
        ],
        lambda _: None,
    )
    db.flush()
    _, assignments = stage_conditions(
        db,
        context,
        experiment,
        change_id,
        [
            axis.assignment(UUID(unit_id), run.settings[axis.factor_id]).model_dump(mode="json")
            for unit_id, run in zip(units, runs, strict=True)
            for axis in request.all_factors()
        ],
        lambda _: None,
    )
    # Coding and equivalence checks must see the combined planned levels.
    db.flush()
    return units, assignments


def apply_design(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    command: PlannerApply | SizingApply,
    prepared: PreparedAdoption,
) -> CommandResult:
    """Verify the full decision under the capture locks, then publish one experiment revision."""
    experiment = _locked_experiment(db, context, experiment_id)
    scope = design_capture_scope(db, experiment)
    request, preview = command.request, prepared.preview
    try:
        captures = capture_revision_effects(db, experiment, scope, prepared.outcomes)
        assert_live_workspace_authority(db, context.actor, "scientist")
        etag, inputs = _reload(db, experiment, context.actor.id, request)
        evidence = inputs.evidence
        assert evidence is not None
        fence_catalog_epoch(db, evidence["catalogue_epoch"])
    except (InputsChanged, CatalogueEpochChanged) as exc:
        raise _stale_review() from exc
    selection = _checked_selection(command, preview, etag, inputs)

    current = current_analysis_plan(db, experiment)
    assert current is not None
    plan = _analysis_plan(analysis_plan_document(current), request)
    body = AnalysisPlanRevisionInput(document=plan, reason=command.reason)
    change_id = uuid4()
    units, assignments = _stage_sheet(
        db, context, experiment, change_id, request, selection.proposal.runs, inputs.next_position
    )
    update = read_analysis_plan_update(db, experiment, body, design_scope=scope)
    assert update is not None
    revision = stage_plan_revision(
        db, current, body, change_id, RevisionEvidence(scope, captures), update
    )
    return publish_experiment_change(
        db,
        context,
        experiment,
        {
            **to_jsonable_python(evidence),
            "selected_results": {
                str(row.unit_id): str(row.result_id) for row in inputs.rows if row.result_id
            },
        },
        {
            "units": units,
            "assignments": assignments,
            "decision": {
                **selection.model_dump(mode="json"),
                "preview_digest": command.digest,
                "revision_id": str(revision.id),
                "added_unit_ids": list(units),
                "prior_captures": {str(key): str(value) for key, value in captures.items()},
            },
        },
        change_id=change_id,
        reason=command.reason,
    )
