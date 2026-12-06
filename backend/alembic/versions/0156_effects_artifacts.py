"""Pin exact Effects captures from saved artifacts.

Alpha needs no corpus reload. Downgrade refuses while Effects artifacts or
artifact-caused captures exist.
"""

import sqlalchemy as sa

from alembic import op

revision = "effects_artifacts_20261206"
down_revision = "feed_rate_basis_20261206"
branch_labels = None
depends_on = None

_DEPENDENCIES = "artifact_dependencies"
_CAPTURES = "experiment_effects_captures"
_CAPTURE_FK = "artifact_dependencies_effects_capture_fkey"
_PRIOR_EDGES = {
    "run": ("run_id data_revision", "catalogue_epoch"),
    "acquisition": ("run_id acquisition_id", ""),
    "data_source": ("data_source_id source_sha256", ""),
    "experiment": ("experiment_id context_revision", "catalogue_epoch"),
    "response_result": (
        (
            "experiment_id response_id spec_version_id analysis_run_id analysis_result_id "
            "scientific_input_manifest_id run_id data_revision"
        ),
        "catalogue_epoch",
    ),
    "materialization": ("materialization_id digest", ""),
}


def _checks(*, expanded: bool) -> None:
    edges = dict(_PRIOR_EDGES)
    kinds = ["timeseries:v1", "response_table:v1", "kpi:v1", "markdown:v1"]
    causes = ["completion", "plan_revision"]
    if expanded:
        edges["effects_capture"] = ("capture_id response_id experiment_id", "")
        kinds.append("effects:v1")
        causes.append("artifact")
    columns = {name for required, allowed in edges.values() for name in (required + " " + allowed).split()}
    shapes = []
    for kind, (required, allowed) in edges.items():
        terms = [f"edge_kind = '{kind}'"]
        terms.extend(f"{name} IS NOT NULL" for name in required.split())
        terms.extend(
            f"{name} IS NULL" for name in sorted(columns - set((required + " " + allowed).split()))
        )
        shapes.append("(" + " AND ".join(terms) + ")")
    kind_check = f"kind IN {tuple(kinds)}"
    for table, name, condition in (
        ("artifacts", "chk_artifacts_kind", kind_check),
        (
            "artifact_materialization_requests",
            "chk_artifact_requests_identity",
            kind_check + " AND request_digest ~ '^[0-9a-f]{64}$'",
        ),
        (
            "report_publication_items",
            "chk_report_items_identity",
            (
                "ordinal BETWEEN 0 AND 23 AND item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
                f"AND {kind_check} AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)"
            ),
        ),
        (_CAPTURES, "chk_effects_capture_cause", f"cause IN {tuple(causes)}"),
        (_DEPENDENCIES, "chk_artifact_dep_kind", f"edge_kind IN {tuple(edges)}"),
        (_DEPENDENCIES, "chk_artifact_dep_shape", " OR ".join(shapes)),
    ):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    """Allow saved Effects evidence with a same-workspace capture pin."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_DEPENDENCIES, sa.Column("capture_id", sa.Uuid()))
    op.create_foreign_key(
        _CAPTURE_FK,
        _DEPENDENCIES,
        _CAPTURES,
        ["capture_id", "response_id", "experiment_id", "workspace_id"],
        ["id", "response_id", "experiment_id", "workspace_id"],
        ondelete="RESTRICT",
    )
    _checks(expanded=True)


def downgrade() -> None:
    """Remove the Effects kind only if it has never retained evidence."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE artifacts, {_CAPTURES} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM artifacts WHERE kind = 'effects:v1') "
            f"OR EXISTS (SELECT 1 FROM {_CAPTURES} WHERE cause = 'artifact')"
        )
    ):
        raise RuntimeError("Cannot downgrade with saved Effects artifacts or artifact captures")
    _checks(expanded=False)
    op.drop_constraint(_CAPTURE_FK, _DEPENDENCIES, type_="foreignkey")
    op.drop_column(_DEPENDENCIES, "capture_id")
