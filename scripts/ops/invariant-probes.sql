-- Probe codes are those of docs/evidence/2026-10-24-architecture-assessment.md.
SHOW default_transaction_read_only;
\pset tuples_only on

SELECT 'W1' AS code, count(*) AS violations FROM runs r
LEFT JOIN workspaces w ON w.id = r.workspace_id WHERE w.id IS NULL;

SELECT 'W2' AS code, count(*) AS violations FROM runs r
LEFT JOIN experiments e ON e.id = r.experiment_id
WHERE r.experiment_id IS NOT NULL AND (e.id IS NULL OR e.workspace_id <> r.workspace_id);

SELECT 'W3' AS code, count(*) AS violations FROM data_sources ds
LEFT JOIN runs r ON r.id = ds.run_id
LEFT JOIN uploaded_files u ON u.id = ds.uploaded_file_id
WHERE r.id IS NULL OR r.workspace_id <> ds.workspace_id
   OR (ds.uploaded_file_id IS NOT NULL AND (u.id IS NULL OR u.workspace_id <> ds.workspace_id));

SELECT 'W4' AS code, count(*) AS violations FROM measurement_channels mc
LEFT JOIN runs r ON r.id = mc.run_id
WHERE r.id IS NULL OR r.workspace_id <> mc.workspace_id;

SELECT 'W5' AS code, count(*) AS violations FROM measurement_channels mc
JOIN ingestion_jobs j ON j.id = mc.ingestion_job_id
JOIN data_sources ds ON ds.id = j.data_source_id
WHERE ds.run_id IS DISTINCT FROM mc.run_id OR ds.workspace_id <> mc.workspace_id;

SELECT 'W6' AS code, count(*) AS violations FROM measurement_channels mc
LEFT JOIN acquisitions a ON a.id = mc.acquisition_id
WHERE a.id IS NULL OR a.run_id IS DISTINCT FROM mc.run_id OR a.workspace_id <> mc.workspace_id;

SELECT 'W7' AS code, count(*) AS violations FROM workspaces
WHERE status NOT IN ('active', 'archived', 'quarantined');

SELECT 'W8' AS code, count(*) AS violations FROM workspace_memberships
WHERE num_nonnulls(user_id, service_principal_id) <> 1;

SELECT 'W9' AS code, count(*) AS violations FROM audit_logs al
LEFT JOIN runs r ON al.target_type = 'run' AND r.id::text = al.target_id
LEFT JOIN experiments e ON al.target_type = 'experiment' AND e.id::text = al.target_id
LEFT JOIN data_sources ds ON al.target_type = 'data_source' AND ds.id::text = al.target_id
LEFT JOIN uploaded_files u ON al.target_type = 'upload' AND u.id::text = al.target_id
WHERE (al.workspace_id IS NULL AND al.target_type IN (
        'artifact', 'artifact_request', 'assay_result', 'board', 'curation_action',
        'data_source', 'experiment', 'ingestion_job', 'measurement',
        'metric_mapping', 'process_phase', 'report_publication', 'response_job', 'run',
        'run_event', 'sample', 'upload'))
   OR al.workspace_id IS DISTINCT FROM coalesce(r.workspace_id, e.workspace_id, ds.workspace_id, u.workspace_id, al.workspace_id);

SELECT 'W10' AS code, count(*) AS violations FROM command_receipt_experiments cre
LEFT JOIN experiments e ON e.id = cre.experiment_id
LEFT JOIN command_receipts r ON r.id = cre.receipt_id
WHERE e.workspace_id IS DISTINCT FROM cre.workspace_id OR r.workspace_id IS DISTINCT FROM cre.workspace_id;

SELECT 'M1' AS code, count(*) AS violations FROM measurement_channels mc
LEFT JOIN acquisition_source_segments s ON s.id = mc.acquisition_source_segment_id
LEFT JOIN data_sources ds ON ds.id = mc.data_source_id
WHERE s.id IS NULL OR ds.id IS NULL
   OR s.acquisition_id <> mc.acquisition_id
   OR s.data_source_id <> mc.data_source_id;

