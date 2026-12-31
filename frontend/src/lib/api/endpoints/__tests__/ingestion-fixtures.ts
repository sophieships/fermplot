import type { components } from '../../generated/openapi';

type Schemas = components['schemas'];
const AT = '2026-11-01T12:00:00Z';

export function ingestionSummary(
  patch: Partial<Schemas['IngestionJobSummary']> = {}
): Schemas['IngestionJobSummary'] {
  return {
    id: 'job-1',
    data_source_id: 'source-1',
    status: 'running',
    current_step: null,
    created_at: AT,
    completed_at: null,
    ...patch,
  };
}

export function ingestionJob(
  patch: Partial<Schemas['IngestionJobDetail']> = {}
): Schemas['IngestionJobDetail'] {
  return {
    ...ingestionSummary(),
    run_id: 'run-1',
    filename: null,
    actor: null,
    step_details: {},
    failure_kind: null,
    error_code: null,
    safe_error_message: null,
    removed: false,
    retry_allowed: false,
    result: null,
    curation_action_id: null,
    job_attempt: 1,
    last_error_at: null,
    started_at: null,
    updated_at: AT,
    ...patch,
  };
}

export function ingestionResult(
  patch: Partial<Schemas['IngestionResult']> = {}
): Schemas['IngestionResult'] {
  return {
    file_id: null,
    run_id: 'run-1',
    data_revision: '1',
    filename: 'data.csv',
    rows_processed: 0,
    columns_detected: [],
    time_ranges: {},
    resolution_status: {
      resolved: [],
      ambiguous: {},
      unresolved: [],
    },
    skipped_measurements: [],
    warnings: [],
    excel_time_rows: null,
    destination: null,
    ...patch,
  };
}

export function ingestionListItem(
  patch: Partial<Schemas['IngestionJobListItem']> = {}
): Schemas['IngestionJobListItem'] {
  return {
    ...ingestionSummary(),
    run_id: 'run-1',
    run_name: 'Run 1',
    filename: null,
    file_size_bytes: null,
    row_count: null,
    rows_processed: null,
    samples_created: null,
    assay_results_created: null,
    ...patch,
  };
}
