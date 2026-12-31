"""Keep untimed numeric results with the sample's source generation.

Alpha needs no corpus reload. Downgrade refuses to discard endpoint values.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from alembic import op

revision = "sample_endpoints_20261231"
down_revision = "source_only_channels_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sample_imports", sa.Column("endpoint_readings", JSONB()))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM sample_imports WHERE endpoint_readings IS NOT NULL)")
    ):
        raise RuntimeError("Downgrade would discard untimed sample readings")
    op.drop_column("sample_imports", "endpoint_readings")
