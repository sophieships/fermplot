"""Add screening import batches, items and fenced attempts, plus placement and execution kind.

Revision ID: screening_imports_20260906_01
Revises: delegated_tokens_20260906_01
Create Date: 2026-09-06

Four additive tables' worth of new state, two additive columns and one new unique key on
an existing table. Nothing existing is rewritten and no row is seeded.

``runs.execution_kind`` backfills to ``unknown`` because no existing run declared its
physical container, and nothing infers one from scale or name. ``acquisitions.placement``
stays null for every existing stream; it carries the plate coordinate of an assay well or
of a culture well, and only an assay well also carries a technical replicate label.
``acquisitions.acquired_ts_utc`` is the instant the stream was read, when the source
declared one; it is never the sample's collection time.
``samples`` gains ``(id, run_id)`` so an import item
can carry its target sample and that sample's run in one foreign key, which is what makes
the same-run lineage a database fact. The ``audit_logs`` target-type check is replaced the
way 0016/0023/0024/0029/0030/0031 replace it, so its members are the ones 0031 left.

An import has no data source until it publishes, so a batch cannot borrow an
``ingestion_jobs`` row without inventing one; it carries its own job control instead.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "screening_imports_20260906_01"
down_revision = "delegated_tokens_20260906_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_DIGEST = "~ '^[0-9a-f]{64}$'"
_WELL = "^[A-P](0[1-9]|1[0-9]|2[0-4])$"
_AUTHORITY_CHECK = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)
PREVIOUS_TARGET_TYPES = (
    "access_request",
    "artifact",
    "artifact_request",
    "assay_result",
    "board",
    "curation_action",
    "data_source",
    "delegated_credential",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_mapping",
    "metric_quality_rules",
    "pilot_catalogue_plan",
    "process_phase",
    "response_job",
    "retained_storage",
    "run",
    "run_event",
    "sample",
    "upload",
    "user",
)
TARGET_TYPES = tuple(sorted(PREVIOUS_TARGET_TYPES + ("screening_import",)))


def _replace_audit_target_types(values, *, validate=True):
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
        + ("" if validate else " NOT VALID")
    )


_ACQUISITION_IDENTITY = (
    "id",
    "workspace_id",
    "run_id",
    "source_kind",
    "native_origin",
    "identity_status",
    "instrument_label",
    "channel_label",
    "technical_replicate_label",
)


def _replace_acquisition_immutability(columns):
    arguments = ", ".join(f"'{column}'" for column in columns)
    op.execute("DROP TRIGGER trg_acquisitions_immutable_acquisition ON public.acquisitions")
    op.execute(
        "CREATE TRIGGER trg_acquisitions_immutable_acquisition"
        f" BEFORE UPDATE OF {', '.join(columns)} ON public.acquisitions"
        " FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity"
        f"({arguments})"
    )


def _workspace_owner():
    return sa.Column(
        "workspace_id", _UUID, sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )


def _batches():
    op.create_table(
        "screening_import_batches",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        _workspace_owner(),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("mode", sa.String(30), nullable=False),
        sa.Column("parser_version", sa.String(64), nullable=False),
        sa.Column("plate_format", sa.String(3), nullable=False),
        sa.Column("uploaded_file_id", _UUID, nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("byte_length", sa.BigInteger, nullable=False),
        sa.Column("mapping", JSONB, nullable=False),
        sa.Column("mapping_digest", sa.String(64), nullable=False),
        sa.Column("manifest_digest", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer, nullable=False),
        sa.Column("mapped_metric_count", sa.Integer, nullable=False),
        sa.Column("problem_count", sa.Integer, nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="previewed"),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column("receipt_id", _UUID, nullable=True),
        sa.Column("expected_record_revision", sa.BigInteger, nullable=True),
        sa.Column("expected_context_revision", sa.BigInteger, nullable=True),
        sa.Column("result_manifest", JSONB, nullable=True),
        sa.Column("result_digest", sa.String(64), nullable=True),
        sa.Column("failure_code", sa.String(40), nullable=True),
        sa.Column("failure_detail", JSONB, nullable=True),
        sa.Column("control_revision", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("expires_at", _TIME, nullable=False),
        sa.Column("available_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("committed_at", _TIME, nullable=True),
        sa.Column("published_at", _TIME, nullable=True),
        sa.UniqueConstraint(
            "workspace_id", "experiment_id", "mode", "file_sha256", "mapping_digest",
            "parser_version",
            name="uq_screening_import_batches_identity",
        ),
        sa.UniqueConstraint(
            "id", "workspace_id", name="uq_screening_import_batches_id_workspace"
        ),
        sa.UniqueConstraint(
            "id", "experiment_id", "workspace_id",
            name="uq_screening_import_batches_id_experiment_workspace",
        ),
        sa.UniqueConstraint("id", "mode", name="uq_screening_import_batches_id_mode"),
        sa.CheckConstraint(
            "mode IN ('culture_endpoint:v1', 'sample_assay:v1')",
            name="chk_screening_batches_mode",
        ),
        sa.CheckConstraint(
            "state IN ('previewed', 'queued', 'running', 'published', 'failed')",
            name="chk_screening_batches_state",
        ),
        sa.CheckConstraint(
            "plate_format IN ('96', '384')", name="chk_screening_batches_plate_format"
        ),
        sa.CheckConstraint(
            f"file_sha256 {_DIGEST} AND mapping_digest {_DIGEST} AND manifest_digest {_DIGEST} "
            f"AND (result_digest IS NULL OR result_digest {_DIGEST})",
            name="chk_screening_batches_digests",
        ),
        sa.CheckConstraint(
            "byte_length BETWEEN 1 AND 16777216 AND row_count BETWEEN 1 AND 500 "
            "AND mapped_metric_count BETWEEN 1 AND 12 AND problem_count >= 0 "
            "AND control_revision >= 0",
            name="chk_screening_batches_limits",
        ),
        sa.CheckConstraint(
            "problem_count = 0 OR state = 'previewed'",
            name="chk_screening_batches_problems_block_commit",
        ),
        sa.CheckConstraint(
            "(state = 'previewed') = (receipt_id IS NULL) "
            "AND (receipt_id IS NULL) = (committed_at IS NULL) "
            "AND (receipt_id IS NULL) = (expected_record_revision IS NULL) "
            "AND (receipt_id IS NULL) = (expected_context_revision IS NULL)",
            name="chk_screening_batches_commit_fields",
        ),
        sa.CheckConstraint(
            "(state = 'published') = (result_manifest IS NOT NULL) "
            "AND (result_manifest IS NULL) = (result_digest IS NULL) "
            "AND (result_manifest IS NULL) = (published_at IS NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL)",
            name="chk_screening_batches_outcome",
        ),
        sa.CheckConstraint(
            "expected_record_revision IS NULL "
            "OR (expected_record_revision >= 0 AND expected_context_revision >= 0)",
            name="chk_screening_batches_revisions",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(mapping) = 'object' AND octet_length(mapping::text) <= 65536 "
            "AND (result_manifest IS NULL OR (jsonb_typeof(result_manifest) = 'object' "
            "AND octet_length(result_manifest::text) <= 1048576)) "
            "AND (failure_detail IS NULL OR (failure_code IS NOT NULL "
            "AND jsonb_typeof(failure_detail) = 'object' "
            "AND octet_length(failure_detail::text) <= 4096))",
            name="chk_screening_batches_documents",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_screening_batches_principal"
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_screening_batches_authority"),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="screening_import_batches_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_file_id", "workspace_id"],
            ["uploaded_files.id", "uploaded_files.workspace_id"],
            name="screening_import_batches_uploaded_file_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipts.id",
                "command_receipts.experiment_id",
                "command_receipts.workspace_id",
            ],
            name="screening_import_batches_receipt_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_screening_batches_experiment_created",
        "screening_import_batches",
        ["experiment_id", "created_at"],
    )
    op.create_index(
        "idx_screening_batches_workspace_state",
        "screening_import_batches",
        ["workspace_id", "state", "created_at"],
    )
    op.create_index(
        "idx_screening_batches_claim", "screening_import_batches", ["state", "available_at"]
    )


def _items():
    op.create_table(
        "screening_import_items",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        _workspace_owner(),
        sa.Column("batch_id", _UUID, nullable=False),
        sa.Column("experiment_id", _UUID, nullable=False),
        sa.Column("mode", sa.String(30), nullable=False),
        sa.Column("source_row_number", sa.Integer, nullable=False),
        sa.Column("plate_key", sa.String(120), nullable=False),
        sa.Column("well", sa.String(3), nullable=False),
        sa.Column("well_source_text", sa.String(120), nullable=False),
        sa.Column("sample_code", sa.String(100), nullable=True),
        sa.Column("run_name", sa.String(255), nullable=True),
        sa.Column("sample_reference", sa.String(100), nullable=True),
        sa.Column("technical_replicate_id", sa.String(120), nullable=True),
        sa.Column("unit_id", _UUID, nullable=True),
        sa.Column("target_sample_id", _UUID, nullable=True),
        sa.Column("target_run_id", _UUID, nullable=True),
        sa.Column("original_cells", JSONB, nullable=False),
        sa.Column("observations", JSONB, nullable=False),
        sa.Column("source_time", JSONB, nullable=False),
        sa.Column("published_run_id", _UUID, nullable=True),
        sa.Column("published_sample_id", _UUID, nullable=True),
        sa.Column("published_acquisition_id", _UUID, nullable=True),
        sa.Column("published_data_source_id", _UUID, nullable=True),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.UniqueConstraint(
            "batch_id", "source_row_number", name="uq_screening_items_batch_row"
        ),
        sa.UniqueConstraint(
            "batch_id", "plate_key", "well", name="uq_screening_items_batch_well"
        ),
        sa.CheckConstraint(
            f"source_row_number > 0 AND well ~ '{_WELL}'",
            name="chk_screening_items_coordinates",
        ),
        sa.CheckConstraint(
            "(mode = 'culture_endpoint:v1' AND unit_id IS NOT NULL AND sample_code IS NOT NULL "
            "AND sample_reference IS NULL AND technical_replicate_id IS NULL "
            "AND target_sample_id IS NULL AND target_run_id IS NULL) OR "
            "(mode = 'sample_assay:v1' AND unit_id IS NULL AND sample_code IS NULL "
            "AND run_name IS NULL AND sample_reference IS NOT NULL "
            "AND technical_replicate_id IS NOT NULL "
            "AND target_sample_id IS NOT NULL AND target_run_id IS NOT NULL)",
            name="chk_screening_items_mode_target",
        ),
        sa.CheckConstraint(
            "(published_run_id IS NULL) = (published_sample_id IS NULL) "
            "AND (published_run_id IS NULL) = (published_acquisition_id IS NULL) "
            "AND (published_run_id IS NULL) = (published_data_source_id IS NULL)",
            name="chk_screening_items_publication_complete",
        ),
        sa.CheckConstraint(
            "mode <> 'sample_assay:v1' OR published_run_id IS NULL "
            "OR (published_run_id = target_run_id AND published_sample_id = target_sample_id)",
            name="chk_screening_items_assay_reuses_target",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(original_cells) = 'object' "
            "AND octet_length(original_cells::text) <= 65536 "
            "AND jsonb_typeof(observations) = 'array' "
            "AND jsonb_array_length(observations) BETWEEN 1 AND 12 "
            "AND jsonb_typeof(source_time) = 'object'",
            name="chk_screening_items_documents",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id", "experiment_id", "workspace_id"],
            [
                "screening_import_batches.id",
                "screening_import_batches.experiment_id",
                "screening_import_batches.workspace_id",
            ],
            name="screening_import_items_batch_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id", "mode"],
            ["screening_import_batches.id", "screening_import_batches.mode"],
            name="screening_import_items_batch_mode_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="screening_import_items_unit_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="screening_import_items_target_run_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_sample_id", "target_run_id"],
            ["samples.id", "samples.run_id"],
            name="screening_import_items_target_sample_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["published_run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="screening_import_items_published_run_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["published_sample_id", "published_run_id"],
            ["samples.id", "samples.run_id"],
            name="screening_import_items_published_sample_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["published_acquisition_id", "workspace_id", "published_run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="screening_import_items_published_acquisition_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["published_data_source_id", "published_run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="screening_import_items_published_data_source_id_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "uq_screening_items_published_replicate", "screening_import_items",
        ["published_sample_id", "technical_replicate_id"], unique=True,
        postgresql_where=sa.text("published_sample_id IS NOT NULL AND technical_replicate_id IS NOT NULL"),
    )
    op.create_index("idx_screening_items_unit_id", "screening_import_items", ["unit_id"])
    op.create_index(
        "idx_screening_items_target_sample_id", "screening_import_items", ["target_sample_id"]
    )


def _attempts():
    op.create_table(
        "screening_import_attempts",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        _workspace_owner(),
        sa.Column("batch_id", _UUID, nullable=False),
        sa.Column("attempt_number", sa.Integer, nullable=False),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("token", _UUID, nullable=False),
        sa.Column("lease_owner", sa.String(255), nullable=False),
        sa.Column("claimed_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("lease_expires_at", _TIME, nullable=False),
        sa.Column("heartbeat_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("released_at", _TIME, nullable=True),
        sa.Column("outcome", sa.String(12), nullable=True),
        sa.Column("failure_code", sa.String(40), nullable=True),
        sa.UniqueConstraint(
            "batch_id", "receipt_id", "attempt_number", name="uq_screening_attempts_batch_number"
        ),
        sa.UniqueConstraint("token", name="uq_screening_attempts_token"),
        sa.CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_screening_attempts_number"
        ),
        sa.CheckConstraint(
            "(released_at IS NULL) = (outcome IS NULL) "
            "AND (outcome IS NULL OR outcome IN ('published','failed','reclaimed')) "
            "AND (failure_code IS NULL OR outcome = 'failed')",
            name="chk_screening_attempts_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id", "workspace_id"],
            ["screening_import_batches.id", "screening_import_batches.workspace_id"],
            name="screening_import_attempts_batch_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "uq_screening_attempts_open",
        "screening_import_attempts",
        ["batch_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_index(
        "idx_screening_attempts_lease", "screening_import_attempts", ["lease_expires_at"]
    )


def _publication_guards():
    op.execute("""
        CREATE FUNCTION public.fermplot_screening_published_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (to_jsonb(OLD)->>'state' = 'published'
                OR to_jsonb(OLD)->>'published_run_id' IS NOT NULL)
                AND (TG_OP = 'DELETE' OR NEW IS DISTINCT FROM OLD) THEN
                RAISE EXCEPTION 'published screening evidence is immutable'
                    USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END $$
    """)
    for table in ("screening_import_batches", "screening_import_items"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON public.{table}"
            " FOR EACH ROW EXECUTE FUNCTION public.fermplot_screening_published_immutable()"
        )
    op.execute("""
        CREATE FUNCTION public.fermplot_screening_item_evidence() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.published_data_source_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.data_sources source
                JOIN public.screening_import_batches batch ON batch.id = NEW.batch_id
                JOIN public.acquisition_source_segments segment
                  ON segment.data_source_id = source.id
                 AND segment.acquisition_id = NEW.published_acquisition_id
                WHERE source.id = NEW.published_data_source_id
                  AND source.uploaded_file_id = batch.uploaded_file_id
                  AND source.metadata->>'screening_batch_id' = batch.id::text
            ) THEN
                RAISE EXCEPTION 'screening item evidence belongs to another source or batch'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER trg_screening_item_evidence BEFORE INSERT OR UPDATE"
        " ON public.screening_import_items FOR EACH ROW"
        " EXECUTE FUNCTION public.fermplot_screening_item_evidence()"
    )

    op.execute("""
        CREATE FUNCTION public.fermplot_screening_source_identity() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (NEW.uploaded_file_id IS DISTINCT FROM OLD.uploaded_file_id
                OR NEW.metadata->>'screening_batch_id'
                   IS DISTINCT FROM OLD.metadata->>'screening_batch_id')
                AND EXISTS (
                    SELECT 1 FROM public.screening_import_items item
                    WHERE item.published_data_source_id = OLD.id
                ) THEN
                RAISE EXCEPTION 'published screening source identity is immutable'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER trg_screening_source_identity"
        " BEFORE UPDATE OF uploaded_file_id, metadata ON public.data_sources"
        " FOR EACH ROW EXECUTE FUNCTION public.fermplot_screening_source_identity()"
    )


def upgrade() -> None:
    """Add the import tables and the two declarations a screening publication writes."""
    op.add_column(
        "runs",
        sa.Column("execution_kind", sa.String(20), nullable=False, server_default="unknown"),
    )
    op.create_check_constraint(
        "chk_runs_execution_kind",
        "runs",
        "execution_kind IN ('vessel', 'culture_well', 'unknown')",
    )
    op.add_column("acquisitions", sa.Column("placement", JSONB, nullable=True))
    op.add_column("acquisitions", sa.Column("acquired_ts_utc", _TIME, nullable=True))
    op.create_check_constraint(
        "chk_acquisitions_placement",
        "acquisitions",
        "placement IS NULL OR ("
        "jsonb_typeof(placement) = 'object' "
        "AND placement->'schema_version' = '1'::jsonb "
        "AND jsonb_typeof(placement->'plate_key') = 'string' "
        "AND jsonb_typeof(placement->'well') = 'string' "
        "AND placement->>'kind' IN ('assay_well', 'culture_well') "
        "AND length(placement->>'plate_key') BETWEEN 1 AND 120 "
        f"AND placement->>'well' ~ '{_WELL}') IS TRUE",
    )
    op.create_check_constraint(
        "chk_acquisitions_placement_replicate",
        "acquisitions",
        "placement IS NULL "
        "OR (placement->>'kind' = 'assay_well') = (technical_replicate_label IS NOT NULL)",
    )
    op.create_index(
        "uq_acquisitions_placed_well",
        "acquisitions",
        [
            "run_id",
            sa.text("(placement->>'plate_key')"),
            sa.text("(placement->>'well')"),
            sa.text("coalesce(technical_replicate_label, '')"),
        ],
        unique=True,
        postgresql_where=sa.text("placement IS NOT NULL"),
    )
    _replace_acquisition_immutability(
        (*_ACQUISITION_IDENTITY, "placement", "acquired_ts_utc")
    )
    op.create_unique_constraint("uq_samples_id_run", "samples", ["id", "run_id"])
    _batches()
    _items()
    _attempts()
    _publication_guards()
    _replace_audit_target_types(TARGET_TYPES)


def downgrade() -> None:
    """Drop the import tables and the two declarations; no scientific row is touched."""
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES, validate=False)
    op.execute("DROP TRIGGER trg_screening_source_identity ON public.data_sources")
    op.execute("DROP FUNCTION public.fermplot_screening_source_identity()")
    op.drop_table("screening_import_attempts")
    op.drop_table("screening_import_items")
    op.drop_table("screening_import_batches")
    op.execute("DROP FUNCTION public.fermplot_screening_item_evidence()")
    op.execute("DROP FUNCTION public.fermplot_screening_published_immutable()")
    op.drop_constraint("uq_samples_id_run", "samples", type_="unique")
    _replace_acquisition_immutability(_ACQUISITION_IDENTITY)
    op.drop_index("uq_acquisitions_placed_well", table_name="acquisitions")
    op.drop_constraint("chk_acquisitions_placement_replicate", "acquisitions", type_="check")
    op.drop_constraint("chk_acquisitions_placement", "acquisitions", type_="check")
    op.drop_column("acquisitions", "acquired_ts_utc")
    op.drop_column("acquisitions", "placement")
    op.drop_constraint("chk_runs_execution_kind", "runs", type_="check")
    op.drop_column("runs", "execution_kind")