SELECT 'M2' AS code, count(*) AS violations FROM measurement_channels mc
JOIN ingestion_jobs j ON j.id = mc.ingestion_job_id
JOIN data_sources ds ON ds.id = mc.data_source_id
WHERE j.data_source_id <> mc.data_source_id
   OR mc.run_id <> ds.run_id
   OR mc.workspace_id <> ds.workspace_id;

SELECT 'M3' AS code, count(*) AS violations FROM measurement_point_overrides o
LEFT JOIN curation_actions ca ON ca.id = o.curation_action_id
LEFT JOIN data_sources ds ON ds.id = o.data_source_id
WHERE ca.id IS NULL OR ds.id IS NULL
   OR ca.workspace_id <> o.workspace_id
   OR ds.workspace_id <> o.workspace_id;

SELECT 'M4' AS code, (
    SELECT count(*) FROM assay_results
    WHERE quality IS NULL OR quality NOT IN ('good', 'suspect', 'bad')
) + (
    SELECT count(*) FROM measurement_point_overrides
    WHERE quality IS NOT NULL AND quality NOT IN ('good', 'suspect', 'bad')
) + (
    SELECT count(*) FROM measurement_channels
    WHERE quality IS NOT NULL AND NOT quality <@ '{0,1,2}'::smallint[]
) AS violations;

SELECT 'M5' AS code, (
    SELECT count(*) FROM measurement_channels
    WHERE 'Infinity'::float8 = ANY(time_hours) OR '-Infinity'::float8 = ANY(time_hours)
       OR 'Infinity'::float8 = ANY(value) OR '-Infinity'::float8 = ANY(value)
       OR (source_value IS NOT NULL
           AND ('Infinity'::float8 = ANY(source_value) OR '-Infinity'::float8 = ANY(source_value)))
) + (
    SELECT count(*) FROM measurement_point_overrides
    WHERE value IN ('NaN'::float8, 'Infinity'::float8, '-Infinity'::float8)
) AS violations;

SELECT 'M6' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n
    FROM measurement_channels mc
    CROSS JOIN LATERAL unnest(mc.ts_utc) AS instant
    WHERE mc.ts_utc IS NOT NULL
      AND mc.time_source IS DISTINCT FROM 'projected'
      AND instant IS NOT NULL
    GROUP BY mc.ingestion_job_id, mc.acquisition_id, mc.measurement_type_id, instant
    HAVING count(*) > 1
) d;

SELECT 'M7' AS code, count(*) AS violations FROM (
    SELECT j.data_source_id
    FROM (SELECT DISTINCT ingestion_job_id FROM measurement_channels) g
    JOIN ingestion_jobs j ON j.id = g.ingestion_job_id
    GROUP BY j.data_source_id
    HAVING count(*) > 1 OR bool_or(j.status <> 'completed')
) s;

SELECT 'M8' AS code, count(*) AS violations FROM measurement_channels mc
JOIN runs r ON r.id = mc.run_id
CROSS JOIN LATERAL unnest(mc.time_hours, mc.ts_utc) AS pt(time_hours, ts_utc)
WHERE mc.ts_utc IS NOT NULL AND pt.ts_utc IS NOT NULL AND r.origin_ts_utc IS NOT NULL
  AND abs(pt.time_hours - extract(epoch FROM pt.ts_utc - r.origin_ts_utc) / 3600.0) > 1e-9;

SELECT 'M9' AS code, count(*) AS violations FROM runs
WHERE (origin_ts_utc IS NULL) <> (origin_kind IS NULL);

SELECT 'M10' AS code, count(*) AS violations FROM runs r
WHERE r.origin_ts_utc IS NULL AND EXISTS (
    SELECT 1 FROM measurement_channels mc
    WHERE mc.run_id = r.id AND mc.ts_utc IS NOT NULL AND mc.time_source IS DISTINCT FROM 'projected');

