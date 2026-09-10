"""Add the immutable artifact graph, its input manifests and its materialization control.

Revision ID: artifact_graph_20260906_01
Revises: job_failure_detail_20260906_01
Create Date: 2026-09-06

Seven additive tables plus two new audit target types. Nothing existing is altered,
no row is seeded, and no observation, scalar or retained-storage table is touched.
Versions, input manifests, dependency edges and materializations are immutable after
insertion; an artifact identity is archived rather than deleted. The head pointers are
deferrable so one transaction can create an artifact, its first version and that
version's materialization before the pointers resolve.

The artifact dependency edges pin domain rows relationally (``ondelete RESTRICT``) and
introduce no storage key of their own, so ``retained_storage``'s path pin and removal
guards keep covering every retained storage key without change.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "artifact_graph_20260906_01"
down_revision = "job_failure_detail_20260906_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_DIGEST = "~ '^[0-9a-f]{64}$'"

PREVIOUS_TARGET_TYPES = (
    "access_request",
    "assay_result",
    "curation_action",
    "data_source",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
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
TARGET_TYPES = tuple(
    sorted(PREVIOUS_TARGET_TYPES + ("artifact", "artifact_request"))
)

KINDS = "('timeseries:v1','response_table:v1','kpi:v1','markdown:v1')"
MANIFEST_KINDS = "('series_selection:v1','prepared_study:v1','citations:v1')"
EDGE_KINDS = (
    "('run','acquisition','data_source','experiment','response_result','materialization')"
)
PAYLOAD_BYTES = 5 * 1024 * 1024
# ``payload_bytes`` is the canonical encoding preparation measured and refuses above.
# PostgreSQL renders jsonb back with a space after every ``:`` and ``,``, which is fewer
# than one extra byte per canonical byte, so twice the canonical ceiling is a backstop a
# payload preparation accepted can never reach and the 413 stays the binding refusal.
PAYLOAD_TEXT_BYTES = 2 * PAYLOAD_BYTES
SPEC_BYTES = 256 * 1024

_AUTHORITY_CHECK = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL) OR "
    # An agent acting under a human's delegation attributes the work to that human
    # and carries the delegation's own expiry, with no session and no api key.
    "(credential_kind = 'delegated' AND principal_type = 'user' AND session_id IS NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL)"
)

# Each edge kind names exactly the identity columns it is defined by; every other
# identity column is required to stay null, so one composite foreign key per kind is the
# only chain that can be satisfied and a dependency read can never return an identity
# this edge's kind does not pin.
_EDGE_IDENTITY_COLUMNS = (
    "run_id",
    "acquisition_id",
    "data_source_id",
    "source_sha256",
    "experiment_id",
    "response_id",
    "spec_version_id",
    "analysis_run_id",
    "analysis_result_id",
    "scientific_input_manifest_id",
    "materialization_id",
    "data_revision",
    "context_revision",
    "catalogue_epoch",
    "digest",
)
# kind -> (columns it must carry, columns it may carry)
_EDGE_KIND_COLUMNS = {
    "run": (("run_id", "data_revision"), ("catalogue_epoch",)),
    "acquisition": (("run_id", "acquisition_id"), ()),
    "data_source": (("data_source_id", "source_sha256"), ()),
    "experiment": (("experiment_id", "context_revision"), ("catalogue_epoch",)),
    "response_result": (
        (
            "experiment_id",
            "response_id",
            "spec_version_id",
            "analysis_run_id",
            "analysis_result_id",
            "scientific_input_manifest_id",
            "run_id",
            "data_revision",
        ),
        ("catalogue_epoch",),
    ),
    "materialization": (("materialization_id", "digest"), ()),
}


def _edge_shape() -> str:
    branches = []
    for kind, (required, permitted) in _EDGE_KIND_COLUMNS.items():
        terms = [f"edge_kind = '{kind}'"]
        terms.extend(f"{column} IS NOT NULL" for column in required)
        terms.extend(
            f"{column} IS NULL"
            for column in _EDGE_IDENTITY_COLUMNS
            if column not in required and column not in permitted
        )
        branches.append("(" + " AND ".join(terms) + ")")
    return " OR ".join(branches)


_EDGE_SHAPE = _edge_shape()

_REQUEST_OUTCOME = (
    "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
    "AND (state = 'succeeded') = (materialization_id IS NOT NULL) "
    "AND (state = 'failed') = (failure_code IS NOT NULL) "
    "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL) "
    "AND (state <> 'running' OR attempt_count > 0)"
)

_ATTEMPT_PROCESS = (
    "(child_pid IS NULL) = (child_start_ticks IS NULL) "
    "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
    "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0 "
    "AND (backend_pid IS NULL) = (backend_start IS NULL) "
    "AND (backend_pid IS NULL) = (backend_application_name IS NULL)"
)
_ATTEMPT_TERMINAL = (
    "(finished_at IS NULL) = (terminal_reason IS NULL) "
    "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL) "
    "AND (released_at IS NULL OR (finished_at IS NOT NULL "
    "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL))"
)


def _immutable_row_guard(table: str, function: str, message: str) -> str:
    return f"""
