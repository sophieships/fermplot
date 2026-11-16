"""Keep a workspace's reviewed lab file layouts as source profiles with immutable revisions.

Two additive tables. ``source_profiles`` names a workspace's profile, unique by name in
the workspace, with the record revision an ``If-Match`` names and the time it was
retired. ``source_profile_revisions`` holds each numbered revision: the canonical JSON
body and its generated digest, the example file's SHA-256 and timezone, the preview digest
the server computed when it was proposed, and its one decision, ``approved`` with the
preview digest the approver saw, or ``rejected``. A revision belongs to its profile's
workspace through a composite foreign key.

A trigger admits a revision only as ``proposed`` on a profile not retired, refuses every
update except the move from ``proposed`` to ``approved`` or ``rejected`` of a profile not
retired that sets only the decision columns, and refuses its delete.
Another refuses a profile update that changes its identity, does not advance its record
revision by one or touches a retired profile, and refuses its delete.

The audit log admits the ``source_profile`` target. ``data_sources`` gains a nullable ``source_profile_revision_id`` naming the approved
revision an upload read its layout from, as a same-workspace composite foreign key, and
the interpretation immutability trigger freezes it with the other interpretation columns.

Nothing existing is rewritten and no row is written, so alpha needs no corpus reload.
Downgrade deletes the ``source_profile`` audit rows, which the narrowed target check would
refuse, drops the column, restores the interpretation trigger and drops both tables.

Revision ID: source_profiles_20261115_01
Revises: assay_acquisition_20261115_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "source_profiles_20261115_01"
down_revision = "assay_acquisition_20261115_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_HEX = "~ '^[0-9a-f]{64}$'"
_INTERPRETATION = (
    "source_kind", "interpretation_timezone", "timestamp_policy", "parser_version",
    "interpretation_options",
)
_FROZEN_REVISION = (
    "id", "workspace_id", "profile_id", "revision_number", "body", "proposed_by",
    "proposed_at", "example_sha256", "example_timezone", "preview_digest",
)
_FROZEN_PROFILE = ("id", "workspace_id", "name", "created_by", "created_at")
_PREVIOUS_TARGETS = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "derived_metric", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_publication", "response_job",
    "retained_storage", "run", "run_event", "sample", "scientific_rate_unit",
    "system_setting", "unit", "upload", "user",
)


def _row(prefix: str, columns: tuple[str, ...]) -> str:
    return ", ".join(f"{prefix}.{column}" for column in columns)


def _interpretation_function(columns: tuple[str, ...]) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION public.fermplot_data_source_interpretation_immutable()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            IF NEW.source_kind IS NULL
               OR NEW.source_kind NOT IN ('timeseries', 'assay') THEN
                RETURN NEW;
            END IF;
            IF ({_row("NEW", columns)}) IS DISTINCT FROM ({_row("OLD", columns)}) THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    CONSTRAINT = 'data_source_interpretation_immutable',
                    MESSAGE = 'data source interpretation is immutable';
            END IF;
            RETURN NEW;
        END;
        $function$;
    """


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def upgrade() -> None:
    """Create both tables and their guards, and record the revision a source was read under."""
    op.create_table(
        "source_profiles",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "record_revision", sa.BigInteger(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("retired_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_source_profiles_id_workspace"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_source_profiles_workspace_name"),
        sa.CheckConstraint("record_revision > 0", name="chk_source_profiles_record_revision"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 255", name="chk_source_profiles_name"),
    )
    op.create_index(
        "idx_source_profiles_workspace_created",
        "source_profiles",
        ["workspace_id", "created_at", "id"],
    )
    op.create_table(
        "source_profile_revisions",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("profile_id", _UUID, nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "body_digest",
            sa.String(64),
            sa.Computed("encode(digest(body, 'sha256'), 'hex')", persisted=True),
            nullable=False,
        ),
        sa.Column(
            "state", sa.String(10), nullable=False, server_default=sa.text("'proposed'")
        ),
        sa.Column("proposed_by", sa.String(255), nullable=False),
        sa.Column("proposed_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("example_sha256", sa.String(64), nullable=False),
        sa.Column("example_timezone", sa.String(64), nullable=True),
        sa.Column("preview_digest", sa.String(64), nullable=True),
        sa.Column("decided_by", sa.String(255), nullable=True),
        sa.Column("decided_at", _TIME, nullable=True),
        sa.Column("approved_preview_digest", sa.String(64), nullable=True),
        sa.ForeignKeyConstraint(
            ["profile_id", "workspace_id"],
            ["source_profiles.id", "source_profiles.workspace_id"],
            name="fk_source_profile_revisions_profile_owner",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "id", "workspace_id", name="uq_source_profile_revisions_id_workspace"
        ),
        sa.UniqueConstraint(
            "profile_id", "revision_number", name="uq_source_profile_revisions_number"
        ),
        sa.CheckConstraint(
            "revision_number > 0", name="chk_source_profile_revisions_number"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(body::jsonb -> 'layout') = 'object'",
            name="chk_source_profile_revisions_body",
        ),
        sa.CheckConstraint(
            f"example_sha256 {_HEX} AND (preview_digest IS NULL OR preview_digest {_HEX}) "
            f"AND (approved_preview_digest IS NULL OR approved_preview_digest {_HEX})",
            name="chk_source_profile_revisions_digests",
        ),
        sa.CheckConstraint(
            "state IN ('proposed', 'approved', 'rejected') "
            "AND (state = 'proposed') = (decided_at IS NULL) "
            "AND (decided_at IS NULL) = (decided_by IS NULL) "
            "AND (state = 'approved') = (approved_preview_digest IS NOT NULL)",
            name="chk_source_profile_revisions_decision",
        ),
    )
    op.execute(
        f"""
        CREATE FUNCTION public.fermplot_source_profile_revision_guard()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            IF TG_OP <> 'DELETE' AND EXISTS (
                SELECT 1 FROM public.source_profiles
                WHERE id = NEW.profile_id AND retired_at IS NULL
            ) THEN
                IF TG_OP = 'INSERT' AND NEW.state = 'proposed' THEN
                    RETURN NEW;
                END IF;
                IF TG_OP = 'UPDATE'
                   AND OLD.state = 'proposed'
                   AND NEW.state IN ('approved', 'rejected')
                   AND ({_row("NEW", _FROZEN_REVISION)})
                       IS NOT DISTINCT FROM ({_row("OLD", _FROZEN_REVISION)}) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                CONSTRAINT = 'source_profile_revision_immutable',
                MESSAGE = 'a source profile revision changes only by its one decision';
        END;
        $function$;

        CREATE TRIGGER trg_source_profile_revisions_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON public.source_profile_revisions
        FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_source_profile_revision_guard();

        CREATE FUNCTION public.fermplot_source_profile_guard()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND OLD.retired_at IS NULL
               AND NEW.record_revision = OLD.record_revision + 1
               AND ({_row("NEW", _FROZEN_PROFILE)})
                   IS NOT DISTINCT FROM ({_row("OLD", _FROZEN_PROFILE)}) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION USING
                ERRCODE = '23514',
                CONSTRAINT = 'source_profile_frozen',
                MESSAGE = 'a source profile advances its record revision and is frozen once retired';
        END;
        $function$;

        CREATE TRIGGER trg_source_profiles_guard
        BEFORE UPDATE OR DELETE ON public.source_profiles
        FOR EACH ROW
        EXECUTE FUNCTION public.fermplot_source_profile_guard();
        """
    )
    op.add_column(
        "data_sources", sa.Column("source_profile_revision_id", _UUID, nullable=True)
    )
    op.create_foreign_key(
        "fk_data_sources_source_profile_revision",
        "data_sources",
        "source_profile_revisions",
        ["source_profile_revision_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )
    op.execute(_interpretation_function((*_INTERPRETATION, "source_profile_revision_id")))
    _audit_targets((*_PREVIOUS_TARGETS, "source_profile"))


def downgrade() -> None:
    """Drop the source column and both tables, and restore the interpretation trigger."""
    op.execute("DELETE FROM audit_logs WHERE target_type = 'source_profile'")
    _audit_targets(_PREVIOUS_TARGETS)
    op.execute(_interpretation_function(_INTERPRETATION))
    op.drop_constraint(
        "fk_data_sources_source_profile_revision", "data_sources", type_="foreignkey"
    )
    op.drop_column("data_sources", "source_profile_revision_id")
    op.drop_table("source_profile_revisions")
    op.drop_table("source_profiles")
    op.execute("DROP FUNCTION public.fermplot_source_profile_revision_guard()")
    op.execute("DROP FUNCTION public.fermplot_source_profile_guard()")
