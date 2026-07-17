"""Add workspace ownership and membership foundations.

Revision ID: 0006_workspace_ownership
Revises: 0005_audit_target_type_assay
"""

from __future__ import annotations

import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_workspace_ownership"
down_revision = "0005_audit_target_type_assay"
branch_labels = None
depends_on = None

DIRECT_OWNER_TABLES = (
    "experiments",
    "runs",
    "uploaded_files",
    "data_sources",
    "measurements",
    "analysis_runs",
    "curation_actions",
)
WORKSPACE_ROLES = (
    (
        "admin",
        "Full administrative access within an assigned workspace",
    ),
    (
        "scientist",
        "Workspace analysis, materialization, and curation access",
    ),
    (
        "technician",
        "Workspace upload, mapping, event, phase, sample, and assay access",
    ),
    (
        "viewer",
        "Read-only access within an assigned workspace",
    ),
)
LEGACY_QUARANTINE_ID = "00000000-0000-4000-8000-000000000099"
LEGACY_QUARANTINE_SLUG = "legacy-quarantine"
DESTRUCTIVE_DOWNGRADE_FLAG = "FERMPLOT_ALLOW_WORKSPACE_OWNERSHIP_LOSS"
DESTRUCTIVE_DOWNGRADE_CONFIRMATION = "FERMPLOT_WORKSPACE_DOWNGRADE_CONFIRM"
DESTRUCTIVE_DOWNGRADE_CONFIRMATION_VALUE = "DROP WORKSPACE OWNERSHIP"


