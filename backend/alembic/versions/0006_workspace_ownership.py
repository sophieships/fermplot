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
    _enforce_workspace_links()


def downgrade() -> None:
    """Remove nullable workspace ownership foundations."""
    _assert_downgrade_safe()
    _drop_workspace_links()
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
            .on_conflict_do_nothing(index_elements=[role_rows.c.name])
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


def _enforce_workspace_links() -> None:
    _replace_direct_foreign_keys()
    op.execute(
        """
        CREATE FUNCTION fermplot_check_derived_metric_workspace()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            expected_workspace uuid;
            linked_workspace uuid;
            linked_run_id uuid;
            result_analysis_run_id uuid;
        BEGIN
            SELECT workspace_id INTO expected_workspace
            FROM public.runs WHERE id = NEW.run_id
            FOR SHARE;

            IF NEW.analysis_run_id IS NOT NULL THEN
                SELECT run_id, workspace_id
                INTO linked_run_id, linked_workspace
                FROM public.analysis_runs WHERE id = NEW.analysis_run_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id
                   OR linked_workspace IS DISTINCT FROM expected_workspace THEN
                    RAISE EXCEPTION 'derived metric analysis run crosses run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.analysis_result_id IS NOT NULL THEN
                SELECT ar.id, ar.run_id, ar.workspace_id
                INTO result_analysis_run_id, linked_run_id, linked_workspace
                FROM public.analysis_results result
                JOIN public.analysis_runs ar ON ar.id = result.analysis_run_id
                WHERE result.id = NEW.analysis_result_id
                FOR SHARE OF result, ar;

                IF linked_run_id IS DISTINCT FROM NEW.run_id
                   OR linked_workspace IS DISTINCT FROM expected_workspace THEN
                    RAISE EXCEPTION 'derived metric result crosses run or workspace'
                        USING ERRCODE = '23514';
                END IF;
                IF NEW.analysis_run_id IS NOT NULL
                   AND result_analysis_run_id IS DISTINCT FROM NEW.analysis_run_id THEN
                    RAISE EXCEPTION 'derived metric result has another analysis run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_derived_metrics_workspace
        AFTER INSERT OR UPDATE ON public.derived_metrics
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_derived_metric_workspace();
        """
    )
    op.execute(
        """
        CREATE FUNCTION fermplot_check_process_phase_events()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            linked_run_id uuid;
        BEGIN
            IF NEW.start_event_id IS NOT NULL THEN
                SELECT run_id INTO linked_run_id
                FROM public.run_events WHERE id = NEW.start_event_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'phase start event belongs to another run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            IF NEW.end_event_id IS NOT NULL THEN
                SELECT run_id INTO linked_run_id
                FROM public.run_events WHERE id = NEW.end_event_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'phase end event belongs to another run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_process_phases_event_run
        AFTER INSERT OR UPDATE ON public.process_phases
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_process_phase_events();
        """
    )
    op.execute(
        """
        CREATE FUNCTION fermplot_check_raw_measurement_lineage()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            job_source_id uuid;
        BEGIN
            SELECT data_source_id INTO job_source_id
            FROM public.ingestion_jobs WHERE id = NEW.job_id
            FOR SHARE;
            IF job_source_id IS DISTINCT FROM NEW.data_source_id THEN
                RAISE EXCEPTION 'raw measurement job and source disagree'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_measurements_raw_lineage
        AFTER INSERT OR UPDATE ON public.measurements_raw
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_raw_measurement_lineage();

        CREATE FUNCTION fermplot_keep_ingestion_source()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.data_source_id IS DISTINCT FROM OLD.data_source_id THEN
                RAISE EXCEPTION 'ingestion job source is immutable'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_ingestion_jobs_immutable_source
        BEFORE UPDATE OF data_source_id ON public.ingestion_jobs
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_keep_ingestion_source();
        """
    )
    op.execute(
        """
        CREATE FUNCTION fermplot_check_normalized_measurement_lineage()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            raw_job_id uuid;
            raw_source_id uuid;
            job_source_id uuid;
            mapping_source_id uuid;
        BEGIN
            SELECT job_id, data_source_id
            INTO raw_job_id, raw_source_id
            FROM public.measurements_raw
            WHERE id = NEW.raw_measurement_id
            FOR SHARE;

            SELECT data_source_id INTO job_source_id
            FROM public.ingestion_jobs WHERE id = NEW.job_id
            FOR SHARE;

            IF raw_job_id IS DISTINCT FROM NEW.job_id
               OR raw_source_id IS DISTINCT FROM NEW.data_source_id
               OR job_source_id IS DISTINCT FROM NEW.data_source_id THEN
                RAISE EXCEPTION 'normalized measurement lineage disagrees'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.metric_mapping_id IS NOT NULL THEN
                SELECT data_source_id INTO mapping_source_id
                FROM public.metric_mappings WHERE id = NEW.metric_mapping_id
                FOR SHARE;
                IF mapping_source_id IS DISTINCT FROM NEW.data_source_id THEN
                    RAISE EXCEPTION 'normalized mapping belongs to another source'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_measurements_normalized_lineage
        AFTER INSERT OR UPDATE ON public.measurements_normalized
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_normalized_measurement_lineage();
        """
    )
    op.execute(
        """
        CREATE FUNCTION fermplot_check_sample_lineage()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            linked_run_id uuid;
        BEGIN
            IF NEW.data_source_id IS NOT NULL THEN
                SELECT run_id INTO linked_run_id
                FROM public.data_sources WHERE id = NEW.data_source_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'sample source belongs to another run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            IF NEW.run_event_id IS NOT NULL THEN
                SELECT run_id INTO linked_run_id
                FROM public.run_events WHERE id = NEW.run_event_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'sample event belongs to another run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_samples_run_lineage
        AFTER INSERT OR UPDATE ON public.samples
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_sample_lineage();
        """
    )
    op.execute(
        """
        CREATE FUNCTION fermplot_check_assay_lineage()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            linked_run_id uuid;
            expected_workspace uuid;
            measurement_workspace uuid;
        BEGIN
            SELECT run_id INTO linked_run_id
            FROM public.samples WHERE id = NEW.sample_id
            FOR SHARE;
            IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                RAISE EXCEPTION 'assay sample belongs to another run'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.data_source_id IS NOT NULL THEN
                SELECT run_id INTO linked_run_id
                FROM public.data_sources WHERE id = NEW.data_source_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'assay source belongs to another run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.measurement_id IS NOT NULL THEN
                SELECT run_id, workspace_id
                INTO linked_run_id, measurement_workspace
                FROM public.measurements WHERE id = NEW.measurement_id
                FOR SHARE;
                SELECT workspace_id INTO expected_workspace
                FROM public.runs WHERE id = NEW.run_id
                FOR SHARE;
                IF linked_run_id IS DISTINCT FROM NEW.run_id
                   OR measurement_workspace IS DISTINCT FROM expected_workspace THEN
                    RAISE EXCEPTION 'assay measurement belongs to another run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_assay_results_run_lineage
        AFTER INSERT OR UPDATE ON public.assay_results
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_assay_lineage();
        """
    )
    op.execute(
        """
        CREATE FUNCTION fermplot_check_curated_measurement_lineage()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            source_run_id uuid;
            source_workspace_id uuid;
        BEGIN
            IF NEW.normalized_measurement_id IS NOT NULL THEN
                SELECT source.run_id, source.workspace_id
                INTO source_run_id, source_workspace_id
                FROM public.measurements_normalized normalized
                JOIN public.data_sources source
                  ON source.id = normalized.data_source_id
                WHERE normalized.id = NEW.normalized_measurement_id
                FOR SHARE OF normalized, source;

                IF (
                    NEW.run_id IS NOT NULL
                    OR NEW.workspace_id IS NOT NULL
                ) AND (
                    NEW.run_id IS DISTINCT FROM source_run_id
                    OR NEW.workspace_id IS DISTINCT FROM source_workspace_id
                ) THEN
                    RAISE EXCEPTION
                        'curated measurement crosses normalized run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER trg_measurements_curated_lineage
        AFTER INSERT OR UPDATE ON public.measurements
        DEFERRABLE INITIALLY IMMEDIATE
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_check_curated_measurement_lineage();
        """
    )
    _protect_lineage_identity()
    _validate_existing_lineage()


