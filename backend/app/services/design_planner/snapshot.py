"""Detach the planned design and selected response evidence from one scientific read."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.experiment_status import ExperimentStatus
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import versioned_etag
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    Run,
    experiment_editable,
)
from app.schemas.analysis_plans import AnalysisPlanV1, EffectsModel
from app.schemas.design_planner import PlannerDesign, PlannerRequest
from app.schemas.design_sizing import SizingRequest
from app.schemas.prepared_study import PreparedCell, PreparedSelection
from app.services.analysis_plan_documents import analysis_plan_document
from app.services.analysis_plans import current_analysis_plan
from app.services.design_planner.history import DecisionEvidence, decision_evidence
from app.services.experiment_context import active_factor_versions
from app.services.experiments import visible_experiment
from app.services.prepared_matrix_values import current_censoring, current_value, response_cell
from app.services.prepared_study import prepare_cohort, read_unit_conditions
from app.services.scientific_catalog import read_catalog_epoch
from app.services.scientific_outcomes import Outcome

type Point = tuple[Decimal, ...]
type Scale = Literal["raw", "log"]


@dataclass(frozen=True)
class PlanningRow:
    unit_id: UUID
    values: Point
    block: str
    center: bool
    pending: bool
    missing: bool
    result_id: UUID | None


@dataclass(frozen=True)
class PlanningSnapshot:
    existing_count: int = 0
    rows: tuple[PlanningRow, ...] = ()
    response_scale: Scale | None = None
    evidence: DecisionEvidence | None = None
    next_position: int = 1
    adoption_warnings: tuple[str, ...] = ()


def _adoption_warnings(
    plan: AnalysisPlanV1, request: PlannerDesign, names: dict[UUID, str]
) -> tuple[str, ...]:
    def model_label(model: EffectsModel | None, pair: list[UUID]) -> str:
        if pair:
            if set(pair) - names.keys():
                return "an interaction involving a retired factor"
            return "main effects plus " + " × ".join(name for i, name in names.items() if i in pair)
        if model is None:
            return "automatic model selection"
        if model == "two_factor_interactions":
            return "main effects plus all two-factor interactions"
        return model.replace("_", " ")

    warnings = []
    codings = {item.factor_id: item.coding for item in plan.factor_codings}
    for coding, label in (("categories", "categories"), (None, "automatic coding")):
        changed = [
            names[a.factor_id] for a in request.factors if codings.get(a.factor_id) == coding
        ]
        if changed:
            warnings.append(
                f"Adoption sets numeric coding. The plan uses {label} for {', '.join(changed)}."
            )
    if plan.model_factor_ids:
        added = [name for i, name in names.items() if i not in plan.model_factor_ids]
        message = "Adoption replaces the selected model factors with all active factors."
        if added:
            message += f" The model will include {', '.join(added)}."
        warnings.append(message)
    if plan.effects_model != request.model or set(plan.interaction_factor_ids) != set(
        request.interaction_factor_ids
    ):
        before = model_label(plan.effects_model, plan.interaction_factor_ids)
        after = model_label(request.model, request.interaction_factor_ids)
        warnings.append(f"Adoption changes the model from {before} to {after}.")
    return tuple(warnings)


def invalid_design(message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, "invalid_experiment_design", message=message)


def free_slots(request: PlannerRequest, existing: int) -> int:
    left = request.capacity - existing - request.count - request.reserve
    if left < 0:
        raise invalid_design("Increase capacity or reduce the proposed runs or reserve.")
    return left


def _missing(cell: PreparedCell, scale: Scale) -> bool:
    if cell.freshness != "current":
        raise invalid_design(
            f"The selected response has {cell.freshness} results. Refresh it before repair."
        )
    if current_censoring(cell):
        raise invalid_design("Censored results prevent a repair for this response.")
    value = current_value(cell)
    if value is None:
        if cell.scalar is not None and cell.scalar.outcome == Outcome.MISSING:
            return True
        raise invalid_design("Resolve ambiguous or incompatible results before repair.")
    if scale == "log" and value <= 0:
        raise invalid_design("Log-scale results must be positive for this response.")
    return False


def _model_units(
    db: Session, experiment: Experiment, request: PlannerRequest | SizingRequest
) -> tuple[
    int, list[ExperimentDesignUnit], Sequence[ExperimentDesignUnit], dict[UUID, tuple[str, int]]
]:
    unit = ExperimentDesignUnit
    planned = select(unit).where(
        unit.workspace_id == experiment.workspace_id,
        unit.experiment_id == experiment.id,
        unit.retired_at.is_(None),
    )
    runs = select(Run.id, Run.status, Run.data_revision).where(
        Run.workspace_id == experiment.workspace_id,
        Run.experiment_id == experiment.id,
    )
    if isinstance(request, SizingRequest) or request.categorical is not None:
        occupied = db.execute(select(planned.exists() | runs.exists())).scalar_one()
        if experiment.status != ExperimentStatus.PLANNED or occupied:
            if isinstance(request, PlannerRequest):
                raise invalid_design(
                    "Follow-ups require numeric factors only. Mixed designs require a planned "
                    "experiment without active planned units or home runs."
                )
            raise invalid_design(
                "Use a planned experiment without active planned units or home runs."
            )
        return 0, [], [], {}
    if not experiment_editable(experiment.status):
        raise invalid_design("Select a planned or active experiment.")

    active = db.scalars(planned.order_by(unit.position, unit.id)).all()
    home = {
        identity: (state, revision)
        for identity, state, revision in db.execute(runs.limit(request.capacity + 1))
    }
    existing = len(home) + sum(item.current_run_id is None for item in active)
    # The limited home map can omit bound runs only when over capacity. Refuse before lookup.
    free_slots(request, existing)
    eligible = [
        item
        for item in active
        if item.design_role != "validation"
        and item.sample_role in ("control", "treatment")
        and (item.current_run_id is None or home[item.current_run_id][0] != ARCHIVED_RUN_STATUS)
    ]
    if len({item.block_label for item in eligible} | {request.block_label}) > 12:
        raise invalid_design("Use at most twelve blocks including the proposed additions.")
    if any(
        item.replicate_kind != "independent" or item.whole_plot_label is not None
        for item in eligible
    ):
        raise invalid_design("Existing model units must declare independent replication.")

    return existing, eligible, active, home


def load_snapshot(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    request: PlannerRequest | SizingRequest,
    actor_id: UUID,
) -> tuple[str, PlanningSnapshot]:
    """Count each active slot or unbound home run once and load only eligible responses."""
    experiment = visible_experiment(db, workspace_id, experiment_id)
    etag = versioned_etag("experiment", experiment_id, experiment.record_revision)
    factors = {item.factor_id: item for item in db.scalars(active_factor_versions(experiment))}
    ids = request.factor_ids()
    if set(ids) - factors.keys():
        raise NotVisible()
    response_id = request.response_id
    scale = None
    if response_id is not None:
        response = ExperimentResponseDefinition
        scale = db.scalar(
            select(response.analysis_scale).where(
                response.workspace_id == workspace_id,
                response.experiment_id == experiment_id,
                response.id == response_id,
                response.retired_at.is_(None),
            )
        )
        if scale is None:
            raise NotVisible()
        if isinstance(request, SizingRequest) and scale != request.analysis_scale:
            raise invalid_design("Use the selected response’s analysis scale for sizing.")
    if isinstance(request, SizingRequest) and any(
        factor.kind == "categorical" for factor in factors.values()
    ):
        raise invalid_design(
            "Sizing supports only numeric experiments. Use preview for mixed designs."
        )
    if set(ids) != factors.keys() or any(
        factors[axis.factor_id].kind != "numeric" for axis in request.factors
    ):
        if any(factor.kind == "categorical" for factor in factors.values()):
            raise invalid_design(
                "Supply categorical labels for an initial design. "
                "Follow-ups require numeric factors only."
            )
        raise invalid_design(
            "Select all active factors and supply ranges only for numeric factors."
        )
    if isinstance(request, PlannerRequest) and (category := request.categorical):
        current = factors[category.factor_id]
        if current.kind != "categorical":
            raise invalid_design("Choose a categorical factor for the declared labels.")
        if not current.levels or sorted(category.levels) != sorted(current.levels):
            raise invalid_design("Supply every current category label exactly once.")
    existing, eligible, active, home = _model_units(db, experiment, request)
    plan = current_analysis_plan(db, experiment)
    codings = plan.factor_codings if plan is not None else ()
    if any(item.stratum and item.factor_id in ids for item in codings):
        raise invalid_design("A split-plot analysis plan requires a separate whole-plot design.")
    if not eligible and (existing or experiment.status != ExperimentStatus.PLANNED):
        raise invalid_design("A follow-up requires an existing treatment or control.")
    if plan is None:
        raise invalid_design("Pin an analysis plan before comparing designs.")

    epoch = read_catalog_epoch(db)
    cells = {}
    conditions = {}
    bound = [item.current_run_id for item in eligible if item.current_run_id is not None]
    if response_id is not None and bound:
        study = prepare_cohort(
            db,
            workspace_id,
            experiment_id,
            PreparedSelection(
                run_ids=bound,
                response_ids=[response_id],
            ),
        )
        for run in study.rows:
            assert run.unit is not None
            cells[run.unit.id] = response_cell(run, response_id)
            conditions[run.unit.id] = run.unit.conditions
    conditions.update(
        read_unit_conditions(
            db, workspace_id, [item.id for item in active if item.id not in conditions]
        )
    )
    rows = []
    for item in eligible:
        planned = {c.factor_id: c for c in conditions.get(item.id, ()) if c.kind == "planned"}
        values = []
        for identity in ids:
            setting = planned.get(identity)
            if setting is None or setting.value_numeric is None:
                raise invalid_design(
                    f"Complete the planned factor settings for unit {item.position}."
                )
            if setting.unit_id != factors[identity].unit_id:
                raise invalid_design(
                    f"Existing and proposed units of measure differ for {factors[identity].name}."
                )
            values.append(Decimal(setting.value_numeric))
        missing = False
        result_id = None
        if scale is not None and item.current_run_id is not None:
            cell = cells[item.id]
            missing = _missing(cell, scale)
            result_id = cell.analysis_result_id
        rows.append(
            PlanningRow(
                unit_id=item.id,
                values=tuple(values),
                block=item.block_label or "",
                center=item.design_role == "center_point",
                pending=item.current_run_id is None,
                missing=missing,
                result_id=result_id,
            )
        )
    evidence = decision_evidence(
        db,
        experiment,
        actor_id,
        plan.id,
        epoch,
        factors,
        active,
        home,
        conditions,
        response_id,
        cells,
    )
    return etag, PlanningSnapshot(
        existing,
        tuple(rows),
        scale,
        evidence,
        active[-1].position + 1 if active else 1,
        adoption_warnings=_adoption_warnings(
            analysis_plan_document(plan), request, {i: factors[i].name for i in ids}
        ),
    )
