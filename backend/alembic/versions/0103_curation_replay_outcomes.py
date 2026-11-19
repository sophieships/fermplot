"""Add ``curation_replay_outcomes``, each curation action's outcome on each data source.

A row holds what the latest reprocess of one data source did with one curation action:
the reprocess job, ``replayed`` or ``orphaned``, and the orphan reason, which is NULL
exactly when the action replayed. Its composite keys put the action, the source and the
job in one workspace, and deleting any of them deletes the row.

There is no backfill: alpha held no curation action on 2026-11-18, so the table starts
empty and alpha needs no corpus reload. An action recorded before this revision has no
row, and a reversal treats it as never reprocessed, so the release first confirms that
alpha still holds no curation action. The downgrade drops the table; the audit rows still
record each outcome.

Revision ID: replay_outcomes_20261119_01
Revises: audit_attribution_20261119_01
Create Date: 2026-11-19
"""

from alembic import op

revision = "replay_outcomes_20261119_01"
down_revision = "audit_attribution_20261119_01"
branch_labels = None
depends_on = None

_TABLE = """
CREATE TABLE public.curation_replay_outcomes (
    curation_action_id uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES public.workspaces (id) ON DELETE RESTRICT,
    data_source_id uuid NOT NULL,
    ingestion_job_id uuid NOT NULL,
    outcome character varying(20) NOT NULL,
    orphan_reason character varying(40),
    recorded_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT curation_replay_outcomes_pkey PRIMARY KEY (curation_action_id, data_source_id),
    CONSTRAINT curation_replay_outcomes_curation_action_id_fkey
        FOREIGN KEY (curation_action_id, workspace_id)
        REFERENCES public.curation_actions (id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT curation_replay_outcomes_data_source_id_fkey
        FOREIGN KEY (data_source_id, workspace_id)
        REFERENCES public.data_sources (id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT curation_replay_outcomes_ingestion_job_id_fkey
        FOREIGN KEY (ingestion_job_id, data_source_id)
        REFERENCES public.ingestion_jobs (id, data_source_id) ON DELETE CASCADE,
    CONSTRAINT chk_curation_replay_outcomes_outcome CHECK (
        outcome IN ('replayed', 'orphaned')
    ),
    CONSTRAINT chk_curation_replay_outcomes_orphan_reason CHECK (
        orphan_reason IS NULL OR orphan_reason IN (
            'target_missing',
            'identity_rejected',
            'after_state_names_no_cell',
            'after_state_incomplete',
            'channel_changed'
        )
    ),
    CONSTRAINT chk_curation_replay_outcomes_reason_iff_orphaned CHECK (
        (outcome = 'replayed') = (orphan_reason IS NULL)
    )
);
CREATE INDEX idx_curation_replay_outcomes_source_job
    ON public.curation_replay_outcomes (data_source_id, ingestion_job_id);
"""


def upgrade() -> None:
    """Create the table."""
    op.execute(_TABLE)


def downgrade() -> None:
    """Drop the table."""
    op.execute("DROP TABLE public.curation_replay_outcomes")