SELECT 'M11' AS code, count(*) AS violations FROM runs r
WHERE r.data_revision < 1 AND EXISTS (SELECT 1 FROM measurement_channels mc WHERE mc.run_id = r.id);

SELECT 'M12' AS code, (
    SELECT count(*) FROM assay_results
    WHERE NOT fermplot_validation_flags_are_valid(validation_flags)
) + (
    SELECT count(*) FROM measurement_channels mc
    CROSS JOIN LATERAL jsonb_each(mc.flag_detail) AS entry(row_key, flags)
    WHERE mc.flag_detail IS NOT NULL AND NOT fermplot_validation_flags_are_valid(entry.flags)
) AS violations;

SELECT 'M13' AS code, count(*) AS violations FROM measurement_channels
WHERE cardinality(time_hours) <> point_count
   OR cardinality(value) <> point_count
   OR cardinality(row_index) <> point_count
   OR (ts_utc IS NOT NULL AND cardinality(ts_utc) <> point_count)
   OR (quality IS NOT NULL AND cardinality(quality) <> point_count)
   OR (value_condition IS NOT NULL AND cardinality(value_condition) <> point_count);

SELECT 'M14' AS code, count(*) AS violations FROM measurement_channels
WHERE jsonb_typeof(unit_evidence) IS DISTINCT FROM 'object';

SELECT 'M15' AS code, count(*) AS violations FROM measurement_channels mc
LEFT JOIN metric_mappings mm ON mm.id = mc.metric_mapping_id
WHERE mc.metric_mapping_id IS NOT NULL
  AND (mm.id IS NULL OR mm.data_source_id <> mc.data_source_id
       OR mm.measurement_type_id IS DISTINCT FROM mc.measurement_type_id);

SELECT 'M16' AS code, count(*) AS violations FROM measurement_channels mc
CROSS JOIN LATERAL unnest(
    mc.value,
    coalesce(mc.value_condition, array_fill(0::smallint, ARRAY[mc.point_count]))
) AS pt(val, cond)
WHERE (pt.cond = 0) <> (pt.val IS NOT NULL AND pt.val <> 'NaN'::float8);

SELECT 'M17' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n
    FROM measurement_channels mc
    CROSS JOIN LATERAL unnest(mc.row_index) AS row_idx
    GROUP BY mc.ingestion_job_id, mc.acquisition_source_segment_id, row_idx
    HAVING count(*) > 1
) d;

SELECT 'A1' AS code, count(*) AS violations FROM acquisition_source_segments s
JOIN acquisitions a ON a.id = s.acquisition_id
JOIN runs r ON r.id = s.run_id
WHERE a.run_id <> s.run_id OR a.workspace_id <> s.workspace_id OR r.workspace_id <> s.workspace_id;

SELECT 'A2' AS code, count(*) AS violations FROM acquisition_source_segments s
JOIN data_sources ds ON ds.id = s.data_source_id
WHERE ds.run_id <> s.run_id OR ds.workspace_id <> s.workspace_id;

SELECT 'A3' AS code, count(*) AS violations FROM measurement_channels mc
JOIN acquisition_source_segments s ON s.id = mc.acquisition_source_segment_id
JOIN acquisitions a ON a.id = mc.acquisition_id
JOIN data_sources ds ON ds.id = s.data_source_id
WHERE s.channel_kind <> 'parser_column'
   OR a.source_kind <> 'timeseries'
   OR ds.source_kind <> 'timeseries'
   OR s.data_source_id <> mc.data_source_id
   OR s.channel_key <> mc.column_name;

SELECT 'A4' AS code, count(*) AS violations FROM assay_results ar
JOIN acquisitions a ON a.id = ar.acquisition_id
LEFT JOIN acquisition_source_segments s ON s.id = ar.acquisition_source_segment_id
WHERE coalesce(ar.observation_origin ->> 'kind', '') <> 'source_cell'
  AND (a.source_kind <> 'assay' OR (s.id IS NOT NULL AND s.channel_kind <> 'assay_results'));

