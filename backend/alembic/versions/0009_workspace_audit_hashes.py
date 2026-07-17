"""Add versioned workspace identity to audit hashes.

Revision ID: 0009_workspace_audit_hashes
Revises: 0008_job_workspace_snapshot
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009_workspace_audit_hashes"
down_revision = "0008_job_workspace_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Preserve v1 rows and hash every new row with its workspace identity."""
    op.add_column(
        "audit_logs",
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "audit_logs",
        sa.Column(
            "hash_version",
            sa.SmallInteger(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )
    op.create_foreign_key(
        "audit_logs_workspace_id_fkey",
        "audit_logs",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "audit_logs_hash_version_check",
        "audit_logs",
        "hash_version IN (1, 2)",
    )
    op.create_index(
        "idx_audit_logs_workspace_event",
        "audit_logs",
        ["workspace_id", "event_time"],
    )
    op.execute(
        r"""
        CREATE FUNCTION public.audit_log_compute_hash_v2(
            p_event_time timestamp with time zone,
            p_actor character varying,
            p_action character varying,
            p_target_type character varying,
            p_target_id character varying,
            p_before_json jsonb,
            p_after_json jsonb,
            p_request_id character varying,
            p_ip_address character varying,
            p_user_agent character varying,
            p_workspace_id uuid,
            p_prev_hash character varying
        ) RETURNS character varying
            LANGUAGE sql STABLE
            AS $$
                SELECT encode(
                    digest(
                        'v2' || chr(31)
                        || COALESCE(p_event_time::text, '') || chr(31)
                        || COALESCE(p_actor, '') || chr(31)
                        || COALESCE(p_action, '') || chr(31)
                        || COALESCE(p_target_type, '') || chr(31)
                        || COALESCE(p_target_id, '') || chr(31)
                        || COALESCE(p_before_json::text, '') || chr(31)
                        || COALESCE(p_after_json::text, '') || chr(31)
                        || COALESCE(p_request_id, '') || chr(31)
                        || COALESCE(p_ip_address, '') || chr(31)
                        || COALESCE(p_user_agent, '') || chr(31)
                        || COALESCE(p_workspace_id::text, '<global>') || chr(31)
                        || COALESCE(p_prev_hash, ''),
                        'sha256'
                    ),
                    'hex'
                )::VARCHAR(64);
            $$;

        CREATE OR REPLACE FUNCTION public.audit_log_hash_chain()
        RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER
            SET search_path TO 'public'
            AS $$
                DECLARE
                    previous_hash VARCHAR(64);
                BEGIN
                    IF NEW.id IS NULL THEN
                        NEW.id := nextval('audit_logs_id_seq');
                    END IF;
                    NEW.event_time := COALESCE(NEW.event_time, CURRENT_TIMESTAMP);
                    SELECT latest_hash
                    INTO previous_hash
                    FROM audit_chain_head
                    WHERE id = 1
                    FOR UPDATE;
                    NEW.prev_hash := previous_hash;
                    NEW.hash_version := 2;
                    NEW.row_hash := audit_log_compute_hash_v2(
                        NEW.event_time,
                        NEW.actor,
                        NEW.action,
                        NEW.target_type,
                        NEW.target_id,
                        NEW.before_json,
                        NEW.after_json,
                        NEW.request_id,
                        NEW.ip_address,
                        NEW.user_agent,
                        NEW.workspace_id,
                        NEW.prev_hash
                    );
                    UPDATE audit_chain_head
                    SET latest_audit_id = NEW.id,
                        latest_hash = NEW.row_hash
                    WHERE id = 1;
                    RETURN NEW;
                END;
            $$;
        """
    )


def downgrade() -> None:
    """Restore v1 writes only when no v2 rows would become unverifiable."""
    connection = op.get_bind()
    v2_exists = connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM audit_logs WHERE hash_version = 2)")
    ).scalar_one()
    if v2_exists:
        raise RuntimeError(
            "Audit hash downgrade refused: version 2 rows include workspace identity"
        )

    op.execute(
        r"""
        CREATE OR REPLACE FUNCTION public.audit_log_hash_chain()
        RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER
            SET search_path TO 'public'
            AS $$
                DECLARE
                    previous_hash VARCHAR(64);
                BEGIN
                    IF NEW.id IS NULL THEN
                        NEW.id := nextval('audit_logs_id_seq');
                    END IF;
                    NEW.event_time := COALESCE(NEW.event_time, CURRENT_TIMESTAMP);
                    SELECT latest_hash
                    INTO previous_hash
                    FROM audit_chain_head
                    WHERE id = 1
                    FOR UPDATE;
                    NEW.prev_hash := previous_hash;
                    NEW.row_hash := audit_log_compute_hash(
                        NEW.event_time,
                        NEW.actor,
                        NEW.action,
                        NEW.target_type,
                        NEW.target_id,
                        NEW.before_json,
                        NEW.after_json,
                        NEW.request_id,
                        NEW.ip_address,
                        NEW.user_agent,
                        NEW.prev_hash
                    );
                    UPDATE audit_chain_head
                    SET latest_audit_id = NEW.id,
                        latest_hash = NEW.row_hash
                    WHERE id = 1;
                    RETURN NEW;
                END;
            $$;
        """
    )
    op.execute("DROP FUNCTION public.audit_log_compute_hash_v2")
    op.drop_index("idx_audit_logs_workspace_event", table_name="audit_logs")
    op.drop_constraint(
        "audit_logs_hash_version_check",
        "audit_logs",
        type_="check",
    )
    op.drop_constraint(
        "audit_logs_workspace_id_fkey",
        "audit_logs",
        type_="foreignkey",
    )
    op.drop_column("audit_logs", "hash_version")
    op.drop_column("audit_logs", "workspace_id")
