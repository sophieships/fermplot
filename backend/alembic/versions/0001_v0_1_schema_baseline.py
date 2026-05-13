# ruff: noqa: E501
"""v0.1 schema baseline.

Revision ID: 0001_v0_1
Revises:
Create Date: 2026-05-13 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "0001_v0_1"
down_revision = None
branch_labels = None
depends_on = None


BASELINE_SCHEMA_SQL = r"""
SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp" WITH SCHEMA public;
CREATE FUNCTION public.audit_log_compute_hash(p_event_time timestamp with time zone, p_actor character varying, p_action character varying, p_target_type character varying, p_target_id character varying, p_before_json jsonb, p_after_json jsonb, p_request_id character varying, p_ip_address character varying, p_user_agent character varying, p_prev_hash character varying) RETURNS character varying
    LANGUAGE sql STABLE
    AS $$
            SELECT encode(
                digest(
                    COALESCE(p_event_time::text, '') || chr(31)
                    || COALESCE(p_actor, '') || chr(31)
                    || COALESCE(p_action, '') || chr(31)
                    || COALESCE(p_target_type, '') || chr(31)
                    || COALESCE(p_target_id, '') || chr(31)
                    || COALESCE(p_before_json::text, '') || chr(31)
                    || COALESCE(p_after_json::text, '') || chr(31)
                    || COALESCE(p_request_id, '') || chr(31)
                    || COALESCE(p_ip_address, '') || chr(31)
                    || COALESCE(p_user_agent, '') || chr(31)
                    || COALESCE(p_prev_hash, ''),
                    'sha256'
                ),
                'hex'
            )::VARCHAR(64);
        $$;
CREATE FUNCTION public.audit_log_hash_chain() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
        DECLARE
            previous_hash VARCHAR(64);
        BEGIN
            IF NEW.id IS NULL THEN
                NEW.id := nextval('audit_logs_id_seq');
            END IF;
            NEW.event_time := COALESCE(NEW.event_time, CURRENT_TIMESTAMP);
            SELECT latest_hash
            INTO previous_hash
            FROM audit_chain_head
            WHERE id = 1
            FOR UPDATE;
            NEW.prev_hash := previous_hash;
            NEW.row_hash := audit_log_compute_hash(
                NEW.event_time,
                NEW.actor,
                NEW.action,
                NEW.target_type,
                NEW.target_id,
                NEW.before_json,
                NEW.after_json,
                NEW.request_id,
                NEW.ip_address,
                NEW.user_agent,
                NEW.prev_hash
            );
            UPDATE audit_chain_head
            SET latest_audit_id = NEW.id,
                latest_hash = NEW.row_hash
            WHERE id = 1;
            RETURN NEW;
        END;
        $$;
