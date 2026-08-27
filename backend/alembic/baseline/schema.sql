--
-- PostgreSQL database dump
--


-- Dumped from database version 16.14
-- Dumped by pg_dump version 16.14

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: pgcrypto; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;


--
-- Name: EXTENSION pgcrypto; Type: COMMENT; Schema: -; Owner: -
--



--
-- Name: uuid-ossp; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS "uuid-ossp" WITH SCHEMA public;


--
-- Name: EXTENSION "uuid-ossp"; Type: COMMENT; Schema: -; Owner: -
--



--
-- Name: audit_log_compute_hash_v2(timestamp with time zone, character varying, character varying, character varying, character varying, jsonb, jsonb, character varying, character varying, character varying, uuid, character varying); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.audit_log_compute_hash_v2(p_event_time timestamp with time zone, p_actor character varying, p_action character varying, p_target_type character varying, p_target_id character varying, p_before_json jsonb, p_after_json jsonb, p_request_id character varying, p_ip_address character varying, p_user_agent character varying, p_workspace_id uuid, p_prev_hash character varying) RETURNS character varying
    LANGUAGE sql STABLE
    AS $$
                SELECT encode(
                    digest(
                        'v2' || chr(31)
                        || COALESCE(p_event_time::text, '') || chr(31)
                        || COALESCE(p_actor, '') || chr(31)
                        || COALESCE(p_action, '') || chr(31)
                        || COALESCE(p_target_type, '') || chr(31)
                        || COALESCE(p_target_id, '') || chr(31)
                        || COALESCE(p_before_json::text, '') || chr(31)
                        || COALESCE(p_after_json::text, '') || chr(31)
                        || COALESCE(p_request_id, '') || chr(31)
                        || COALESCE(p_ip_address, '') || chr(31)
                        || COALESCE(p_user_agent, '') || chr(31)
                        || COALESCE(p_workspace_id::text, '<global>') || chr(31)
                        || COALESCE(p_prev_hash, ''),
                        'sha256'
                    ),
                    'hex'
                )::VARCHAR(64);
            $$;


--
-- Name: audit_log_hash_chain(); Type: FUNCTION; Schema: public; Owner: -
--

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
                    NEW.hash_version := 2;
                    NEW.row_hash := audit_log_compute_hash_v2(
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
                        NEW.workspace_id,
                        NEW.prev_hash
                    );
                    UPDATE audit_chain_head
                    SET latest_audit_id = NEW.id,
                        latest_hash = NEW.row_hash
                    WHERE id = 1;
                    RETURN NEW;
                END;
            $$;


--
-- Name: fermplot_check_analysis_inputs(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_analysis_inputs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            input_value text;
            input_id uuid;
            linked_workspace uuid;
            linked_run_id uuid;
            linked_file_id uuid;
        BEGIN
            IF NEW.input_query IS NOT NULL
               AND jsonb_typeof(NEW.input_query) <> 'object' THEN
                RAISE EXCEPTION 'analysis input_query must be a JSON object'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.input_query ? 'run_id' THEN
                BEGIN
                    input_id := (NEW.input_query ->> 'run_id')::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input_query run_id is not a UUID'
                        USING ERRCODE = '23514';
                END;
                IF NEW.run_id IS NULL OR input_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION 'analysis input_query run_id disagrees'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_query ? 'file_id' THEN
                BEGIN
                    input_id := (NEW.input_query ->> 'file_id')::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input_query file_id is not a UUID'
                        USING ERRCODE = '23514';
                END;
                IF NEW.uploaded_file_id IS NULL
                   OR input_id IS DISTINCT FROM NEW.uploaded_file_id THEN
                    RAISE EXCEPTION 'analysis input_query file_id disagrees'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_measurement_ids IS NULL THEN
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.input_measurement_ids) <> 'array' THEN
                RAISE EXCEPTION 'analysis input_measurement_ids must be an array'
                    USING ERRCODE = '23514';
            END IF;

            FOR input_value IN
                SELECT value
                FROM jsonb_array_elements_text(NEW.input_measurement_ids)
            LOOP
                BEGIN
                    input_id := input_value::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'analysis input measurement is not a UUID'
                        USING ERRCODE = '23514';
                END;
                SELECT workspace_id, run_id, file_id
                INTO linked_workspace, linked_run_id, linked_file_id
                FROM public.measurements
                WHERE id = input_id
                FOR SHARE;
                IF NOT FOUND
                   OR linked_workspace IS DISTINCT FROM NEW.workspace_id
                   OR (
                        NEW.run_id IS NOT NULL
                        AND linked_run_id IS DISTINCT FROM NEW.run_id
                   )
                   OR (
                        NEW.uploaded_file_id IS NOT NULL
                        AND linked_file_id IS DISTINCT FROM NEW.uploaded_file_id
                   ) THEN
                    RAISE EXCEPTION
                        'analysis input measurement crosses input or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$;


