import type { RunComparisonAssaySeries } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import { RUN_A } from './compare-view-fixtures';

const ACQUISITION = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const SOURCE = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';

export function assaySeries(
  runId = RUN_A,
  overrides: Partial<RunComparisonAssaySeries> = {}
): RunComparisonAssaySeries {
  const descriptor = fixtureDescriptor(runId, { unit_symbol: 'g/L' });
  const sampleIds = [
    'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    'ffffffff-ffff-4fff-8fff-ffffffffffff',
  ];
  return {
    run_id: runId,
    variable_name: 'methanol_conc',
    variable_display_name: 'Methanol',
    series_id: 'methanol-assay',
    acquisition_id: ACQUISITION,
    descriptor: {
      ...descriptor,
      acquisition: {
        ...descriptor.acquisition,
        id: ACQUISITION,
        source_kind: 'assay',
        native_origin: { schema_version: 1, kind: 'sample_collection' },
      },
    },
    unit: 'g/L',
    sample_ids: sampleIds,
    sample_codes: ['S-1', 'S-2'],
    sample_names: ['First draw', null],
    observation_origins: sampleIds.map((id) => ({
      kind: 'assay_result',
      data_source_id: SOURCE,
      sample_id: id,
      measurement_type_id: descriptor.metric_id,
    })),
    times: [0, 24],
    source_time_hours: [null, 24],
    timestamps: ['2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z'],
    values: [2, 6],
    qualities: ['good', 'good'],
    summary: { last: 6, min: 2, max: 6, mean: 4, last_tie_count: 1 },
    median_interval_hours: 24,
    downsampled: false,
    original_point_count: 2,
    frame: 'run_relative',
    anchor_event_type: null,
    ...overrides,
  };
}
