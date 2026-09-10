"""Reserve measured storage capacity and retain immutable scientific input evidence.

Revision ID: retained_inputs_20260905_01
Revises: upload_destination_20260905_01
Create Date: 2026-09-05
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "retained_inputs_20260905_01"
down_revision = "upload_destination_20260905_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add unconfigured controls without inventing a deployment storage allowance."""
    op.create_table(
        "retained_storage_capacity",
        sa.Column("id", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column("volume_device", sa.BigInteger, nullable=False),
        sa.Column("minimum_free_bytes", sa.BigInteger, nullable=False),
        sa.Column("reserved_bytes", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("measurement_digest", sa.String(64), nullable=False),
        sa.Column(
            "configured_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("id = 1", name="chk_retained_capacity_singleton"),
        sa.CheckConstraint(
            "minimum_free_bytes >= 0 AND reserved_bytes >= 0", name="chk_retained_capacity_bytes"
        ),
        sa.CheckConstraint(
            "measurement_digest ~ '^[0-9a-f]{64}$'", name="chk_retained_capacity_measurement"
        ),
    )
    op.create_table(
        "scientific_storage_budgets",
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("retained_limit_bytes", sa.BigInteger, nullable=False),
        sa.Column("accounted_bytes", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("reserved_bytes", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("measurement_digest", sa.String(64), nullable=False),
        sa.Column(
            "configured_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "retained_limit_bytes > 0 AND accounted_bytes >= 0 AND reserved_bytes >= 0 AND accounted_bytes + reserved_bytes <= retained_limit_bytes",
            name="chk_scientific_budget_bytes",
        ),
        sa.CheckConstraint(
            "measurement_digest ~ '^[0-9a-f]{64}$'", name="chk_scientific_budget_measurement"
        ),
    )
    op.create_table(
        "scientific_storage_reservations",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")
        ),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("request_id", UUID(as_uuid=True), nullable=False),
        sa.Column("attempt_id", UUID(as_uuid=True), nullable=False),
        sa.Column("purpose", sa.String(10), nullable=False),
        sa.Column("byte_ceiling", sa.BigInteger, nullable=False),
        sa.Column("remaining_bytes", sa.BigInteger, nullable=False),
        sa.Column("state", sa.String(10), nullable=False, server_default=sa.text("'active'")),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_scientific_reservation_owner"),
        sa.UniqueConstraint(
            "workspace_id", "request_id", "attempt_id", name="uq_scientific_reservation_request"
        ),
        sa.CheckConstraint(
            "purpose IN ('upload','scalar')", name="chk_scientific_reservation_purpose"
        ),
        sa.CheckConstraint(
            "byte_ceiling > 0 AND byte_ceiling <= 2147483648 AND remaining_bytes >= 0 AND remaining_bytes <= byte_ceiling",
            name="chk_scientific_reservation_bytes",
        ),
        sa.CheckConstraint(
            "state IN ('active','published','abandoned') AND ((state = 'active') = (finished_at IS NULL)) AND (state <> 'published' OR remaining_bytes = 0)",
            name="chk_scientific_reservation_state",
        ),
    )
    _evidence_tables()
    _evidence_guards()
    op.execute("""
        CREATE FUNCTION public.guard_retained_capacity() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'configured retained capacity cannot be removed' USING ERRCODE = '23514';
          END IF;
          IF NEW.volume_device IS DISTINCT FROM OLD.volume_device THEN
            RAISE EXCEPTION 'retained storage volume identity cannot change' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER retained_capacity_guard
          BEFORE UPDATE OR DELETE ON public.retained_storage_capacity
          FOR EACH ROW EXECUTE FUNCTION public.guard_retained_capacity();
        CREATE FUNCTION public.check_retained_reservations() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF (SELECT reserved_bytes FROM public.retained_storage_capacity WHERE id = 1)
             IS DISTINCT FROM
             (SELECT COALESCE(sum(remaining_bytes), 0)
                FROM public.scientific_storage_reservations) THEN
            RAISE EXCEPTION 'retained volume reservation accounting differs' USING ERRCODE = '23514';
          END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER retained_capacity_accounting
          AFTER INSERT OR UPDATE ON public.retained_storage_capacity
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
          EXECUTE FUNCTION public.check_retained_reservations();
        CREATE CONSTRAINT TRIGGER retained_reservation_accounting
          AFTER INSERT OR UPDATE ON public.scientific_storage_reservations
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
          EXECUTE FUNCTION public.check_retained_reservations();
        CREATE FUNCTION public.guard_scientific_reservation() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'retained storage reservations cannot be deleted' USING ERRCODE = '23514';
          END IF;
          IF ROW(NEW.id, NEW.workspace_id, NEW.request_id, NEW.attempt_id,
                 NEW.purpose, NEW.byte_ceiling, NEW.created_at)
             IS DISTINCT FROM ROW(OLD.id, OLD.workspace_id, OLD.request_id,
                 OLD.attempt_id, OLD.purpose, OLD.byte_ceiling, OLD.created_at)
             OR NEW.remaining_bytes > OLD.remaining_bytes
             OR (OLD.state <> 'active' AND NEW IS DISTINCT FROM OLD) THEN
            RAISE EXCEPTION 'invalid retained storage reservation transition' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER scientific_reservation_guard
          BEFORE UPDATE OR DELETE ON public.scientific_storage_reservations
          FOR EACH ROW EXECUTE FUNCTION public.guard_scientific_reservation();
    """)


def downgrade() -> None:
    """Refuse to discard durable storage charges or scientific evidence."""
    raise RuntimeError("Retained scientific inputs cannot be downgraded")


def _evidence_tables():
    op.execute("""
CREATE TABLE scientific_blobs (
	id UUID DEFAULT uuid_generate_v4() NOT NULL,
	workspace_id UUID NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	byte_length BIGINT NOT NULL,
	storage_key VARCHAR(512) NOT NULL,
	format_version SMALLINT NOT NULL,
	creating_reservation_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_scientific_blob_owner UNIQUE (id, workspace_id),
	CONSTRAINT uq_scientific_blob_digest UNIQUE (workspace_id, sha256),
	CONSTRAINT uq_scientific_blob_key UNIQUE (workspace_id, storage_key),
	CONSTRAINT chk_scientific_blob_digest CHECK (sha256 ~ '^[0-9a-f]{64}$'),
	CONSTRAINT chk_scientific_blob_size CHECK (byte_length > 0 AND byte_length <= 4194304 AND format_version = 1),
	CONSTRAINT scientific_blob_reservation_fkey FOREIGN KEY(creating_reservation_id, workspace_id) REFERENCES scientific_storage_reservations (id, workspace_id) ON DELETE RESTRICT,
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT
);
CREATE TABLE scientific_input_manifests (
	id UUID DEFAULT uuid_generate_v4() NOT NULL,
	workspace_id UUID NOT NULL,
	run_id UUID NOT NULL,
	acquisition_id UUID,
	schema_version SMALLINT NOT NULL,
	root_sha256 VARCHAR(64) NOT NULL,
	context JSONB NOT NULL,
	publishing_transaction_id BIGINT DEFAULT txid_current() NOT NULL,
	observed_count BIGINT NOT NULL,
	chunk_count INTEGER NOT NULL,
	chunk_bytes BIGINT NOT NULL,
	source_count INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_scientific_manifest_owner UNIQUE (id, workspace_id),
	CONSTRAINT chk_scientific_manifest_version CHECK (schema_version = 1 AND root_sha256 ~ '^[0-9a-f]{64}$'),
	CONSTRAINT chk_scientific_manifest_limits CHECK (observed_count BETWEEN 0 AND 25000000 AND chunk_count BETWEEN 0 AND 512 AND chunk_bytes BETWEEN 0 AND 2147483648 AND source_count BETWEEN 0 AND 1024),
	CONSTRAINT chk_scientific_manifest_context CHECK (jsonb_typeof(context) = 'object' AND octet_length(context::text) <= 5242880),
	CONSTRAINT scientific_manifest_run_fkey FOREIGN KEY(run_id, workspace_id) REFERENCES runs (id, workspace_id) ON DELETE RESTRICT,
	CONSTRAINT scientific_manifest_acquisition_fkey FOREIGN KEY(acquisition_id, workspace_id, run_id) REFERENCES acquisitions (id, workspace_id, run_id) ON DELETE RESTRICT,
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT
);
CREATE TABLE scientific_manifest_chunks (
	manifest_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	ordinal INTEGER NOT NULL,
	blob_id UUID NOT NULL,
	record_count BIGINT NOT NULL,
	kind VARCHAR(12) NOT NULL,
	byte_length BIGINT NOT NULL,
	PRIMARY KEY (manifest_id, ordinal),
	CONSTRAINT chk_scientific_chunk_limits CHECK (ordinal BETWEEN 0 AND 511 AND record_count > 0 AND record_count <= 25000000 AND kind IN ('observations','provenance') AND byte_length BETWEEN 1 AND 4194304),
	CONSTRAINT scientific_chunk_manifest_fkey FOREIGN KEY(manifest_id, workspace_id) REFERENCES scientific_input_manifests (id, workspace_id) ON DELETE RESTRICT,
	CONSTRAINT scientific_chunk_blob_fkey FOREIGN KEY(blob_id, workspace_id) REFERENCES scientific_blobs (id, workspace_id) ON DELETE RESTRICT,
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT
);
CREATE TABLE scientific_manifest_sources (
	manifest_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	data_source_id UUID NOT NULL,
	uploaded_file_id UUID NOT NULL,
	original_storage_key TEXT NOT NULL,
	storage_key TEXT NOT NULL,
	role VARCHAR(20) NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	byte_length BIGINT NOT NULL,
	provenance_chunk_ordinal INTEGER NOT NULL,
	PRIMARY KEY (manifest_id, data_source_id, storage_key),
        CONSTRAINT uq_scientific_source_role UNIQUE (manifest_id, data_source_id, role),
        CONSTRAINT chk_scientific_source_role CHECK (role IN ('original_upload','synthetic_truth')),
	CONSTRAINT chk_scientific_source_evidence CHECK (sha256 ~ '^[0-9a-f]{64}$' AND byte_length >= 0),
	CONSTRAINT scientific_source_manifest_fkey FOREIGN KEY(manifest_id, workspace_id) REFERENCES scientific_input_manifests (id, workspace_id) ON DELETE RESTRICT,
	CONSTRAINT scientific_source_data_source_fkey FOREIGN KEY(data_source_id, workspace_id) REFERENCES data_sources (id, workspace_id) ON DELETE RESTRICT,
	CONSTRAINT scientific_source_upload_fkey FOREIGN KEY(uploaded_file_id, workspace_id) REFERENCES uploaded_files (id, workspace_id) ON DELETE RESTRICT,
	CONSTRAINT scientific_source_provenance_fkey FOREIGN KEY(manifest_id, provenance_chunk_ordinal) REFERENCES scientific_manifest_chunks (manifest_id, ordinal) ON DELETE RESTRICT,
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT
);
ALTER TABLE public.analysis_runs ADD COLUMN input_manifest_id UUID;
ALTER TABLE public.analysis_runs ADD CONSTRAINT uq_analysis_run_input_manifest UNIQUE (input_manifest_id);
ALTER TABLE public.analysis_runs ADD CONSTRAINT analysis_run_input_manifest_fkey
  FOREIGN KEY (input_manifest_id, workspace_id)
  REFERENCES public.scientific_input_manifests (id, workspace_id) ON DELETE RESTRICT;
ALTER TABLE public.analysis_runs ADD CONSTRAINT chk_analysis_run_scientific_manifest
  CHECK ((analysis_type = 'scientific_scalar') = (input_manifest_id IS NOT NULL)
    AND (input_manifest_id IS NULL OR (status = 'completed'
      AND input_measurement_ids IS NULL AND run_id IS NOT NULL)));
    """)


def _evidence_guards():
    op.execute("""
        CREATE FUNCTION public.reject_retained_evidence_change() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          RAISE EXCEPTION 'retained scientific evidence is immutable' USING ERRCODE = '23514';
        END $$;
        CREATE FUNCTION public.guard_retained_manifest_transaction() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF NEW.publishing_transaction_id <> txid_current() THEN
            RAISE EXCEPTION 'manifest publication transaction is server-owned' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER retained_manifest_transaction BEFORE INSERT ON public.scientific_input_manifests
          FOR EACH ROW EXECUTE FUNCTION public.guard_retained_manifest_transaction();
        CREATE FUNCTION public.guard_retained_graph_attachment() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM public.scientific_input_manifests
            WHERE id = NEW.manifest_id AND workspace_id = NEW.workspace_id
              AND publishing_transaction_id = txid_current()
          ) THEN
            RAISE EXCEPTION 'retained manifest graph must be published atomically'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE FUNCTION public.check_retained_manifest_graph() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE identity uuid; manifest record; chunks record;
        BEGIN
          IF TG_TABLE_NAME = 'scientific_input_manifests' THEN
            identity := NEW.id;
          ELSE
            identity := NEW.manifest_id;
          END IF;
          SELECT * INTO STRICT manifest FROM public.scientific_input_manifests
            WHERE id = identity;
          SELECT count(*) AS count, min(ordinal) AS first, max(ordinal) AS last,
            COALESCE(sum(byte_length), 0) AS bytes,
            COALESCE(sum(record_count) FILTER (WHERE kind = 'observations'), 0) AS observations
            INTO chunks FROM public.scientific_manifest_chunks WHERE manifest_id = identity;
          IF chunks.count <> manifest.chunk_count OR chunks.bytes <> manifest.chunk_bytes
             OR chunks.observations <> manifest.observed_count
             OR (chunks.count > 0 AND (chunks.first <> 0 OR chunks.last <> chunks.count - 1))
             OR (SELECT count(*) FROM public.scientific_manifest_sources
                   WHERE manifest_id = identity) <> manifest.source_count
             OR EXISTS (
               SELECT 1 FROM public.scientific_manifest_chunks c
               JOIN public.scientific_blobs b ON b.id = c.blob_id
               WHERE c.manifest_id = identity AND c.byte_length <> b.byte_length
             ) OR EXISTS (
               SELECT 1 FROM public.scientific_manifest_sources s
               JOIN public.scientific_manifest_chunks c ON c.manifest_id = s.manifest_id
                 AND c.ordinal = s.provenance_chunk_ordinal
               WHERE s.manifest_id = identity AND c.kind <> 'provenance'
             ) OR EXISTS (
               SELECT 1 FROM public.scientific_manifest_sources s
               WHERE s.manifest_id = identity AND s.role = 'synthetic_truth'
                 AND NOT EXISTS (SELECT 1 FROM public.scientific_manifest_sources original
                   WHERE original.manifest_id = identity AND original.data_source_id = s.data_source_id
                     AND original.role = 'original_upload')
             ) THEN
            RAISE EXCEPTION 'retained manifest graph is incomplete' USING ERRCODE = '23514';
          END IF;
          RETURN NULL;
        END $$;
        CREATE FUNCTION public.guard_retained_source_pin() RETURNS trigger
        LANGUAGE plpgsql AS $$ DECLARE source record; upload record; BEGIN
          SELECT * INTO STRICT source FROM public.data_sources WHERE id = NEW.data_source_id FOR SHARE;
          SELECT * INTO STRICT upload FROM public.uploaded_files WHERE id = NEW.uploaded_file_id FOR SHARE;
          IF source.workspace_id <> NEW.workspace_id OR upload.workspace_id <> NEW.workspace_id
             OR source.uploaded_file_id IS DISTINCT FROM NEW.uploaded_file_id
             OR (NEW.role = 'original_upload' AND
                (source.checksum IS DISTINCT FROM NEW.sha256
                 OR upload.file_path IS DISTINCT FROM NEW.original_storage_key))
             OR (NEW.role = 'synthetic_truth' AND
                (upload.upload_metadata->>'synthetic_truth_path' IS DISTINCT FROM NEW.original_storage_key
                 OR upload.upload_metadata#>>'{manifest,truth_sha256}' IS DISTINCT FROM NEW.sha256))
             OR NOT EXISTS (SELECT 1 FROM public.scientific_input_manifests m
               WHERE m.id = NEW.manifest_id AND m.run_id = source.run_id) THEN
            RAISE EXCEPTION 'retained source proof does not match original upload'
              USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE FUNCTION public.guard_pinned_original() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_TABLE_NAME = 'data_sources' THEN
            IF ROW(NEW.checksum, NEW.uploaded_file_id) IS DISTINCT FROM
               ROW(OLD.checksum, OLD.uploaded_file_id)
               AND EXISTS (SELECT 1 FROM public.scientific_manifest_sources WHERE data_source_id = OLD.id)
            THEN
              RAISE EXCEPTION 'published source proof is pinned' USING ERRCODE = '23514';
            END IF;
          ELSE
            IF NEW.file_path IS DISTINCT FROM OLD.file_path
               AND EXISTS (SELECT 1 FROM public.scientific_manifest_sources
                 WHERE uploaded_file_id = OLD.id AND role = 'original_upload') THEN
              RAISE EXCEPTION 'published original path is pinned' USING ERRCODE = '23514';
            END IF;
            IF ROW(NEW.upload_metadata->>'synthetic_truth_path', NEW.upload_metadata#>>'{manifest,truth_sha256}')
               IS DISTINCT FROM ROW(OLD.upload_metadata->>'synthetic_truth_path', OLD.upload_metadata#>>'{manifest,truth_sha256}')
               AND EXISTS (SELECT 1 FROM public.scientific_manifest_sources
                 WHERE uploaded_file_id = OLD.id AND role = 'synthetic_truth') THEN
              RAISE EXCEPTION 'published synthetic truth is pinned' USING ERRCODE = '23514';
            END IF;
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER retained_source_original_check BEFORE INSERT ON public.scientific_manifest_sources
          FOR EACH ROW EXECUTE FUNCTION public.guard_retained_source_pin();
        CREATE TRIGGER retained_source_original_guard BEFORE UPDATE ON public.data_sources
          FOR EACH ROW EXECUTE FUNCTION public.guard_pinned_original();
        CREATE TRIGGER retained_upload_original_guard BEFORE UPDATE ON public.uploaded_files
          FOR EACH ROW EXECUTE FUNCTION public.guard_pinned_original();
        CREATE FUNCTION public.guard_retained_execution() RETURNS trigger
        LANGUAGE plpgsql AS $$ DECLARE parent record; BEGIN
          IF TG_TABLE_NAME = 'analysis_runs' THEN
            IF TG_OP <> 'INSERT' AND OLD.input_manifest_id IS NOT NULL THEN
              RAISE EXCEPTION 'retained scientific execution is immutable' USING ERRCODE = '23514';
            END IF;
            IF TG_OP <> 'DELETE' AND NEW.input_manifest_id IS NOT NULL THEN
              IF TG_OP <> 'INSERT' OR NOT EXISTS (
                SELECT 1 FROM public.scientific_input_manifests m
                WHERE m.id = NEW.input_manifest_id AND m.workspace_id = NEW.workspace_id
                  AND m.run_id = NEW.run_id
                  AND m.publishing_transaction_id = txid_current()
              ) THEN
                RAISE EXCEPTION 'scientific execution requires its new complete input manifest'
                  USING ERRCODE = '23514';
              END IF;
            END IF;
          ELSE
            IF TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM public.analysis_runs
              WHERE id = OLD.analysis_run_id AND input_manifest_id IS NOT NULL)
            THEN
              RAISE EXCEPTION 'retained scientific result is immutable' USING ERRCODE = '23514';
            END IF;
            IF TG_OP <> 'DELETE' THEN
              SELECT * INTO STRICT parent FROM public.analysis_runs WHERE id = NEW.analysis_run_id;
              IF (NEW.result_type = 'scientific_scalar') <> (parent.input_manifest_id IS NOT NULL)
                 OR (parent.input_manifest_id IS NOT NULL AND
                   (TG_OP <> 'INSERT' OR NEW.scalar_outputs IS NULL
                    OR jsonb_typeof(NEW.scalar_outputs) <> 'object'
                    OR octet_length(NEW.scalar_outputs::text) > 5242880
                    OR NEW.series_outputs IS NOT NULL OR NEW.window_outputs IS NOT NULL
                    OR NOT EXISTS (SELECT 1 FROM public.scientific_input_manifests m
                      WHERE m.id = parent.input_manifest_id
                        AND m.publishing_transaction_id = txid_current()))) THEN
                RAISE EXCEPTION 'scientific result requires its new immutable execution'
                  USING ERRCODE = '23514';
              END IF;
            END IF;
          END IF;
          IF TG_OP = 'DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
        END $$;
        CREATE TRIGGER retained_execution_guard BEFORE INSERT OR UPDATE OR DELETE ON public.analysis_runs
          FOR EACH ROW EXECUTE FUNCTION public.guard_retained_execution();
        CREATE TRIGGER retained_result_guard BEFORE INSERT OR UPDATE OR DELETE ON public.analysis_results
          FOR EACH ROW EXECUTE FUNCTION public.guard_retained_execution();
        CREATE FUNCTION public.check_retained_execution_result() RETURNS trigger
        LANGUAGE plpgsql AS $$ DECLARE identity uuid; BEGIN
          IF TG_TABLE_NAME = 'analysis_runs' THEN identity := NEW.id;
          ELSE identity := NEW.analysis_run_id; END IF;
          IF EXISTS (SELECT 1 FROM public.analysis_runs WHERE id = identity AND input_manifest_id IS NOT NULL)
             AND (SELECT count(*) FROM public.analysis_results WHERE analysis_run_id = identity) <> 1 THEN
            RAISE EXCEPTION 'scientific execution requires exactly one result' USING ERRCODE = '23514';
          END IF;
          RETURN NULL;
        END $$;
        CREATE CONSTRAINT TRIGGER retained_execution_result AFTER INSERT ON public.analysis_runs
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.check_retained_execution_result();
        CREATE CONSTRAINT TRIGGER retained_result_complete AFTER INSERT ON public.analysis_results
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.check_retained_execution_result();
    """)
    for table in (
        "scientific_blobs",
        "scientific_input_manifests",
        "scientific_manifest_chunks",
        "scientific_manifest_sources",
    ):
        op.execute(f"""
          CREATE TRIGGER retained_immutable BEFORE UPDATE OR DELETE ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.reject_retained_evidence_change();
        """)
    for table in ("scientific_manifest_chunks", "scientific_manifest_sources"):
        op.execute(f"""
          CREATE TRIGGER retained_atomic_attachment BEFORE INSERT ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.guard_retained_graph_attachment();
        """)
    for table in (
        "scientific_input_manifests",
        "scientific_manifest_chunks",
        "scientific_manifest_sources",
    ):
        op.execute(f"""
          CREATE CONSTRAINT TRIGGER retained_graph_complete AFTER INSERT ON public.{table}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.check_retained_manifest_graph();
        """)
    op.execute("""
        CREATE FUNCTION public.guard_scientific_budget() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_OP = 'DELETE' OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id THEN
            RAISE EXCEPTION 'retained workspace budget identity cannot be removed' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER scientific_budget_guard BEFORE UPDATE OR DELETE ON public.scientific_storage_budgets
          FOR EACH ROW EXECUTE FUNCTION public.guard_scientific_budget();
        CREATE FUNCTION public.check_scientific_budget() RETURNS trigger
        LANGUAGE plpgsql AS $$ DECLARE owner uuid; budget record; BEGIN
          owner := NEW.workspace_id;
          SELECT * INTO STRICT budget FROM public.scientific_storage_budgets WHERE workspace_id = owner;
          IF budget.reserved_bytes <> (SELECT COALESCE(sum(remaining_bytes), 0)
                FROM public.scientific_storage_reservations WHERE workspace_id = owner AND purpose = 'scalar')
             OR budget.accounted_bytes <> (SELECT COALESCE(sum(byte_length), 0)
                FROM public.scientific_blobs WHERE workspace_id = owner) THEN
            RAISE EXCEPTION 'retained workspace accounting differs' USING ERRCODE = '23514';
          END IF;
          RETURN NULL;
        END $$;
        CREATE FUNCTION public.guard_scientific_blob_reservation() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM public.scientific_storage_reservations
            WHERE id = NEW.creating_reservation_id AND workspace_id = NEW.workspace_id
              AND purpose = 'scalar' AND state = 'active') THEN
            RAISE EXCEPTION 'scientific blob requires active scalar admission' USING ERRCODE = '23514';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER scientific_blob_admission BEFORE INSERT ON public.scientific_blobs
          FOR EACH ROW EXECUTE FUNCTION public.guard_scientific_blob_reservation();
        CREATE CONSTRAINT TRIGGER scientific_budget_accounting AFTER INSERT OR UPDATE ON public.scientific_storage_budgets
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.check_scientific_budget();
        CREATE CONSTRAINT TRIGGER scientific_blob_accounting AFTER INSERT ON public.scientific_blobs
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.check_scientific_budget();
        CREATE CONSTRAINT TRIGGER scientific_reservation_budget AFTER INSERT OR UPDATE ON public.scientific_storage_reservations
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.purpose = 'scalar')
          EXECUTE FUNCTION public.check_scientific_budget();
        CREATE FUNCTION public.guard_scientific_history_truncate() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF EXISTS (SELECT 1 FROM public.analysis_runs WHERE input_manifest_id IS NOT NULL) THEN
            RAISE EXCEPTION 'retained scientific history cannot be truncated' USING ERRCODE = '23514';
          END IF;
          RETURN NULL;
        END $$;
        CREATE TRIGGER retained_execution_truncate BEFORE TRUNCATE ON public.analysis_runs
          FOR EACH STATEMENT EXECUTE FUNCTION public.guard_scientific_history_truncate();
        CREATE TRIGGER retained_result_truncate BEFORE TRUNCATE ON public.analysis_results
          FOR EACH STATEMENT EXECUTE FUNCTION public.guard_scientific_history_truncate();
    """)
    for table in (
        "retained_storage_capacity",
        "scientific_storage_budgets",
        "scientific_storage_reservations",
        "scientific_blobs",
        "scientific_input_manifests",
        "scientific_manifest_chunks",
        "scientific_manifest_sources",
    ):
        op.execute(f"""
          CREATE TRIGGER retained_no_truncate BEFORE TRUNCATE ON public.{table}
            FOR EACH STATEMENT EXECUTE FUNCTION public.reject_retained_evidence_change();
        """)