CREATE FUNCTION public.{function}() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '{message}' USING ERRCODE = '23514';
END $$;
CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE
ON {table} FOR EACH ROW EXECUTE FUNCTION {function}();
CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE
ON {table} FOR EACH STATEMENT EXECUTE FUNCTION {function}();
"""


_ARTIFACT_GUARD = """
CREATE FUNCTION public.fermplot_guard_artifact() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'artifact % is archived, never deleted', OLD.id USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.id, NEW.workspace_id, NEW.kind, NEW.principal_id, NEW.principal_type,
           NEW.actor_name, NEW.credential_kind, NEW.session_id, NEW.credential_expires_at,
           NEW.api_key_fingerprint, NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.kind, OLD.principal_id, OLD.principal_type,
           OLD.actor_name, OLD.credential_kind, OLD.session_id, OLD.credential_expires_at,
           OLD.api_key_fingerprint, OLD.created_at) THEN
        RAISE EXCEPTION 'artifact identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.version_count < OLD.version_count OR NEW.record_revision <= OLD.record_revision THEN
        RAISE EXCEPTION 'artifact % revision must advance', OLD.id USING ERRCODE = '23514';
    END IF;
    IF OLD.state = 'archived' AND ROW(NEW.state, NEW.archived_at, NEW.head_version_id,
                                      NEW.head_materialization_id, NEW.title, NEW.version_count)
       IS DISTINCT FROM ROW(OLD.state, OLD.archived_at, OLD.head_version_id,
                            OLD.head_materialization_id, OLD.title, OLD.version_count) THEN
        RAISE EXCEPTION 'artifact % is archived', OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_artifacts_guard BEFORE UPDATE OR DELETE
ON artifacts FOR EACH ROW EXECUTE FUNCTION fermplot_guard_artifact();
"""

_REQUEST_GUARD = """
CREATE FUNCTION public.fermplot_guard_artifact_request() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'materialization request % is durable', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.id, NEW.workspace_id, NEW.artifact_id, NEW.target_version_id, NEW.kind,
           NEW.request_digest, NEW.intent, NEW.expected_head_materialization_id,
           NEW.receipt_id, NEW.principal_id, NEW.principal_type, NEW.actor_name,
           NEW.credential_kind, NEW.session_id, NEW.credential_expires_at,
           NEW.api_key_fingerprint, NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.artifact_id, OLD.target_version_id, OLD.kind,
           OLD.request_digest, OLD.intent, OLD.expected_head_materialization_id,
           OLD.receipt_id, OLD.principal_id, OLD.principal_type, OLD.actor_name,
           OLD.credential_kind, OLD.session_id, OLD.credential_expires_at,
           OLD.api_key_fingerprint, OLD.created_at) THEN
        RAISE EXCEPTION 'materialization request identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.finished_at IS NOT NULL THEN
        RAISE EXCEPTION 'materialization request % is terminal', OLD.id USING ERRCODE = '23514';
    END IF;
    IF NEW.control_revision <= OLD.control_revision
       OR NEW.attempt_count < OLD.attempt_count THEN
        RAISE EXCEPTION 'materialization request % counters must advance', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF OLD.cancel_requested_at IS NOT NULL
       AND NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at THEN
        RAISE EXCEPTION 'materialization request % cancellation is recorded once', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_artifact_materialization_requests_guard BEFORE UPDATE OR DELETE