--
-- Name: fermplot_check_assay_lineage(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_assay_lineage() RETURNS trigger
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


--
-- Name: fermplot_check_curated_measurement_lineage(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_curated_measurement_lineage() RETURNS trigger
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


--
-- Name: fermplot_check_derived_metric_inputs(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_derived_metric_inputs() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            expected_workspace uuid;
            analysis_inputs jsonb;
            input_value text;
            input_id uuid;
            linked_workspace uuid;
            linked_run_id uuid;
        BEGIN
            SELECT workspace_id
            INTO expected_workspace
            FROM public.runs
            WHERE id = NEW.run_id
            FOR SHARE;

            IF NEW.analysis_run_id IS NOT NULL THEN
                SELECT input_measurement_ids
                INTO analysis_inputs
                FROM public.analysis_runs
                WHERE id = NEW.analysis_run_id
                FOR SHARE;
                IF NEW.input_measurement_ids IS DISTINCT FROM analysis_inputs THEN
                    RAISE EXCEPTION
                        'derived metric inputs disagree with analysis run'
                        USING ERRCODE = '23514';
                END IF;
            END IF;

            IF NEW.input_measurement_ids IS NULL THEN
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.input_measurement_ids) <> 'array' THEN
                RAISE EXCEPTION 'derived metric input ids must be an array'
                    USING ERRCODE = '23514';
            END IF;

            FOR input_value IN
                SELECT value
                FROM jsonb_array_elements_text(NEW.input_measurement_ids)
            LOOP
                BEGIN
                    input_id := input_value::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'derived metric input is not a UUID'
                        USING ERRCODE = '23514';
                END;
                SELECT workspace_id, run_id
                INTO linked_workspace, linked_run_id
                FROM public.measurements
                WHERE id = input_id
                FOR SHARE;
                IF NOT FOUND
                   OR linked_workspace IS DISTINCT FROM expected_workspace
                   OR linked_run_id IS DISTINCT FROM NEW.run_id THEN
                    RAISE EXCEPTION
                        'derived metric input crosses run or workspace'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$;


--
-- Name: fermplot_check_derived_metric_workspace(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_derived_metric_workspace() RETURNS trigger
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


--
-- Name: fermplot_check_ingestion_workspace_snapshot(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_ingestion_workspace_snapshot() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            new_top_workspace_id text;
            new_worker_workspace_id text;
            new_top_workspace_present boolean;
            new_worker_workspace_present boolean;
            source_workspace_id text;
        BEGIN
            IF NEW.step_details IS NOT NULL
               AND jsonb_typeof(NEW.step_details) <> 'object' THEN
                RAISE EXCEPTION
                    'ingestion job step_details must be a JSON object';
            END IF;

            SELECT workspace_id::text INTO source_workspace_id
            FROM public.data_sources
            WHERE id = NEW.data_source_id;

            IF source_workspace_id IS NULL THEN
                RAISE EXCEPTION
                    'ingestion job workspace snapshot does not match source';
            END IF;

            new_top_workspace_id := NEW.step_details ->> 'workspace_id';
            new_worker_workspace_id :=
                NEW.step_details #>> '{worker,workspace_id}';
            new_top_workspace_present :=
                COALESCE(NEW.step_details ? 'workspace_id', false);
            new_worker_workspace_present :=
                NEW.step_details #> '{worker,workspace_id}' IS NOT NULL;

            IF TG_OP = 'INSERT'
               AND NOT new_top_workspace_present
               AND NOT new_worker_workspace_present THEN
                NEW.step_details := jsonb_set(
                    COALESCE(NEW.step_details, '{}'::jsonb),
                    '{workspace_id}',
                    to_jsonb(source_workspace_id),
                    true
                );
                new_top_workspace_id := source_workspace_id;
                new_top_workspace_present := true;
            END IF;

            IF TG_OP = 'UPDATE'
               AND (
                   OLD.step_details -> 'workspace_id'
                       IS DISTINCT FROM NEW.step_details -> 'workspace_id'
                   OR OLD.step_details #> '{worker,workspace_id}'
                       IS DISTINCT FROM
                           NEW.step_details #> '{worker,workspace_id}'
               ) THEN
                RAISE EXCEPTION 'ingestion job workspace snapshot is immutable';
            END IF;

            IF (
                new_top_workspace_present
                AND source_workspace_id IS DISTINCT FROM new_top_workspace_id
            ) OR (
                new_worker_workspace_present
                AND source_workspace_id IS DISTINCT FROM new_worker_workspace_id
            ) THEN
                RAISE EXCEPTION
                    'ingestion job workspace snapshot does not match source';
            END IF;
            RETURN NEW;
        END;
        $$;


--
-- Name: fermplot_check_normalized_measurement_lineage(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_normalized_measurement_lineage() RETURNS trigger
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


--
-- Name: fermplot_check_process_phase_events(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_process_phase_events() RETURNS trigger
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


--
-- Name: fermplot_check_raw_measurement_lineage(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_raw_measurement_lineage() RETURNS trigger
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


--
-- Name: fermplot_check_sample_lineage(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_check_sample_lineage() RETURNS trigger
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


--
-- Name: fermplot_keep_analysis_run_identity(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_keep_analysis_run_identity() RETURNS trigger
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


--
-- Name: fermplot_keep_ingestion_source(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_keep_ingestion_source() RETURNS trigger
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


--
-- Name: fermplot_keep_lineage_identity(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_keep_lineage_identity() RETURNS trigger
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


--
-- Name: fermplot_keep_normalized_mapping_identity(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fermplot_keep_normalized_mapping_identity() RETURNS trigger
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


--
-- Name: fermplot_validation_flags_are_valid(jsonb); Type: FUNCTION; Schema: public; Owner: -
--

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

--
-- Name: access_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.access_requests (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    email character varying(255) NOT NULL,
    display_name character varying(255) NOT NULL,
    organization character varying(255),
    reason text,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    decided_at timestamp with time zone,
    decided_by_user_id uuid,
    user_id uuid,
    CONSTRAINT chk_access_requests_status CHECK (((status)::text = ANY ((ARRAY['pending'::character varying, 'approved'::character varying, 'declined'::character varying])::text[])))
);


--
-- Name: analysis_results; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: analysis_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.analysis_runs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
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


--
-- Name: assay_results; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: audit_chain_head; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_chain_head (
    id smallint NOT NULL,
    latest_audit_id bigint,
    latest_hash character varying(64),
    CONSTRAINT audit_chain_head_id_check CHECK ((id = 1)),
    CONSTRAINT audit_chain_head_latest_hash_check CHECK (((latest_hash IS NULL) OR (char_length((latest_hash)::text) = 64)))
);


--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: -
--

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
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY (ARRAY[('access_request'::character varying)::text, ('assay_result'::character varying)::text, ('curation_action'::character varying)::text, ('data_source'::character varying)::text, ('derived_metric'::character varying)::text, ('ingestion_job'::character varying)::text, ('measurement'::character varying)::text, ('metric'::character varying)::text, ('metric_quality_rules'::character varying)::text, ('metric_mapping'::character varying)::text, ('process_phase'::character varying)::text, ('run'::character varying)::text, ('run_event'::character varying)::text, ('sample'::character varying)::text, ('upload'::character varying)::text, ('user'::character varying)::text])))
)
PARTITION BY RANGE (event_time);


--
-- Name: audit_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.audit_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: audit_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.audit_logs_id_seq OWNED BY public.audit_logs.id;


--
-- Name: audit_logs_2026_05; Type: TABLE; Schema: public; Owner: -
--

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
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY (ARRAY[('access_request'::character varying)::text, ('assay_result'::character varying)::text, ('curation_action'::character varying)::text, ('data_source'::character varying)::text, ('derived_metric'::character varying)::text, ('ingestion_job'::character varying)::text, ('measurement'::character varying)::text, ('metric'::character varying)::text, ('metric_quality_rules'::character varying)::text, ('metric_mapping'::character varying)::text, ('process_phase'::character varying)::text, ('run'::character varying)::text, ('run_event'::character varying)::text, ('sample'::character varying)::text, ('upload'::character varying)::text, ('user'::character varying)::text])))
);


--
-- Name: audit_logs_2026_06; Type: TABLE; Schema: public; Owner: -
--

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
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY (ARRAY[('access_request'::character varying)::text, ('assay_result'::character varying)::text, ('curation_action'::character varying)::text, ('data_source'::character varying)::text, ('derived_metric'::character varying)::text, ('ingestion_job'::character varying)::text, ('measurement'::character varying)::text, ('metric'::character varying)::text, ('metric_quality_rules'::character varying)::text, ('metric_mapping'::character varying)::text, ('process_phase'::character varying)::text, ('run'::character varying)::text, ('run_event'::character varying)::text, ('sample'::character varying)::text, ('upload'::character varying)::text, ('user'::character varying)::text])))
);


--
-- Name: audit_logs_2026_07; Type: TABLE; Schema: public; Owner: -
--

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
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY (ARRAY[('access_request'::character varying)::text, ('assay_result'::character varying)::text, ('curation_action'::character varying)::text, ('data_source'::character varying)::text, ('derived_metric'::character varying)::text, ('ingestion_job'::character varying)::text, ('measurement'::character varying)::text, ('metric'::character varying)::text, ('metric_quality_rules'::character varying)::text, ('metric_mapping'::character varying)::text, ('process_phase'::character varying)::text, ('run'::character varying)::text, ('run_event'::character varying)::text, ('sample'::character varying)::text, ('upload'::character varying)::text, ('user'::character varying)::text])))
);


--
-- Name: audit_logs_2026_08; Type: TABLE; Schema: public; Owner: -
--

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
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY (ARRAY[('access_request'::character varying)::text, ('assay_result'::character varying)::text, ('curation_action'::character varying)::text, ('data_source'::character varying)::text, ('derived_metric'::character varying)::text, ('ingestion_job'::character varying)::text, ('measurement'::character varying)::text, ('metric'::character varying)::text, ('metric_quality_rules'::character varying)::text, ('metric_mapping'::character varying)::text, ('process_phase'::character varying)::text, ('run'::character varying)::text, ('run_event'::character varying)::text, ('sample'::character varying)::text, ('upload'::character varying)::text, ('user'::character varying)::text])))
);


--
-- Name: audit_logs_default; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_logs_default (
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
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY (ARRAY[('access_request'::character varying)::text, ('assay_result'::character varying)::text, ('curation_action'::character varying)::text, ('data_source'::character varying)::text, ('derived_metric'::character varying)::text, ('ingestion_job'::character varying)::text, ('measurement'::character varying)::text, ('metric'::character varying)::text, ('metric_quality_rules'::character varying)::text, ('metric_mapping'::character varying)::text, ('process_phase'::character varying)::text, ('run'::character varying)::text, ('run_event'::character varying)::text, ('sample'::character varying)::text, ('upload'::character varying)::text, ('user'::character varying)::text])))
);


--
-- Name: corpus_load_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.corpus_load_items (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    corpus_load_id uuid NOT NULL,
    corpus_run_key character varying(255) NOT NULL,
    entry_fingerprint character varying(64) NOT NULL,
    csv_sha256 character varying(64) NOT NULL,
    truth_sha256 character varying(64),
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    disposition character varying(20),
    run_id uuid,
    attempt_count integer DEFAULT 0 NOT NULL,
    error_message text,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_corpus_load_items_disposition CHECK (((disposition IS NULL) OR ((disposition)::text = ANY ((ARRAY['created'::character varying, 'adopted'::character varying])::text[])))),
    CONSTRAINT chk_corpus_load_items_status CHECK (((status)::text = ANY ((ARRAY['pending'::character varying, 'running'::character varying, 'completed'::character varying, 'failed'::character varying])::text[])))
);


