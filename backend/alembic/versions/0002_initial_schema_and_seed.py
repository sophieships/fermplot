"""initial schema and seed reference data

Revision ID: 0002
Revises: 0001
Create Date: 2025-09-04 00:00:01
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Extensions
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp";')
    op.execute('CREATE EXTENSION IF NOT EXISTS "pg_trgm";')
    op.execute('CREATE EXTENSION IF NOT EXISTS "btree_gist";')

    # Enums (idempotent creation via DO blocks to avoid DuplicateObject on reruns)
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'instrument_status') THEN
        CREATE TYPE instrument_status AS ENUM ('active','maintenance','retired','calibration');
      END IF;
    END $$;
    """)
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'experiment_status') THEN
        CREATE TYPE experiment_status AS ENUM ('planned','running','completed','failed','cancelled');
      END IF;
    END $$;
    """)
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'run_status') THEN
        CREATE TYPE run_status AS ENUM ('running','completed','failed','aborted');
      END IF;
    END $$;
    """)
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'quality_flag') THEN
        CREATE TYPE quality_flag AS ENUM ('good','suspect','bad');
      END IF;
    END $$;
    """)
    op.execute("""
    DO $$ BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'user_role') THEN
        CREATE TYPE user_role AS ENUM ('admin','scientist','operator','viewer');
      END IF;
    END $$;
    """)

    # Reference tables
    op.create_table(
        'units',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('symbol', sa.String(20), nullable=False, unique=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('unit_type', sa.String(50), nullable=False),
        sa.Column('conversion_factor', sa.Numeric(15, 6), nullable=True),
        sa.Column('base_unit_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('units.id'), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
    )
    op.create_index('idx_units_type', 'units', ['unit_type'])

    op.create_table(
        'measurement_types',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('code', sa.String(50), nullable=False, unique=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('default_unit_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('units.id')),
        sa.Column('data_type', sa.String(20), nullable=False, server_default='numeric'),
        sa.Column('valid_range_min', sa.Numeric(15, 6), nullable=True),
        sa.Column('valid_range_max', sa.Numeric(15, 6), nullable=True),
        sa.Column('metadata_schema', postgresql.JSONB, nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint("data_type IN ('numeric','text','binary','json')", name='chk_measurement_types_data_type'),
    )
    op.create_index('idx_measurement_types_code', 'measurement_types', ['code'])

    op.create_table(
        'instrument_types',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('manufacturer', sa.String(100), nullable=False),
        sa.Column('model', sa.String(100), nullable=False),
        sa.Column('category', sa.String(50), nullable=False),
        sa.Column('capabilities', postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('specifications', postgresql.JSONB, nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.UniqueConstraint('manufacturer', 'model', name='uq_instrument_types_make_model'),
    )
    op.create_index('idx_instrument_types_category', 'instrument_types', ['category'])

    # Organizational entities
    op.create_table(
        'users',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('username', sa.String(50), nullable=False, unique=True),
        sa.Column('email', sa.String(255), nullable=False, unique=True),
        sa.Column('first_name', sa.String(100), nullable=False),
        sa.Column('last_name', sa.String(100), nullable=False),
        sa.Column('role', sa.Enum('admin','scientist','operator','viewer', name='user_role', create_type=False), nullable=False, server_default='operator'),
        sa.Column('department', sa.String(100), nullable=True),
        sa.Column('is_active', sa.Boolean, nullable=False, server_default=sa.text('true')),
        sa.Column('password_hash', sa.String(255), nullable=False),
        sa.Column('last_login', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
    )
    op.create_index('idx_users_email', 'users', ['email'])
    op.create_index('idx_users_role', 'users', ['role'])

    op.create_table(
        'facilities',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('location', sa.String(200), nullable=False),
        sa.Column('facility_type', sa.String(50), nullable=False),
        sa.Column('capacity_info', postgresql.JSONB, nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint("facility_type IN ('lab','pilot_plant','production')", name='chk_facility_type'),
    )

    # Instruments
    op.create_table(
        'instruments',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('serial_number', sa.String(100), nullable=False, unique=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('instrument_type_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('instrument_types.id'), nullable=False),
        sa.Column('facility_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('facilities.id'), nullable=False),
        sa.Column('location_detail', sa.String(200), nullable=True),
        sa.Column('status', sa.Enum('active','maintenance','retired','calibration', name='instrument_status', create_type=False), nullable=False, server_default='active'),
        sa.Column('installation_date', sa.Date, nullable=True),
        sa.Column('last_calibration_date', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('calibration_due_date', sa.Date, nullable=True),
        sa.Column('maintenance_schedule', postgresql.JSONB, nullable=True),
        sa.Column('connection_config', postgresql.JSONB, nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
    )
    op.create_index('idx_instruments_status', 'instruments', ['status'])
    op.create_index('idx_instruments_facility', 'instruments', ['facility_id'])
    op.create_index('idx_instruments_calibration_due', 'instruments', ['calibration_due_date'])

    op.create_table(
        'instrument_calibrations',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('instrument_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('instruments.id', ondelete='CASCADE'), nullable=False),
        sa.Column('calibrated_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('calibration_date', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('calibration_type', sa.String(50), nullable=False),
        sa.Column('reference_standards', postgresql.JSONB, nullable=True),
        sa.Column('calibration_data', postgresql.JSONB, nullable=True),
        sa.Column('certificate_url', sa.Text, nullable=True),
        sa.Column('next_calibration_due', sa.Date, nullable=True),
        sa.Column('notes', sa.Text, nullable=True),
        sa.Column('is_valid', sa.Boolean, nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint("calibration_type IN ('routine','after_maintenance','verification','initial')", name='chk_calibration_type'),
    )
    op.create_index('idx_calibrations_instrument_date', 'instrument_calibrations', ['instrument_id', sa.text('calibration_date DESC')])

    # Experimental framework
    op.create_table(
        'projects',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('project_code', sa.String(50), nullable=True, unique=True),
        sa.Column('principal_investigator_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('team_members', postgresql.ARRAY(postgresql.UUID(as_uuid=True)), nullable=True, server_default=sa.text("'{}'::uuid[]")),
        sa.Column('start_date', sa.Date, nullable=True),
        sa.Column('end_date', sa.Date, nullable=True),
        sa.Column('budget', sa.Numeric(12, 2), nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('tags', postgresql.ARRAY(sa.Text), nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint("status IN ('planning','active','completed','cancelled','on_hold')", name='chk_project_status'),
    )
    op.create_index('idx_projects_status', 'projects', ['status'])
    op.create_index('idx_projects_pi', 'projects', ['principal_investigator_id'])

    op.create_table(
        'experiments',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('experiment_id', sa.String(50), nullable=False, unique=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('description', sa.Text, nullable=True),
        sa.Column('project_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('projects.id'), nullable=False),
        sa.Column('protocol_version', sa.String(20), nullable=True),
        sa.Column('protocol_document', postgresql.JSONB, nullable=True),
        sa.Column('objective', sa.Text, nullable=True),
        sa.Column('hypothesis', sa.Text, nullable=True),
        sa.Column('planned_start_date', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('actual_start_date', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('planned_end_date', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('actual_end_date', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('status', sa.Enum('planned','running','completed','failed','cancelled', name='experiment_status', create_type=False), nullable=False, server_default='planned'),
        sa.Column('tags', postgresql.ARRAY(sa.Text), nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('approved_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approval_date', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint("(planned_end_date IS NULL OR planned_start_date IS NULL OR planned_end_date > planned_start_date) AND (actual_end_date IS NULL OR actual_start_date IS NULL OR actual_end_date > actual_start_date)", name='chk_experiment_dates'),
    )
    op.create_index('idx_experiments_project_status', 'experiments', ['project_id', 'status'])
    op.create_index('idx_experiments_dates', 'experiments', ['actual_start_date', 'actual_end_date'])
    op.create_index('idx_experiments_tags', 'experiments', ['tags'], postgresql_using='gin')

    op.create_table(
        'experiment_runs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('run_id', sa.String(50), nullable=False),
        sa.Column('experiment_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('experiments.id'), nullable=False),
        sa.Column('bioreactor_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('instruments.id'), nullable=True),
        sa.Column('operator_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('start_time', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('end_time', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('run_conditions', postgresql.JSONB, nullable=True),
        sa.Column('initial_conditions', postgresql.JSONB, nullable=True),
        sa.Column('final_conditions', postgresql.JSONB, nullable=True),
        sa.Column('status', sa.Enum('running','completed','failed','aborted', name='run_status', create_type=False), nullable=False, server_default='running'),
        sa.Column('notes', sa.Text, nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint('end_time IS NULL OR end_time > start_time', name='chk_run_times'),
        sa.UniqueConstraint('experiment_id', 'run_id', name='uq_experiment_run'),
    )
    op.create_index('idx_runs_experiment_time', 'experiment_runs', ['experiment_id', 'start_time'])
    op.create_index('idx_runs_status', 'experiment_runs', ['status'])

    # Samples
    op.create_table(
        'samples',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('sample_id', sa.String(50), nullable=False, unique=True),
        sa.Column('experiment_run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('experiment_runs.id'), nullable=False),
        sa.Column('sample_type', sa.String(50), nullable=False),
        sa.Column('collection_time', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('collected_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('collection_method', sa.String(100), nullable=True),
        sa.Column('volume_collected', sa.Numeric(10, 3), nullable=True),
        sa.Column('volume_unit_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('units.id'), nullable=True),
        sa.Column('storage_location', sa.String(200), nullable=True),
        sa.Column('storage_conditions', sa.String(100), nullable=True),
        sa.Column('parent_sample_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('samples.id'), nullable=True),
        sa.Column('chain_of_custody', postgresql.JSONB, nullable=True, server_default=sa.text("'[]'::jsonb")),
        sa.Column('notes', sa.Text, nullable=True),
        sa.Column('metadata', postgresql.JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.CheckConstraint("sample_type IN ('culture','supernatant','cell_pellet','feed','product','waste')", name='chk_sample_type'),
    )
    op.create_index('idx_samples_run_time', 'samples', ['experiment_run_id', 'collection_time'])
    op.create_index('idx_samples_type_time', 'samples', ['sample_type', 'collection_time'])
    op.create_index('idx_samples_parent', 'samples', ['parent_sample_id'])

    op.create_table(
        'sample_preparations',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('sample_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('samples.id', ondelete='CASCADE'), nullable=False),
        sa.Column('preparation_type', sa.String(50), nullable=False),
        sa.Column('preparation_method', sa.Text, nullable=True),
        sa.Column('prepared_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('preparation_time', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('dilution_factor', sa.Numeric(10, 3), nullable=True),
        sa.Column('volume_prepared', sa.Numeric(10, 3), nullable=True),
        sa.Column('volume_unit_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('units.id'), nullable=True),
        sa.Column('reagents_used', postgresql.JSONB, nullable=True),
        sa.Column('notes', sa.Text, nullable=True),
        sa.CheckConstraint("preparation_type IN ('dilution','filtration','extraction','centrifugation','homogenization')", name='chk_prep_type'),
    )
    op.create_index('idx_sample_preps_sample', 'sample_preparations', ['sample_id'])

    # Combined measurements table
    op.create_table(
        'measurements',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('uuid_generate_v4()')),
        sa.Column('experiment_run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('experiment_runs.id'), nullable=True),
        sa.Column('instrument_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('instruments.id'), nullable=True),
        sa.Column('sample_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('samples.id'), nullable=True),
        sa.Column('measurement_type_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('measurement_types.id'), nullable=False),
        sa.Column('time', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('unit_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('units.id'), nullable=True),
        sa.Column('quality', sa.Enum('good','suspect','bad', name='quality_flag', create_type=False), nullable=False, server_default='good'),
        sa.Column('metadata', postgresql.JSONB, nullable=True),
        sa.Column('value_numeric', sa.Float, nullable=True),
        sa.Column('value_text', sa.Text, nullable=True),
        sa.Column('value_json', postgresql.JSONB, nullable=True),
        sa.Column('binary_data', sa.LargeBinary, nullable=True),
        sa.CheckConstraint(
            "((value_numeric IS NOT NULL)::int + (value_text IS NOT NULL)::int + (value_json IS NOT NULL)::int + (binary_data IS NOT NULL)::int) >= 1",
            name='chk_measurements_has_value'
        ),
    )
    op.create_index('idx_measurements_run_time', 'measurements', ['experiment_run_id', sa.text('time DESC')])
    op.create_index('idx_measurements_instrument_time', 'measurements', ['instrument_id', sa.text('time DESC')])
    op.create_index('idx_measurements_type_time', 'measurements', ['measurement_type_id', sa.text('time DESC')])
    op.create_index('idx_measurements_metadata_gin', 'measurements', ['metadata'], postgresql_using='gin')

    # Seed units
    op.execute("""
        INSERT INTO units (symbol, name, unit_type)
        VALUES
          ('%', 'percent', 'dimensionless'),
          ('kg', 'kilogram', 'mass'),
          ('mmol/L*hr', 'millimoles per liter per hour', 'rate_density'),
          ('C', 'degree Celsius', 'temperature'),
          ('RPM', 'revolutions per minute', 'rotational_speed'),
          ('L', 'liter', 'volume'),
          ('g/L', 'grams per liter', 'concentration'),
          ('g/L/h', 'grams per liter per hour', 'productivity'),
          ('1', 'dimensionless', 'dimensionless')
        ON CONFLICT (symbol) DO NOTHING;
    """)

    # Seed measurement_types (using subqueries to resolve default unit)
    op.execute("""
        INSERT INTO measurement_types (code, name, description, default_unit_id, data_type, valid_range_min, valid_range_max)
        VALUES
          ('od_600', 'Optical density at 600 nm', NULL, (SELECT id FROM units WHERE symbol='1'), 'numeric', NULL, NULL),
          ('product', 'Cumulative product mass', NULL, (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL),
          ('do', 'Dissolved oxygen', NULL, (SELECT id FROM units WHERE symbol='%'), 'numeric', NULL, NULL),
          ('glucose_delivered', 'Glucose delivered', NULL, (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL),
          ('feed_delivered', 'Feed delivered', NULL, (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL),
          ('cer', 'CO2 evolution rate', NULL, (SELECT id FROM units WHERE symbol='mmol/L*hr'), 'numeric', NULL, NULL),
          ('vessel_weight', 'Vessel weight', NULL, (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL),
          ('ph', 'Acidity (pH)', NULL, (SELECT id FROM units WHERE symbol='1'), 'numeric', 0, 14),
          ('temperature', 'Temperature', NULL, (SELECT id FROM units WHERE symbol='C'), 'numeric', NULL, NULL),
          ('agitation', 'Agitation rate', NULL, (SELECT id FROM units WHERE symbol='RPM'), 'numeric', NULL, NULL),
          ('base_weight', 'Base weight', NULL, (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL),
          ('vessel_volume', 'Vessel volume', NULL, (SELECT id FROM units WHERE symbol='L'), 'numeric', NULL, NULL),
          ('glucose', 'Glucose concentration', NULL, (SELECT id FROM units WHERE symbol='g/L'), 'numeric', NULL, NULL),
          ('dry_cell_weight', 'Biomass concentration', NULL, (SELECT id FROM units WHERE symbol='g/L'), 'numeric', NULL, NULL),
          ('product_concentration', 'Product concentration', NULL, (SELECT id FROM units WHERE symbol='g/L'), 'numeric', NULL, NULL),
          ('productivity', 'Volumetric productivity', NULL, (SELECT id FROM units WHERE symbol='g/L/h'), 'numeric', NULL, NULL),
          ('yield', 'Yield', NULL, (SELECT id FROM units WHERE symbol='%'), 'numeric', NULL, NULL)
        ON CONFLICT (code) DO NOTHING;
    """)


def downgrade() -> None:
    # Drop in reverse dependency order
    op.drop_index('idx_measurements_metadata_gin', table_name='measurements')
    op.drop_index('idx_measurements_type_time', table_name='measurements')
    op.drop_index('idx_measurements_instrument_time', table_name='measurements')
    op.drop_index('idx_measurements_run_time', table_name='measurements')
    op.drop_table('measurements')

    op.drop_index('idx_sample_preps_sample', table_name='sample_preparations')
    op.drop_table('sample_preparations')

    op.drop_index('idx_samples_parent', table_name='samples')
    op.drop_index('idx_samples_type_time', table_name='samples')
    op.drop_index('idx_samples_run_time', table_name='samples')
    op.drop_table('samples')

    op.drop_index('idx_runs_status', table_name='experiment_runs')
    op.drop_index('idx_runs_experiment_time', table_name='experiment_runs')
    op.drop_table('experiment_runs')

    op.drop_index('idx_experiments_tags', table_name='experiments')
    op.drop_index('idx_experiments_dates', table_name='experiments')
    op.drop_index('idx_experiments_project_status', table_name='experiments')
    op.drop_table('experiments')

    op.drop_index('idx_projects_pi', table_name='projects')
    op.drop_index('idx_projects_status', table_name='projects')
    op.drop_table('projects')

    op.drop_index('idx_calibrations_instrument_date', table_name='instrument_calibrations')
    op.drop_table('instrument_calibrations')

    op.drop_index('idx_instruments_calibration_due', table_name='instruments')
    op.drop_index('idx_instruments_facility', table_name='instruments')
    op.drop_index('idx_instruments_status', table_name='instruments')
    op.drop_table('instruments')

    op.drop_table('facilities')

    op.drop_index('idx_users_role', table_name='users')
    op.drop_index('idx_users_email', table_name='users')
    op.drop_table('users')

    op.drop_index('idx_instrument_types_category', table_name='instrument_types')
    op.drop_table('instrument_types')

    op.drop_index('idx_measurement_types_code', table_name='measurement_types')
    op.drop_table('measurement_types')

    op.drop_index('idx_units_type', table_name='units')
    op.drop_table('units')

    # Enums
    for enum_name in ('instrument_status','experiment_status','run_status','quality_flag','user_role'):
        op.execute(f'DROP TYPE IF EXISTS {enum_name};')
