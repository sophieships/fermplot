import type { CurationAction, CurationMutationResponse } from '../curation';
import type { MetricMapping } from '../metric-mappings';

export function curationActionFixture(
  runId: string,
  overrides: Partial<CurationAction> = {}
): CurationAction {
  return {
    id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
    action_type: 'mark_suspect',
    status: 'applied',
    replay_outcomes: [],
    actor: 'curator',
    reason: 'Review point',
    note: null,
    affected_count: 1,
    target_identity: null,
    selection_query: null,
    before_state: { measurements: [] },
    after_state: { measurements: [] },
    audit_target_metadata: { run_ids: [runId] },
    reversed_action_id: null,
    reversed_by_action_id: null,
    created_at: '2026-05-10T00:00:00Z',
    updated_at: '2026-05-10T00:00:00Z',
    ...overrides,
  };
}

export function curationMutationFixture(
  runId: string,
  overrides: Partial<CurationMutationResponse> = {}
): CurationMutationResponse {
  return {
    ...curationActionFixture(runId),
    run_data_revisions: [{ run_id: runId, data_revision: '7' }],
    ...overrides,
  };
}

export const metricMapping = {
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  data_source_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
  run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
  original_column: 'OD 600 (AU)',
  current_metric: {
    id: 'ffffffff-ffff-ffff-ffff-ffffffffffff',
    code: 'od_600',
    display_name: 'OD 600',
    version: 1,
    is_reviewed: true,
  },
  unit: {
    id: '11111111-1111-1111-1111-111111111111',
    symbol: 'AU',
    name: 'absorbance unit',
    unit_type: 'signal',
  },
  unit_resolution: 'resolved',
  unit_symbol_raw: 'AU',
  resolution_method: 'auto_created',
  confidence: 0,
  candidates: [],
  is_confirmed: false,
  ignore_reason: null,
  source_profile: null,
  data_source: {
    id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
    source_type: 'csv_upload',
    source_name: null,
    uploaded_file_id: null,
    uploaded_filename: null,
    checksum: null,
    ingested_at: null,
  },
  source_data_context: {
    raw_count: 2,
    unit_raw_values: ['AU'],
    time_hours_min: null,
    time_hours_max: null,
    value_numeric_min: null,
    value_numeric_max: null,
    sample_values: [],
  },
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
} satisfies MetricMapping;
