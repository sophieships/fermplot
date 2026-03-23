"""Add identity foundation tables for principals and roles.

Revision ID: 87e844d44a9f
Revises: 0010
Create Date: 2026-03-22 01:06:37.265307
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '87e844d44a9f'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create identity tables and seed the locked RBAC roles."""
    op.create_table(
        'users',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()'),
        ),
        sa.Column('email', sa.String(255), nullable=False, unique=True),
        sa.Column('display_name', sa.String(255), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
        sa.Column(
            'updated_at',
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
    )

    op.create_table(
        'roles',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()'),
        ),
        sa.Column('name', sa.String(50), nullable=False, unique=True),
        sa.Column('description', sa.Text(), nullable=True),
    )

    op.create_table(
        'service_principals',
        sa.Column(
            'id',
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text('uuid_generate_v4()'),
        ),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('api_key_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column(
            'created_at',
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
        sa.Column(
            'updated_at',
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
    )

    op.create_table(
        'user_roles',
        sa.Column(
            'user_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('users.id', ondelete='CASCADE'),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            'role_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('roles.id', ondelete='CASCADE'),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            'assigned_at',
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
        sa.Column('assigned_by', postgresql.UUID(as_uuid=True), nullable=True),
    )

    op.create_index('idx_user_roles_role_id', 'user_roles', ['role_id'], postgresql_using='btree')

    op.execute("""
        INSERT INTO roles (name, description)
        VALUES
            ('admin', 'Full administrative access across the platform'),
            ('scientist', 'Scientific analysis and data interpretation access'),
            ('technician', 'Operational data entry and run execution access'),
            ('viewer', 'Read-only access to platform data')
    """)

    op.create_table(
        'service_principal_roles',
        sa.Column(
            'service_principal_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('service_principals.id', ondelete='CASCADE'),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            'role_id',
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey('roles.id', ondelete='CASCADE'),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            'assigned_at',
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
        sa.Column('assigned_by', postgresql.UUID(as_uuid=True), nullable=True),
    )

    op.create_index(
        'idx_service_principal_roles_role_id',
        'service_principal_roles',
        ['role_id'],
        postgresql_using='btree',
    )

    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fermplot_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON users TO fermplot_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON roles TO fermplot_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON user_roles TO fermplot_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON service_principals TO fermplot_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON service_principal_roles TO fermplot_app;
            END IF;
        END $$;
    """)


def downgrade() -> None:
    """Drop identity tables and seeded role data."""
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fermplot_app') THEN
                REVOKE ALL PRIVILEGES ON service_principal_roles FROM fermplot_app;
                REVOKE ALL PRIVILEGES ON service_principals FROM fermplot_app;
                REVOKE ALL PRIVILEGES ON user_roles FROM fermplot_app;
                REVOKE ALL PRIVILEGES ON roles FROM fermplot_app;
                REVOKE ALL PRIVILEGES ON users FROM fermplot_app;
            END IF;
        END $$;
    """)

    op.drop_index('idx_service_principal_roles_role_id', table_name='service_principal_roles')
    op.drop_table('service_principal_roles')
    op.drop_index('idx_user_roles_role_id', table_name='user_roles')
    op.drop_table('user_roles')
    op.drop_table('service_principals')
    op.drop_table('roles')
    op.drop_table('users')