--
-- Name: corpus_loads; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.corpus_loads (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    corpus_name character varying(255) NOT NULL,
    corpus_fingerprint character varying(64) NOT NULL,
    manifest_schema_version integer NOT NULL,
    generator_revision character varying(100) NOT NULL,
    expected_run_count integer NOT NULL,
    expected_measurement_count bigint,
    actor_label character varying(255) NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    created_count integer DEFAULT 0 NOT NULL,
    adopted_count integer DEFAULT 0 NOT NULL,
    failed_count integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT chk_corpus_loads_status CHECK (((status)::text = ANY ((ARRAY['pending'::character varying, 'running'::character varying, 'completed'::character varying, 'failed'::character varying])::text[])))
);


--
-- Name: curation_actions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.curation_actions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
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


--
-- Name: data_sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.data_sources (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    run_id uuid NOT NULL,
    uploaded_file_id uuid,
    source_type character varying(50) NOT NULL,
    source_name character varying(255),
    checksum character varying(64),
    ingested_at timestamp with time zone,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: derived_metrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.derived_metrics (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    run_id uuid NOT NULL,
    analysis_run_id uuid,
    analysis_result_id uuid,
    result_type character varying(50) NOT NULL,
    measurement_type_id uuid,
    variable_code character varying(100),
    variable_display_name character varying(255),
    method_version character varying(100) NOT NULL,
    version integer NOT NULL,
    lineage_hash character varying(64) NOT NULL,
    value_numeric double precision,
    value_json jsonb,
    quality_filter jsonb,
    input_measurement_ids jsonb,
    stale boolean DEFAULT false NOT NULL,
    created_by character varying(255),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: experiments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.experiments (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    description text,
    objective text,
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: ingestion_jobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ingestion_jobs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    data_source_id uuid NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    current_step character varying(20),
    step_details jsonb,
    error_message text,
    error_detail jsonb,
    job_attempt integer DEFAULT 0 NOT NULL,
    last_error_at timestamp with time zone,
    last_error_type character varying(100),
    last_error_message text,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    actor character varying(255),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: measurement_types; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.measurement_types (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    default_unit_id uuid,
    data_type character varying(20) DEFAULT 'numeric'::character varying NOT NULL,
    valid_range_min numeric(15,6),
    valid_range_max numeric(15,6),
    quality_rules jsonb DEFAULT '[]'::jsonb NOT NULL,
    metadata_schema jsonb,
    alternative_names jsonb,
    molar_mass double precision,
    method character varying(100),
    basis character varying(100),
    wavelength double precision,
    assay_type character varying(50),
    is_timeseries boolean DEFAULT true NOT NULL,
    measurement_category character varying(50),
    is_active boolean DEFAULT true NOT NULL,
    is_reviewed boolean DEFAULT true NOT NULL,
    analysis_role character varying(20),
    current_version integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_measurement_types_data_type CHECK (((data_type)::text = ANY ((ARRAY['numeric'::character varying, 'text'::character varying, 'binary'::character varying, 'json'::character varying])::text[])))
);


--
-- Name: measurements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.measurements (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    file_id uuid,
    run_id uuid,
    measurement_type_id uuid NOT NULL,
    measurement_type_version integer,
    time_hours double precision NOT NULL,
    ts_utc timestamp with time zone,
    ts_raw character varying(100),
    time_source character varying(20) DEFAULT 'export'::character varying,
    timezone character varying(64),
    unit_id uuid,
    quality character varying(20) DEFAULT 'good'::character varying NOT NULL,
    metadata jsonb,
    value_numeric double precision,
    value_text text,
    value_json jsonb,
    binary_data bytea,
    normalized_measurement_id uuid,
    CONSTRAINT chk_measurements_one_value CHECK (((((((value_numeric IS NOT NULL))::integer + ((value_text IS NOT NULL))::integer) + ((value_json IS NOT NULL))::integer) + ((binary_data IS NOT NULL))::integer) = 1)),
    CONSTRAINT chk_measurements_quality CHECK (((quality)::text = ANY ((ARRAY['good'::character varying, 'suspect'::character varying, 'bad'::character varying])::text[])))
);


--
-- Name: measurements_normalized; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.measurements_normalized (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    raw_measurement_id uuid NOT NULL,
    job_id uuid NOT NULL,
    data_source_id uuid NOT NULL,
    measurement_type_id uuid NOT NULL,
    measurement_type_version integer,
    metric_mapping_id uuid,
    time_hours double precision NOT NULL,
    ts_utc timestamp with time zone,
    ts_raw character varying(100),
    time_source character varying(20) DEFAULT 'export'::character varying NOT NULL,
    timezone character varying(64),
    unit_id uuid,
    original_unit_id uuid,
    value_numeric double precision,
    original_value double precision,
    value_text text,
    quality character varying(20) DEFAULT 'good'::character varying NOT NULL,
    validation_flags jsonb,
    norm_metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_measurements_normalized_quality CHECK (((quality)::text = ANY ((ARRAY['good'::character varying, 'suspect'::character varying, 'bad'::character varying])::text[]))),
    CONSTRAINT chk_measurements_normalized_validation_flags CHECK (public.fermplot_validation_flags_are_valid(validation_flags))
);


--
-- Name: measurements_raw; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: metric_hierarchies; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.metric_hierarchies (
    parent_metric_id uuid NOT NULL,
    child_metric_id uuid NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    CONSTRAINT ck_metric_hierarchies_no_self_ref CHECK ((parent_metric_id <> child_metric_id))
);


--
-- Name: metric_mappings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.metric_mappings (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    data_source_id uuid NOT NULL,
    column_name character varying(255) NOT NULL,
    measurement_type_id uuid,
    unit_id uuid,
    resolution_method character varying(20) NOT NULL,
    confidence double precision DEFAULT '0'::double precision NOT NULL,
    candidates_json jsonb,
    is_confirmed boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: metric_revisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.metric_revisions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    measurement_type_id uuid NOT NULL,
    version integer NOT NULL,
    changed_by character varying(255) NOT NULL,
    changed_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    snapshot jsonb NOT NULL,
    change_note text
);


--
-- Name: process_phases; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.roles (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    name character varying(50) NOT NULL,
    description text
);


--
-- Name: run_events; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: run_metrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.run_metrics (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    run_id uuid NOT NULL,
    measurement_type_id uuid NOT NULL,
    value_numeric double precision,
    value_text text,
    value_json jsonb,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


--
-- Name: runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.runs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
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


--
-- Name: samples; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: service_principal_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.service_principal_roles (
    service_principal_id uuid NOT NULL,
    role_id uuid NOT NULL,
    assigned_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    assigned_by uuid
);


--
-- Name: service_principals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.service_principals (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    name character varying(255) NOT NULL,
    api_key_hash character varying(64) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: system_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.system_settings (
    key character varying(100) NOT NULL,
    value jsonb NOT NULL,
    description text,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: units; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.units (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    symbol character varying(20) NOT NULL,
    name character varying(100) NOT NULL,
    unit_type character varying(50) NOT NULL,
    conversion_factor numeric(15,6),
    conversion_offset numeric(15,6),
    base_unit_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


--
-- Name: uploaded_files; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.uploaded_files (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    filename character varying(255) NOT NULL,
    file_path text,
    file_size integer NOT NULL,
    status character varying(20) DEFAULT 'completed'::character varying NOT NULL,
    upload_metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_uploaded_files_status CHECK (((status)::text = ANY ((ARRAY['processing'::character varying, 'completed'::character varying, 'failed'::character varying])::text[])))
);


--
-- Name: user_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_roles (
    user_id uuid NOT NULL,
    role_id uuid NOT NULL,
    assigned_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    assigned_by uuid
);


--
-- Name: user_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_sessions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    current_token_id character varying(32) NOT NULL,
    previous_token_id character varying(32),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    last_rotated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    revoked_at timestamp with time zone,
    revoked_reason character varying(40),
    user_agent character varying(255),
    ip_address character varying(45)
);


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    email character varying(255) NOT NULL,
    display_name character varying(255) NOT NULL,
    password_hash character varying(255),
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: workspace_memberships; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.workspace_memberships (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    workspace_id uuid NOT NULL,
    role_id uuid NOT NULL,
    user_id uuid,
    service_principal_id uuid,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_workspace_memberships_one_principal CHECK ((((user_id IS NOT NULL) AND (service_principal_id IS NULL)) OR ((user_id IS NULL) AND (service_principal_id IS NOT NULL))))
);


--
-- Name: workspaces; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.workspaces (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    slug character varying(100) NOT NULL,
    name character varying(255) NOT NULL,
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_workspaces_status CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'archived'::character varying, 'quarantined'::character varying])::text[])))
);


--
-- Name: audit_logs_2026_05; Type: TABLE ATTACH; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_05 FOR VALUES FROM ('2026-05-01 00:00:00+00') TO ('2026-06-01 00:00:00+00');


--
-- Name: audit_logs_2026_06; Type: TABLE ATTACH; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_06 FOR VALUES FROM ('2026-06-01 00:00:00+00') TO ('2026-07-01 00:00:00+00');


--
-- Name: audit_logs_2026_07; Type: TABLE ATTACH; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_07 FOR VALUES FROM ('2026-07-01 00:00:00+00') TO ('2026-08-01 00:00:00+00');


--
-- Name: audit_logs_2026_08; Type: TABLE ATTACH; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_08 FOR VALUES FROM ('2026-08-01 00:00:00+00') TO ('2026-09-01 00:00:00+00');


--
-- Name: audit_logs_default; Type: TABLE ATTACH; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_default DEFAULT;


--
-- Name: audit_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs ALTER COLUMN id SET DEFAULT nextval('public.audit_logs_id_seq'::regclass);


--
-- Name: access_requests access_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_pkey PRIMARY KEY (id);


--
-- Name: analysis_results analysis_results_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_results
    ADD CONSTRAINT analysis_results_pkey PRIMARY KEY (id);


--
-- Name: analysis_runs analysis_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_pkey PRIMARY KEY (id);


--
-- Name: assay_results assay_results_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_pkey PRIMARY KEY (id);


--
-- Name: audit_chain_head audit_chain_head_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_chain_head
    ADD CONSTRAINT audit_chain_head_pkey PRIMARY KEY (id);


--
-- Name: corpus_load_items corpus_load_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_load_items
    ADD CONSTRAINT corpus_load_items_pkey PRIMARY KEY (id);


--
-- Name: corpus_loads corpus_loads_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_loads
    ADD CONSTRAINT corpus_loads_pkey PRIMARY KEY (id);


--
-- Name: curation_actions curation_actions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_pkey PRIMARY KEY (id);


--
-- Name: data_sources data_sources_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_pkey PRIMARY KEY (id);


--
-- Name: derived_metrics derived_metrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.derived_metrics
    ADD CONSTRAINT derived_metrics_pkey PRIMARY KEY (id);


--
-- Name: experiments experiments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.experiments
    ADD CONSTRAINT experiments_pkey PRIMARY KEY (id);


--
-- Name: ingestion_jobs ingestion_jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_pkey PRIMARY KEY (id);


--
-- Name: measurement_types measurement_types_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurement_types
    ADD CONSTRAINT measurement_types_code_key UNIQUE (code);


--
-- Name: measurement_types measurement_types_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurement_types
    ADD CONSTRAINT measurement_types_pkey PRIMARY KEY (id);


--
-- Name: measurements_normalized measurements_normalized_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_pkey PRIMARY KEY (id);


--
-- Name: measurements measurements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_pkey PRIMARY KEY (id);


--
-- Name: measurements_raw measurements_raw_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_raw
    ADD CONSTRAINT measurements_raw_pkey PRIMARY KEY (id);


--
-- Name: metric_hierarchies metric_hierarchies_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_hierarchies
    ADD CONSTRAINT metric_hierarchies_pkey PRIMARY KEY (parent_metric_id, child_metric_id);


--
-- Name: metric_mappings metric_mappings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_pkey PRIMARY KEY (id);


--
-- Name: metric_revisions metric_revisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_revisions
    ADD CONSTRAINT metric_revisions_pkey PRIMARY KEY (id);


--
-- Name: process_phases process_phases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_pkey PRIMARY KEY (id);


--
-- Name: roles roles_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_name_key UNIQUE (name);


--
-- Name: roles roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_pkey PRIMARY KEY (id);


--
-- Name: run_events run_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.run_events
    ADD CONSTRAINT run_events_pkey PRIMARY KEY (id);


--
-- Name: run_metrics run_metrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_pkey PRIMARY KEY (id);


--
-- Name: runs runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_pkey PRIMARY KEY (id);


--
-- Name: samples samples_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_pkey PRIMARY KEY (id);


--
-- Name: service_principal_roles service_principal_roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.service_principal_roles
    ADD CONSTRAINT service_principal_roles_pkey PRIMARY KEY (service_principal_id, role_id);


--
-- Name: service_principals service_principals_api_key_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.service_principals
    ADD CONSTRAINT service_principals_api_key_hash_key UNIQUE (api_key_hash);


--
-- Name: service_principals service_principals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.service_principals
    ADD CONSTRAINT service_principals_pkey PRIMARY KEY (id);


--
-- Name: system_settings system_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.system_settings
    ADD CONSTRAINT system_settings_pkey PRIMARY KEY (key);


--
-- Name: units units_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.units
    ADD CONSTRAINT units_pkey PRIMARY KEY (id);


--
-- Name: units units_symbol_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.units
    ADD CONSTRAINT units_symbol_key UNIQUE (symbol);


--
-- Name: uploaded_files uploaded_files_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.uploaded_files
    ADD CONSTRAINT uploaded_files_pkey PRIMARY KEY (id);


--
-- Name: analysis_runs uq_analysis_runs_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT uq_analysis_runs_id_workspace UNIQUE (id, workspace_id);


--
-- Name: corpus_load_items uq_corpus_load_items_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_load_items
    ADD CONSTRAINT uq_corpus_load_items_id_workspace UNIQUE (id, workspace_id);


--
-- Name: corpus_load_items uq_corpus_load_items_load_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_load_items
    ADD CONSTRAINT uq_corpus_load_items_load_key UNIQUE (corpus_load_id, corpus_run_key);


--
-- Name: corpus_loads uq_corpus_loads_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_loads
    ADD CONSTRAINT uq_corpus_loads_id_workspace UNIQUE (id, workspace_id);


--
-- Name: corpus_loads uq_corpus_loads_workspace_name; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_loads
    ADD CONSTRAINT uq_corpus_loads_workspace_name UNIQUE (workspace_id, corpus_name);


--
-- Name: curation_actions uq_curation_actions_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT uq_curation_actions_id_workspace UNIQUE (id, workspace_id);


--
-- Name: data_sources uq_data_sources_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT uq_data_sources_id_workspace UNIQUE (id, workspace_id);


--
-- Name: derived_metrics uq_derived_metrics_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.derived_metrics
    ADD CONSTRAINT uq_derived_metrics_version UNIQUE (run_id, result_type, variable_code, method_version, version);


--
-- Name: experiments uq_experiments_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.experiments
    ADD CONSTRAINT uq_experiments_id_workspace UNIQUE (id, workspace_id);


--
-- Name: measurements uq_measurements_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT uq_measurements_id_workspace UNIQUE (id, workspace_id);


--
-- Name: metric_mappings uq_metric_mapping_ds_col; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT uq_metric_mapping_ds_col UNIQUE (data_source_id, column_name);


--
-- Name: metric_revisions uq_metric_revisions_measurement_type_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_revisions
    ADD CONSTRAINT uq_metric_revisions_measurement_type_version UNIQUE (measurement_type_id, version);


--
-- Name: runs uq_runs_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT uq_runs_id_workspace UNIQUE (id, workspace_id);


--
-- Name: samples uq_samples_run_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT uq_samples_run_code UNIQUE (run_id, sample_code);


--
-- Name: uploaded_files uq_uploaded_files_id_workspace; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.uploaded_files
    ADD CONSTRAINT uq_uploaded_files_id_workspace UNIQUE (id, workspace_id);


--
-- Name: workspace_memberships uq_workspace_memberships_service; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT uq_workspace_memberships_service UNIQUE (workspace_id, service_principal_id);


--
-- Name: workspace_memberships uq_workspace_memberships_user; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT uq_workspace_memberships_user UNIQUE (workspace_id, user_id);


--
-- Name: user_roles user_roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_pkey PRIMARY KEY (user_id, role_id);


--
-- Name: user_sessions user_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_pkey PRIMARY KEY (id);


--
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: workspace_memberships workspace_memberships_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT workspace_memberships_pkey PRIMARY KEY (id);


--
-- Name: workspaces workspaces_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_pkey PRIMARY KEY (id);


--
-- Name: workspaces workspaces_slug_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_slug_key UNIQUE (slug);


--
-- Name: idx_audit_logs_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_action ON ONLY public.audit_logs USING btree (action);


--
-- Name: audit_logs_2026_05_action_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_05_action_idx ON public.audit_logs_2026_05 USING btree (action);


--
-- Name: idx_audit_logs_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_actor ON ONLY public.audit_logs USING btree (actor);


--
-- Name: audit_logs_2026_05_actor_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_05_actor_idx ON public.audit_logs_2026_05 USING btree (actor);


--
-- Name: idx_audit_logs_event_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_event_time ON ONLY public.audit_logs USING btree (event_time);


--
-- Name: audit_logs_2026_05_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_05_event_time_idx ON public.audit_logs_2026_05 USING btree (event_time);


--
-- Name: idx_audit_logs_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_id ON ONLY public.audit_logs USING btree (id);


--
-- Name: audit_logs_2026_05_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_05_id_idx ON public.audit_logs_2026_05 USING btree (id);


--
-- Name: idx_audit_logs_target; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_target ON ONLY public.audit_logs USING btree (target_type, target_id);


--
-- Name: audit_logs_2026_05_target_type_target_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_05_target_type_target_id_idx ON public.audit_logs_2026_05 USING btree (target_type, target_id);


--
-- Name: idx_audit_logs_workspace_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_audit_logs_workspace_event ON ONLY public.audit_logs USING btree (workspace_id, event_time);


--
-- Name: audit_logs_2026_05_workspace_id_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_05_workspace_id_event_time_idx ON public.audit_logs_2026_05 USING btree (workspace_id, event_time);


--
-- Name: audit_logs_2026_06_action_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_06_action_idx ON public.audit_logs_2026_06 USING btree (action);


--
-- Name: audit_logs_2026_06_actor_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_06_actor_idx ON public.audit_logs_2026_06 USING btree (actor);


--
-- Name: audit_logs_2026_06_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_06_event_time_idx ON public.audit_logs_2026_06 USING btree (event_time);


--
-- Name: audit_logs_2026_06_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_06_id_idx ON public.audit_logs_2026_06 USING btree (id);


--
-- Name: audit_logs_2026_06_target_type_target_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_06_target_type_target_id_idx ON public.audit_logs_2026_06 USING btree (target_type, target_id);


--
-- Name: audit_logs_2026_06_workspace_id_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_06_workspace_id_event_time_idx ON public.audit_logs_2026_06 USING btree (workspace_id, event_time);


--
-- Name: audit_logs_2026_07_action_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_07_action_idx ON public.audit_logs_2026_07 USING btree (action);


--
-- Name: audit_logs_2026_07_actor_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_07_actor_idx ON public.audit_logs_2026_07 USING btree (actor);


--
-- Name: audit_logs_2026_07_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_07_event_time_idx ON public.audit_logs_2026_07 USING btree (event_time);


--
-- Name: audit_logs_2026_07_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_07_id_idx ON public.audit_logs_2026_07 USING btree (id);


--
-- Name: audit_logs_2026_07_target_type_target_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_07_target_type_target_id_idx ON public.audit_logs_2026_07 USING btree (target_type, target_id);


--
-- Name: audit_logs_2026_07_workspace_id_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_07_workspace_id_event_time_idx ON public.audit_logs_2026_07 USING btree (workspace_id, event_time);


--
-- Name: audit_logs_2026_08_action_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_08_action_idx ON public.audit_logs_2026_08 USING btree (action);


--
-- Name: audit_logs_2026_08_actor_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_08_actor_idx ON public.audit_logs_2026_08 USING btree (actor);


--
-- Name: audit_logs_2026_08_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_08_event_time_idx ON public.audit_logs_2026_08 USING btree (event_time);


--
-- Name: audit_logs_2026_08_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_08_id_idx ON public.audit_logs_2026_08 USING btree (id);


--
-- Name: audit_logs_2026_08_target_type_target_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_08_target_type_target_id_idx ON public.audit_logs_2026_08 USING btree (target_type, target_id);


--
-- Name: audit_logs_2026_08_workspace_id_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_2026_08_workspace_id_event_time_idx ON public.audit_logs_2026_08 USING btree (workspace_id, event_time);


--
-- Name: audit_logs_default_action_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_default_action_idx ON public.audit_logs_default USING btree (action);


--
-- Name: audit_logs_default_actor_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_default_actor_idx ON public.audit_logs_default USING btree (actor);


--
-- Name: audit_logs_default_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_default_event_time_idx ON public.audit_logs_default USING btree (event_time);


--
-- Name: audit_logs_default_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_default_id_idx ON public.audit_logs_default USING btree (id);


--
-- Name: audit_logs_default_target_type_target_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_default_target_type_target_id_idx ON public.audit_logs_default USING btree (target_type, target_id);


--
-- Name: audit_logs_default_workspace_id_event_time_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX audit_logs_default_workspace_id_event_time_idx ON public.audit_logs_default USING btree (workspace_id, event_time);


--
-- Name: idx_access_requests_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_access_requests_status_created ON public.access_requests USING btree (status, created_at);


--
-- Name: idx_analysis_results_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_analysis_results_run_id ON public.analysis_results USING btree (analysis_run_id);


--
-- Name: idx_analysis_results_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_analysis_results_type ON public.analysis_results USING btree (result_type);


--
-- Name: idx_analysis_runs_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_analysis_runs_created_at ON public.analysis_runs USING btree (created_at);


--
-- Name: idx_analysis_runs_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_analysis_runs_run_id ON public.analysis_runs USING btree (run_id);


--
-- Name: idx_analysis_runs_uploaded_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_analysis_runs_uploaded_file_id ON public.analysis_runs USING btree (uploaded_file_id);


--
-- Name: idx_analysis_runs_workspace_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_analysis_runs_workspace_created ON public.analysis_runs USING btree (workspace_id, created_at);


--
-- Name: idx_assay_results_measurement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_assay_results_measurement_id ON public.assay_results USING btree (measurement_id);


--
-- Name: idx_assay_results_run_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_assay_results_run_type ON public.assay_results USING btree (run_id, measurement_type_id);


--
-- Name: idx_assay_results_sample_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_assay_results_sample_id ON public.assay_results USING btree (sample_id);


--
-- Name: idx_corpus_load_items_workspace_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_corpus_load_items_workspace_status ON public.corpus_load_items USING btree (workspace_id, status);


--
-- Name: idx_corpus_loads_workspace_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_corpus_loads_workspace_created ON public.corpus_loads USING btree (workspace_id, created_at);


--
-- Name: idx_curation_actions_action_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_curation_actions_action_type ON public.curation_actions USING btree (action_type);


--
-- Name: idx_curation_actions_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_curation_actions_created_at ON public.curation_actions USING btree (created_at);


--
-- Name: idx_curation_actions_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_curation_actions_status ON public.curation_actions USING btree (status);


--
-- Name: idx_curation_actions_workspace_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_curation_actions_workspace_created ON public.curation_actions USING btree (workspace_id, created_at);


--
-- Name: idx_data_sources_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_data_sources_run_id ON public.data_sources USING btree (run_id);


--
-- Name: idx_data_sources_workspace_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_data_sources_workspace_created ON public.data_sources USING btree (workspace_id, created_at);


--
-- Name: idx_derived_metrics_latest_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_derived_metrics_latest_key ON public.derived_metrics USING btree (run_id, result_type, variable_code, method_version, version);


--
-- Name: idx_derived_metrics_run_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_derived_metrics_run_created ON public.derived_metrics USING btree (run_id, created_at);


--
-- Name: idx_experiments_workspace_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_experiments_workspace_name ON public.experiments USING btree (workspace_id, name);


--
-- Name: idx_ingestion_jobs_claim; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ingestion_jobs_claim ON public.ingestion_jobs USING btree (status, created_at);


--
-- Name: idx_ingestion_jobs_ds; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ingestion_jobs_ds ON public.ingestion_jobs USING btree (data_source_id);


--
-- Name: idx_ingestion_jobs_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ingestion_jobs_status ON public.ingestion_jobs USING btree (status);


--
-- Name: idx_measurement_types_active_reviewed; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurement_types_active_reviewed ON public.measurement_types USING btree (is_active, is_reviewed);


--
-- Name: idx_measurement_types_alt_names; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurement_types_alt_names ON public.measurement_types USING gin (alternative_names);


--
-- Name: idx_measurement_types_analysis_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurement_types_analysis_role ON public.measurement_types USING btree (analysis_role);


--
-- Name: idx_measurement_types_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurement_types_code ON public.measurement_types USING btree (code);


--
-- Name: idx_measurements_file_type_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_file_type_time ON public.measurements USING btree (file_id, measurement_type_id, time_hours DESC);


--
-- Name: idx_measurements_metadata_gin; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_metadata_gin ON public.measurements USING gin (metadata);


--
-- Name: idx_measurements_normalized_measurement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_normalized_measurement_id ON public.measurements USING btree (normalized_measurement_id);


--
-- Name: idx_measurements_run_quality; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_run_quality ON public.measurements USING btree (run_id, quality) INCLUDE (workspace_id);


--
-- Name: idx_measurements_run_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_run_time ON public.measurements USING btree (run_id, time_hours DESC);


--
-- Name: idx_measurements_run_type_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_run_type_time ON public.measurements USING btree (run_id, measurement_type_id, time_hours DESC);


--
-- Name: idx_measurements_ts_utc; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_ts_utc ON public.measurements USING btree (ts_utc);


--
-- Name: idx_measurements_type_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_type_time ON public.measurements USING btree (measurement_type_id, time_hours DESC);


--
-- Name: idx_measurements_workspace_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_measurements_workspace_time ON public.measurements USING btree (workspace_id, time_hours DESC);


--
-- Name: idx_metric_hierarchies_child; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_metric_hierarchies_child ON public.metric_hierarchies USING btree (child_metric_id);


--
-- Name: idx_norm_data_source_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_norm_data_source_id ON public.measurements_normalized USING btree (data_source_id);


--
-- Name: idx_norm_job_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_norm_job_id ON public.measurements_normalized USING btree (job_id);


--
-- Name: idx_norm_raw_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_norm_raw_id ON public.measurements_normalized USING btree (raw_measurement_id);


--
-- Name: idx_norm_type_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_norm_type_time ON public.measurements_normalized USING btree (measurement_type_id, time_hours);


--
-- Name: idx_process_phases_end_event_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_process_phases_end_event_id ON public.process_phases USING btree (end_event_id);


--
-- Name: idx_process_phases_run_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_process_phases_run_type ON public.process_phases USING btree (run_id, phase_type);


--
-- Name: idx_process_phases_start_event_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_process_phases_start_event_id ON public.process_phases USING btree (start_event_id);


--
-- Name: idx_raw_data_source_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_raw_data_source_id ON public.measurements_raw USING btree (data_source_id);


--
-- Name: idx_raw_ds_col_row; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_raw_ds_col_row ON public.measurements_raw USING btree (data_source_id, column_name, row_index);


--
-- Name: idx_raw_ds_col_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_raw_ds_col_time ON public.measurements_raw USING btree (data_source_id, column_name, time_hours);


--
-- Name: idx_raw_job_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_raw_job_id ON public.measurements_raw USING btree (job_id);


--
-- Name: idx_run_events_event_ts; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_run_events_event_ts ON public.run_events USING btree (event_ts_utc);


--
-- Name: idx_run_events_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_run_events_run_id ON public.run_events USING btree (run_id);


--
-- Name: idx_run_metrics_run; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_run_metrics_run ON public.run_metrics USING btree (run_id);


--
-- Name: idx_run_metrics_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_run_metrics_type ON public.run_metrics USING btree (measurement_type_id);


--
-- Name: idx_runs_experiment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_experiment_id ON public.runs USING btree (experiment_id);


--
-- Name: idx_runs_metadata_tags_gin; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_metadata_tags_gin ON public.runs USING gin (((metadata -> 'tags'::text)) jsonb_path_ops);


--
-- Name: idx_runs_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_status ON public.runs USING btree (status);


--
-- Name: idx_runs_workspace_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_workspace_created_id ON public.runs USING btree (workspace_id, created_at DESC, id DESC);


--
-- Name: idx_runs_workspace_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_workspace_name ON public.runs USING btree (workspace_id, name);


--
-- Name: idx_runs_workspace_seed; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_workspace_seed ON public.runs USING btree (workspace_id, (
CASE
    WHEN ((jsonb_typeof((metadata -> 'seed'::text)) = 'number'::text) AND ((metadata ->> 'seed'::text) ~ '^-?[0-9]+$'::text) AND (((metadata ->> 'seed'::text))::numeric >= ('-9223372036854775808'::bigint)::numeric) AND (((metadata ->> 'seed'::text))::numeric <= ('9223372036854775807'::bigint)::numeric)) THEN ((metadata ->> 'seed'::text))::bigint
    ELSE NULL::bigint
END));


--
-- Name: idx_runs_workspace_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_runs_workspace_status_created ON public.runs USING btree (workspace_id, status, created_at DESC, id DESC);


--
-- Name: idx_samples_data_source_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_samples_data_source_id ON public.samples USING btree (data_source_id);


--
-- Name: idx_samples_run_time; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_samples_run_time ON public.samples USING btree (run_id, sample_time_hours);


--
-- Name: idx_service_principal_roles_role_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_service_principal_roles_role_id ON public.service_principal_roles USING btree (role_id);


--
-- Name: idx_units_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_units_type ON public.units USING btree (unit_type);


--
-- Name: idx_uploaded_files_workspace_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_uploaded_files_workspace_created ON public.uploaded_files USING btree (workspace_id, created_at);


--
-- Name: idx_user_roles_role_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_user_roles_role_id ON public.user_roles USING btree (role_id);


--
-- Name: idx_user_sessions_user_live; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_user_sessions_user_live ON public.user_sessions USING btree (user_id, revoked_at);


--
-- Name: idx_workspace_memberships_service_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_workspace_memberships_service_active ON public.workspace_memberships USING btree (service_principal_id, is_active);


--
-- Name: idx_workspace_memberships_user_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_workspace_memberships_user_active ON public.workspace_memberships USING btree (user_id, is_active);


--
-- Name: idx_workspace_memberships_workspace_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_workspace_memberships_workspace_active ON public.workspace_memberships USING btree (workspace_id, is_active);


--
-- Name: idx_workspaces_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_workspaces_status ON public.workspaces USING btree (status);


--
-- Name: ix_data_sources_run_id_checksum; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_data_sources_run_id_checksum ON public.data_sources USING btree (run_id, checksum) WHERE (checksum IS NOT NULL);


--
-- Name: uq_runs_workspace_corpus_run_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_runs_workspace_corpus_run_key ON public.runs USING btree (workspace_id, ((metadata ->> 'corpus_run_key'::text))) WHERE ((metadata ? 'corpus_run_key'::text) AND (length((metadata ->> 'corpus_run_key'::text)) > 0));


--
-- Name: audit_logs_2026_05_action_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_05_action_idx;


--
-- Name: audit_logs_2026_05_actor_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_05_actor_idx;


--
-- Name: audit_logs_2026_05_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_05_event_time_idx;


--
-- Name: audit_logs_2026_05_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_05_id_idx;


--
-- Name: audit_logs_2026_05_target_type_target_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_05_target_type_target_id_idx;


--
-- Name: audit_logs_2026_05_workspace_id_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_05_workspace_id_event_time_idx;


--
-- Name: audit_logs_2026_06_action_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_06_action_idx;


--
-- Name: audit_logs_2026_06_actor_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_06_actor_idx;


--
-- Name: audit_logs_2026_06_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_06_event_time_idx;


--
-- Name: audit_logs_2026_06_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_06_id_idx;


--
-- Name: audit_logs_2026_06_target_type_target_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_06_target_type_target_id_idx;


--
-- Name: audit_logs_2026_06_workspace_id_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_06_workspace_id_event_time_idx;


--
-- Name: audit_logs_2026_07_action_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_07_action_idx;


--
-- Name: audit_logs_2026_07_actor_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_07_actor_idx;


--
-- Name: audit_logs_2026_07_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_07_event_time_idx;


--
-- Name: audit_logs_2026_07_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_07_id_idx;


--
-- Name: audit_logs_2026_07_target_type_target_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_07_target_type_target_id_idx;


--
-- Name: audit_logs_2026_07_workspace_id_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_07_workspace_id_event_time_idx;


--
-- Name: audit_logs_2026_08_action_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_08_action_idx;


--
-- Name: audit_logs_2026_08_actor_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_08_actor_idx;


--
-- Name: audit_logs_2026_08_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_08_event_time_idx;


--
-- Name: audit_logs_2026_08_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_08_id_idx;


--
-- Name: audit_logs_2026_08_target_type_target_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_08_target_type_target_id_idx;


--
-- Name: audit_logs_2026_08_workspace_id_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_08_workspace_id_event_time_idx;


--
-- Name: audit_logs_default_action_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_default_action_idx;


--
-- Name: audit_logs_default_actor_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_default_actor_idx;


--
-- Name: audit_logs_default_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_default_event_time_idx;


--
-- Name: audit_logs_default_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_default_id_idx;


--
-- Name: audit_logs_default_target_type_target_id_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_default_target_type_target_id_idx;


--
-- Name: audit_logs_default_workspace_id_event_time_idx; Type: INDEX ATTACH; Schema: public; Owner: -
--

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_default_workspace_id_event_time_idx;


--
-- Name: analysis_results trg_analysis_results_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_analysis_results_immutable_lineage BEFORE UPDATE OF analysis_run_id ON public.analysis_results FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('analysis_run_id');


--
-- Name: analysis_runs trg_analysis_runs_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_analysis_runs_immutable_lineage BEFORE UPDATE OF workspace_id ON public.analysis_runs FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id');


--
-- Name: analysis_runs trg_analysis_runs_immutable_run; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_analysis_runs_immutable_run BEFORE UPDATE OF run_id ON public.analysis_runs FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_analysis_run_identity();


--
-- Name: analysis_runs trg_analysis_runs_input_workspace; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_analysis_runs_input_workspace AFTER INSERT OR UPDATE OF workspace_id, run_id, uploaded_file_id, input_query, input_measurement_ids ON public.analysis_runs DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_analysis_inputs();


--
-- Name: assay_results trg_assay_results_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_assay_results_immutable_lineage BEFORE UPDATE OF sample_id, run_id ON public.assay_results FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('sample_id', 'run_id');


--
-- Name: assay_results trg_assay_results_run_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_assay_results_run_lineage AFTER INSERT OR UPDATE ON public.assay_results DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_assay_lineage();


--
-- Name: audit_logs trg_audit_log_hash_chain; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_audit_log_hash_chain BEFORE INSERT ON public.audit_logs FOR EACH ROW EXECUTE FUNCTION public.audit_log_hash_chain();


--
-- Name: curation_actions trg_curation_actions_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_curation_actions_immutable_lineage BEFORE UPDATE OF workspace_id ON public.curation_actions FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id');


--
-- Name: data_sources trg_data_sources_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_data_sources_immutable_lineage BEFORE UPDATE OF workspace_id, run_id ON public.data_sources FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id', 'run_id');


--
-- Name: derived_metrics trg_derived_metrics_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_derived_metrics_immutable_lineage BEFORE UPDATE OF run_id ON public.derived_metrics FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('run_id');


--
-- Name: derived_metrics trg_derived_metrics_input_workspace; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_derived_metrics_input_workspace AFTER INSERT OR UPDATE OF run_id, analysis_run_id, input_measurement_ids ON public.derived_metrics DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_derived_metric_inputs();


--
-- Name: derived_metrics trg_derived_metrics_workspace; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_derived_metrics_workspace AFTER INSERT OR UPDATE ON public.derived_metrics DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_derived_metric_workspace();


--
-- Name: experiments trg_experiments_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_experiments_immutable_lineage BEFORE UPDATE OF workspace_id ON public.experiments FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id');


--
-- Name: ingestion_jobs trg_ingestion_jobs_immutable_source; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ingestion_jobs_immutable_source BEFORE UPDATE OF data_source_id ON public.ingestion_jobs FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_ingestion_source();


--
-- Name: ingestion_jobs trg_ingestion_jobs_workspace_snapshot; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ingestion_jobs_workspace_snapshot BEFORE INSERT OR UPDATE ON public.ingestion_jobs FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_ingestion_workspace_snapshot();


--
-- Name: measurements trg_measurements_curated_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_measurements_curated_lineage AFTER INSERT OR UPDATE ON public.measurements DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_curated_measurement_lineage();


--
-- Name: measurements trg_measurements_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_measurements_immutable_lineage BEFORE UPDATE OF workspace_id, run_id ON public.measurements FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id', '+run_id');


--
-- Name: measurements_normalized trg_measurements_normalized_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_measurements_normalized_immutable_lineage BEFORE UPDATE OF raw_measurement_id, job_id, data_source_id ON public.measurements_normalized FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('raw_measurement_id', 'job_id', 'data_source_id');


--
-- Name: measurements_normalized trg_measurements_normalized_immutable_mapping; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_measurements_normalized_immutable_mapping BEFORE UPDATE OF metric_mapping_id ON public.measurements_normalized FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_normalized_mapping_identity();


--
-- Name: measurements_normalized trg_measurements_normalized_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_measurements_normalized_lineage AFTER INSERT OR UPDATE ON public.measurements_normalized DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_normalized_measurement_lineage();


--
-- Name: measurements_raw trg_measurements_raw_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_measurements_raw_immutable_lineage BEFORE UPDATE OF job_id, data_source_id ON public.measurements_raw FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('job_id', 'data_source_id');


--
-- Name: measurements_raw trg_measurements_raw_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_measurements_raw_lineage AFTER INSERT OR UPDATE ON public.measurements_raw DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_raw_measurement_lineage();


--
-- Name: metric_mappings trg_metric_mappings_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_metric_mappings_immutable_lineage BEFORE UPDATE OF data_source_id ON public.metric_mappings FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('data_source_id');


--
-- Name: process_phases trg_process_phases_event_run; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_process_phases_event_run AFTER INSERT OR UPDATE ON public.process_phases DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_process_phase_events();


--
-- Name: process_phases trg_process_phases_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_process_phases_immutable_lineage BEFORE UPDATE OF run_id ON public.process_phases FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('run_id');


--
-- Name: run_events trg_run_events_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_run_events_immutable_lineage BEFORE UPDATE OF run_id ON public.run_events FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('run_id');


--
-- Name: run_metrics trg_run_metrics_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_run_metrics_immutable_lineage BEFORE UPDATE OF run_id ON public.run_metrics FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('run_id');


--
-- Name: runs trg_runs_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_runs_immutable_lineage BEFORE UPDATE OF workspace_id ON public.runs FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id');


--
-- Name: samples trg_samples_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_samples_immutable_lineage BEFORE UPDATE OF run_id ON public.samples FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('run_id');


--
-- Name: samples trg_samples_run_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_samples_run_lineage AFTER INSERT OR UPDATE ON public.samples DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION public.fermplot_check_sample_lineage();


--
-- Name: uploaded_files trg_uploaded_files_immutable_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_uploaded_files_immutable_lineage BEFORE UPDATE OF workspace_id ON public.uploaded_files FOR EACH ROW EXECUTE FUNCTION public.fermplot_keep_lineage_identity('workspace_id');


--
-- Name: access_requests access_requests_decided_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_decided_by_user_id_fkey FOREIGN KEY (decided_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: access_requests access_requests_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: analysis_results analysis_results_analysis_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_results
    ADD CONSTRAINT analysis_results_analysis_run_id_fkey FOREIGN KEY (analysis_run_id) REFERENCES public.analysis_runs(id) ON DELETE CASCADE;


--
-- Name: analysis_results analysis_results_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_results
    ADD CONSTRAINT analysis_results_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE SET NULL;


--
-- Name: analysis_runs analysis_runs_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_run_id_fkey FOREIGN KEY (run_id, workspace_id) REFERENCES public.runs(id, workspace_id) ON DELETE SET NULL (run_id);


--
-- Name: analysis_runs analysis_runs_uploaded_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_uploaded_file_id_fkey FOREIGN KEY (uploaded_file_id, workspace_id) REFERENCES public.uploaded_files(id, workspace_id) ON DELETE SET NULL (uploaded_file_id);


--
-- Name: analysis_runs analysis_runs_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.analysis_runs
    ADD CONSTRAINT analysis_runs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: assay_results assay_results_data_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE SET NULL;


--
-- Name: assay_results assay_results_measurement_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_measurement_id_fkey FOREIGN KEY (measurement_id) REFERENCES public.measurements(id) ON DELETE SET NULL;


--
-- Name: assay_results assay_results_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);


--
-- Name: assay_results assay_results_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;


--
-- Name: assay_results assay_results_sample_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES public.samples(id) ON DELETE CASCADE;


--
-- Name: assay_results assay_results_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assay_results
    ADD CONSTRAINT assay_results_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);