SELECT 'J1' AS code, count(*) AS violations FROM ingestion_jobs
WHERE status NOT IN ('pending', 'running', 'completed', 'failed', 'superseded', 'dead_letter');

SELECT 'J2' AS code, count(*) AS violations FROM (
    SELECT j.id FROM jobs j
    LEFT JOIN ingestion_jobs g ON g.id = j.id
    WHERE j.kind = 'ingestion'
      AND (g.id IS NULL OR (j.state IN ('queued', 'running')) <> (g.status = 'pending'))
    UNION ALL
    SELECT g.id FROM ingestion_jobs g
    WHERE g.status = 'pending'
      AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.id = g.id AND j.kind = 'ingestion')
) AS disagreeing;

SELECT 'J3' AS code, count(*) AS violations FROM (
    SELECT data_source_id FROM ingestion_jobs
    WHERE status IN ('pending', 'running')
    GROUP BY data_source_id HAVING count(*) > 1
) d;

SELECT 'J4' AS code, count(*) AS violations FROM ingestion_jobs
WHERE status IN ('completed', 'failed', 'dead_letter') AND completed_at IS NULL;

SELECT 'J5' AS code, count(*) AS violations FROM ingestion_jobs j
WHERE j.status = 'completed'
  AND NOT EXISTS (SELECT 1 FROM measurement_channels mc WHERE mc.ingestion_job_id = j.id)
  AND NOT EXISTS (SELECT 1 FROM assay_results ar WHERE ar.ingestion_job_id = j.id)
  AND (j.step_details -> 'curate' ->> 'rows_curated') IS DISTINCT FROM '0';

SELECT 'R1' AS code, count(*) AS violations FROM runs
WHERE status NOT IN ('draft', 'running', 'completed', 'archived');

SELECT 'R2' AS code, count(*) AS violations FROM experiment_unit_bindings b
JOIN runs r ON r.id = b.run_id
WHERE b.unbound_at IS NULL
  AND (r.experiment_id IS DISTINCT FROM b.experiment_id OR r.workspace_id <> b.workspace_id);

SELECT 'R3' AS code, (
    SELECT count(*) FROM experiment_design_units u
    WHERE u.current_run_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM experiment_unit_bindings b
        WHERE b.unit_id = u.id AND b.unbound_at IS NULL AND b.run_id = u.current_run_id)
) + (
    SELECT count(*) FROM experiment_unit_bindings b
    LEFT JOIN experiment_design_units u ON u.id = b.unit_id
    WHERE b.unbound_at IS NULL AND u.current_run_id IS DISTINCT FROM b.run_id
) AS violations;

SELECT 'R4' AS code, (
    SELECT count(*) FROM (SELECT run_id FROM experiment_unit_bindings WHERE unbound_at IS NULL
                          GROUP BY run_id HAVING count(*) > 1) d
) + (
    SELECT count(*) FROM (SELECT unit_id FROM experiment_unit_bindings WHERE unbound_at IS NULL
                          GROUP BY unit_id HAVING count(*) > 1) d
) AS violations;

SELECT 'R5' AS code, count(*) AS violations FROM experiments
WHERE status NOT IN ('planned', 'active', 'completed', 'archived');

SELECT 'R6' AS code, count(*) AS violations FROM experiments
WHERE record_revision < context_revision;

SELECT 'R7' AS code, count(*) AS violations FROM experiments e
WHERE (SELECT count(*) FROM experiment_changes c WHERE c.experiment_id = e.id) > e.record_revision;

SELECT 'R8' AS code, count(*) AS violations FROM command_receipts r
WHERE r.result_kind = 'experiment' AND (
    (SELECT count(*) FROM command_receipt_experiments cre WHERE cre.receipt_id = r.id) <> 1
    OR NOT EXISTS (SELECT 1 FROM command_receipt_experiments cre
                   WHERE cre.receipt_id = r.id AND cre.experiment_id = r.experiment_id));

