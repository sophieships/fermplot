"""Allow saved treatment comparisons and the inputs they pin.

Alpha needs no corpus reload. Downgrade refuses while a treatment comparison exists.

Revision ID: treatment_comparison_20261230
Revises: retired_shapes_20261230
Create Date: 2026-12-30
"""

import sqlalchemy as sa

from alembic import op

revision = "treatment_comparison_20261230"
down_revision = "retired_shapes_20261230"
branch_labels = None
depends_on = None

_KIND = "treatment_comparison:v1"
_ARTIFACTS = ("timeseries:v1", "response_table:v1", "kpi:v1", "markdown:v1", "effects:v1")
_MANIFESTS = ("series_selection:v1", "prepared_study:v1", "citations:v1")


def _checks(added: tuple[str, ...]) -> None:
    kinds = f"kind IN {_ARTIFACTS + added}"
    for table, name, condition in (
        ("artifacts", "chk_artifacts_kind", kinds),
        (
            "artifact_materialization_requests",
            "chk_artifact_requests_identity",
            f"{kinds} AND request_digest ~ '^[0-9a-f]{{64}}$'",
        ),
        (
            "report_publication_items",
            "chk_report_items_identity",
            (
                "ordinal BETWEEN 0 AND 23 AND item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
                f"AND {kinds} AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)"
            ),
        ),
        (
            "artifact_input_manifests",
            "chk_artifact_input_manifests_identity",
            (
                f"manifest_kind IN {_MANIFESTS + added} AND schema_version = 1 "
                "AND root_sha256 ~ '^[0-9a-f]{64}$'"
            ),
        ),
    ):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    """Admit the treatment comparison artifact and manifest kinds."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _checks((_KIND,))


def downgrade() -> None:
    """Remove the kind only if it has never retained evidence."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE artifacts, artifact_input_manifests IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM artifacts WHERE kind = :kind) "
            "OR EXISTS (SELECT 1 FROM artifact_input_manifests WHERE manifest_kind = :kind)"
        ),
        {"kind": _KIND},
    ):
        raise RuntimeError("Cannot downgrade with saved treatment comparisons")
    _checks(())