--
-- Name: audit_logs audit_logs_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE public.audit_logs
    ADD CONSTRAINT audit_logs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: corpus_load_items corpus_load_items_load_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_load_items
    ADD CONSTRAINT corpus_load_items_load_id_fkey FOREIGN KEY (corpus_load_id, workspace_id) REFERENCES public.corpus_loads(id, workspace_id) ON DELETE CASCADE;


--
-- Name: corpus_load_items corpus_load_items_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_load_items
    ADD CONSTRAINT corpus_load_items_run_id_fkey FOREIGN KEY (run_id, workspace_id) REFERENCES public.runs(id, workspace_id) ON DELETE SET NULL (run_id);


--
-- Name: corpus_load_items corpus_load_items_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_load_items
    ADD CONSTRAINT corpus_load_items_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: corpus_loads corpus_loads_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.corpus_loads
    ADD CONSTRAINT corpus_loads_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: curation_actions curation_actions_reversed_action_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_reversed_action_id_fkey FOREIGN KEY (reversed_action_id, workspace_id) REFERENCES public.curation_actions(id, workspace_id) ON DELETE SET NULL (reversed_action_id);


--
-- Name: curation_actions curation_actions_reversed_by_action_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_reversed_by_action_id_fkey FOREIGN KEY (reversed_by_action_id, workspace_id) REFERENCES public.curation_actions(id, workspace_id) ON DELETE SET NULL (reversed_by_action_id);


