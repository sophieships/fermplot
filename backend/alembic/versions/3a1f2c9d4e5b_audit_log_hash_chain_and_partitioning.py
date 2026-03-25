"""Add audit log hash chain and monthly partitioning.

Revision ID: 3a1f2c9d4e5b
Revises: d4b7818e1f2a
Create Date: 2026-03-24 09:00:00
"""

from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "3a1f2c9d4e5b"
down_revision = "d4b7818e1f2a"
branch_labels = None
depends_on = None


def _month_start(value: datetime) -> datetime:
    """Return the first UTC instant of the month containing value."""
    utc_value = value.astimezone(timezone.utc)
    return utc_value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _add_months(value: datetime, months: int) -> datetime:
    """Return value shifted forward by whole calendar months."""
    month_index = (value.month - 1) + months
    year = value.year + month_index // 12
    month = (month_index % 12) + 1
    return value.replace(year=year, month=month)


def _create_monthly_partition(start: datetime) -> None:
    """Create one monthly partition for the given UTC month boundary."""
    end = _add_months(start, 1)
    partition_name = f"audit_logs_{start:%Y_%m}"
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {partition_name}
        PARTITION OF audit_logs
        FOR VALUES FROM ('{start:%Y-%m-%d}') TO ('{end:%Y-%m-%d}')
        """
    )


def upgrade() -> None:
    """Partition audit logs and add DB-enforced hash chaining."""
    bind = op.get_bind()

    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto";')

    op.execute("ALTER TABLE audit_logs RENAME TO audit_logs_old;")
    op.execute("DROP INDEX IF EXISTS idx_audit_logs_event_time;")
    op.execute("DROP INDEX IF EXISTS idx_audit_logs_target;")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM pg_class
                WHERE relkind = 'S' AND relname = 'audit_logs_id_seq'
            ) THEN
                ALTER SEQUENCE audit_logs_id_seq RENAME TO audit_logs_old_id_seq;
            END IF;
        END $$;
        """
    )

    op.execute("CREATE SEQUENCE audit_logs_id_seq AS BIGINT;")
    op.execute(
        """
        CREATE TABLE audit_logs (
            id BIGINT NOT NULL DEFAULT nextval('audit_logs_id_seq'),
            event_time TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            actor VARCHAR(255) NOT NULL DEFAULT 'system',
            action VARCHAR(50) NOT NULL,
            target_type VARCHAR(50) NOT NULL,
            target_id VARCHAR(64),
            before_json JSONB,
            after_json JSONB,
            request_id VARCHAR(64),
            ip_address VARCHAR(45),
            user_agent VARCHAR(255),
            row_hash VARCHAR(64) NOT NULL,
            prev_hash VARCHAR(64)
        ) PARTITION BY RANGE (event_time);
        """
    )
    op.execute("ALTER SEQUENCE audit_logs_id_seq OWNED BY audit_logs.id;")

    partition_bounds = bind.execute(
        sa.text(
            """
            SELECT
                MIN(event_time) AS min_event_time,
                MAX(event_time) AS max_event_time
            FROM audit_logs_old
            """
        )
    ).mappings().one()

    current_month = _month_start(datetime.now(timezone.utc))
    first_month = current_month
    last_month = _add_months(current_month, 3)

    min_event_time = partition_bounds["min_event_time"]
    max_event_time = partition_bounds["max_event_time"]

    if min_event_time is not None:
        first_month = min(first_month, _month_start(min_event_time))
    if max_event_time is not None:
        last_month = max(last_month, _month_start(max_event_time))

    month_cursor = first_month
    while month_cursor <= last_month:
        _create_monthly_partition(month_cursor)
        month_cursor = _add_months(month_cursor, 1)

    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_log_hash_chain()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            previous_hash VARCHAR(64);
        BEGIN
            NEW.event_time := COALESCE(NEW.event_time, CURRENT_TIMESTAMP);

            SELECT row_hash
            INTO previous_hash
            FROM audit_logs
            ORDER BY id DESC
            LIMIT 1
            FOR UPDATE;

            NEW.prev_hash := previous_hash;
            NEW.row_hash := encode(
                digest(
                    (
                        NEW.event_time::text
                        || NEW.actor
                        || NEW.action
                        || NEW.target_type
                        || COALESCE(NEW.target_id, '')
                        || COALESCE(NEW.before_json::text, '')
                        || COALESCE(NEW.after_json::text, '')
                    ),
                    'sha256'
                ),
                'hex'
            );

            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_log_hash_chain
        BEFORE INSERT ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION audit_log_hash_chain();
        """
    )

    op.execute(
        """
        INSERT INTO audit_logs (
            id,
            event_time,
            actor,
            action,
            target_type,
            target_id,
            before_json,
            after_json,
            request_id,
            ip_address,
            user_agent
        )
        SELECT
            id,
            event_time,
            actor,
            action,
            target_type,
            target_id,
            before_json,
            after_json,
            request_id,
            ip_address,
            user_agent
        FROM audit_logs_old
        ORDER BY id
        """
    )

    op.execute(
        """
        SELECT setval(
            'audit_logs_id_seq',
            COALESCE((SELECT MAX(id) FROM audit_logs), 1),
            EXISTS (SELECT 1 FROM audit_logs)
        );
        """
    )

    op.execute("DROP TABLE audit_logs_old;")

    op.execute("CREATE INDEX idx_audit_logs_event_time ON audit_logs (event_time);")
    op.execute("CREATE INDEX idx_audit_logs_target ON audit_logs (target_type, target_id);")
    op.execute("CREATE INDEX idx_audit_logs_actor ON audit_logs (actor);")
    op.execute("CREATE INDEX idx_audit_logs_action ON audit_logs (action);")
    op.execute("CREATE INDEX idx_audit_logs_id ON audit_logs (id);")

    op.execute(
        """
        DO $$
        DECLARE
            partition_name TEXT;
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fermplot_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON audit_logs TO fermplot_app;
                REVOKE UPDATE, DELETE ON audit_logs FROM fermplot_app;
                GRANT USAGE, SELECT ON SEQUENCE audit_logs_id_seq TO fermplot_app;

                FOR partition_name IN
                    SELECT child.relname
                    FROM pg_inherits
                    JOIN pg_class parent ON parent.oid = pg_inherits.inhparent
                    JOIN pg_class child ON child.oid = pg_inherits.inhrelid
                    WHERE parent.relname = 'audit_logs'
                LOOP
                    EXECUTE format(
                        'GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO fermplot_app',
                        partition_name
                    );
                    EXECUTE format(
                        'REVOKE UPDATE, DELETE ON %I FROM fermplot_app',
                        partition_name
                    );
                END LOOP;
            END IF;
        END $$;
        """
    )

    # Future monthly partitions:
    # CREATE TABLE audit_logs_YYYY_MM PARTITION OF audit_logs
    # FOR VALUES FROM ('YYYY-MM-01') TO ('YYYY-MM+1-01');


def downgrade() -> None:
    """Downgrade requires manual unpartitioning of audit_logs."""
    raise NotImplementedError(
        "Downgrading partitioned audit_logs requires manual intervention."
    )