ON artifact_materialization_requests
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_artifact_request();
"""

_ATTEMPT_GUARD = """
CREATE FUNCTION public.fermplot_guard_artifact_attempt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'materialization attempt % is durable', OLD.id USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.id, NEW.workspace_id, NEW.request_id, NEW.attempt_number, NEW.token,
           NEW.admission_id, NEW.service_instance_id, NEW.host_boot_id,
           NEW.pid_namespace_inode,
           NEW.supervisor_pid, NEW.supervisor_start_ticks, NEW.claimed_at,
           NEW.sql_deadline_at, NEW.wall_deadline_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.workspace_id, OLD.request_id, OLD.attempt_number, OLD.token,
           OLD.admission_id, OLD.service_instance_id, OLD.host_boot_id,
           OLD.pid_namespace_inode,
           OLD.supervisor_pid, OLD.supervisor_start_ticks, OLD.claimed_at,
           OLD.sql_deadline_at, OLD.wall_deadline_at) THEN
        RAISE EXCEPTION 'materialization attempt identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.child_pid IS NOT NULL
       AND ROW(NEW.child_pid, NEW.child_start_ticks)
           IS DISTINCT FROM ROW(OLD.child_pid, OLD.child_start_ticks) THEN
        RAISE EXCEPTION 'materialization attempt % child identity is fixed', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF OLD.released_at IS NOT NULL THEN
        RAISE EXCEPTION 'materialization attempt % is released', OLD.id USING ERRCODE = '23514';
    END IF;
    IF OLD.finished_at IS NOT NULL
       AND ROW(NEW.finished_at, NEW.terminal_reason) IS DISTINCT FROM
           ROW(OLD.finished_at, OLD.terminal_reason) THEN
        RAISE EXCEPTION 'materialization attempt % is finished', OLD.id USING ERRCODE = '23514';
    END IF;
    IF OLD.exit_confirmed_at IS NOT NULL
       AND NEW.exit_confirmed_at IS DISTINCT FROM OLD.exit_confirmed_at THEN
        RAISE EXCEPTION 'materialization attempt % exit proof is recorded once', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_artifact_materialization_attempts_guard BEFORE UPDATE OR DELETE
ON artifact_materialization_attempts
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_artifact_attempt();
"""


_DEPENDENCY_INSERT_GUARD = """
CREATE FUNCTION public.fermplot_guard_artifact_dependency_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE declared integer;
BEGIN
    SELECT edge_count INTO STRICT declared FROM public.artifact_input_manifests
        WHERE id = NEW.manifest_id;
    IF NEW.ordinal >= declared THEN
        RAISE EXCEPTION 'artifact manifest % is complete at % edges', NEW.manifest_id, declared
            USING ERRCODE = '23514';
    END IF;
    IF NEW.edge_kind = 'response_result' AND NOT EXISTS (
        SELECT 1 FROM public.analysis_runs a
        JOIN public.experiment_response_spec_versions v ON v.id = NEW.spec_version_id
        JOIN public.scientific_input_manifests m ON m.id = NEW.scientific_input_manifest_id
        WHERE a.id = NEW.analysis_run_id
          AND a.parameters IS NOT DISTINCT FROM v.spec
          AND m.run_id = NEW.run_id AND m.workspace_id = NEW.workspace_id
    ) THEN
        RAISE EXCEPTION 'artifact response edge does not match its execution specification'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER trg_artifact_dependencies_insert AFTER INSERT