SELECT 'R9' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n FROM command_receipts
    GROUP BY workspace_id, principal_id, operation, idempotency_key HAVING count(*) > 1
) d;

SELECT 'R10' AS code, count(*) AS violations FROM command_receipts
WHERE status_code NOT BETWEEN 200 AND 299;

SELECT 'R11' AS code, count(*) AS violations FROM experiments e
JOIN LATERAL (
    SELECT cre.context_revision FROM command_receipt_experiments cre
    JOIN command_receipts r ON r.id = cre.receipt_id
    WHERE cre.experiment_id = e.id
    ORDER BY r.committed_at DESC, cre.context_revision DESC
    LIMIT 1
) last ON true
WHERE last.context_revision <> e.context_revision;

SELECT 'S1' AS code, count(*) AS violations FROM assay_results ar
JOIN samples s ON s.id = ar.sample_id
LEFT JOIN data_sources ds ON ds.id = ar.data_source_id
WHERE s.run_id <> ar.run_id OR (ar.data_source_id IS NOT NULL AND ds.run_id IS DISTINCT FROM ar.run_id);

SELECT 'S2' AS code, count(*) AS violations FROM assay_results ar
LEFT JOIN acquisitions a ON a.id = ar.acquisition_id
WHERE ar.observation_origin ->> 'kind' = 'source_cell'
  AND (a.id IS NULL OR a.source_kind <> 'timeseries' OR ar.censoring IS NOT NULL);

SELECT 'S3' AS code, count(*) AS violations FROM samples s
JOIN runs r ON r.id = s.run_id
WHERE s.sample_ts_utc IS NOT NULL AND r.origin_ts_utc IS NOT NULL
  AND (s.sample_time_hours IS NULL
       OR abs(s.sample_time_hours - extract(epoch FROM s.sample_ts_utc - r.origin_ts_utc) / 3600.0) > 1e-9);

SELECT 'S4' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n FROM samples GROUP BY run_id, sample_code HAVING count(*) > 1
) d;

SELECT 'P1' AS code, count(*) AS violations FROM process_phases p
LEFT JOIN run_events se ON se.id = p.start_event_id
LEFT JOIN run_events ee ON ee.id = p.end_event_id
WHERE (p.start_event_id IS NOT NULL AND se.run_id IS DISTINCT FROM p.run_id)
   OR (p.end_event_id IS NOT NULL AND ee.run_id IS DISTINCT FROM p.run_id);

SELECT 'P2' AS code, count(*) AS violations FROM process_phases
WHERE end_time_hours < start_time_hours OR end_ts_utc < start_ts_utc;

SELECT 'P3' AS code, count(*) AS violations FROM process_phases p
JOIN runs r ON r.id = p.run_id
LEFT JOIN run_events se ON se.id = p.start_event_id
LEFT JOIN run_events ee ON ee.id = p.end_event_id
CROSS JOIN LATERAL (VALUES
    (coalesce(p.start_ts_utc, se.event_ts_utc), p.start_time_hours),
    (coalesce(p.end_ts_utc, ee.event_ts_utc), p.end_time_hours)
) AS bound (instant, hours)
WHERE r.origin_ts_utc IS NOT NULL AND bound.instant IS NOT NULL
  AND (bound.hours IS NULL
       OR abs(bound.hours - extract(epoch FROM bound.instant - r.origin_ts_utc) / 3600.0) > 1e-9);

SELECT 'AU4' AS code, (
    SELECT coalesce(sum(n - 1), 0) FROM (
        SELECT count(*) AS n FROM audit_logs WHERE idempotency_key IS NOT NULL
        GROUP BY idempotency_key HAVING count(*) > 1) d
) + (
    SELECT count(DISTINCT al.idempotency_key) FROM audit_logs al
    LEFT JOIN audit_idempotency_keys k ON k.idempotency_key = al.idempotency_key
    WHERE al.idempotency_key IS NOT NULL AND k.idempotency_key IS NULL
) + (
    SELECT count(*) FROM audit_idempotency_keys k
    WHERE NOT EXISTS (SELECT 1 FROM audit_logs al WHERE al.idempotency_key = k.idempotency_key)
) AS violations;

