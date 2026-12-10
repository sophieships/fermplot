import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { SeriesDescriptor } from '@/lib/validation/series.schema';
import type { CohortPanel } from '../lib/compare-cohort';

export const RUN_A_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
export const RUN_B_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
export const ACQUISITION_B_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbc';
const SOURCE_B_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbd';
export const TITER_A_ID = `acquisition-v1:${'1'.repeat(64)}`;
export const TITER_B_ID = `acquisition-v1:${'2'.repeat(64)}`;
export const ACIDITY_A_ID = `acquisition-v1:${'3'.repeat(64)}`;
const EVENT_ID = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';

export const anchorView: SeriesDescriptor['view'] = {
  frame: 'anchor_relative',
  run_origin_ts_utc: '2026-08-24T00:00:00Z',
  run_origin_kind: 'derived',
  anchor_event_id: EVENT_ID,
  anchor_event_type: 'inoculation',
  anchor_ts_utc: '2026-08-24T00:00:00Z',
};
export const titerA = fixtureDescriptor(RUN_A_ID, { unit_symbol: 'g/L', view: anchorView });
export const titerB = fixtureDescriptor(RUN_B_ID, {
  unit_symbol: 'g/L',
  acquisition: {
    ...fixtureDescriptor(RUN_B_ID).acquisition,
    id: ACQUISITION_B_ID,
  },
  view: { ...anchorView, anchor_event_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeef' },
});
export const originA0 = { ...fixtureOrigin(0), column_name: 'titer' };
export const originA1 = { ...fixtureOrigin(1), column_name: 'titer' };
export const originB0 = { ...fixtureOrigin(0), data_source_id: SOURCE_B_ID, column_name: 'titer' };
export const acidityOrigin0 = { ...fixtureOrigin(0), column_name: 'pH' };
export const acidityOrigin1 = { ...fixtureOrigin(1), column_name: 'pH' };
export const originCell = (origin: typeof originA0) =>
  `"${JSON.stringify(origin).replaceAll('"', '""')}"`;

export const TITER_PANEL = {
  metricCode: 'titer',
  coordinateKey: 'anchor_relative:inoculation',
  coordinateLabel: 'Hours from inoculation',
  canUseRunAnnotations: true,
  code: 'titer',
  name: 'Titer',
  unit: 'g/L',
  series: [
    {
      seriesId: TITER_A_ID,
      acquisitionId: FIXTURE_ACQUISITION_ID,
      descriptor: titerA,
      seriesName: 'run_a, first',
      runId: RUN_A_ID,
      runName: 'run_a, first',
      slot: 0,
      dash: 0,
      condition: null,
      unit: 'g/L',
      pointCount: 2,
      originalPointCount: 2,
      downsampled: false,
      summary: null,
      toleranceHours: 6,
      points: [],
      gapSpans: [],
      assayPoints: [],
      flaggedPoints: [],
      samples: [
        {
          observationOrigin: originA0,
          timestampUtc: '2026-08-24T00:00:00Z',
          hours: 0,
          timeHours: 0,
          sourceTimeHours: 0,
          value: 1,
          quality: 'good' as const,
          gapAfter: false,
        },
        {
          observationOrigin: originA1,
          timestampUtc: '2026-08-24T12:00:00Z',
          hours: 12,
          timeHours: 12,
          sourceTimeHours: 12,
          value: 2,
          quality: 'good' as const,
          gapAfter: false,
        },
      ],
    },
    {
      seriesId: TITER_B_ID,
      acquisitionId: ACQUISITION_B_ID,
      descriptor: titerB,
      seriesName: 'run_b',
      runId: RUN_B_ID,
      runName: 'run_b',
      slot: 1,
      dash: 0,
      condition: null,
      unit: 'g/L',
      pointCount: 1,
      originalPointCount: 1,
      downsampled: false,
      summary: null,
      toleranceHours: 0,
      points: [],
      gapSpans: [],
      assayPoints: [],
      flaggedPoints: [],
      samples: [
        {
          observationOrigin: originB0,
          timestampUtc: '2026-08-24T00:00:00Z',
          hours: 0,
          timeHours: 0,
          sourceTimeHours: 0,
          value: 3,
          quality: 'good' as const,
          gapAfter: false,
        },
      ],
    },
  ],
  excluded: [],
  converted: [],
  yDomain: [0, 4] as [number, number],
  offline: false,
} satisfies CohortPanel;
