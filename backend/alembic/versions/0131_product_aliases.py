"""Remove cumulative product aliases from the vessel product mass metric.

Preserve the prior definition in metric history and audit the edit. The version
and catalog epoch advance when the metric changes. Affected profile rules need
review against the current metric fingerprint, and an active pilot catalog plan
needs re-registration and activation. Alpha needs no corpus reload.

Revision ID: product_aliases_20261205_01
Revises: pilot_plan_epoch_20261204_01
Create Date: 2026-12-05
"""

from alembic import op

revision = "product_aliases_20261205_01"
down_revision = "pilot_plan_epoch_20261204_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Remove the aliases and record one catalog edit if either was present."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        DO $$
        DECLARE
            product measurement_types%ROWTYPE;
            kept_aliases jsonb;
            snapshot jsonb;
            migration_actor text := 'alembic product_aliases_20261205_01';
        BEGIN
            SELECT * INTO product FROM measurement_types WHERE code = 'product' FOR UPDATE;
            IF NOT FOUND OR jsonb_typeof(product.alternative_names) IS DISTINCT FROM 'array' THEN
                RETURN;
            END IF;

            SELECT COALESCE(jsonb_agg(alias ORDER BY ordinal), '[]'::jsonb)
            INTO kept_aliases
            FROM jsonb_array_elements(product.alternative_names)
                WITH ORDINALITY AS names(alias, ordinal)
            WHERE COALESCE(lower(btrim(alias #>> '{}')), '')
                NOT IN ('cumulative product', 'cumulative product mass');
            IF kept_aliases = product.alternative_names THEN
                RETURN;
            END IF;

            snapshot := (to_jsonb(product) - ARRAY['id', 'current_version', 'created_at', 'updated_at'])
                || jsonb_build_object('sub_metrics', COALESCE((
                    SELECT jsonb_agg(jsonb_build_object('code', child.code, 'priority', link.priority)
                                     ORDER BY link.priority, child.code)
                    FROM metric_hierarchies link
                    JOIN measurement_types child ON child.id = link.child_metric_id
                    WHERE link.parent_metric_id = product.id
                ), '[]'::jsonb));

            INSERT INTO metric_revisions
                (measurement_type_id, version, changed_by, snapshot, change_note)
            VALUES (product.id, product.current_version, migration_actor, snapshot,
                    'Remove cumulative product aliases from vessel product mass');

            UPDATE measurement_types
            SET alternative_names = kept_aliases, current_version = current_version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = product.id;

            INSERT INTO audit_logs (actor, action, target_type, target_id, before_json, after_json)
            VALUES (migration_actor, 'update', 'metric', product.id::text,
                    snapshot, jsonb_set(snapshot, '{alternative_names}', kept_aliases));
        END $$;
    """)


def downgrade() -> None:
    """Keep the corrected catalog and its history in the compatible earlier schema."""
