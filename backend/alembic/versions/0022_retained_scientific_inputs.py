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
    op.execute("""
        CREATE FUNCTION public.guard_retained_capacity() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'configured retained capacity cannot be removed';
          END IF;
          IF NEW.volume_device IS DISTINCT FROM OLD.volume_device THEN
            RAISE EXCEPTION 'retained storage volume identity cannot change';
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
            RAISE EXCEPTION 'retained volume reservation accounting differs';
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
            RAISE EXCEPTION 'retained storage reservations cannot be deleted';
          END IF;
          IF ROW(NEW.id, NEW.workspace_id, NEW.request_id, NEW.attempt_id,
                 NEW.purpose, NEW.byte_ceiling, NEW.created_at)
             IS DISTINCT FROM ROW(OLD.id, OLD.workspace_id, OLD.request_id,
                 OLD.attempt_id, OLD.purpose, OLD.byte_ceiling, OLD.created_at)
             OR NEW.remaining_bytes > OLD.remaining_bytes
             OR (OLD.state <> 'active' AND NEW IS DISTINCT FROM OLD) THEN
            RAISE EXCEPTION 'invalid retained storage reservation transition';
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
