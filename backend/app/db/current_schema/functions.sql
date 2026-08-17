CREATE OR REPLACE FUNCTION public.audit_log_compute_hash(p_event_time timestamp with time zone, p_actor character varying, p_action character varying, p_target_type character varying, p_target_id character varying, p_before_json jsonb, p_after_json jsonb, p_request_id character varying, p_ip_address character varying, p_user_agent character varying, p_prev_hash character varying)
 RETURNS character varying
 LANGUAGE sql
 STABLE
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.audit_log_compute_hash_v2(p_event_time timestamp with time zone, p_actor character varying, p_action character varying, p_target_type character varying, p_target_id character varying, p_before_json jsonb, p_after_json jsonb, p_request_id character varying, p_ip_address character varying, p_user_agent character varying, p_workspace_id uuid, p_prev_hash character varying)
 RETURNS character varying
 LANGUAGE sql
 STABLE
AS $function$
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
            $function$
;
CREATE OR REPLACE FUNCTION public.audit_log_hash_chain()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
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
            $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_analysis_inputs()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_assay_lineage()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_curated_measurement_lineage()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_derived_metric_inputs()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_derived_metric_workspace()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_ingestion_workspace_snapshot()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_normalized_measurement_lineage()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_process_phase_events()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_raw_measurement_lineage()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_check_sample_lineage()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_keep_analysis_run_identity()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_keep_ingestion_source()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            IF NEW.data_source_id IS DISTINCT FROM OLD.data_source_id THEN
                RAISE EXCEPTION 'ingestion job source is immutable'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_keep_lineage_identity()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_keep_normalized_mapping_identity()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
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
        $function$
;
CREATE OR REPLACE FUNCTION public.fermplot_validation_flags_are_valid(flags jsonb)
 RETURNS boolean
 LANGUAGE sql
 IMMUTABLE
AS $function$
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
$function$
;
