"""What the latest reprocess of each data source did with each curation action on it."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base
from app.models.core import vocabulary_check


class ReplayOutcome(StrEnum):
    """Whether a reprocess replayed a curation action on its data source."""

    REPLAYED = "replayed"
    ORPHANED = "orphaned"


class OrphanReason(StrEnum):
    """Why a reprocess could not replay a curation action on its data source."""

    TARGET_MISSING = "target_missing"
    IDENTITY_REJECTED = "identity_rejected"
    AFTER_STATE_NAMES_NO_CELL = "after_state_names_no_cell"
    AFTER_STATE_INCOMPLETE = "after_state_incomplete"
    CHANNEL_CHANGED = "channel_changed"


class CurationReplayOutcome(Base):
    """One curation action's outcome on the latest reprocess of one data source it targets.

    Replay writes the row in the transaction that writes the action's overrides of the
    source, and a later reprocess of the source replaces it
    (``docs/contracts/measurement-rw.md``, "Replay outcomes").

    Attributes:
        curation_action_id: Curation action; deleting it deletes the row.
        workspace_id: Required direct workspace owner, shared with the action and the source.
        data_source_id: Data source the reprocess replaced the generation of.
        ingestion_job_id: Job of the reprocess that recorded the outcome, one of the source's.
        outcome: ``replayed`` or ``orphaned``.
        orphan_reason: Why the action is an orphan on the source; NULL when it replayed.
        recorded_at: When the reprocess recorded the outcome.
    """

    __tablename__ = "curation_replay_outcomes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["curation_action_id", "workspace_id"],
            ["curation_actions.id", "curation_actions.workspace_id"],
            name="curation_replay_outcomes_curation_action_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="curation_replay_outcomes_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["ingestion_job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="curation_replay_outcomes_ingestion_job_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            vocabulary_check("outcome", ReplayOutcome),
            name="chk_curation_replay_outcomes_outcome",
        ),
        CheckConstraint(
            f"orphan_reason IS NULL OR {vocabulary_check('orphan_reason', OrphanReason)}",
            name="chk_curation_replay_outcomes_orphan_reason",
        ),
        CheckConstraint(
            "(outcome = 'replayed') = (orphan_reason IS NULL)",
            name="chk_curation_replay_outcomes_reason_iff_orphaned",
        ),
        Index(
            "idx_curation_replay_outcomes_source_job",
            "data_source_id",
            "ingestion_job_id",
        ),
    )

    curation_action_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ingestion_job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    orphan_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