def upgrade() -> None:
    """Create workspace roots, memberships, and nullable direct ownership."""
    op.create_table(
        "workspaces",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active','archived','quarantined')",
            name="chk_workspaces_status",
        ),
        sa.PrimaryKeyConstraint("id", name="workspaces_pkey"),
        sa.UniqueConstraint("slug", name="workspaces_slug_key"),
    )
    op.create_index("idx_workspaces_status", "workspaces", ["status"])

    op.create_table(
        "workspace_memberships",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "service_principal_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(user_id IS NOT NULL AND service_principal_id IS NULL) OR "
            "(user_id IS NULL AND service_principal_id IS NOT NULL)",
            name="chk_workspace_memberships_one_principal",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name="workspace_memberships_role_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["service_principal_id"],
            ["service_principals.id"],
            name="workspace_memberships_service_principal_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="workspace_memberships_user_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="workspace_memberships_workspace_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="workspace_memberships_pkey"),
        sa.UniqueConstraint(
            "workspace_id",
            "service_principal_id",
            name="uq_workspace_memberships_service",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "user_id",
            name="uq_workspace_memberships_user",
        ),
    )
    op.create_index(
        "idx_workspace_memberships_service_active",
        "workspace_memberships",
        ["service_principal_id", "is_active"],
    )
    op.create_index(
        "idx_workspace_memberships_user_active",
        "workspace_memberships",
        ["user_id", "is_active"],
    )
    op.create_index(
        "idx_workspace_memberships_workspace_active",
        "workspace_memberships",
        ["workspace_id", "is_active"],
    )

    for table_name in DIRECT_OWNER_TABLES:
        op.add_column(
            table_name,
            sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            f"{table_name}_workspace_id_fkey",
            table_name,
            "workspaces",
            ["workspace_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_unique_constraint(
            f"uq_{table_name}_id_workspace",
            table_name,
            ["id", "workspace_id"],
        )

    op.create_index(
        "idx_experiments_workspace_name",
        "experiments",
        ["workspace_id", "name"],
    )
    op.create_index(
        "idx_runs_workspace_created",
        "runs",
        ["workspace_id", "created_at"],
    )
    op.create_index("idx_runs_workspace_name", "runs", ["workspace_id", "name"])
    op.create_index(
        "idx_uploaded_files_workspace_created",
        "uploaded_files",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "idx_data_sources_workspace_created",
        "data_sources",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "idx_measurements_workspace_time",
        "measurements",
        ["workspace_id", sa.text("time_hours DESC")],
    )
    op.create_index(
        "idx_analysis_runs_workspace_created",
        "analysis_runs",
        ["workspace_id", "created_at"],
    )
    op.create_index(
        "idx_curation_actions_workspace_created",
        "curation_actions",
        ["workspace_id", "created_at"],
    )
    _seed_workspace_roles()
    _quarantine_legacy_data()


def downgrade() -> None:
    """Remove nullable workspace ownership foundations."""
    _assert_downgrade_safe()
    op.drop_index(
        "idx_curation_actions_workspace_created",
        table_name="curation_actions",
    )
    op.drop_index("idx_analysis_runs_workspace_created", table_name="analysis_runs")
    op.drop_index("idx_measurements_workspace_time", table_name="measurements")
    op.drop_index("idx_data_sources_workspace_created", table_name="data_sources")
    op.drop_index("idx_uploaded_files_workspace_created", table_name="uploaded_files")
    op.drop_index("idx_runs_workspace_name", table_name="runs")
    op.drop_index("idx_runs_workspace_created", table_name="runs")
    op.drop_index("idx_experiments_workspace_name", table_name="experiments")

    for table_name in reversed(DIRECT_OWNER_TABLES):
        op.drop_constraint(
            f"uq_{table_name}_id_workspace",
            table_name,
            type_="unique",
        )
        op.drop_constraint(
            f"{table_name}_workspace_id_fkey",
            table_name,
            type_="foreignkey",
        )
        op.drop_column(table_name, "workspace_id")

    op.drop_index(
        "idx_workspace_memberships_workspace_active",
        table_name="workspace_memberships",
    )
    op.drop_index(
        "idx_workspace_memberships_user_active",
        table_name="workspace_memberships",
    )
    op.drop_index(
        "idx_workspace_memberships_service_active",
        table_name="workspace_memberships",
    )
    op.drop_table("workspace_memberships")
    op.drop_index("idx_workspaces_status", table_name="workspaces")
    op.drop_table("workspaces")


def _seed_workspace_roles() -> None:
    role_rows = sa.table(
        "roles",
        sa.column("name", sa.String()),
        sa.column("description", sa.Text()),
    )
    for name, description in WORKSPACE_ROLES:
        op.execute(
            postgresql.insert(role_rows)
            .values(name=name, description=description)
            .on_conflict_do_update(
                index_elements=[role_rows.c.name],
                set_={"description": description},
            )
        )


def _quarantine_legacy_data() -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text(
            """
            INSERT INTO workspaces (id, slug, name, status)
            VALUES (
                CAST(:workspace_id AS uuid),
                :slug,
                'Legacy Quarantine',
                'quarantined'
            )
            ON CONFLICT (slug) DO NOTHING
            """
        ),
        {
            "workspace_id": LEGACY_QUARANTINE_ID,
            "slug": LEGACY_QUARANTINE_SLUG,
        },
    )
    for table_name in DIRECT_OWNER_TABLES:
        connection.execute(
            sa.text(
                f"""
                UPDATE {table_name}
                SET workspace_id = CAST(:workspace_id AS uuid)
                WHERE workspace_id IS NULL
                """
            ),
            {"workspace_id": LEGACY_QUARANTINE_ID},
        )


def _assert_downgrade_safe() -> None:
    connection = op.get_bind()
    non_quarantine_exists = connection.execute(
        sa.text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM workspaces
                WHERE slug <> :quarantine_slug
            )
            """
        ),
        {"quarantine_slug": LEGACY_QUARANTINE_SLUG},
    ).scalar_one()
    if not non_quarantine_exists:
        return

    destructive = os.getenv(DESTRUCTIVE_DOWNGRADE_FLAG) == "1"
    confirmed = (
        os.getenv(DESTRUCTIVE_DOWNGRADE_CONFIRMATION)
        == DESTRUCTIVE_DOWNGRADE_CONFIRMATION_VALUE
    )
    if destructive and confirmed:
        return
    raise RuntimeError(
        "Workspace ownership downgrade refused: non-quarantine workspaces exist. "
        f"Set {DESTRUCTIVE_DOWNGRADE_FLAG}=1 and "
        f"{DESTRUCTIVE_DOWNGRADE_CONFIRMATION}="
        f"{DESTRUCTIVE_DOWNGRADE_CONFIRMATION_VALUE!r} to confirm ownership loss."
    )
