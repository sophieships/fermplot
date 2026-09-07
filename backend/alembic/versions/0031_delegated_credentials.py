"""Add hash-only delegated credentials, their scope rows, fixed-run grants and last use.

Revision ID: delegated_tokens_20260906_01
Revises: boards_20260906_01
Create Date: 2026-09-06

Four additive tables plus the new ``delegated_credential`` audit target type. Nothing
existing is altered and no row is seeded; the only touched pre-existing object is the
``audit_logs`` target-type check, replaced the way 0016/0023/0024 replace it.

No column holds a secret. ``secret_hash`` is the SHA-256 digest presented credentials are
looked up by and ``fingerprint`` is a non-invertible digest of that digest, safe to show
and to name a credential in queued work. A fixed-run grant carries its runs through
composite foreign keys, so the shared workspace is a database fact rather than an
application check, and the grant can never widen to a run in another workspace. Last use
lives in its own table because a request holds ``FOR SHARE`` on its credential row while
it resolves, and writing to that row would need the same row's exclusive lock.

An issued credential is sealed by triggers, not by application discipline. The only update
the row accepts is the single transition from live to revoked: a no-op update is refused
too, because PostgreSQL stamps the current transaction on the rewritten tuple and a grant
row is admitted only while its parent carries this transaction's ``xmin`` and is still
live. After issue, a grant can be revoked but never widened, renamed or extended, and a
revoked row takes no further write at all.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "delegated_tokens_20260906_01"
down_revision = "boards_20260906_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)

PREVIOUS_TARGET_TYPES = (
    "access_request",
    "artifact",
    "artifact_request",
    "assay_result",
    "board",
    "curation_action",
    "data_source",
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
TARGET_TYPES = tuple(sorted(PREVIOUS_TARGET_TYPES + ("delegated_credential",)))

SCOPES = (
    "data:read",
    "experiments:read",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
    "reports:read",
)


def _replace_audit_target_types(values: tuple[str, ...], *, validate: bool = True) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
        f"{'' if validate else ' NOT VALID'}"
    )


def _vocabulary(column: str, values: tuple[str, ...]) -> str:
    return "%s IN (%s)" % (column, ", ".join(f"'{value}'" for value in values))


def _create_credentials() -> None:
    op.create_table(
        "delegated_credentials",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            _UUID,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("fingerprint", sa.String(16), nullable=False),
        sa.Column("role_ceiling", sa.String(50), nullable=False),
        sa.Column("resource_mode", sa.String(16), nullable=False),
        sa.Column("issued_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("expires_at", _TIME, nullable=False),
        sa.Column("revoked_at", _TIME, nullable=True),
        sa.Column("revoked_reason", sa.String(40), nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_delegated_credentials_id_workspace"),
        sa.CheckConstraint(
            _vocabulary("resource_mode", ("workspace", "runs")),
            name="chk_delegated_credentials_resource_mode",
        ),
        sa.CheckConstraint(
            _vocabulary("role_ceiling", ("viewer", "technician", "scientist")),
            name="chk_delegated_credentials_role_ceiling",
        ),
        sa.CheckConstraint(
            "secret_hash ~ '^[0-9a-f]{64}$'", name="chk_delegated_credentials_secret_hash"
        ),
        sa.CheckConstraint(
            "fingerprint = left(encode(sha256(decode(secret_hash, 'escape')), 'hex'), 16)",
            name="chk_delegated_credentials_fingerprint",
        ),
        sa.CheckConstraint(
            "expires_at > issued_at", name="chk_delegated_credentials_expiry_after_issue"
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="chk_delegated_credentials_revocation_coherent",
        ),
    )
    op.create_index(
        "idx_delegated_credentials_user_workspace_live",
        "delegated_credentials",
        ["user_id", "workspace_id", "revoked_at"],
    )


def _create_scopes() -> None:
    op.create_table(
        "delegated_credential_scopes",
        sa.Column(
            "credential_id",
            _UUID,
            sa.ForeignKey("delegated_credentials.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope", sa.String(32), primary_key=True),
        sa.CheckConstraint(
            _vocabulary("scope", SCOPES), name="chk_delegated_credential_scopes_scope"
        ),
    )


def _create_runs() -> None:
    op.create_table(
        "delegated_credential_runs",
        sa.Column("credential_id", _UUID, primary_key=True),
        sa.Column("run_id", _UUID, primary_key=True),
        sa.Column("workspace_id", _UUID, nullable=False),
        sa.ForeignKeyConstraint(
            ["credential_id", "workspace_id"],
            ["delegated_credentials.id", "delegated_credentials.workspace_id"],
            name="delegated_credential_runs_credential_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="delegated_credential_runs_run_id_fkey",
            ondelete="CASCADE",
        ),
    )
    op.create_index("idx_delegated_credential_runs_run", "delegated_credential_runs", ["run_id"])


def _create_usage() -> None:
    op.create_table(
        "delegated_credential_usage",
        sa.Column(
            "credential_id",
            _UUID,
            sa.ForeignKey("delegated_credentials.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("last_used_at", _TIME, nullable=False),
    )


_IMMUTABLE_CREDENTIAL = """
CREATE FUNCTION delegated_credential_immutable() RETURNS trigger AS $$
BEGIN
    IF (
        NEW.id, NEW.workspace_id, NEW.user_id, NEW.name, NEW.secret_hash, NEW.fingerprint,
        NEW.role_ceiling, NEW.resource_mode, NEW.issued_at, NEW.expires_at
    ) IS DISTINCT FROM (
        OLD.id, OLD.workspace_id, OLD.user_id, OLD.name, OLD.secret_hash, OLD.fingerprint,
        OLD.role_ceiling, OLD.resource_mode, OLD.issued_at, OLD.expires_at
    ) THEN
        RAISE EXCEPTION 'delegated credential % accepts no edit but revocation', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF OLD.revoked_at IS NOT NULL THEN
        RAISE EXCEPTION 'delegated credential % is revoked and takes no further update', OLD.id
            USING ERRCODE = '23514';
    END IF;
    IF NEW.revoked_at IS NULL THEN
        RAISE EXCEPTION 'delegated credential % accepts no update but its revocation', OLD.id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

