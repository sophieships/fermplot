"""Default metric aliases and enable the three product titer bases.

Alpha needs no corpus reload. Register and activate the pilot plan again after
the catalog epoch advances. Affected response results can be recomputed from
the retained observations. Existing response specifications keep their metric IDs.
Upgrade preserves any existing non-null role on the three metrics. Downgrade clears
the product role once no stored harvest titer references them.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "metric_titer_defaults_20261209"
down_revision = "analyser_metrics_20261209_01"
branch_labels = None
depends_on = None

_TITER_CODES = sa.bindparam(
    "codes",
    ("product_cell_content", "product_mass_fraction", "product_active_titer"),
    expanding=True,
)


def _lock_metrics() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")


def upgrade() -> None:
    """Backfill aliases and assign missing product roles."""
    _lock_metrics()
    op.execute("""
        UPDATE measurement_types SET alternative_names = '[]'::jsonb
        WHERE alternative_names IS NULL OR alternative_names = 'null'::jsonb
    """)
    op.get_bind().execute(
        sa.text("""
            UPDATE measurement_types SET analysis_role = 'product'
            WHERE code IN :codes AND analysis_role IS NULL
        """).bindparams(_TITER_CODES)
    )
    op.alter_column(
        "measurement_types",
        "alternative_names",
        existing_type=JSONB(),
        server_default=sa.text("'[]'::jsonb"),
        nullable=False,
    )


def downgrade() -> None:
    """Restore nullable aliases and clear titer roles after checking response references."""
    _lock_metrics()
    bind = op.get_bind()
    if bind.scalar(
        sa.text("""
            SELECT EXISTS (
                SELECT 1
                FROM measurement_types AS metric
                JOIN experiment_response_spec_versions AS spec ON spec.metric_id = metric.id
                JOIN experiment_response_definitions AS response ON response.id = spec.response_id
                WHERE metric.code IN :codes AND response.quantity = 'harvest_titer'
            )
        """).bindparams(_TITER_CODES)
    ):
        raise RuntimeError(
            "Remove harvest titer responses using the titer basis metrics before downgrading."
        )
    bind.execute(
        sa.text("""
            UPDATE measurement_types SET analysis_role = NULL
            WHERE code IN :codes AND analysis_role = 'product'
        """).bindparams(_TITER_CODES)
    )
    op.alter_column(
        "measurement_types",
        "alternative_names",
        existing_type=JSONB(),
        server_default=None,
        nullable=True,
    )
