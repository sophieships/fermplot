"""Select the Effects evidence affected by an analysis plan revision."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.domain import Experiment, ExperimentResponseResult
from app.schemas.analysis_plans import (
    AnalysisPlanResponseOption,
    AnalysisPlanResultEvidence,
    AnalysisPlanV1,
)

_RESPONSE_FIELDS = {"equivalence_targets", "response_limits"}


@dataclass(frozen=True, slots=True)
class RevisionCaptureScope:
    """The revision's result evidence and the responses whose Effects it can affect."""

    evidence: dict[str, JsonValue]
    affected: set[UUID]
    candidate_dependents: set[UUID]


def _results_evidence(db: Session, experiment: Experiment) -> dict[str, JsonValue]:
    result = ExperimentResponseResult
    rows = db.execute(
        select(result.response_id, func.min(result.published_at), func.count())
        .where(
            result.workspace_id == experiment.workspace_id, result.experiment_id == experiment.id
        )
        .group_by(result.response_id)
    )
    return {
        str(response_id): AnalysisPlanResultEvidence(
            first_result_at=first_result_at, result_count=result_count
        ).model_dump(mode="json")
        for response_id, first_result_at, result_count in rows
    }


def control_capture_scope(db: Session, experiment: Experiment) -> RevisionCaptureScope:
    evidence = _results_evidence(db, experiment)
    return RevisionCaptureScope(evidence, {UUID(key) for key in evidence}, set())


def revision_capture_scope(
    db: Session,
    experiment: Experiment,
    before: AnalysisPlanV1,
    after: AnalysisPlanV1,
    responses: Mapping[UUID, AnalysisPlanResponseOption],
    *,
    same_convention: bool,
) -> RevisionCaptureScope:
    """Find the responses and dependent candidates that need prior Effects evidence."""
    evidence = _results_evidence(db, experiment)
    changed_limits = {
        item.response_id for item in set(before.response_limits) ^ set(after.response_limits)
    }
    changed_responses = changed_limits | {
        item.response_id
        for item in set(before.equivalence_targets) ^ set(after.equivalence_targets)
    }
    affected = {UUID(key) for key in evidence}
    if same_convention and before.model_dump(
        mode="json", exclude=_RESPONSE_FIELDS
    ) == after.model_dump(mode="json", exclude=_RESPONSE_FIELDS):
        evidence = {key: value for key, value in evidence.items() if UUID(key) in changed_responses}
    candidate_dependents = set()
    if (
        same_convention
        and before.effects_model == after.effects_model
        and before.model_factor_ids == after.model_factor_ids
        and before.interaction_factor_ids == after.interaction_factor_ids
        and before.factor_codings == after.factor_codings
        and before.factor_strata == after.factor_strata
        and before.constrain_candidates == after.constrain_candidates
    ):
        if any(not responses[identity].retired for identity in changed_limits):
            candidate_dependents = affected - changed_responses
        affected &= changed_responses
    return RevisionCaptureScope(evidence, affected, candidate_dependents)
