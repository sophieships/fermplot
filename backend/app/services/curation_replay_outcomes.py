"""Each curation action's outcome on the latest reprocess of each data source it targets."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.domain import (
    CurationAction,
    CurationReplayOutcome,
    IngestionJob,
    OrphanReason,
    ReplayOutcome,
)


class SourceOutcome(NamedTuple):
    """An action's outcome on the latest reprocess of one data source."""

    data_source_id: UUID
    outcome: ReplayOutcome
    orphan_reason: OrphanReason | None


def record_replay_outcome(
    db: Session,
    *,
    action: CurationAction,
    job: IngestionJob,
    orphan_reason: OrphanReason | None,
) -> None:
    """Record the action's outcome on the job's data source, replacing an earlier one."""
    statement = insert(CurationReplayOutcome).values(
        curation_action_id=action.id,
        workspace_id=action.workspace_id,
        data_source_id=job.data_source_id,
        ingestion_job_id=job.id,
        outcome=ReplayOutcome.REPLAYED if orphan_reason is None else ReplayOutcome.ORPHANED,
        orphan_reason=orphan_reason,
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[
                CurationReplayOutcome.curation_action_id,
                CurationReplayOutcome.data_source_id,
            ],
            set_={
                "ingestion_job_id": statement.excluded.ingestion_job_id,
                "outcome": statement.excluded.outcome,
                "orphan_reason": statement.excluded.orphan_reason,
                "recorded_at": statement.excluded.recorded_at,
            },
        )
    )


def replay_outcomes(
    db: Session,
    *,
    workspace_id: UUID,
    action_ids: Sequence[UUID],
) -> dict[UUID, list[SourceOutcome]]:
    """Return each action's outcomes ordered by data source id; one never replayed has none."""
    if not action_ids:
        return {}
    outcomes: dict[UUID, list[SourceOutcome]] = {}
    for action_id, data_source_id, outcome, orphan_reason in db.execute(
        select(
            CurationReplayOutcome.curation_action_id,
            CurationReplayOutcome.data_source_id,
            CurationReplayOutcome.outcome,
            CurationReplayOutcome.orphan_reason,
        )
        .where(
            CurationReplayOutcome.workspace_id == workspace_id,
            CurationReplayOutcome.curation_action_id.in_(action_ids),
        )
        .order_by(CurationReplayOutcome.curation_action_id, CurationReplayOutcome.data_source_id)
    ):
        outcomes.setdefault(action_id, []).append(
            SourceOutcome(
                data_source_id,
                ReplayOutcome(outcome),
                None if orphan_reason is None else OrphanReason(orphan_reason),
            )
        )
    return outcomes