--
-- Name: curation_actions curation_actions_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.curation_actions
    ADD CONSTRAINT curation_actions_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: data_sources data_sources_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_run_id_fkey FOREIGN KEY (run_id, workspace_id) REFERENCES public.runs(id, workspace_id) ON DELETE CASCADE;


--
-- Name: data_sources data_sources_uploaded_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_uploaded_file_id_fkey FOREIGN KEY (uploaded_file_id, workspace_id) REFERENCES public.uploaded_files(id, workspace_id) ON DELETE SET NULL (uploaded_file_id);


--
-- Name: data_sources data_sources_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.data_sources
    ADD CONSTRAINT data_sources_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: derived_metrics derived_metrics_analysis_result_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.derived_metrics
    ADD CONSTRAINT derived_metrics_analysis_result_id_fkey FOREIGN KEY (analysis_result_id) REFERENCES public.analysis_results(id) ON DELETE SET NULL;


--
-- Name: derived_metrics derived_metrics_analysis_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.derived_metrics
    ADD CONSTRAINT derived_metrics_analysis_run_id_fkey FOREIGN KEY (analysis_run_id) REFERENCES public.analysis_runs(id) ON DELETE SET NULL;


--
-- Name: derived_metrics derived_metrics_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.derived_metrics
    ADD CONSTRAINT derived_metrics_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE SET NULL;


