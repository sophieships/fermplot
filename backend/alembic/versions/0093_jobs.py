"""Add the one table that queues background work, and the trigger that guards its moves.

``jobs`` is additive and empty: no job family writes it yet. ``docs/contracts/jobs.md``
states what the CHECKs and ``fermplot_guard_job`` enforce.

No stored row changes, and alpha needs no corpus reload. Downgrade drops the table with
every job in it.

Revision ID: jobs_table_20261116_01
Revises: study_draft_scope_20261116_01
Create Date: 2026-11-16
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "jobs_table_20261116_01"
down_revision = "study_draft_scope_20261116_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_SEQUENCE = "jobs_enqueue_order_seq"
_FROZEN = (
    "id", "workspace_id", "kind", "payload", "dedupe_key", "enqueue_order", "max_attempts",
    "receipt_id", "principal_id", "principal_type", "actor_name", "credential_kind",
    "session_id", "credential_expires_at", "api_key_fingerprint", "created_at",
)
_CLAIM = ("lease_token", "lease_owner", "claimed_at", "sql_deadline_at", "wall_deadline_at")
_AUTHORITY = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)


def _row(prefix: str, columns: tuple[str, ...]) -> str:
    return ", ".join(f"{prefix}.{column}" for column in columns)


def _guard() -> str:
    backend = "ARRAY['backend_pid', 'backend_start', 'backend_application_name']"
    return f"""
    CREATE FUNCTION public.fermplot_guard_job() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE
        moved boolean := OLD.state <> NEW.state;
        cancel_written boolean :=
            NEW.cancel_requested_at IS DISTINCT FROM OLD.cancel_requested_at;
    BEGIN
        IF ROW({_row("NEW", _FROZEN)}) IS DISTINCT FROM ROW({_row("OLD", _FROZEN)}) THEN
            RAISE EXCEPTION 'job identity is immutable' USING ERRCODE = '23514';
        END IF;
        IF OLD.state IN ('succeeded', 'failed', 'cancelled') THEN
            IF OLD.backend_pid IS NOT NULL AND NEW.backend_pid IS NULL
               AND to_jsonb(NEW) - {backend} = to_jsonb(OLD) - {backend} THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'job % is terminal', OLD.id USING ERRCODE = '23514';
        END IF;
        IF moved AND (OLD.state, NEW.state) NOT IN (
            ('queued', 'running'), ('queued', 'cancelled'), ('running', 'queued'),
            ('running', 'succeeded'), ('running', 'failed'), ('running', 'cancelled')
        ) THEN
            RAISE EXCEPTION 'job % cannot move from % to %', OLD.id, OLD.state, NEW.state
                USING ERRCODE = '23514';
        END IF;
        IF NEW.attempt_count
           <> OLD.attempt_count + (OLD.state = 'queued' AND NEW.state = 'running')::int THEN
            RAISE EXCEPTION 'job attempt count rises by one, on a claim only'
                USING ERRCODE = '23514';
        END IF;
        IF OLD.cancel_requested_at IS NOT NULL AND cancel_written THEN
            RAISE EXCEPTION 'job cancel request is written once' USING ERRCODE = '23514';
        END IF;
        IF NEW.control_revision <> OLD.control_revision + (moved OR cancel_written)::int THEN
            RAISE EXCEPTION
                'job control revision advances by one per state change or cancel request'
                USING ERRCODE = '23514';
        END IF;
        IF NOT moved AND OLD.state = 'running' AND (
            ROW({_row("NEW", _CLAIM)}) IS DISTINCT FROM ROW({_row("OLD", _CLAIM)})
            OR NEW.lease_expires_at < OLD.lease_expires_at
        ) THEN
            RAISE EXCEPTION 'job lease is fixed by its claim and never moves back'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END $$;
    """


def upgrade() -> None:
    """Create the sequence, the table, its indexes and its guard."""
    op.execute(f"CREATE SEQUENCE public.{_SEQUENCE} AS bigint")
    op.create_table(
        "jobs",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("dedupe_key", sa.String(128), nullable=True),
        sa.Column(
            "enqueue_order",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text(f"nextval('{_SEQUENCE}'::regclass)"),
        ),
        sa.Column("attempt_count", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.SmallInteger(), nullable=False),
        sa.Column("run_after", _TIME, nullable=False, server_default=_NOW),
        sa.Column("lease_token", _UUID, nullable=True),
        sa.Column("lease_owner", sa.String(64), nullable=True),
        sa.Column("lease_expires_at", _TIME, nullable=True),
        sa.Column("claimed_at", _TIME, nullable=True),
        sa.Column("sql_deadline_at", _TIME, nullable=True),
        sa.Column("wall_deadline_at", _TIME, nullable=True),
        sa.Column("backend_pid", sa.Integer(), nullable=True),
        sa.Column("backend_start", _TIME, nullable=True),
        sa.Column("backend_application_name", sa.String(64), nullable=True),
        sa.Column("cancel_requested_at", _TIME, nullable=True),
        sa.Column("error_code", sa.String(48), nullable=True),
        sa.Column("error_detail", JSONB, nullable=True),
        sa.Column(
            "control_revision", sa.BigInteger(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("receipt_id", _UUID, nullable=True),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("finished_at", _TIME, nullable=True),
        sa.UniqueConstraint("id", "workspace_id", name="uq_jobs_id_workspace"),
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="jobs_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="chk_jobs_state",
        ),
        sa.CheckConstraint(
            "kind ~ '^[a-z][a-z0-9_]{0,39}$' "
            "AND (dedupe_key IS NULL OR length(dedupe_key) BETWEEN 1 AND 128) "
            "AND jsonb_typeof(payload) = 'object' "
            "AND octet_length(payload::text) <= 16384",
            name="chk_jobs_identity",
        ),
        sa.CheckConstraint(
            "max_attempts >= 1 AND attempt_count BETWEEN 0 AND max_attempts "
            "AND control_revision >= 0 AND enqueue_order > 0 "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_jobs_counters",
        ),
        sa.CheckConstraint(
            "(state = 'running') = (lease_token IS NOT NULL) "
            "AND (state = 'running') = (lease_owner IS NOT NULL) "
            "AND (state = 'running') = (lease_expires_at IS NOT NULL) "
            "AND (state = 'running') = (claimed_at IS NOT NULL) "
            "AND (state = 'running' OR (sql_deadline_at IS NULL AND wall_deadline_at IS NULL))",
            name="chk_jobs_lease",
        ),
        sa.CheckConstraint(
            "lease_expires_at > claimed_at "
            "AND sql_deadline_at > claimed_at AND wall_deadline_at > claimed_at "
            "AND sql_deadline_at <= wall_deadline_at",
            name="chk_jobs_deadlines",
        ),
        sa.CheckConstraint(
            "(backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL) "
            "AND (backend_pid IS NULL OR (backend_pid > 0 AND state <> 'queued'))",
            name="chk_jobs_backend",
        ),
        sa.CheckConstraint(
            "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
            "AND (state = 'failed') = (error_code IS NOT NULL) "
            "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL) "
            "AND (state <> 'queued' OR cancel_requested_at IS NULL)",
            name="chk_jobs_outcome",
        ),
        sa.CheckConstraint(
            "error_detail IS NULL OR (error_code IS NOT NULL "
            "AND jsonb_typeof(error_detail) = 'object' "
            "AND octet_length(error_detail::text) <= 4096)",
            name="chk_jobs_error_detail",
        ),
        sa.CheckConstraint("principal_type IN ('user','service')", name="chk_jobs_principal"),
        sa.CheckConstraint(_AUTHORITY, name="chk_jobs_authority"),
    )
    op.execute(f"ALTER SEQUENCE public.{_SEQUENCE} OWNED BY jobs.enqueue_order")
    op.create_index(
        "uq_jobs_live_dedupe",
        "jobs",
        ["workspace_id", "kind", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued','running')"),
    )
    op.create_index(
        "idx_jobs_claim",
        "jobs",
        ["kind", "workspace_id", "enqueue_order"],
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "idx_jobs_receipt",
        "jobs",
        ["receipt_id"],
        postgresql_where=sa.text("receipt_id IS NOT NULL"),
    )
    op.execute(_guard())
    op.execute(
        "CREATE TRIGGER jobs_guard BEFORE UPDATE ON jobs "
        "FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_job()"
    )


def downgrade() -> None:
    """Drop the table, with its sequence and trigger, and the guard function."""
    op.drop_table("jobs")
    op.execute("DROP FUNCTION public.fermplot_guard_job()")