_SEALED_GRANT = """
CREATE FUNCTION delegated_credential_grant_sealed() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM delegated_credentials
        WHERE id = NEW.credential_id
          AND xmin = pg_current_xact_id()::xid
          AND revoked_at IS NULL
    ) THEN
        RAISE EXCEPTION 'delegated credential % was issued in an earlier transaction',
            NEW.credential_id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def _create_immutability_guards() -> None:
    op.execute(_IMMUTABLE_CREDENTIAL)
    op.execute(_SEALED_GRANT)
    op.execute(
        "CREATE TRIGGER delegated_credentials_immutable BEFORE UPDATE ON delegated_credentials"
        " FOR EACH ROW EXECUTE FUNCTION delegated_credential_immutable()"
    )
    for table in ("delegated_credential_scopes", "delegated_credential_runs"):
        op.execute(
            f"CREATE TRIGGER {table}_sealed BEFORE INSERT OR UPDATE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION delegated_credential_grant_sealed()"
        )


def upgrade() -> None:
    """Create the delegated credential tables, their guards and the audit target type."""
    _replace_audit_target_types(TARGET_TYPES)
    _create_credentials()
    _create_scopes()
    _create_runs()
    _create_usage()
    _create_immutability_guards()


def downgrade() -> None:
    """Drop the delegated credential tables and narrow the audit vocabulary again.

    Any database that minted a credential holds audit rows naming
    ``delegated_credential``, and this revision is the only thing that ever admitted
    that word. The narrowed constraint is therefore restored ``NOT VALID``: it governs
    every later write while leaving the recorded history intact. Re-upgrading replaces
    it with the validated wider constraint.
    """
    op.drop_table("delegated_credential_usage")
    op.drop_index("idx_delegated_credential_runs_run", table_name="delegated_credential_runs")
    op.drop_table("delegated_credential_runs")
    op.drop_table("delegated_credential_scopes")
    op.drop_index(
        "idx_delegated_credentials_user_workspace_live", table_name="delegated_credentials"
    )
    op.drop_table("delegated_credentials")
    op.execute("DROP FUNCTION delegated_credential_grant_sealed()")
    op.execute("DROP FUNCTION delegated_credential_immutable()")
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES, validate=False)