--
-- Name: derived_metrics derived_metrics_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.derived_metrics
    ADD CONSTRAINT derived_metrics_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;


--
-- Name: experiments experiments_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.experiments
    ADD CONSTRAINT experiments_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: measurements_normalized fk_measurements_normalized_original_unit_id_units; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT fk_measurements_normalized_original_unit_id_units FOREIGN KEY (original_unit_id) REFERENCES public.units(id);


--
-- Name: ingestion_jobs ingestion_jobs_data_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;


--
-- Name: measurement_types measurement_types_default_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurement_types
    ADD CONSTRAINT measurement_types_default_unit_id_fkey FOREIGN KEY (default_unit_id) REFERENCES public.units(id);


--
-- Name: measurements measurements_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_file_id_fkey FOREIGN KEY (file_id, workspace_id) REFERENCES public.uploaded_files(id, workspace_id);


--
-- Name: measurements measurements_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);


--
-- Name: measurements_normalized measurements_normalized_data_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;


--
-- Name: measurements_normalized measurements_normalized_job_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.ingestion_jobs(id) ON DELETE CASCADE;


--
-- Name: measurements measurements_normalized_measurement_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_normalized_measurement_id_fkey FOREIGN KEY (normalized_measurement_id) REFERENCES public.measurements_normalized(id) ON DELETE SET NULL;