SELECT 'AU6' AS code, count(*) AS violations FROM experiment_changes c
WHERE c.audit_log_id IS NULL
   OR NOT EXISTS (SELECT 1 FROM audit_logs al WHERE al.id = c.audit_log_id);

SELECT 'AU7' AS code, coalesce(max(id) - min(id) + 1 - count(*), 0) AS violations FROM audit_logs;

SELECT 'C1' AS code, (
    SELECT coalesce(sum(n - 1), 0) FROM (
        SELECT count(*) AS n FROM measurement_types GROUP BY code HAVING count(*) > 1) d
) + (
    SELECT coalesce(sum(n - 1), 0) FROM (
        SELECT count(*) AS n FROM units GROUP BY symbol HAVING count(*) > 1) d
) AS violations;

SELECT 'C2' AS code, count(*) AS violations FROM units
WHERE (base_unit_id IS NULL OR base_unit_id = id)
  AND ((conversion_factor_numerator IS NOT NULL
        AND conversion_factor_numerator <> conversion_factor_denominator)
       OR (conversion_offset_numerator IS NOT NULL AND conversion_offset_numerator <> 0));

SELECT 'C3' AS code, count(*) AS violations FROM measurement_types t
WHERE t.current_version < (SELECT max(v.version) FROM metric_revisions v
                           WHERE v.measurement_type_id = t.id);

SELECT 'C4' AS code, coalesce(sum(p.n), 0) AS violations FROM (
    SELECT measurement_type_id, measurement_type_version, count(*) AS n
    FROM measurement_channels GROUP BY measurement_type_id, measurement_type_version
) p
JOIN measurement_types t ON t.id = p.measurement_type_id
WHERE p.measurement_type_version IS NULL
   OR (p.measurement_type_version <> t.current_version AND NOT EXISTS (
        SELECT 1 FROM metric_revisions v
        WHERE v.measurement_type_id = p.measurement_type_id
          AND v.version = p.measurement_type_version));

SELECT 'RT1' AS code, count(*) AS violations FROM analysis_runs ar
WHERE ar.input_manifest_id IS NOT NULL
  AND (SELECT count(*) FROM analysis_results res WHERE res.analysis_run_id = ar.id) <> 1;

SELECT 'RT2' AS code, count(*) AS violations FROM response_jobs r
JOIN jobs j ON j.id = r.id AND j.workspace_id = r.workspace_id
WHERE (j.state = 'succeeded') <> (r.analysis_run_id IS NOT NULL AND r.analysis_result_id IS NOT NULL);

SELECT 'RT3' AS code, count(*) AS violations FROM scientific_storage_budgets b
WHERE b.accounted_bytes + b.reserved_bytes > b.retained_limit_bytes
   OR (SELECT coalesce(sum(byte_length), 0) FROM scientific_blobs sb WHERE sb.workspace_id = b.workspace_id)
    + (SELECT coalesce(sum(remaining_bytes), 0) FROM scientific_storage_reservations sr
       WHERE sr.workspace_id = b.workspace_id AND sr.purpose = 'scalar')
    > b.retained_limit_bytes;

SELECT 'D1' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n FROM data_sources WHERE checksum IS NOT NULL
    GROUP BY run_id, checksum, interpretation_fingerprint HAVING count(*) > 1
) d;

SELECT 'D2' AS code, count(*) AS violations FROM acquisition_source_segments s
JOIN data_sources ds ON ds.id = s.data_source_id
WHERE s.segment_metadata ->> 'parser_version' IS DISTINCT FROM ds.parser_version
   OR s.segment_metadata ->> 'timestamp_policy' IS DISTINCT FROM ds.timestamp_policy
   OR s.segment_metadata ->> 'interpretation_timezone' IS DISTINCT FROM ds.interpretation_timezone;
