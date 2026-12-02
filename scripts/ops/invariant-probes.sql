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

SELECT 'W4' AS code, count(*) AS violations FROM measurements m
LEFT JOIN runs r ON r.id = m.run_id
WHERE m.run_id IS NOT NULL AND (r.id IS NULL OR r.workspace_id <> m.workspace_id);

SELECT 'W5' AS code, count(*) AS violations FROM measurements m
JOIN ingestion_jobs j ON j.id = m.ingestion_job_id
JOIN data_sources ds ON ds.id = j.data_source_id
WHERE ds.run_id IS DISTINCT FROM m.run_id OR ds.workspace_id <> m.workspace_id;

SELECT 'W6' AS code, count(*) AS violations FROM measurements m
LEFT JOIN acquisitions a ON a.id = m.acquisition_id
WHERE m.acquisition_id IS NOT NULL
  AND (a.id IS NULL OR a.run_id IS DISTINCT FROM m.run_id OR a.workspace_id <> m.workspace_id);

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

SELECT 'M1' AS code, count(*) AS violations FROM measurements m
LEFT JOIN measurements_normalized n ON n.id = m.normalized_measurement_id
LEFT JOIN measurements_raw w ON w.id = n.raw_measurement_id
WHERE n.id IS NULL OR w.id IS NULL;

SELECT 'M2' AS code, count(*) AS violations FROM measurements m
JOIN measurements_normalized n ON n.id = m.normalized_measurement_id
JOIN data_sources ds ON ds.id = n.data_source_id
WHERE m.ingestion_job_id IS DISTINCT FROM n.job_id
   OR m.run_id IS DISTINCT FROM ds.run_id
   OR m.workspace_id <> ds.workspace_id
   OR m.acquisition_id IS DISTINCT FROM n.acquisition_id
   OR m.acquisition_source_segment_id IS DISTINCT FROM n.acquisition_source_segment_id;

SELECT 'M3' AS code, count(*) AS violations FROM measurements_normalized n
JOIN measurements_raw w ON w.id = n.raw_measurement_id
WHERE n.job_id <> w.job_id
   OR n.data_source_id <> w.data_source_id
   OR n.acquisition_id IS DISTINCT FROM w.acquisition_id
   OR n.acquisition_source_segment_id IS DISTINCT FROM w.acquisition_source_segment_id;

SELECT 'M4' AS code, count(*) AS violations FROM (
    SELECT quality FROM measurements
    UNION ALL SELECT quality FROM measurements_normalized
    UNION ALL SELECT quality FROM assay_results
) q WHERE quality IS NULL OR quality NOT IN ('good', 'suspect', 'bad');

SELECT 'M5' AS code, count(*) AS violations FROM (
    SELECT time_hours, value_numeric FROM measurements
    UNION ALL SELECT time_hours, value_numeric FROM measurements_normalized
    UNION ALL SELECT time_hours, value_numeric FROM measurements_raw
) v WHERE time_hours IN ('Infinity', '-Infinity') OR value_numeric IN ('Infinity', '-Infinity');

SELECT 'M6' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n FROM measurements
    WHERE ts_utc IS NOT NULL AND time_source IS DISTINCT FROM 'projected'
      AND ingestion_job_id IS NOT NULL AND acquisition_id IS NOT NULL
    GROUP BY ingestion_job_id, acquisition_id, measurement_type_id, ts_utc
    HAVING count(*) > 1
) d;

SELECT 'M7' AS code, count(*) AS violations FROM (
    SELECT j.data_source_id FROM (SELECT DISTINCT ingestion_job_id FROM measurements) g
    JOIN ingestion_jobs j ON j.id = g.ingestion_job_id
    GROUP BY j.data_source_id
    HAVING count(*) > 1 OR bool_or(j.status <> 'completed')
) s;

SELECT 'M8' AS code, count(*) AS violations FROM measurements m
JOIN runs r ON r.id = m.run_id
WHERE m.ts_utc IS NOT NULL AND r.origin_ts_utc IS NOT NULL
  AND abs(m.time_hours - extract(epoch FROM m.ts_utc - r.origin_ts_utc) / 3600.0) > 1e-9;

SELECT 'M9' AS code, count(*) AS violations FROM runs
WHERE (origin_ts_utc IS NULL) <> (origin_kind IS NULL);

SELECT 'M10' AS code, count(*) AS violations FROM runs r
WHERE r.origin_ts_utc IS NULL AND EXISTS (
    SELECT 1 FROM measurements m
    WHERE m.run_id = r.id AND m.ts_utc IS NOT NULL AND m.time_source IS DISTINCT FROM 'projected');

SELECT 'M11' AS code, count(*) AS violations FROM runs r
WHERE r.data_revision < 1 AND EXISTS (SELECT 1 FROM measurements m WHERE m.run_id = r.id);

SELECT 'M12' AS code, count(*) AS violations FROM measurements_normalized
WHERE NOT fermplot_validation_flags_are_valid(validation_flags);

