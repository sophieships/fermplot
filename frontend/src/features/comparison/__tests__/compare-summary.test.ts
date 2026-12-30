import { expect, it } from 'vitest';
import { comparisonRequestFixture } from '@/__tests__/fixtures/run';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunSummaryFields,
} from '@/lib/validation/__tests__/series-fixtures';
import { comparisonSeriesCounts } from '../lib/compare-summary';

const RUN_A_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const ACQUISITION_B_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbc';
const TITER_A_ID = 'titer-a';
const titerA = fixtureDescriptor(RUN_A_ID, {
  unit_symbol: 'g/L',
  view: {
    frame: 'anchor_relative',
    run_origin_ts_utc: '2026-08-24T00:00:00Z',
    run_origin_kind: 'derived',
    anchor_event_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    anchor_event_type: 'inoculation',
    anchor_ts_utc: '2026-08-24T00:00:00Z',
  },
});

it('counts an eligible acquisition even when all its points are quality-excluded', () => {
  const secondDescriptor = {
    ...titerA,
    acquisition: { ...titerA.acquisition, id: ACQUISITION_B_ID },
  };
  const response: RunComparisonResponse = {
    series_representation: 'acquisition-v2',
    calculation_version: 1,
    fingerprint: 'b'.repeat(64),
    catalog_fingerprint: 'a'.repeat(64),
    request: comparisonRequestFixture({
      run_ids: [RUN_A_ID],
      metrics: ['titer'],
      quality: ['good'],
    }),
    input_revisions: [{ run_id: RUN_A_ID, data_revision: '1' }],
    events: {},
    event_alignment: null,
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    runs: [
      {
        ...fixtureRunSummaryFields,
        id: RUN_A_ID,
        name: 'Run A',
        status: 'completed',
        data_revision: '1',
        created_at: '2026-08-24T00:00:00Z',
      },
    ],
    metrics: [
      {
        variable_name: 'titer',
        variable_display_name: 'Titer',
        measurement_category: null,
        units: ['g/L'],
        run_ids: [RUN_A_ID],
      },
    ],
    series: [
      {
        run_id: RUN_A_ID,
        series_id: TITER_A_ID,
        acquisition_id: FIXTURE_ACQUISITION_ID,
        descriptor: titerA,
        variable_name: 'titer',
        variable_display_name: 'Titer',
        unit: 'g/L',
        observation_origins: [fixtureOrigin(0)],
        times: [0],
        source_time_hours: [0],
        timestamps: [null],
        values: [1],
        qualities: ['good'],
        summary: { last: 1, min: 1, max: 1, mean: 1, last_tie_count: 1 },
        original_point_count: 1,
        downsampled: false,
        median_interval_hours: null,
        gap_after: [false],
        frame: 'anchor_relative',
        anchor_event_type: 'inoculation',
      },
    ],
    missing_series: [],
    warnings: [],
    quality_filter: ['good'],
    eligibility_exclusions: [],
    quality_exclusions: [titerA, secondDescriptor].map((descriptor) => ({
      descriptor,
      run_id: RUN_A_ID,
      variable_name: 'titer',
      unit: 'g/L',
      quality: 'suspect',
      count: 2,
    })),
  };
  expect(comparisonSeriesCounts(response).get(JSON.stringify([RUN_A_ID, 'titer']))).toBe(2);
});