CREATE FUNCTION public.fermplot_validation_flags_are_valid(flags jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    AS $$
    SELECT CASE
        WHEN flags IS NULL THEN TRUE
        WHEN jsonb_typeof(flags) <> 'array' THEN FALSE
        ELSE NOT EXISTS (
            SELECT 1
            FROM jsonb_array_elements(flags) AS flag
            WHERE jsonb_typeof(flag) <> 'object'
                OR NOT (
                    flag ? 'rule'
                    AND flag ? 'severity'
                    AND flag ? 'message'
                    AND flag ? 'params'
                )
                OR jsonb_typeof(flag -> 'rule') <> 'string'
                OR jsonb_typeof(flag -> 'severity') <> 'string'
                OR (flag ->> 'severity') NOT IN ('info', 'warn', 'error')
                OR jsonb_typeof(flag -> 'message') <> 'string'
                OR jsonb_typeof(flag -> 'params') <> 'object'
        )
    END
$$;
SET default_tablespace = '';
SET default_table_access_method = heap;
CREATE TABLE public.analysis_results (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    analysis_run_id uuid NOT NULL,
    result_type character varying(50) NOT NULL,
    measurement_type_id uuid,
    variable_code character varying(100),
    variable_display_name character varying(255),
    scalar_outputs jsonb,
    series_outputs jsonb,
    window_outputs jsonb,
    warnings jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.analysis_runs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    uploaded_file_id uuid,
    run_id uuid,
    analysis_type character varying(50) NOT NULL,
    method_version character varying(100) NOT NULL,
    parameters jsonb,
    input_query jsonb,
    input_measurement_ids jsonb,
    quality_filter jsonb,
    selected_variables jsonb,
    warnings jsonb,
    status character varying(20) DEFAULT 'completed'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    created_by character varying(255)
);
CREATE TABLE public.assay_results (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    sample_id uuid NOT NULL,
    run_id uuid NOT NULL,
    data_source_id uuid,
    measurement_type_id uuid NOT NULL,
    measurement_type_version integer,
    unit_id uuid,
    measurement_id uuid,
    value_numeric double precision,
    value_text text,
    value_json jsonb,
    method character varying(100),
    preparation text,
    dilution_factor double precision,
    quality character varying(20) DEFAULT 'good'::character varying NOT NULL,
    validation_flags jsonb,
    metadata jsonb,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_assay_results_quality CHECK (((quality)::text = ANY ((ARRAY['good'::character varying, 'suspect'::character varying, 'bad'::character varying])::text[]))),
    CONSTRAINT chk_assay_results_validation_flags CHECK (public.fermplot_validation_flags_are_valid(validation_flags))
);
CREATE TABLE public.audit_chain_head (
    id smallint NOT NULL,
    latest_audit_id bigint,
    latest_hash character varying(64),
    CONSTRAINT audit_chain_head_id_check CHECK ((id = 1)),
    CONSTRAINT audit_chain_head_latest_hash_check CHECK (((latest_hash IS NULL) OR (char_length((latest_hash)::text) = 64)))
);
CREATE TABLE public.audit_logs (
    id bigint NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY ((ARRAY['create'::character varying, 'update'::character varying, 'delete'::character varying, 'review'::character varying, 'upload'::character varying, 'ingest'::character varying, 'verify'::character varying])::text[]))),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64))
)
PARTITION BY RANGE (event_time);
CREATE SEQUENCE public.audit_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
ALTER SEQUENCE public.audit_logs_id_seq OWNED BY public.audit_logs.id;
CREATE TABLE public.audit_logs_2026_05 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY ((ARRAY['create'::character varying, 'update'::character varying, 'delete'::character varying, 'review'::character varying, 'upload'::character varying, 'ingest'::character varying, 'verify'::character varying])::text[]))),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64))
);
CREATE TABLE public.audit_logs_2026_06 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY ((ARRAY['create'::character varying, 'update'::character varying, 'delete'::character varying, 'review'::character varying, 'upload'::character varying, 'ingest'::character varying, 'verify'::character varying])::text[]))),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64))
);
CREATE TABLE public.audit_logs_2026_07 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY ((ARRAY['create'::character varying, 'update'::character varying, 'delete'::character varying, 'review'::character varying, 'upload'::character varying, 'ingest'::character varying, 'verify'::character varying])::text[]))),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64))
);
CREATE TABLE public.audit_logs_2026_08 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY ((ARRAY['create'::character varying, 'update'::character varying, 'delete'::character varying, 'review'::character varying, 'upload'::character varying, 'ingest'::character varying, 'verify'::character varying])::text[]))),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64))
);
CREATE TABLE public.curation_actions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    action_type character varying(50) NOT NULL,
    status character varying(20) DEFAULT 'applied'::character varying NOT NULL,
    actor character varying(255) NOT NULL,
    reason text,
    note text,
    affected_measurement_ids jsonb,
    selection_query jsonb,
    before_state jsonb,
    after_state jsonb,
    audit_target_metadata jsonb,
    reversed_action_id uuid,
    reversed_by_action_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_curation_actions_action_type CHECK (((action_type)::text = ANY ((ARRAY['mark_invalid'::character varying, 'mark_suspect'::character varying, 'restore_quality'::character varying, 'add_deviation_note'::character varying, 'edit_value'::character varying, 'remap_metric'::character varying, 'reverse_action'::character varying])::text[]))),
    CONSTRAINT chk_curation_actions_status CHECK (((status)::text = ANY ((ARRAY['applied'::character varying, 'reversed'::character varying, 'failed'::character varying])::text[])))
);
CREATE TABLE public.data_sources (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    run_id uuid NOT NULL,
    uploaded_file_id uuid,
    source_type character varying(50) NOT NULL,
    source_name character varying(255),
    checksum character varying(64),
    ingested_at timestamp with time zone,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.experiments (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    name character varying(255) NOT NULL,
    description text,
    objective text,
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.ingestion_jobs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    data_source_id uuid NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    current_step character varying(20),
    step_details jsonb,
    error_message text,
    error_detail jsonb,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255),
    job_attempt integer DEFAULT 0 NOT NULL,
    last_error_at timestamp with time zone,
    last_error_type character varying(100),
    last_error_message text
);
CREATE TABLE public.measurement_types (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    default_unit_id uuid,
    data_type character varying(20) DEFAULT 'numeric'::character varying NOT NULL,
    valid_range_min numeric(15,6),
    valid_range_max numeric(15,6),
    metadata_schema jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    alternative_names jsonb,
    molar_mass double precision,
    is_timeseries boolean DEFAULT true NOT NULL,
    measurement_category character varying(50),
    is_active boolean DEFAULT true NOT NULL,
    is_reviewed boolean DEFAULT true NOT NULL,
    analysis_role character varying(20),
    method character varying(100),
    basis character varying(100),
    wavelength double precision,
    assay_type character varying(50),
    current_version integer DEFAULT 1 NOT NULL,
    CONSTRAINT chk_measurement_types_data_type CHECK (((data_type)::text = ANY ((ARRAY['numeric'::character varying, 'text'::character varying, 'binary'::character varying, 'json'::character varying])::text[])))
);
CREATE TABLE public.measurements (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    file_id uuid,
    measurement_type_id uuid NOT NULL,
    time_hours double precision NOT NULL,
    unit_id uuid,
    quality character varying(20) DEFAULT 'good'::character varying NOT NULL,
    metadata jsonb,
    value_numeric double precision,
    value_text text,
    value_json jsonb,
    binary_data bytea,
    run_id uuid,
    ts_utc timestamp with time zone,
    ts_raw character varying(100),
    time_source character varying(20) DEFAULT 'export'::character varying,
    timezone character varying(64),
    normalized_measurement_id uuid,
    measurement_type_version integer,
    CONSTRAINT chk_measurements_one_value CHECK (((((((value_numeric IS NOT NULL))::integer + ((value_text IS NOT NULL))::integer) + ((value_json IS NOT NULL))::integer) + ((binary_data IS NOT NULL))::integer) = 1)),
    CONSTRAINT chk_measurements_quality CHECK (((quality)::text = ANY ((ARRAY['good'::character varying, 'suspect'::character varying, 'bad'::character varying])::text[])))
);
CREATE TABLE public.measurements_normalized (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    raw_measurement_id uuid NOT NULL,
    job_id uuid NOT NULL,
    data_source_id uuid NOT NULL,
    measurement_type_id uuid NOT NULL,
    metric_mapping_id uuid,
    time_hours double precision NOT NULL,
    ts_utc timestamp with time zone,
    ts_raw character varying(100),
    time_source character varying(20) DEFAULT 'export'::character varying NOT NULL,
    timezone character varying(64),
    unit_id uuid,
    value_numeric double precision,
    value_text text,
    quality character varying(20) DEFAULT 'good'::character varying NOT NULL,
    validation_flags jsonb,
    norm_metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    original_value double precision,
    original_unit_id uuid,
    measurement_type_version integer,
    CONSTRAINT chk_measurements_normalized_quality CHECK (((quality)::text = ANY ((ARRAY['good'::character varying, 'suspect'::character varying, 'bad'::character varying])::text[]))),
    CONSTRAINT chk_measurements_normalized_validation_flags CHECK (public.fermplot_validation_flags_are_valid(validation_flags))
);
CREATE TABLE public.measurements_raw (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    job_id uuid NOT NULL,
    data_source_id uuid NOT NULL,
    row_index integer NOT NULL,
    column_name character varying(255) NOT NULL,
    time_raw character varying(100),
    time_hours double precision,
    ts_utc timestamp with time zone,
    value_raw character varying(500),
    value_numeric double precision,
    unit_raw character varying(50),
    raw_metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.metric_hierarchies (
    parent_metric_id uuid NOT NULL,
    child_metric_id uuid NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    CONSTRAINT ck_metric_hierarchies_no_self_ref CHECK ((parent_metric_id <> child_metric_id))
);
CREATE TABLE public.metric_mappings (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    data_source_id uuid NOT NULL,
    column_name character varying(255) NOT NULL,
    measurement_type_id uuid NOT NULL,
    unit_id uuid,
    resolution_method character varying(20) NOT NULL,
    confidence double precision DEFAULT '0'::double precision NOT NULL,
    candidates_json jsonb,
    is_confirmed boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.metric_revisions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    measurement_type_id uuid NOT NULL,
    version integer NOT NULL,
    changed_by character varying(255) NOT NULL,
    changed_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    snapshot jsonb NOT NULL,
    change_note text
);
CREATE TABLE public.process_phases (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    run_id uuid NOT NULL,
    phase_type character varying(50) NOT NULL,
    start_event_id uuid,
    end_event_id uuid,
    start_ts_utc timestamp with time zone,
    end_ts_utc timestamp with time zone,
    start_time_hours double precision,
    end_time_hours double precision,
    description text,
    metadata jsonb,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_process_phases_start_anchor CHECK (((start_event_id IS NOT NULL) OR (start_ts_utc IS NOT NULL) OR (start_time_hours IS NOT NULL))),
    CONSTRAINT chk_process_phases_time_order CHECK (((end_time_hours IS NULL) OR (start_time_hours IS NULL) OR (end_time_hours >= start_time_hours))),
    CONSTRAINT chk_process_phases_ts_order CHECK (((end_ts_utc IS NULL) OR (start_ts_utc IS NULL) OR (end_ts_utc >= start_ts_utc)))
);
CREATE TABLE public.roles (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    name character varying(50) NOT NULL,
    description text
);
CREATE TABLE public.run_events (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    run_id uuid NOT NULL,
    event_type character varying(50) NOT NULL,
    event_ts_utc timestamp with time zone,
    event_ts_raw character varying(100),
    time_source character varying(20) DEFAULT 'export'::character varying NOT NULL,
    timezone character varying(64),
    description text,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    created_by character varying(255)
);
CREATE TABLE public.run_metrics (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    measurement_type_id uuid NOT NULL,
    value_numeric double precision,
    value_text text,
    value_json jsonb,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    run_id uuid NOT NULL
);
CREATE TABLE public.runs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    experiment_id uuid,
    name character varying(255) NOT NULL,
    description text,
    status character varying(20) DEFAULT 'draft'::character varying NOT NULL,
    timezone character varying(64),
    run_start_ts_utc timestamp with time zone,
    run_end_ts_utc timestamp with time zone,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.samples (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    run_id uuid NOT NULL,
    data_source_id uuid,
    sample_code character varying(100) NOT NULL,
    sample_name character varying(255),
    sample_time_hours double precision,
    sample_ts_utc timestamp with time zone,
    sample_ts_raw character varying(100),
    timezone character varying(64),
    time_source character varying(20) DEFAULT 'manual'::character varying NOT NULL,
    source_type character varying(50),
    run_event_id uuid,
    phase_label character varying(100),
    metadata jsonb,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.service_principal_roles (
    service_principal_id uuid NOT NULL,
    role_id uuid NOT NULL,
    assigned_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    assigned_by uuid
);
CREATE TABLE public.service_principals (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    name character varying(255) NOT NULL,
    api_key_hash character varying(64) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.system_settings (
    key character varying(100) NOT NULL,
    value jsonb NOT NULL,
    description text,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
CREATE TABLE public.units (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    symbol character varying(20) NOT NULL,
    name character varying(100) NOT NULL,
    unit_type character varying(50) NOT NULL,
    conversion_factor numeric(15,6),
    base_unit_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    conversion_offset numeric(15,6)
);
CREATE TABLE public.uploaded_files (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    filename character varying(255) NOT NULL,
    file_size integer NOT NULL,
    status character varying(20) DEFAULT 'completed'::character varying NOT NULL,
    upload_metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    file_path text,
    CONSTRAINT chk_uploaded_files_status CHECK (((status)::text = ANY ((ARRAY['processing'::character varying, 'completed'::character varying, 'failed'::character varying])::text[])))
);
CREATE TABLE public.user_roles (
    user_id uuid NOT NULL,
    role_id uuid NOT NULL,
    assigned_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    assigned_by uuid
);
CREATE TABLE public.users (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    email character varying(255) NOT NULL,
    display_name character varying(255) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);
ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_05 FOR VALUES FROM ('2026-05-01 00:00:00+00') TO ('2026-06-01 00:00:00+00');
ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_06 FOR VALUES FROM ('2026-06-01 00:00:00+00') TO ('2026-07-01 00:00:00+00');
ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_07 FOR VALUES FROM ('2026-07-01 00:00:00+00') TO ('2026-08-01 00:00:00+00');
ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_08 FOR VALUES FROM ('2026-08-01 00:00:00+00') TO ('2026-09-01 00:00:00+00');
ALTER TABLE ONLY public.audit_logs ALTER COLUMN id SET DEFAULT nextval('public.audit_logs_id_seq'::regclass);
ALTER TABLE ONLY public.analysis_results
    ADD CONSTRAINT analysis_results_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.audit_chain_head
    ADD CONSTRAINT audit_chain_head_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.experiments
    ADD CONSTRAINT experiments_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.measurement_types
    ADD CONSTRAINT measurement_types_code_key UNIQUE (code);
ALTER TABLE ONLY public.measurement_types
    ADD CONSTRAINT measurement_types_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.measurements_raw
    ADD CONSTRAINT measurements_raw_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.metric_hierarchies
    ADD CONSTRAINT metric_hierarchies_pkey PRIMARY KEY (parent_metric_id, child_metric_id);
ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.metric_revisions
    ADD CONSTRAINT metric_revisions_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_name_key UNIQUE (name);
ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.run_events
    ADD CONSTRAINT run_events_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.service_principal_roles
    ADD CONSTRAINT service_principal_roles_pkey PRIMARY KEY (service_principal_id, role_id);
ALTER TABLE ONLY public.service_principals
    ADD CONSTRAINT service_principals_api_key_hash_key UNIQUE (api_key_hash);
ALTER TABLE ONLY public.service_principals
    ADD CONSTRAINT service_principals_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.system_settings
    ADD CONSTRAINT system_settings_pkey PRIMARY KEY (key);
ALTER TABLE ONLY public.units
    ADD CONSTRAINT units_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.units
    ADD CONSTRAINT units_symbol_key UNIQUE (symbol);
ALTER TABLE ONLY public.uploaded_files
    ADD CONSTRAINT uploaded_files_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT uq_metric_mapping_ds_col UNIQUE (data_source_id, column_name);
ALTER TABLE ONLY public.metric_revisions
    ADD CONSTRAINT uq_metric_revisions_measurement_type_version UNIQUE (measurement_type_id, version);
ALTER TABLE ONLY public.samples
    ADD CONSTRAINT uq_samples_run_code UNIQUE (run_id, sample_code);
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_pkey PRIMARY KEY (user_id, role_id);
ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);
ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);
CREATE INDEX idx_audit_logs_action ON ONLY public.audit_logs USING btree (action);
CREATE INDEX audit_logs_2026_05_action_idx ON public.audit_logs_2026_05 USING btree (action);
CREATE INDEX idx_audit_logs_actor ON ONLY public.audit_logs USING btree (actor);
CREATE INDEX audit_logs_2026_05_actor_idx ON public.audit_logs_2026_05 USING btree (actor);
CREATE INDEX idx_audit_logs_event_time ON ONLY public.audit_logs USING btree (event_time);
CREATE INDEX audit_logs_2026_05_event_time_idx ON public.audit_logs_2026_05 USING btree (event_time);
CREATE INDEX idx_audit_logs_id ON ONLY public.audit_logs USING btree (id);
CREATE INDEX audit_logs_2026_05_id_idx ON public.audit_logs_2026_05 USING btree (id);
CREATE INDEX idx_audit_logs_target ON ONLY public.audit_logs USING btree (target_type, target_id);
CREATE INDEX audit_logs_2026_05_target_type_target_id_idx ON public.audit_logs_2026_05 USING btree (target_type, target_id);
CREATE INDEX audit_logs_2026_06_action_idx ON public.audit_logs_2026_06 USING btree (action);
CREATE INDEX audit_logs_2026_06_actor_idx ON public.audit_logs_2026_06 USING btree (actor);
CREATE INDEX audit_logs_2026_06_event_time_idx ON public.audit_logs_2026_06 USING btree (event_time);
CREATE INDEX audit_logs_2026_06_id_idx ON public.audit_logs_2026_06 USING btree (id);
CREATE INDEX audit_logs_2026_06_target_type_target_id_idx ON public.audit_logs_2026_06 USING btree (target_type, target_id);
CREATE INDEX audit_logs_2026_07_action_idx ON public.audit_logs_2026_07 USING btree (action);
CREATE INDEX audit_logs_2026_07_actor_idx ON public.audit_logs_2026_07 USING btree (actor);
CREATE INDEX audit_logs_2026_07_event_time_idx ON public.audit_logs_2026_07 USING btree (event_time);
CREATE INDEX audit_logs_2026_07_id_idx ON public.audit_logs_2026_07 USING btree (id);
CREATE INDEX audit_logs_2026_07_target_type_target_id_idx ON public.audit_logs_2026_07 USING btree (target_type, target_id);
CREATE INDEX audit_logs_2026_08_action_idx ON public.audit_logs_2026_08 USING btree (action);
CREATE INDEX audit_logs_2026_08_actor_idx ON public.audit_logs_2026_08 USING btree (actor);
CREATE INDEX audit_logs_2026_08_event_time_idx ON public.audit_logs_2026_08 USING btree (event_time);
CREATE INDEX audit_logs_2026_08_id_idx ON public.audit_logs_2026_08 USING btree (id);
CREATE INDEX audit_logs_2026_08_target_type_target_id_idx ON public.audit_logs_2026_08 USING btree (target_type, target_id);
CREATE INDEX idx_analysis_results_run_id ON public.analysis_results USING btree (analysis_run_id);
CREATE INDEX idx_analysis_results_type ON public.analysis_results USING btree (result_type);
CREATE INDEX idx_analysis_runs_created_at ON public.analysis_runs USING btree (created_at);
CREATE INDEX idx_analysis_runs_run_id ON public.analysis_runs USING btree (run_id);
CREATE INDEX idx_analysis_runs_uploaded_file_id ON public.analysis_runs USING btree (uploaded_file_id);
CREATE INDEX idx_assay_results_measurement_id ON public.assay_results USING btree (measurement_id);
CREATE INDEX idx_assay_results_run_type ON public.assay_results USING btree (run_id, measurement_type_id);
CREATE INDEX idx_assay_results_sample_id ON public.assay_results USING btree (sample_id);
CREATE INDEX idx_curation_actions_action_type ON public.curation_actions USING btree (action_type);
CREATE INDEX idx_curation_actions_created_at ON public.curation_actions USING btree (created_at);
CREATE INDEX idx_curation_actions_status ON public.curation_actions USING btree (status);
CREATE INDEX idx_data_sources_run_id ON public.data_sources USING btree (run_id);
CREATE INDEX idx_ingestion_jobs_claim ON public.ingestion_jobs USING btree (status, created_at);
CREATE INDEX idx_ingestion_jobs_ds ON public.ingestion_jobs USING btree (data_source_id);
CREATE INDEX idx_ingestion_jobs_status ON public.ingestion_jobs USING btree (status);
CREATE INDEX idx_measurement_types_active_reviewed ON public.measurement_types USING btree (is_active, is_reviewed);
CREATE INDEX idx_measurement_types_alt_names ON public.measurement_types USING gin (alternative_names);
CREATE INDEX idx_measurement_types_analysis_role ON public.measurement_types USING btree (analysis_role);
CREATE INDEX idx_measurement_types_code ON public.measurement_types USING btree (code);
CREATE INDEX idx_measurements_file_type_time ON public.measurements USING btree (file_id, measurement_type_id, time_hours DESC);
CREATE INDEX idx_measurements_metadata_gin ON public.measurements USING gin (metadata);
CREATE INDEX idx_measurements_normalized_measurement_id ON public.measurements USING btree (normalized_measurement_id);
CREATE INDEX idx_measurements_run_quality_time ON public.measurements USING btree (run_id, quality, time_hours DESC);
CREATE INDEX idx_measurements_run_time ON public.measurements USING btree (run_id, time_hours DESC);
CREATE INDEX idx_measurements_run_type_time ON public.measurements USING btree (run_id, measurement_type_id, time_hours DESC);
CREATE INDEX idx_measurements_ts_utc ON public.measurements USING btree (ts_utc);
CREATE INDEX idx_measurements_type_time ON public.measurements USING btree (measurement_type_id, time_hours DESC);
CREATE INDEX idx_metric_hierarchies_child ON public.metric_hierarchies USING btree (child_metric_id);
CREATE INDEX idx_norm_data_source_id ON public.measurements_normalized USING btree (data_source_id);
CREATE INDEX idx_norm_job_id ON public.measurements_normalized USING btree (job_id);
CREATE INDEX idx_norm_raw_id ON public.measurements_normalized USING btree (raw_measurement_id);
CREATE INDEX idx_norm_type_time ON public.measurements_normalized USING btree (measurement_type_id, time_hours);
CREATE INDEX idx_process_phases_end_event_id ON public.process_phases USING btree (end_event_id);
CREATE INDEX idx_process_phases_run_type ON public.process_phases USING btree (run_id, phase_type);
CREATE INDEX idx_process_phases_start_event_id ON public.process_phases USING btree (start_event_id);
CREATE INDEX idx_raw_data_source_id ON public.measurements_raw USING btree (data_source_id);
CREATE INDEX idx_raw_ds_col_row ON public.measurements_raw USING btree (data_source_id, column_name, row_index);
CREATE INDEX idx_raw_ds_col_time ON public.measurements_raw USING btree (data_source_id, column_name, time_hours);
CREATE INDEX idx_raw_job_id ON public.measurements_raw USING btree (job_id);
CREATE INDEX idx_run_events_event_ts ON public.run_events USING btree (event_ts_utc);
CREATE INDEX idx_run_events_run_id ON public.run_events USING btree (run_id);
CREATE INDEX idx_run_metrics_run ON public.run_metrics USING btree (run_id);
CREATE INDEX idx_run_metrics_type ON public.run_metrics USING btree (measurement_type_id);
CREATE INDEX idx_runs_experiment_id ON public.runs USING btree (experiment_id);
CREATE INDEX idx_runs_status ON public.runs USING btree (status);
CREATE INDEX idx_samples_data_source_id ON public.samples USING btree (data_source_id);
CREATE INDEX idx_samples_run_time ON public.samples USING btree (run_id, sample_time_hours);
CREATE INDEX idx_service_principal_roles_role_id ON public.service_principal_roles USING btree (role_id);
CREATE INDEX idx_units_type ON public.units USING btree (unit_type);
CREATE INDEX idx_user_roles_role_id ON public.user_roles USING btree (role_id);
CREATE UNIQUE INDEX ix_data_sources_run_id_checksum ON public.data_sources USING btree (run_id, checksum) WHERE (checksum IS NOT NULL);
ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_05_action_idx;
ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_05_actor_idx;
ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_05_event_time_idx;
ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_05_id_idx;
ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_05_target_type_target_id_idx;
ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_06_action_idx;
ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_06_actor_idx;
ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_06_event_time_idx;
ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_06_id_idx;
ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_06_target_type_target_id_idx;
ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_07_action_idx;
ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_07_actor_idx;
ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_07_event_time_idx;
ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_07_id_idx;
ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_07_target_type_target_id_idx;
ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_08_action_idx;
ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_08_actor_idx;
ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_08_event_time_idx;
ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_08_id_idx;
ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_08_target_type_target_id_idx;
CREATE TRIGGER trg_audit_log_hash_chain BEFORE INSERT ON public.audit_logs FOR EACH ROW EXECUTE FUNCTION public.audit_log_hash_chain();
ALTER TABLE ONLY public.analysis_results
    ADD CONSTRAINT analysis_results_analysis_run_id_fkey FOREIGN KEY (analysis_run_id) REFERENCES public.analysis_runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.analysis_results
    ADD CONSTRAINT analysis_results_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_uploaded_file_id_fkey FOREIGN KEY (uploaded_file_id) REFERENCES public.uploaded_files(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_measurement_id_fkey FOREIGN KEY (measurement_id) REFERENCES public.measurements(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES public.samples(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_reversed_action_id_fkey FOREIGN KEY (reversed_action_id) REFERENCES public.curation_actions(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_reversed_by_action_id_fkey FOREIGN KEY (reversed_by_action_id) REFERENCES public.curation_actions(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_uploaded_file_id_fkey FOREIGN KEY (uploaded_file_id) REFERENCES public.uploaded_files(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT fk_measurements_normalized_original_unit_id_units FOREIGN KEY (original_unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.measurement_types
    ADD CONSTRAINT measurement_types_default_unit_id_fkey FOREIGN KEY (default_unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.uploaded_files(id);
ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.ingestion_jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_normalized_measurement_id_fkey FOREIGN KEY (normalized_measurement_id) REFERENCES public.measurements_normalized(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_metric_mapping_id_fkey FOREIGN KEY (metric_mapping_id) REFERENCES public.metric_mappings(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_raw_measurement_id_fkey FOREIGN KEY (raw_measurement_id) REFERENCES public.measurements_raw(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.measurements_raw
    ADD CONSTRAINT measurements_raw_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.measurements_raw
    ADD CONSTRAINT measurements_raw_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.ingestion_jobs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.metric_hierarchies
    ADD CONSTRAINT metric_hierarchies_child_metric_id_fkey FOREIGN KEY (child_metric_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.metric_hierarchies
    ADD CONSTRAINT metric_hierarchies_parent_metric_id_fkey FOREIGN KEY (parent_metric_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);
ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.metric_revisions
    ADD CONSTRAINT metric_revisions_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_end_event_id_fkey FOREIGN KEY (end_event_id) REFERENCES public.run_events(id);
ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_start_event_id_fkey FOREIGN KEY (start_event_id) REFERENCES public.run_events(id);
ALTER TABLE ONLY public.run_events
    ADD CONSTRAINT run_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_experiment_id_fkey FOREIGN KEY (experiment_id) REFERENCES public.experiments(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_run_event_id_fkey FOREIGN KEY (run_event_id) REFERENCES public.run_events(id) ON DELETE SET NULL;
ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.service_principal_roles
    ADD CONSTRAINT service_principal_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.service_principal_roles
    ADD CONSTRAINT service_principal_roles_service_principal_id_fkey FOREIGN KEY (service_principal_id) REFERENCES public.service_principals(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.units
    ADD CONSTRAINT units_base_unit_id_fkey FOREIGN KEY (base_unit_id) REFERENCES public.units(id);
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

CREATE TABLE IF NOT EXISTS public.audit_logs_default
    PARTITION OF public.audit_logs DEFAULT;
"""

REFERENCE_DATA_SQL = r"""
INSERT INTO public.audit_chain_head (id, latest_audit_id, latest_hash)
VALUES (1, NULL, NULL)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.units (symbol, name, unit_type)
VALUES
  ( '%%', 'percent', 'dimensionless'),
  ('kg', 'kilogram', 'mass'),
  ('mmol/L*hr', 'millimoles per liter per hour', 'rate_density'),
  ('C', 'degree Celsius', 'temperature'),
  ('RPM', 'revolutions per minute', 'rotational_speed'),
  ('L', 'liter', 'volume'),
  ('g/L', 'grams per liter', 'concentration'),
  ('g/L/h', 'grams per liter per hour', 'productivity'),
  ('1', 'dimensionless', 'dimensionless')
ON CONFLICT (symbol) DO NOTHING;

INSERT INTO public.measurement_types (
    code, name, description, default_unit_id, data_type, valid_range_min, valid_range_max
)
VALUES
  (
    'od_600', 'Optical density at 600 nm', NULL,
    (SELECT id FROM public.units WHERE symbol='1'), 'numeric', NULL, NULL
  ),
  (
    'product', 'Cumulative product mass', NULL,
    (SELECT id FROM public.units WHERE symbol='kg'), 'numeric', NULL, NULL
  ),
  (
    'do', 'Dissolved oxygen', NULL,
    (SELECT id FROM public.units WHERE symbol= '%%'), 'numeric', NULL, NULL
  ),
  (
    'glucose_delivered', 'Glucose delivered', NULL,
    (SELECT id FROM public.units WHERE symbol='kg'), 'numeric', NULL, NULL
  ),
  (
    'feed_delivered', 'Feed delivered', NULL,
    (SELECT id FROM public.units WHERE symbol='kg'), 'numeric', NULL, NULL
  ),
  (
    'cer', 'CO2 evolution rate', NULL,
    (SELECT id FROM public.units WHERE symbol='mmol/L*hr'), 'numeric', NULL, NULL
  ),
  (
    'vessel_weight', 'Vessel weight', NULL,
    (SELECT id FROM public.units WHERE symbol='kg'), 'numeric', NULL, NULL
  ),
  (
    'ph', 'Acidity (pH)', NULL,
    (SELECT id FROM public.units WHERE symbol='1'), 'numeric', 0, 14
  ),
  (
    'temperature', 'Temperature', NULL,
    (SELECT id FROM public.units WHERE symbol='C'), 'numeric', NULL, NULL
  ),
  (
    'agitation', 'Agitation rate', NULL,
    (SELECT id FROM public.units WHERE symbol='RPM'), 'numeric', NULL, NULL
  ),
  (
    'base_weight', 'Base weight', NULL,
    (SELECT id FROM public.units WHERE symbol='kg'), 'numeric', NULL, NULL
  ),
  (
    'vessel_volume', 'Vessel volume', NULL,
    (SELECT id FROM public.units WHERE symbol='L'), 'numeric', NULL, NULL
  ),
  (
    'glucose', 'Glucose concentration', NULL,
    (SELECT id FROM public.units WHERE symbol='g/L'), 'numeric', NULL, NULL
  ),
  (
    'dry_cell_weight', 'Biomass concentration', NULL,
    (SELECT id FROM public.units WHERE symbol='g/L'), 'numeric', NULL, NULL
  ),
  (
    'product_concentration', 'Product concentration', NULL,
    (SELECT id FROM public.units WHERE symbol='g/L'), 'numeric', NULL, NULL
  ),
  (
    'productivity', 'Volumetric productivity', NULL,
    (SELECT id FROM public.units WHERE symbol='g/L/h'), 'numeric', NULL, NULL
  ),
  (
    'yield', 'Yield', NULL,
    (SELECT id FROM public.units WHERE symbol= '%%'), 'numeric', NULL, NULL
  )
ON CONFLICT (code) DO NOTHING;

INSERT INTO public.roles (name, description)
VALUES
  ('admin', 'Full administrative access across the platform'),
  ('scientist', 'Scientific analysis and data interpretation access'),
  ('technician', 'Operational data entry and run execution access'),
  ('viewer', 'Read-only access to platform data')
ON CONFLICT (name) DO NOTHING;

INSERT INTO public.system_settings (key, value, description)
VALUES (
  'default_timezone',
  '"UTC"',
  'Default timezone for data imports without timezone info'
)
ON CONFLICT (key) DO NOTHING;

"""

DOWNGRADE_SQL = r"""
DROP TABLE IF EXISTS public.analysis_results CASCADE;
DROP TABLE IF EXISTS public.analysis_runs CASCADE;
DROP TABLE IF EXISTS public.assay_results CASCADE;
DROP TABLE IF EXISTS public.audit_logs CASCADE;
DROP TABLE IF EXISTS public.audit_chain_head CASCADE;
DROP TABLE IF EXISTS public.curation_actions CASCADE;
DROP TABLE IF EXISTS public.ingestion_jobs CASCADE;
DROP TABLE IF EXISTS public.measurements CASCADE;
DROP TABLE IF EXISTS public.measurements_normalized CASCADE;
DROP TABLE IF EXISTS public.measurements_raw CASCADE;
DROP TABLE IF EXISTS public.metric_mappings CASCADE;
DROP TABLE IF EXISTS public.metric_revisions CASCADE;
DROP TABLE IF EXISTS public.run_metrics CASCADE;
DROP TABLE IF EXISTS public.samples CASCADE;
DROP TABLE IF EXISTS public.process_phases CASCADE;
DROP TABLE IF EXISTS public.run_events CASCADE;
DROP TABLE IF EXISTS public.data_sources CASCADE;
DROP TABLE IF EXISTS public.runs CASCADE;
DROP TABLE IF EXISTS public.experiments CASCADE;
DROP TABLE IF EXISTS public.service_principal_roles CASCADE;
DROP TABLE IF EXISTS public.service_principals CASCADE;
DROP TABLE IF EXISTS public.user_roles CASCADE;
DROP TABLE IF EXISTS public.users CASCADE;
DROP TABLE IF EXISTS public.roles CASCADE;
DROP TABLE IF EXISTS public.metric_hierarchies CASCADE;
DROP TABLE IF EXISTS public.measurement_types CASCADE;
DROP TABLE IF EXISTS public.uploaded_files CASCADE;
DROP TABLE IF EXISTS public.units CASCADE;
DROP TABLE IF EXISTS public.system_settings CASCADE;
DROP SEQUENCE IF EXISTS public.audit_logs_id_seq CASCADE;
DROP FUNCTION IF EXISTS public.audit_log_hash_chain() CASCADE;
DROP FUNCTION IF EXISTS public.audit_log_compute_hash(
    timestamp with time zone,
    character varying,
    character varying,
    character varying,
    character varying,
    jsonb,
    jsonb,
    character varying,
    character varying,
    character varying,
    character varying
) CASCADE;
DROP FUNCTION IF EXISTS public.fermplot_validation_flags_are_valid(jsonb) CASCADE;

"""


def upgrade() -> None:
    """Create the v0.1 schema baseline and seed reference data."""
    bind = op.get_bind()
    bind.exec_driver_sql(BASELINE_SCHEMA_SQL)
    bind.exec_driver_sql(REFERENCE_DATA_SQL)
    bind.exec_driver_sql("SELECT pg_catalog.set_config('search_path', 'public', false)")


def downgrade() -> None:
    """Drop the v0.1 baseline schema while preserving Alembic bookkeeping."""
    op.get_bind().exec_driver_sql(DOWNGRADE_SQL)