SELECT 'M13' AS code, count(*) AS violations FROM measurements
WHERE num_nonnulls(value_numeric, value_text, value_json, binary_data) <> 1;

SELECT 'M14' AS code, count(*) AS violations FROM measurements_normalized
WHERE jsonb_typeof(norm_metadata -> 'scientific_unit_evidence') IS DISTINCT FROM 'object';

SELECT 'M15' AS code, count(*) AS violations FROM measurements m
JOIN measurements_normalized n ON n.id = m.normalized_measurement_id
WHERE m.measurement_type_id <> n.measurement_type_id
   OR m.measurement_type_version IS DISTINCT FROM n.measurement_type_version;

SELECT 'M16' AS code, count(*) AS violations FROM measurements_normalized n
LEFT JOIN metric_mappings mm ON mm.id = n.metric_mapping_id
WHERE n.metric_mapping_id IS NOT NULL
  AND (mm.id IS NULL OR mm.data_source_id <> n.data_source_id
       OR mm.measurement_type_id IS DISTINCT FROM n.measurement_type_id);

SELECT 'M17' AS code, count(*) AS violations FROM (
    SELECT value_condition, value_numeric FROM measurements
    UNION ALL SELECT value_condition, value_numeric FROM measurements_normalized
    UNION ALL SELECT value_condition, value_numeric FROM measurements_raw
) v WHERE (value_condition = 'finite')
       <> (value_numeric IS NOT NULL AND value_numeric <> 'NaN'::float8);

SELECT 'M18' AS code, count(*) AS violations FROM measurements
WHERE acquisition_id IS NOT NULL AND (run_id IS NULL OR observation_origin IS NULL);

SELECT 'M19' AS code, count(*) AS violations FROM (
    SELECT acquisition_id, acquisition_source_segment_id FROM measurements_raw
    UNION ALL SELECT acquisition_id, acquisition_source_segment_id FROM measurements_normalized
) v WHERE (acquisition_id IS NULL) <> (acquisition_source_segment_id IS NULL);

SELECT 'M20' AS code, coalesce(sum(n - 1), 0) AS violations FROM (
    SELECT count(*) AS n FROM measurements_raw
    GROUP BY job_id, row_index, column_name HAVING count(*) > 1
) d;

SELECT 'A1' AS code, count(*) AS violations FROM acquisition_source_segments s
JOIN acquisitions a ON a.id = s.acquisition_id
JOIN runs r ON r.id = s.run_id
WHERE a.run_id <> s.run_id OR a.workspace_id <> s.workspace_id OR r.workspace_id <> s.workspace_id;

SELECT 'A2' AS code, count(*) AS violations FROM acquisition_source_segments s
JOIN data_sources ds ON ds.id = s.data_source_id
WHERE ds.run_id <> s.run_id OR ds.workspace_id <> s.workspace_id;

SELECT 'A3' AS code, count(*) AS violations FROM measurements_raw w
JOIN acquisition_source_segments s ON s.id = w.acquisition_source_segment_id
JOIN acquisitions a ON a.id = w.acquisition_id
JOIN data_sources ds ON ds.id = s.data_source_id
WHERE s.channel_kind <> 'parser_column'
   OR a.source_kind <> 'timeseries'
   OR ds.source_kind <> 'timeseries'
   OR s.data_source_id <> w.data_source_id
   OR s.channel_key <> w.column_name;

SELECT 'A4' AS code, count(*) AS violations FROM assay_results ar
JOIN acquisitions a ON a.id = ar.acquisition_id
LEFT JOIN acquisition_source_segments s ON s.id = ar.acquisition_source_segment_id
WHERE ar.measurement_id IS NULL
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
  AND NOT EXISTS (SELECT 1 FROM measurements m WHERE m.ingestion_job_id = j.id)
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
WHERE status NOT IN ('planned', 'active', 'completed', 'archived', 'legacy')
   OR (status = 'legacy') <> (legacy_status IS NOT NULL);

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
JOIN runs r ON r.id = ar.run_id
LEFT JOIN measurements m ON m.id = ar.measurement_id
WHERE ar.measurement_id IS NOT NULL
  AND (m.id IS NULL OR m.run_id IS DISTINCT FROM ar.run_id OR m.workspace_id <> r.workspace_id
       OR m.measurement_type_id <> ar.measurement_type_id);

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

SELECT 'AU5' AS code, count(*) AS violations FROM audit_logs
WHERE action NOT IN ('create', 'update', 'delete', 'review', 'upload', 'ingest', 'verify')
   OR target_type NOT IN (
        'access_request', 'artifact', 'artifact_request', 'assay_result', 'board',
        'curation_action', 'data_source', 'delegated_credential', 'experiment',
        'ingestion_job', 'measurement', 'metric', 'metric_quality_rules', 'metric_mapping',
        'pilot_catalogue_plan', 'process_phase', 'report_publication', 'response_job',
        'retained_storage', 'run', 'run_event', 'sample', 'scientific_rate_unit',
        'system_setting', 'unit', 'upload', 'user');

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
    FROM measurements GROUP BY measurement_type_id, measurement_type_version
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
