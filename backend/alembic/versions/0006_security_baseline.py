"""Add audit_logs table and create fermplot_app role.

Revision ID: 0006
Revises: 0005
Create Date: 2026-01-20 00:00:01

Adds audit_logs table for security/compliance tracking and creates
the fermplot_app role with limited permissions (no UPDATE/DELETE on audit_logs).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create audit_logs table and configure DB role permissions."""
    # Create audit_logs table
    op.create_table(
        'audit_logs',
        sa.Column('id', sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            'event_time',
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False
        ),
        sa.Column('actor', sa.String(255), nullable=False, server_default='system'),
        sa.Column('action', sa.String(50), nullable=False),
        sa.Column('target_type', sa.String(50), nullable=False),
        sa.Column('target_id', sa.String(64), nullable=True),
        sa.Column('before_json', postgresql.JSONB, nullable=True),
        sa.Column('after_json', postgresql.JSONB, nullable=True),
        sa.Column('request_id', sa.String(64), nullable=True),
        sa.Column('ip_address', sa.String(45), nullable=True),
        sa.Column('user_agent', sa.String(255), nullable=True),
    )

    # Create index for common queries
    op.create_index(
        'idx_audit_logs_event_time',
        'audit_logs',
        ['event_time'],
        postgresql_using='btree'
    )
    op.create_index(
        'idx_audit_logs_target',
        'audit_logs',
        ['target_type', 'target_id'],
        postgresql_using='btree'
    )

    # Create fermplot_app role with limited permissions
    # Note: This requires the migration to run as a superuser or owner role
    # The role creation is idempotent (won't fail if role exists)
    # Password must be set manually after migration:
    #   ALTER ROLE fermplot_app WITH PASSWORD 'secure-password-here';
    op.execute("""
        DO $$
        BEGIN
            -- Create role if it doesn't exist (password set separately for security)
            IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'fermplot_app') THEN
                CREATE ROLE fermplot_app WITH LOGIN;
            END IF;
        END
        $$;
    """)

    # Grant schema usage
    op.execute("GRANT USAGE ON SCHEMA public TO fermplot_app;")

    # Grant full access to existing tables (except audit_logs)
    op.execute("""
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO fermplot_app;
    """)

    # Restrict audit_logs to INSERT, SELECT only (append-only)
    op.execute("REVOKE UPDATE, DELETE ON audit_logs FROM fermplot_app;")

    # Grant sequence usage for auto-increment
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO fermplot_app;")

    # Set default privileges for future tables
    op.execute("""
        ALTER DEFAULT PRIVILEGES IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO fermplot_app;
    """)
    op.execute("""
        ALTER DEFAULT PRIVILEGES IN SCHEMA public
        GRANT USAGE, SELECT ON SEQUENCES TO fermplot_app;
    """)


def downgrade() -> None:
    """Drop audit_logs table and revoke role permissions."""
    # Revoke default privileges
    op.execute("""
        ALTER DEFAULT PRIVILEGES IN SCHEMA public
        REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM fermplot_app;
    """)
    op.execute("""
        ALTER DEFAULT PRIVILEGES IN SCHEMA public
        REVOKE USAGE, SELECT ON SEQUENCES FROM fermplot_app;
    """)

    # Revoke existing grants
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM fermplot_app;")
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM fermplot_app;")
    op.execute("REVOKE USAGE ON SCHEMA public FROM fermplot_app;")

    # Drop role (will fail if role owns objects - intentional safety)
    op.execute("""
        DO $$
        BEGIN
            DROP ROLE IF EXISTS fermplot_app;
        EXCEPTION WHEN dependent_objects_still_exist THEN
            RAISE NOTICE 'Role fermplot_app not dropped - objects still depend on it';
        END
        $$;
    """)

    # Drop indexes
    op.drop_index('idx_audit_logs_target', table_name='audit_logs')
    op.drop_index('idx_audit_logs_event_time', table_name='audit_logs')

    # Drop table
    op.drop_table('audit_logs')
