"""Drop the audit hash chain; audit rows stay append-only by privilege.

Every audit insert took ``audit_chain_head FOR UPDATE`` until its transaction ended, so
every audited write queued behind every other. The revision drops the trigger, both
chain functions, ``audit_chain_head`` and the ``hash_version``, ``row_hash`` and
``prev_hash`` columns. No audit row is deleted: the dropped columns only hold hashes
derived from the row's other fields. Alpha needs no corpus reload.

The downgrade restores the chain and rebuilds it over the rows present at that moment,
in id order, so it attests nothing about rows written while the chain was absent.

Revision ID: audit_chain_drop_20261109_01
Revises: screening_running_20261108_01
Create Date: 2026-11-09
"""

from alembic import op

revision = "audit_chain_drop_20261109_01"
down_revision = "screening_running_20261108_01"
branch_labels = None
depends_on = None

_COMPUTE_SIGNATURE = (
    "timestamp with time zone, character varying, character varying, character varying, "
    "character varying, jsonb, jsonb, character varying, character varying, "
    "character varying, uuid, character varying"
)


def upgrade() -> None:
    """Drop the chain trigger, its functions, its head row and the hash columns."""
    op.execute("DROP TRIGGER trg_audit_log_hash_chain ON public.audit_logs")
    op.execute("DROP FUNCTION public.audit_log_hash_chain()")
    op.execute(f"DROP FUNCTION public.audit_log_compute_hash_v2({_COMPUTE_SIGNATURE})")
    op.execute("DROP TABLE public.audit_chain_head")
    op.execute(
        """
        ALTER TABLE public.audit_logs
            DROP COLUMN hash_version,
            DROP COLUMN row_hash,
            DROP COLUMN prev_hash
        """
    )


def downgrade() -> None:
    """Recreate the chain objects and rebuild the chain over the stored rows."""
    op.execute(
        """
        CREATE TABLE public.audit_chain_head (
            id smallint PRIMARY KEY,
            latest_audit_id bigint,
            latest_hash character varying(64),
            CONSTRAINT audit_chain_head_id_check CHECK ((id = 1)),
            CONSTRAINT audit_chain_head_latest_hash_check
                CHECK (((latest_hash IS NULL) OR (char_length((latest_hash)::text) = 64)))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE public.audit_logs
            ADD COLUMN row_hash character varying(64),
            ADD COLUMN prev_hash character varying(64),
            ADD COLUMN hash_version smallint DEFAULT 2 NOT NULL
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.audit_log_compute_hash_v2(p_event_time timestamp with time zone, p_actor character varying, p_action character varying, p_target_type character varying, p_target_id character varying, p_before_json jsonb, p_after_json jsonb, p_request_id character varying, p_ip_address character varying, p_user_agent character varying, p_workspace_id uuid, p_prev_hash character varying) RETURNS character varying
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

        DO $$
        DECLARE
            entry record;
            previous_hash VARCHAR(64);
            latest_id bigint;
        BEGIN
            FOR entry IN SELECT id, event_time FROM public.audit_logs ORDER BY id LOOP
                UPDATE public.audit_logs
                SET prev_hash = previous_hash,
                    row_hash = public.audit_log_compute_hash_v2(
                        event_time, actor, action, target_type, target_id, before_json,
                        after_json, request_id, ip_address, user_agent, workspace_id,
                        previous_hash
                    )
                WHERE id = entry.id AND event_time = entry.event_time
                RETURNING row_hash INTO previous_hash;
                latest_id := entry.id;
            END LOOP;
            INSERT INTO public.audit_chain_head (id, latest_audit_id, latest_hash)
            VALUES (1, latest_id, previous_hash);
        END
        $$;

        ALTER TABLE public.audit_logs
            ALTER COLUMN row_hash SET NOT NULL,
            ADD CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
            ADD CONSTRAINT audit_logs_prev_hash_check
                CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
            ADD CONSTRAINT audit_logs_row_hash_check
                CHECK ((char_length((row_hash)::text) = 64));

        CREATE FUNCTION public.audit_log_hash_chain() RETURNS trigger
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

        CREATE TRIGGER trg_audit_log_hash_chain BEFORE INSERT ON public.audit_logs
            FOR EACH ROW EXECUTE FUNCTION public.audit_log_hash_chain();
        """
    )