ON artifact_dependencies DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION fermplot_guard_artifact_dependency_insert();
"""

_PINNED_SOURCE_GUARD = """
CREATE FUNCTION public.fermplot_guard_artifact_pinned_source() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'data_sources' THEN
        IF ROW(NEW.checksum, NEW.uploaded_file_id)
           IS DISTINCT FROM ROW(OLD.checksum, OLD.uploaded_file_id)
           AND EXISTS (SELECT 1 FROM public.artifact_dependencies
                       WHERE data_source_id = OLD.id) THEN
            RAISE EXCEPTION 'source % is pinned by saved artifact evidence', OLD.id
                USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.file_path IS DISTINCT FROM OLD.file_path
        AND EXISTS (SELECT 1 FROM public.artifact_dependencies d
                    JOIN public.data_sources s ON s.id = d.data_source_id
                    WHERE s.uploaded_file_id = OLD.id) THEN
        RAISE EXCEPTION 'upload % is pinned by saved artifact evidence', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER trg_artifact_pinned_source_guard BEFORE UPDATE ON data_sources
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_artifact_pinned_source();
CREATE TRIGGER trg_artifact_pinned_upload_guard BEFORE UPDATE ON uploaded_files
FOR EACH ROW EXECUTE FUNCTION fermplot_guard_artifact_pinned_source();
"""


def _replace_audit_target_types(values: tuple[str, ...]) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def _authority_columns() -> list[sa.Column]:
    return [
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
    ]


def _create_artifacts() -> None:
    op.create_table(
        "artifacts",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("state", sa.String(10), nullable=False, server_default=sa.text("'active'")),
        sa.Column("record_revision", sa.BigInteger, nullable=False, server_default=sa.text("1")),
        sa.Column("version_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("head_version_id", _UUID, nullable=True),
        sa.Column("head_materialization_id", _UUID, nullable=True),
        *_authority_columns(),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("archived_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_artifacts_id_workspace"),
        sa.UniqueConstraint("id", "workspace_id", "kind", name="uq_artifacts_id_workspace_kind"),
        sa.CheckConstraint(f"kind IN {KINDS}", name="chk_artifacts_kind"),
        sa.CheckConstraint(
            "state IN ('active','archived') AND (state = 'archived') = (archived_at IS NOT NULL)",
            name="chk_artifacts_state",
        ),
        sa.CheckConstraint(
            "record_revision > 0 AND version_count >= 0 "
            "AND (head_version_id IS NULL) = (version_count = 0) "
            "AND (head_materialization_id IS NULL OR head_version_id IS NOT NULL)",
            name="chk_artifacts_counters",
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 200", name="chk_artifacts_title"),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifacts_principal"
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_artifacts_authority"),
    )
    op.create_index(
        "idx_artifacts_workspace_active",
        "artifacts",
        ["workspace_id", "created_at", "id"],
        postgresql_where=sa.text("state = 'active'"),
    )
    op.execute(_ARTIFACT_GUARD)


def _create_versions() -> None:
    op.create_table(
        "artifact_versions",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("artifact_id", _UUID, nullable=False),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("version_number", sa.Integer, nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("spec_schema_version", sa.SmallInteger, nullable=False),
        sa.Column("spec", JSONB, nullable=False),
        sa.Column("definition_hash", sa.String(64), nullable=False),
        *_authority_columns(),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint(
            "id", "artifact_id", "workspace_id", name="uq_artifact_versions_id_parent"
        ),
        sa.UniqueConstraint("id", "workspace_id", name="uq_artifact_versions_id_workspace"),
        sa.UniqueConstraint(
            "artifact_id", "version_number", name="uq_artifact_versions_number"
        ),
        sa.CheckConstraint(
            "version_number > 0 AND spec_schema_version = 1 "
            f"AND definition_hash {_DIGEST} AND length(title) BETWEEN 1 AND 200",
            name="chk_artifact_versions_identity",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(spec) = 'object' "
            f"AND octet_length(spec::text) <= {SPEC_BYTES}",
            name="chk_artifact_versions_spec",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifact_versions_principal"
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_artifact_versions_authority"),
        sa.ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="artifact_versions_artifact_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.execute(
        _immutable_row_guard(
            "artifact_versions",
            "fermplot_guard_artifact_version",
            "artifact versions are immutable",
        )
    )


def _create_input_manifests() -> None:
    op.create_table(
        "artifact_input_manifests",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("manifest_kind", sa.String(32), nullable=False),
        sa.Column("schema_version", sa.SmallInteger, nullable=False),
        sa.Column("root_sha256", sa.String(64), nullable=False),
        sa.Column("selection", JSONB, nullable=False),
        sa.Column("catalog_fingerprint", sa.String(64), nullable=True),
        sa.Column("catalogue_epoch", sa.BigInteger, nullable=True),
        sa.Column("edge_count", sa.Integer, nullable=False),
        sa.Column("discovered_series_count", sa.Integer, nullable=True),
        sa.Column("original_point_count", sa.BigInteger, nullable=True),
        sa.Column("retained_point_count", sa.BigInteger, nullable=True),
        sa.Column("reduction_algorithm", sa.String(16), nullable=True),
        sa.Column("reduction_version", sa.SmallInteger, nullable=True),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint(
            "id", "workspace_id", name="uq_artifact_input_manifests_id_workspace"
        ),
        sa.CheckConstraint(
            f"manifest_kind IN {MANIFEST_KINDS} AND schema_version = 1 "
            f"AND root_sha256 {_DIGEST}",
            name="chk_artifact_input_manifests_identity",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(selection) = 'object' "
            f"AND octet_length(selection::text) <= {SPEC_BYTES}",
            name="chk_artifact_input_manifests_selection",
        ),
        sa.CheckConstraint(
            "edge_count BETWEEN 0 AND 4096 "
            "AND (discovered_series_count IS NULL OR discovered_series_count >= 0) "
            "AND (original_point_count IS NULL OR original_point_count >= 0) "
            "AND (retained_point_count IS NULL OR retained_point_count >= 0) "
            "AND (retained_point_count IS NULL OR original_point_count IS NULL "
            "OR retained_point_count <= original_point_count) "
            "AND (reduction_algorithm IS NULL) = (reduction_version IS NULL) "
            "AND (catalog_fingerprint IS NULL OR catalogue_epoch IS NOT NULL) "
            "AND (catalogue_epoch IS NULL OR catalogue_epoch >= 0)",
            name="chk_artifact_input_manifests_counters",
        ),
    )
    op.execute(
        _immutable_row_guard(
            "artifact_input_manifests",
            "fermplot_guard_artifact_input_manifest",
            "artifact input manifests are immutable",
        )
    )


def _create_materializations() -> None:
    op.create_table(
        "artifact_materializations",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("artifact_id", _UUID, nullable=False),
        sa.Column("version_id", _UUID, nullable=False),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("input_manifest_id", _UUID, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("payload_bytes", sa.Integer, nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("presentation_hash", sa.String(64), nullable=False),
        sa.Column("input_vector_hash", sa.String(64), nullable=False),
        sa.Column("dedup_key", sa.String(64), nullable=False),
        sa.Column("warnings", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("renderer_profile", sa.String(32), nullable=False),
        sa.Column("renderer_build", sa.String(64), nullable=False),
        sa.Column("captured_at", _TIME, nullable=False),
        sa.Column(
            "publishing_transaction_id",
            sa.BigInteger,
            nullable=False,
            server_default=sa.text("txid_current()"),
        ),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint(
            "id", "version_id", "artifact_id", "workspace_id", name="uq_artifact_mat_id_parent"
        ),
        sa.UniqueConstraint("id", "workspace_id", name="uq_artifact_mat_id_workspace"),
        sa.UniqueConstraint("version_id", "dedup_key", name="uq_artifact_mat_dedup"),
        sa.CheckConstraint(
            f"payload_hash {_DIGEST} AND presentation_hash {_DIGEST} "
            f"AND input_vector_hash {_DIGEST} AND dedup_key {_DIGEST}",
            name="chk_artifact_mat_digests",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object' "
            f"AND payload_bytes BETWEEN 1 AND {PAYLOAD_BYTES} "
            f"AND octet_length(payload::text) <= {PAYLOAD_TEXT_BYTES}",
            name="chk_artifact_mat_payload",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(warnings) = 'array' AND octet_length(warnings::text) <= 65536",
            name="chk_artifact_mat_warnings",
        ),
        sa.ForeignKeyConstraint(
            ["version_id", "artifact_id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifact_materializations_version_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="artifact_materializations_manifest_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "idx_artifact_mat_version",
        "artifact_materializations",
        ["version_id", "created_at", "id"],
    )
    op.execute(
        _immutable_row_guard(
            "artifact_materializations",
            "fermplot_guard_artifact_materialization",
            "artifact materializations are immutable",
        )
    )


def _create_dependencies() -> None:
    op.create_table(
        "artifact_dependencies",
        sa.Column("manifest_id", _UUID, primary_key=True),
        sa.Column("ordinal", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("edge_kind", sa.String(20), nullable=False),
        sa.Column("run_id", _UUID, nullable=True),
        sa.Column("acquisition_id", _UUID, nullable=True),
        sa.Column("data_source_id", _UUID, nullable=True),
        sa.Column("source_sha256", sa.String(64), nullable=True),
        sa.Column("experiment_id", _UUID, nullable=True),
        sa.Column("response_id", _UUID, nullable=True),
        sa.Column("spec_version_id", _UUID, nullable=True),
        sa.Column("analysis_run_id", _UUID, nullable=True),
        sa.Column("analysis_result_id", _UUID, nullable=True),
        sa.Column("scientific_input_manifest_id", _UUID, nullable=True),
        sa.Column("materialization_id", _UUID, nullable=True),
        sa.Column("data_revision", sa.BigInteger, nullable=True),
        sa.Column("context_revision", sa.BigInteger, nullable=True),
        sa.Column("catalogue_epoch", sa.BigInteger, nullable=True),
        sa.Column("digest", sa.String(64), nullable=True),
        sa.CheckConstraint(f"edge_kind IN {EDGE_KINDS}", name="chk_artifact_dep_kind"),
        sa.CheckConstraint("ordinal BETWEEN 0 AND 4095", name="chk_artifact_dep_ordinal"),
        sa.CheckConstraint(_EDGE_SHAPE, name="chk_artifact_dep_shape"),
        sa.CheckConstraint(
            f"(source_sha256 IS NULL OR source_sha256 {_DIGEST}) "
            f"AND (digest IS NULL OR digest {_DIGEST}) "
            "AND (data_revision IS NULL OR data_revision >= 0) "
            "AND (context_revision IS NULL OR context_revision >= 0) "
            "AND (catalogue_epoch IS NULL OR catalogue_epoch >= 0)",
            name="chk_artifact_dep_evidence",
        ),
        sa.ForeignKeyConstraint(
            ["manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="artifact_dependencies_manifest_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="artifact_dependencies_run_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="artifact_dependencies_acquisition_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="artifact_dependencies_data_source_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="artifact_dependencies_experiment_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="artifact_dependencies_spec_version_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.run_id", "analysis_runs.workspace_id"],
            name="artifact_dependencies_analysis_run_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="artifact_dependencies_analysis_result_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id", "scientific_input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="artifact_dependencies_scalar_manifest_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["materialization_id", "workspace_id"],
            ["artifact_materializations.id", "artifact_materializations.workspace_id"],
            name="artifact_dependencies_materialization_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_artifact_dependencies_identity ON artifact_dependencies "
        "(manifest_id, edge_kind, run_id, acquisition_id, data_source_id, experiment_id, "
        "response_id, analysis_result_id, materialization_id) NULLS NOT DISTINCT"
    )
    op.create_index(
        "idx_artifact_dependencies_data_source",
        "artifact_dependencies",
        ["data_source_id"],
        postgresql_where=sa.text("data_source_id IS NOT NULL"),
    )
    op.execute(
        _immutable_row_guard(
            "artifact_dependencies",
            "fermplot_guard_artifact_dependency",
            "artifact dependency edges are immutable",
        )
    )
    # A published manifest declares its edge count once and can never gain another edge:
    # every ordinal below that count is already taken by the edges the manifest was
    # written with, and every ordinal at or above it is refused here. The check is
    # deferred so the composite foreign keys still answer a malformed edge first.
    op.execute(_DEPENDENCY_INSERT_GUARD)
    op.execute(_PINNED_SOURCE_GUARD)


def _attach_head_pointers() -> None:
    op.execute(
        "ALTER TABLE artifacts ADD CONSTRAINT artifacts_head_version_fkey "
        "FOREIGN KEY (head_version_id, id, workspace_id) REFERENCES artifact_versions "
        "(id, artifact_id, workspace_id) ON DELETE RESTRICT "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute(
        "ALTER TABLE artifacts ADD CONSTRAINT artifacts_head_materialization_fkey "
        "FOREIGN KEY (head_materialization_id, head_version_id, id, workspace_id) "
        "REFERENCES artifact_materializations (id, version_id, artifact_id, workspace_id) "
        "ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED"
    )


def _create_control() -> None:
    op.create_table(
        "artifact_materialization_requests",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("artifact_id", _UUID, nullable=False),
        sa.Column("target_version_id", _UUID, nullable=False),
        sa.Column("expected_head_materialization_id", _UUID, nullable=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("request_digest", sa.String(64), nullable=False),
        sa.Column("intent", JSONB, nullable=False),
        sa.Column("receipt_id", _UUID, nullable=False),
        *_authority_columns(),
        sa.Column("state", sa.String(12), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("failure_code", sa.String(48), nullable=True),
        sa.Column("attempt_count", sa.SmallInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("materialization_id", _UUID, nullable=True),
        sa.Column("control_revision", sa.BigInteger, nullable=False, server_default=sa.text("1")),
        sa.Column("cancel_requested_at", _TIME, nullable=True),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_artifact_requests_id_workspace"),
        sa.CheckConstraint(
            "state IN ('queued','running','succeeded','failed','cancelled')",
            name="chk_artifact_requests_state",
        ),
        sa.CheckConstraint(_REQUEST_OUTCOME, name="chk_artifact_requests_outcome"),
        sa.CheckConstraint(
            f"kind IN {KINDS} AND request_digest {_DIGEST} "
            "AND attempt_count BETWEEN 0 AND 3 AND control_revision > 0",
            name="chk_artifact_requests_identity",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(intent) = 'object' "
            f"AND octet_length(intent::text) <= {SPEC_BYTES}",
            name="chk_artifact_requests_intent",
        ),
        sa.CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifact_requests_principal"
        ),
        sa.CheckConstraint(_AUTHORITY_CHECK, name="chk_artifact_requests_authority"),
        sa.ForeignKeyConstraint(
            ["target_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifact_requests_version_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["materialization_id", "target_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="artifact_requests_materialization_fkey",
            ondelete="RESTRICT",
        ),
        # Deferred: the receipt is written by the command machinery after the handler
        # that inserts this request returns, inside the same transaction.
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="artifact_requests_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_artifact_requests_queued",
        "artifact_materialization_requests",
        ["created_at"],
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "uq_artifact_requests_live_version",
        "artifact_materialization_requests",
        ["target_version_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued','running')"),
    )
    op.execute(_REQUEST_GUARD)

    op.create_table(
        "artifact_materialization_attempts",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("request_id", _UUID, nullable=False),
        sa.Column("admission_id", _UUID, nullable=False),
        sa.Column("attempt_number", sa.SmallInteger, nullable=False),
        sa.Column("token", _UUID, nullable=False),
        sa.Column("service_instance_id", _UUID, nullable=False),
        sa.Column("host_boot_id", _UUID, nullable=False),
        sa.Column("pid_namespace_inode", sa.BigInteger, nullable=False),
        sa.Column("supervisor_pid", sa.Integer, nullable=False),
        sa.Column("supervisor_start_ticks", sa.BigInteger, nullable=False),
        sa.Column("child_pid", sa.Integer, nullable=True),
        sa.Column("child_start_ticks", sa.BigInteger, nullable=True),
        sa.Column("claimed_at", _TIME, nullable=False),
        sa.Column("sql_deadline_at", _TIME, nullable=False),
        sa.Column("wall_deadline_at", _TIME, nullable=False),
        sa.Column("lease_expires_at", _TIME, nullable=False),
        sa.Column("heartbeat_at", _TIME, nullable=False),
        sa.Column("cancel_requested_at", _TIME, nullable=True),
        sa.Column("backend_pid", sa.Integer, nullable=True),
        sa.Column("backend_start", _TIME, nullable=True),
        sa.Column("backend_application_name", sa.String(64), nullable=True),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.Column("terminal_reason", sa.String(40), nullable=True),
        sa.Column("exit_confirmed_at", _TIME, nullable=True),
        sa.Column("released_at", _TIME, nullable=True),
        sa.UniqueConstraint("token", name="uq_artifact_attempts_token"),
        sa.UniqueConstraint("admission_id", name="uq_artifact_attempts_admission"),
        sa.UniqueConstraint(
            "request_id", "attempt_number", name="uq_artifact_attempts_number"
        ),
        sa.CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_artifact_attempts_number"
        ),
        sa.CheckConstraint(
            "claimed_at < sql_deadline_at AND sql_deadline_at <= wall_deadline_at "
            "AND lease_expires_at > claimed_at AND heartbeat_at >= claimed_at",
            name="chk_artifact_attempts_deadlines",
        ),
        sa.CheckConstraint(_ATTEMPT_PROCESS, name="chk_artifact_attempts_process"),
        sa.CheckConstraint(_ATTEMPT_TERMINAL, name="chk_artifact_attempts_terminal"),
        sa.ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            [
                "artifact_materialization_requests.id",
                "artifact_materialization_requests.workspace_id",
            ],
            name="artifact_attempts_request_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["admission_id"],
            ["scientific_preparation_admissions.id"],
            name="artifact_attempts_admission_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "idx_artifact_attempts_occupancy",
        "artifact_materialization_attempts",
        ["workspace_id"],
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.execute(_ATTEMPT_GUARD)


def upgrade() -> None:
    """Create the artifact graph and admit its two audit target types."""
    _replace_audit_target_types(TARGET_TYPES)
    _create_artifacts()
    _create_versions()
    _create_input_manifests()
    _create_materializations()
    _create_dependencies()
    _attach_head_pointers()
    _create_control()


def downgrade() -> None:
    """Refuse upfront while artifact history exists, then drop the graph.

    Dropping the tables would discard every saved definition and every payload a report
    cites, and the audit target types cannot be narrowed while an ``artifact`` audit row
    names one. Both are refused before a single object is dropped rather than discovered
    part way through.
    """
    retained = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM artifacts)"
                " + (SELECT count(*) FROM audit_logs"
                "    WHERE target_type IN ('artifact', 'artifact_request'))"
            )
        )
        .scalar_one()
    )
    if retained:
        raise RuntimeError(
            "Saved artifacts and their audit history are retained;"
            " restore a verified backup instead of downgrading"
        )
    op.execute("DROP TRIGGER trg_artifact_pinned_upload_guard ON uploaded_files")
    op.execute("DROP TRIGGER trg_artifact_pinned_source_guard ON data_sources")
    op.execute("DROP FUNCTION public.fermplot_guard_artifact_pinned_source()")
    op.execute("DROP TRIGGER trg_artifact_dependencies_insert ON artifact_dependencies")
    op.execute("DROP FUNCTION public.fermplot_guard_artifact_dependency_insert()")
    for table in (
        "artifact_dependencies",
        "artifact_materializations",
        "artifact_input_manifests",
        "artifact_versions",
    ):
        op.execute(f"DROP TRIGGER trg_{table}_no_truncate ON {table}")
    for trigger, table, function in (
        (
            "trg_artifact_materialization_attempts_guard",
            "artifact_materialization_attempts",
            "fermplot_guard_artifact_attempt",
        ),
        (
            "trg_artifact_materialization_requests_guard",
            "artifact_materialization_requests",
            "fermplot_guard_artifact_request",
        ),
        (
            "trg_artifact_dependencies_immutable",
            "artifact_dependencies",
            "fermplot_guard_artifact_dependency",
        ),
        (
            "trg_artifact_materializations_immutable",
            "artifact_materializations",
            "fermplot_guard_artifact_materialization",
        ),
        (
            "trg_artifact_input_manifests_immutable",
            "artifact_input_manifests",
            "fermplot_guard_artifact_input_manifest",
        ),
        (
            "trg_artifact_versions_immutable",
            "artifact_versions",
            "fermplot_guard_artifact_version",
        ),
        ("trg_artifacts_guard", "artifacts", "fermplot_guard_artifact"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
        op.execute(f"DROP FUNCTION public.{function}()")
    op.drop_table("artifact_materialization_attempts")
    op.drop_table("artifact_materialization_requests")
    op.drop_table("artifact_dependencies")
    op.execute("ALTER TABLE artifacts DROP CONSTRAINT artifacts_head_materialization_fkey")
    op.execute("ALTER TABLE artifacts DROP CONSTRAINT artifacts_head_version_fkey")
    op.drop_table("artifact_materializations")
    op.drop_table("artifact_input_manifests")
    op.drop_table("artifact_versions")
    op.drop_table("artifacts")
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES)
