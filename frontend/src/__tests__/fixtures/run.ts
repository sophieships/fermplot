import type {
  ProcessPhase,
  RunAcquisitionPage,
  RunComparisonResponse,
  RunDataResponse,
  RunDetail,
  RunFacets,
  RunListItem,
} from '@/lib/api/endpoints/runs';
import type { AssayResultRead } from '@/lib/api/endpoints/samples';
import type { components } from '@/lib/api/generated/openapi';
import { RunStatus } from '@/lib/run-status';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureAssayReadFields,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunReadFields,
  fixtureRunSummaryFields,
} from '@/lib/validation/__tests__/series-fixtures';

const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

export function runListItemFixture(overrides: Partial<RunListItem> = {}): RunListItem {
  return {
    ...fixtureRunSummaryFields,
    id: 'run-1',
    experiment_name: null,
    strain: null,
    medium: null,
    name: 'Run A',
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function missingScaleDescriptor(unit: string) {
  return { value: null, unit, reason: 'no_vessel' as const, inputs: {} };
}

export function runDetailFixture(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    server_release: null,
    timezone: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    duration_hours: null,
    organism: null,
    operation_mode: null,
    operation_mode_origin: null,
    strain: null,
    experiment_id: null,
    id: 'run-1',
    name: 'Run A',
    description: 'The first run',
    status: RunStatus.COMPLETED,
    has_curated_generation: true,
    has_gas_source: false,
    vessel_id: null,
    scale_descriptors: {
      power: missingScaleDescriptor('W'),
      power_per_volume: missingScaleDescriptor('W/m³'),
      tip_speed: missingScaleDescriptor('m/s'),
      vvm: missingScaleDescriptor('vvm'),
      superficial_gas_velocity: missingScaleDescriptor('m/s'),
      reynolds_number: missingScaleDescriptor('1'),
    },
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    metadata: {},
    ...overrides,
  };
}

export function makeSample(
  overrides: Partial<RunDataResponse['samples'][number]> = {}
): RunDataResponse['samples'][number] {
  return {
    id: SAMPLE_ID,
    run_id: 'run-1',
    data_source_id: null,
    sample_name: null,
    sample_ts_utc: null,
    sample_ts_raw: null,
    timezone: null,
    source_type: null,
    run_event_id: null,
    phase_label: null,
    volume_ml: null,
    metadata: null,
    sample_code: 'S-001',
    withdrawal_kind: 'analytical_sample',
    kind_origin: { kind: 'default_rule', rule_id: 'withdrawal_kind_default', version: 1 },
    sample_time_hours: 1,
    time_source: 'manual',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
    ...overrides,
  };
}

export function makeAssay(overrides: Partial<AssayResultRead> = {}): AssayResultRead {
  return {
    ...fixtureAssayReadFields,
    acquisition_id: FIXTURE_ACQUISITION_ID,
    acquisition_source_segment_id: null,
    observation_origin: fixtureOrigin(),
    descriptor: fixtureDescriptor('run-1', { unit_symbol: 'AU' }),
    id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
    sample_id: SAMPLE_ID,
    run_id: 'run-1',
    measurement_type_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
    metric_code: 'OD600',
    metric_display_name: 'OD600',
    canonical_status: 'converted',
    value_numeric: 0.5,
    canonical_value_numeric: 0.5,
    unit_symbol: 'AU',
    quality: 'good',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
    ...overrides,
  };
}

export function runPhaseFixture(overrides: Partial<ProcessPhase> = {}): ProcessPhase {
  return {
    id: 'phase-1',
    run_id: 'run-1',
    start_event_id: null,
    end_event_id: null,
    start_ts_utc: null,
    end_ts_utc: null,
    description: null,
    metadata: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    phase_type: 'production',
    start_time_hours: 12,
    end_time_hours: 48,
    ...overrides,
  };
}

const emptyFacet = { buckets: [], missing_count: 0 };

export const emptyRunFacets: RunFacets = {
  program: emptyFacet,
  site: emptyFacet,
  scale_l: emptyFacet,
  organism: emptyFacet,
  strain: emptyFacet,
  medium: emptyFacet,
  product: emptyFacet,
  model_key: emptyFacet,
  operation_mode: emptyFacet,
  campaign: emptyFacet,
  seed: emptyFacet,
  tags: emptyFacet,
};

export function runAcquisitionPageFixture(
  overrides: Partial<RunAcquisitionPage> = {}
): RunAcquisitionPage {
  return {
    run_id: 'run-1',
    acquisitions: [],
    total: 0,
    limit: 50,
    offset: 0,
    selection_mode: 'page',
    ...overrides,
  };
}

export function comparisonRequestFixture(
  overrides: Partial<RunComparisonResponse['request']> = {}
): RunComparisonResponse['request'] {
  return {
    series_representation: 'acquisition-v2',
    alignment: 'relative',
    compatibility_mode: 'warn',
    expected_catalog_fingerprint: null,
    expected_revisions: null,
    max_points_per_series: 1000,
    metrics: null,
    phase_filter: null,
    quality: null,
    requested_unit: null,
    run_ids: [],
    ...overrides,
  };
}

export function comparisonResponseFixture(
  overrides: Partial<RunComparisonResponse> = {}
): RunComparisonResponse {
  return {
    eligibility_exclusions: [],
    series_representation: 'acquisition-v2' as const,
    calculation_version: 1,
    fingerprint: 'b'.repeat(64),
    catalog_fingerprint: 'a'.repeat(64),
    input_revisions: [],
    request: comparisonRequestFixture(),
    events: {},
    event_alignment: null,
    quality_filter: ['good', 'suspect'],
    quality_exclusions: [],
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    runs: [],
    metrics: [],
    series: [],
    missing_series: [],
    warnings: [],
    ...overrides,
  };
}

type WireRunData = components['schemas']['RunDataResponse'];

export function runDataWireFixture(overrides: Partial<WireRunData> = {}): WireRunData {
  return {
    ...fixtureRunReadFields,
    quality_exclusions: [],
    run_id: 'run-1',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '7',
    origin_ts_utc: null,
    origin_kind: null,
    samples: [],
    assay_results: [],
    sample_total: 0,
    assay_result_total: 0,
    assay_censored_results: [],
    assay_censored_total: 0,
    events: [],
    phases: [],
    metric_definitions: [],
    unified_time: [],
    variables: [],
    quality_filter: ['good', 'suspect'],
    downsampled: false,
    downsample_method: null,
    warnings: [],
    ...overrides,
  };
}