--
-- Name: measurements_normalized measurements_normalized_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);


--
-- Name: measurements_normalized measurements_normalized_metric_mapping_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_metric_mapping_id_fkey FOREIGN KEY (metric_mapping_id) REFERENCES public.metric_mappings(id) ON DELETE SET NULL;


--
-- Name: measurements_normalized measurements_normalized_raw_measurement_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_raw_measurement_id_fkey FOREIGN KEY (raw_measurement_id) REFERENCES public.measurements_raw(id) ON DELETE CASCADE;


--
-- Name: measurements_normalized measurements_normalized_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_normalized
    ADD CONSTRAINT measurements_normalized_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);


--
-- Name: measurements_raw measurements_raw_data_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_raw
    ADD CONSTRAINT measurements_raw_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;


--
-- Name: measurements_raw measurements_raw_job_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements_raw
    ADD CONSTRAINT measurements_raw_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.ingestion_jobs(id) ON DELETE CASCADE;


--
-- Name: measurements measurements_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_run_id_fkey FOREIGN KEY (run_id, workspace_id) REFERENCES public.runs(id, workspace_id) ON DELETE RESTRICT;


--
-- Name: measurements measurements_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);


--
-- Name: measurements measurements_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.measurements
    ADD CONSTRAINT measurements_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: metric_hierarchies metric_hierarchies_child_metric_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_hierarchies
    ADD CONSTRAINT metric_hierarchies_child_metric_id_fkey FOREIGN KEY (child_metric_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;


--
-- Name: metric_hierarchies metric_hierarchies_parent_metric_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_hierarchies
    ADD CONSTRAINT metric_hierarchies_parent_metric_id_fkey FOREIGN KEY (parent_metric_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;


--
-- Name: metric_mappings metric_mappings_data_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE CASCADE;


--
-- Name: metric_mappings metric_mappings_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id);


--
-- Name: metric_mappings metric_mappings_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_mappings
    ADD CONSTRAINT metric_mappings_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES public.units(id);


--
-- Name: metric_revisions metric_revisions_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.metric_revisions
    ADD CONSTRAINT metric_revisions_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;


--
-- Name: process_phases process_phases_end_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_end_event_id_fkey FOREIGN KEY (end_event_id) REFERENCES public.run_events(id);


--
-- Name: process_phases process_phases_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;


--
-- Name: process_phases process_phases_start_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.process_phases
    ADD CONSTRAINT process_phases_start_event_id_fkey FOREIGN KEY (start_event_id) REFERENCES public.run_events(id);


--
-- Name: run_events run_events_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.run_events
    ADD CONSTRAINT run_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;


--
-- Name: run_metrics run_metrics_measurement_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_measurement_type_id_fkey FOREIGN KEY (measurement_type_id) REFERENCES public.measurement_types(id) ON DELETE CASCADE;


--
-- Name: run_metrics run_metrics_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;


--
-- Name: runs runs_experiment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_experiment_id_fkey FOREIGN KEY (experiment_id, workspace_id) REFERENCES public.experiments(id, workspace_id) ON DELETE SET NULL (experiment_id);


--
-- Name: runs runs_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: samples samples_data_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_data_source_id_fkey FOREIGN KEY (data_source_id) REFERENCES public.data_sources(id) ON DELETE SET NULL;


--
-- Name: samples samples_run_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_run_event_id_fkey FOREIGN KEY (run_event_id) REFERENCES public.run_events(id) ON DELETE SET NULL;


--
-- Name: samples samples_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;


--
-- Name: service_principal_roles service_principal_roles_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.service_principal_roles
    ADD CONSTRAINT service_principal_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE CASCADE;


--
-- Name: service_principal_roles service_principal_roles_service_principal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.service_principal_roles
    ADD CONSTRAINT service_principal_roles_service_principal_id_fkey FOREIGN KEY (service_principal_id) REFERENCES public.service_principals(id) ON DELETE CASCADE;


--
-- Name: units units_base_unit_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.units
    ADD CONSTRAINT units_base_unit_id_fkey FOREIGN KEY (base_unit_id) REFERENCES public.units(id);


--
-- Name: uploaded_files uploaded_files_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.uploaded_files
    ADD CONSTRAINT uploaded_files_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;


--
-- Name: user_roles user_roles_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE CASCADE;


--
-- Name: user_roles user_roles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_sessions user_sessions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: workspace_memberships workspace_memberships_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT workspace_memberships_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE RESTRICT;


--
-- Name: workspace_memberships workspace_memberships_service_principal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT workspace_memberships_service_principal_id_fkey FOREIGN KEY (service_principal_id) REFERENCES public.service_principals(id) ON DELETE CASCADE;


--
-- Name: workspace_memberships workspace_memberships_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT workspace_memberships_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: workspace_memberships workspace_memberships_workspace_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workspace_memberships
    ADD CONSTRAINT workspace_memberships_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--