def _protect_lineage_identity() -> None:
    op.execute(
        """
        CREATE FUNCTION fermplot_keep_lineage_identity()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            column_index integer;
            column_argument text;
            column_name text;
            allow_initial_assignment boolean;
            old_value text;
            new_value text;
        BEGIN
            FOR column_index IN 0..TG_NARGS - 1 LOOP
                column_argument := TG_ARGV[column_index];
                allow_initial_assignment := left(column_argument, 1) = '+';
                column_name := ltrim(column_argument, '+');
                old_value := to_jsonb(OLD) ->> column_name;
                new_value := to_jsonb(NEW) ->> column_name;
                IF new_value IS DISTINCT FROM old_value
                   AND NOT (
                        allow_initial_assignment
                        AND old_value IS NULL
                        AND new_value IS NOT NULL
                   ) THEN
                    RAISE EXCEPTION '% lineage column % is immutable',
                        TG_TABLE_NAME, column_name
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$;

        CREATE FUNCTION fermplot_keep_analysis_run_identity()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.run_id IS NOT DISTINCT FROM OLD.run_id THEN
                RETURN NEW;
            END IF;
            IF NEW.run_id IS NULL
               AND OLD.run_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1 FROM public.runs WHERE id = OLD.run_id
               ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'analysis run lineage column run_id is immutable'
                USING ERRCODE = '23514';
        END;
        $$;

        CREATE TRIGGER trg_analysis_runs_immutable_run
        BEFORE UPDATE OF run_id ON public.analysis_runs
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_keep_analysis_run_identity();

        CREATE FUNCTION fermplot_keep_normalized_mapping_identity()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.metric_mapping_id IS NOT DISTINCT FROM OLD.metric_mapping_id THEN
                RETURN NEW;
            END IF;
            IF OLD.metric_mapping_id IS NULL
               AND NEW.metric_mapping_id IS NOT NULL THEN
                RETURN NEW;
            END IF;
            IF NEW.metric_mapping_id IS NULL
               AND OLD.metric_mapping_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                    FROM public.metric_mappings
                    WHERE id = OLD.metric_mapping_id
               ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION
                'normalized measurement mapping identity is immutable'
                USING ERRCODE = '23514';
        END;
        $$;

        CREATE TRIGGER trg_measurements_normalized_immutable_mapping
        BEFORE UPDATE OF metric_mapping_id
        ON public.measurements_normalized
        FOR EACH ROW
        EXECUTE FUNCTION fermplot_keep_normalized_mapping_identity();
        """
    )
    immutable_columns = (
        ("experiments", ("workspace_id",)),
        ("runs", ("workspace_id",)),
        ("uploaded_files", ("workspace_id",)),
        ("data_sources", ("workspace_id", "run_id")),
        ("measurements", ("workspace_id", "+run_id")),
        ("analysis_runs", ("workspace_id",)),
        ("curation_actions", ("workspace_id",)),
        ("analysis_results", ("analysis_run_id",)),
        ("derived_metrics", ("run_id",)),
        ("run_events", ("run_id",)),
        ("process_phases", ("run_id",)),
        ("run_metrics", ("run_id",)),
        ("metric_mappings", ("data_source_id",)),
        ("measurements_raw", ("job_id", "data_source_id")),
        (
            "measurements_normalized",
            (
                "raw_measurement_id",
                "job_id",
                "data_source_id",
            ),
        ),
        ("samples", ("run_id",)),
        ("assay_results", ("sample_id", "run_id")),
    )
    for table_name, column_names in immutable_columns:
        columns = ", ".join(
            column_name.removeprefix("+") for column_name in column_names
        )
        arguments = ", ".join(f"'{column_name}'" for column_name in column_names)
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_immutable_lineage
            BEFORE UPDATE OF {columns} ON {table_name}
            FOR EACH ROW
            EXECUTE FUNCTION fermplot_keep_lineage_identity({arguments})
            """
        )


def _validate_existing_lineage() -> None:
    validations = (
        (
            "derived metric",
            """
            SELECT metric.id
            FROM public.derived_metrics metric
            JOIN public.runs run ON run.id = metric.run_id
            LEFT JOIN public.analysis_runs analysis
              ON analysis.id = metric.analysis_run_id
            LEFT JOIN public.analysis_results result
              ON result.id = metric.analysis_result_id
            LEFT JOIN public.analysis_runs result_analysis
              ON result_analysis.id = result.analysis_run_id
            WHERE (
                analysis.id IS NOT NULL
                AND (
                    analysis.run_id IS DISTINCT FROM metric.run_id
                    OR analysis.workspace_id IS DISTINCT FROM run.workspace_id
                )
            ) OR (
                result.id IS NOT NULL
                AND (
                    result_analysis.run_id IS DISTINCT FROM metric.run_id
                    OR result_analysis.workspace_id
                        IS DISTINCT FROM run.workspace_id
                    OR (
                        analysis.id IS NOT NULL
                        AND result.analysis_run_id
                            IS DISTINCT FROM metric.analysis_run_id
                    )
                )
            )
            LIMIT 1
            """,
        ),
        (
            "process phase",
            """
            SELECT phase.id
            FROM public.process_phases phase
            LEFT JOIN public.run_events start_event
              ON start_event.id = phase.start_event_id
            LEFT JOIN public.run_events end_event
              ON end_event.id = phase.end_event_id
            WHERE (
                start_event.id IS NOT NULL
                AND start_event.run_id IS DISTINCT FROM phase.run_id
            ) OR (
                end_event.id IS NOT NULL
                AND end_event.run_id IS DISTINCT FROM phase.run_id
            )
            LIMIT 1
            """,
        ),
        (
            "raw measurement",
            """
            SELECT raw.id
            FROM public.measurements_raw raw
            JOIN public.ingestion_jobs job ON job.id = raw.job_id
            WHERE job.data_source_id IS DISTINCT FROM raw.data_source_id
            LIMIT 1
            """,
        ),
        (
            "normalized measurement",
            """
            SELECT normalized.id
            FROM public.measurements_normalized normalized
            JOIN public.measurements_raw raw
              ON raw.id = normalized.raw_measurement_id
            JOIN public.ingestion_jobs job ON job.id = normalized.job_id
            LEFT JOIN public.metric_mappings mapping
              ON mapping.id = normalized.metric_mapping_id
            WHERE raw.job_id IS DISTINCT FROM normalized.job_id
               OR raw.data_source_id
                    IS DISTINCT FROM normalized.data_source_id
               OR job.data_source_id
                    IS DISTINCT FROM normalized.data_source_id
               OR (
                    mapping.id IS NOT NULL
                    AND mapping.data_source_id
                        IS DISTINCT FROM normalized.data_source_id
               )
            LIMIT 1
            """,
        ),
        (
            "sample",
            """
            SELECT sample.id
            FROM public.samples sample
            LEFT JOIN public.data_sources source
              ON source.id = sample.data_source_id
            LEFT JOIN public.run_events event
              ON event.id = sample.run_event_id
            WHERE (
                source.id IS NOT NULL
                AND source.run_id IS DISTINCT FROM sample.run_id
            ) OR (
                event.id IS NOT NULL
                AND event.run_id IS DISTINCT FROM sample.run_id
            )
            LIMIT 1
            """,
        ),
        (
            "assay result",
            """
            SELECT assay.id
            FROM public.assay_results assay
            JOIN public.samples sample ON sample.id = assay.sample_id
            JOIN public.runs run ON run.id = assay.run_id
            LEFT JOIN public.data_sources source
              ON source.id = assay.data_source_id
            LEFT JOIN public.measurements measurement
              ON measurement.id = assay.measurement_id
            WHERE sample.run_id IS DISTINCT FROM assay.run_id
               OR (
                    source.id IS NOT NULL
                    AND source.run_id IS DISTINCT FROM assay.run_id
               )
               OR (
                    measurement.id IS NOT NULL
                    AND (
                        measurement.run_id IS DISTINCT FROM assay.run_id
                        OR measurement.workspace_id
                            IS DISTINCT FROM run.workspace_id
                    )
               )
            LIMIT 1
            """,
        ),
        (
            "curated measurement",
            """
            SELECT measurement.id
            FROM public.measurements measurement
            JOIN public.measurements_normalized normalized
              ON normalized.id = measurement.normalized_measurement_id
            JOIN public.data_sources source
              ON source.id = normalized.data_source_id
            WHERE (
                measurement.run_id IS NOT NULL
                OR measurement.workspace_id IS NOT NULL
            ) AND (
                measurement.run_id IS DISTINCT FROM source.run_id
                OR measurement.workspace_id
                    IS DISTINCT FROM source.workspace_id
            )
            LIMIT 1
            """,
        ),
    )
    connection = op.get_bind()
    for label, statement in validations:
        invalid_id = connection.execute(sa.text(statement)).scalar_one_or_none()
        if invalid_id is not None:
            raise RuntimeError(
                f"Workspace migration found contradictory {label} lineage "
                f"at row {invalid_id}"
            )


def _replace_direct_foreign_keys() -> None:
    replacements = (
        (
            "runs",
            "runs_experiment_id_fkey",
            ["experiment_id", "workspace_id"],
            "experiments",
            ["id", "workspace_id"],
            "SET NULL (experiment_id)",
        ),
        (
            "data_sources",
            "data_sources_run_id_fkey",
            ["run_id", "workspace_id"],
            "runs",
            ["id", "workspace_id"],
            "CASCADE",
        ),
        (
            "data_sources",
            "data_sources_uploaded_file_id_fkey",
            ["uploaded_file_id", "workspace_id"],
            "uploaded_files",
            ["id", "workspace_id"],
            "SET NULL (uploaded_file_id)",
        ),
        (
            "measurements",
            "measurements_run_id_fkey",
            ["run_id", "workspace_id"],
            "runs",
            ["id", "workspace_id"],
            "RESTRICT",
        ),
        (
            "measurements",
            "measurements_file_id_fkey",
            ["file_id", "workspace_id"],
            "uploaded_files",
            ["id", "workspace_id"],
            None,
        ),
        (
            "analysis_runs",
            "analysis_runs_run_id_fkey",
            ["run_id", "workspace_id"],
            "runs",
            ["id", "workspace_id"],
            "SET NULL (run_id)",
        ),
        (
            "analysis_runs",
            "analysis_runs_uploaded_file_id_fkey",
            ["uploaded_file_id", "workspace_id"],
            "uploaded_files",
            ["id", "workspace_id"],
            "SET NULL (uploaded_file_id)",
        ),
        (
            "curation_actions",
            "curation_actions_reversed_action_id_fkey",
            ["reversed_action_id", "workspace_id"],
            "curation_actions",
            ["id", "workspace_id"],
            "SET NULL (reversed_action_id)",
        ),
        (
            "curation_actions",
            "curation_actions_reversed_by_action_id_fkey",
            ["reversed_by_action_id", "workspace_id"],
            "curation_actions",
            ["id", "workspace_id"],
            "SET NULL (reversed_by_action_id)",
        ),
    )
    for (
        table_name,
        constraint_name,
        local_columns,
        remote_table,
        remote_columns,
        ondelete,
    ) in replacements:
        op.drop_constraint(
            constraint_name,
            table_name,
            type_="foreignkey",
        )
        if ondelete and ondelete.startswith("SET NULL ("):
            local_sql = ", ".join(local_columns)
            remote_sql = ", ".join(remote_columns)
            op.execute(
                f"""
                ALTER TABLE {table_name}
                ADD CONSTRAINT {constraint_name}
                FOREIGN KEY ({local_sql})
                REFERENCES {remote_table} ({remote_sql})
                ON DELETE {ondelete}
                """
            )
        else:
            op.create_foreign_key(
                constraint_name,
                table_name,
                remote_table,
                local_columns,
                remote_columns,
                ondelete=ondelete,
            )


def _drop_workspace_links() -> None:
    for table_name in (
        "experiments",
        "runs",
        "uploaded_files",
        "data_sources",
        "measurements",
        "analysis_runs",
        "curation_actions",
        "analysis_results",
        "derived_metrics",
        "run_events",
        "process_phases",
        "run_metrics",
        "metric_mappings",
        "measurements_raw",
        "measurements_normalized",
        "samples",
        "assay_results",
    ):
        op.execute(
            f"DROP TRIGGER IF EXISTS "
            f"trg_{table_name}_immutable_lineage ON {table_name}"
        )
    op.execute("DROP FUNCTION IF EXISTS fermplot_keep_lineage_identity()")

    for table_name, trigger_name, function_name in (
        (
            "measurements",
            "trg_measurements_curated_lineage",
            "fermplot_check_curated_measurement_lineage",
        ),
        (
            "assay_results",
            "trg_assay_results_run_lineage",
            "fermplot_check_assay_lineage",
        ),
        ("samples", "trg_samples_run_lineage", "fermplot_check_sample_lineage"),
        (
            "measurements_normalized",
            "trg_measurements_normalized_lineage",
            "fermplot_check_normalized_measurement_lineage",
        ),
        (
            "measurements_raw",
            "trg_measurements_raw_lineage",
            "fermplot_check_raw_measurement_lineage",
        ),
        (
            "ingestion_jobs",
            "trg_ingestion_jobs_immutable_source",
            "fermplot_keep_ingestion_source",
        ),
        (
            "process_phases",
            "trg_process_phases_event_run",
            "fermplot_check_process_phase_events",
        ),
        (
            "derived_metrics",
            "trg_derived_metrics_workspace",
            "fermplot_check_derived_metric_workspace",
        ),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name} ON {table_name}")
        op.execute(f"DROP FUNCTION IF EXISTS {function_name}()")

    op.execute(
        "DROP TRIGGER IF EXISTS "
        "trg_analysis_runs_immutable_run ON analysis_runs"
    )
    op.execute("DROP FUNCTION IF EXISTS fermplot_keep_analysis_run_identity()")
    op.execute(
        "DROP TRIGGER IF EXISTS "
        "trg_measurements_normalized_immutable_mapping "
        "ON measurements_normalized"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "fermplot_keep_normalized_mapping_identity()"
    )

    original_foreign_keys = (
        (
            "curation_actions",
            "curation_actions_reversed_by_action_id_fkey",
            ["reversed_by_action_id"],
            "curation_actions",
            ["id"],
            "SET NULL",
        ),
        (
            "curation_actions",
            "curation_actions_reversed_action_id_fkey",
            ["reversed_action_id"],
            "curation_actions",
            ["id"],
            "SET NULL",
        ),
        (
            "analysis_runs",
            "analysis_runs_uploaded_file_id_fkey",
            ["uploaded_file_id"],
            "uploaded_files",
            ["id"],
            "SET NULL",
        ),
        (
            "analysis_runs",
            "analysis_runs_run_id_fkey",
            ["run_id"],
            "runs",
            ["id"],
            "SET NULL",
        ),
        (
            "measurements",
            "measurements_file_id_fkey",
            ["file_id"],
            "uploaded_files",
            ["id"],
            None,
        ),
        (
            "measurements",
            "measurements_run_id_fkey",
            ["run_id"],
            "runs",
            ["id"],
            "SET NULL",
        ),
        (
            "data_sources",
            "data_sources_uploaded_file_id_fkey",
            ["uploaded_file_id"],
            "uploaded_files",
            ["id"],
            "SET NULL",
        ),
        (
            "data_sources",
            "data_sources_run_id_fkey",
            ["run_id"],
            "runs",
            ["id"],
            "CASCADE",
        ),
        (
            "runs",
            "runs_experiment_id_fkey",
            ["experiment_id"],
            "experiments",
            ["id"],
            "SET NULL",
        ),
    )
    for (
        table_name,
        constraint_name,
        local_columns,
        remote_table,
        remote_columns,
        ondelete,
    ) in original_foreign_keys:
        op.drop_constraint(
            constraint_name,
            table_name,
            type_="foreignkey",
        )
        op.create_foreign_key(
            constraint_name,
            table_name,
            remote_table,
            local_columns,
            remote_columns,
            ondelete=ondelete,
        )
