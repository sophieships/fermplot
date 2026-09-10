import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../hooks/use-cohort-metrics', () => ({
  useCohortMetrics: () => ({
    metrics: [{ code: 'titer', name: 'Titer', unit: 'g/L', category: null }],
    offlineCodes: new Set<string>(),
    loading: false,
  }),
}));

vi.mock('../hooks/use-comparison-data', () => ({
  useComparisonData: () => ({
    comparison: {
      ...COMPARISON,
      runs: [currentRun],
      warnings: currentWarnings,
      missing_series: currentMissingSeries,
    },
    loading: false,
    error: null,
    fallbackNotice: null,
    reload: vi.fn(),
  }),
}));

import type { RunComparisonResponse, RunSummary } from '@/lib/validation/runs.schema';
import { useCohortPanels } from '../hooks/use-cohort-panels';

const RUN_ID = 'run-a';

const COMPARISON = {
  eligibility_exclusions: [],
  events: {
    [RUN_ID]: [
      {
        id: 'event-1',
        event_type: 'induction',
        event_ts_utc: '2025-01-02T00:00:00Z',
        time_source: 'export',
        created_at: '2025-01-02T00:00:00Z',
      },
    ],
  },
  request: { run_ids: [RUN_ID], alignment: 'relative', max_points_per_series: 2000 },
  runs: [],
  metrics: [
    { variable_name: 'titer', variable_display_name: 'Titer', units: ['g/L'], run_ids: [RUN_ID] },
  ],
  series: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(RUN_ID, { unit_symbol: 'g/L' }),
      series_id: 'titer',
      run_id: RUN_ID,
      variable_name: 'titer',
      variable_display_name: 'Titer',
      unit: 'g/L',
      points: [
        {
          observation_origin: fixtureOrigin(),
          time_hours: 0,
          ts_utc: null,
          value: 1,
          quality: 'good',
        },
        {
          observation_origin: fixtureOrigin(),
          time_hours: 48,
          ts_utc: null,
          value: 5,
          quality: 'good',
        },
      ],
      point_count: 2,
      original_point_count: 2,
      downsampled: false,
      median_interval_hours: 48,
      gap_after: [false, false],
    },
  ],
  alignment: { mode: 'relative', x_field: 'time_hours', sparse: true, interpolation: 'none' },
  missing_series: [],
  warnings: [],
} as unknown as RunComparisonResponse;

// The origin and the legacy start boundary deliberately disagree, so the band shows which one won.
function runSummary(overrides: Partial<RunSummary>): RunSummary {
  return {
    id: RUN_ID,
    name: 'Run A',
    status: 'completed',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: 0,
    origin_ts_utc: null,
    origin_kind: null,
    run_start_ts_utc: '2025-01-01T12:00:00Z',
    run_end_ts_utc: '2025-01-04T00:00:00Z',
    created_at: '2025-01-01T00:00:00Z',
    ...overrides,
  } as RunSummary;
}

let currentRun: RunSummary = runSummary({});
let currentWarnings: RunComparisonResponse['warnings'] = [];
let currentMissingSeries: RunComparisonResponse['missing_series'] = [];

function panelsFor(
  run: RunSummary,
  warnings: RunComparisonResponse['warnings'] = [],
  missingSeries: RunComparisonResponse['missing_series'] = []
) {
  currentRun = run;
  currentWarnings = warnings;
  currentMissingSeries = missingSeries;
  return renderHook(() =>
    useCohortPanels({
      runIds: [RUN_ID],
      selectedMetrics: ['titer'],
      preset: 'growth',
      showAll: false,
      alignment: 'inoculation',
      units: 'warn',
      runSlots: new Map([[RUN_ID, 0]]),
      runCache: new Map([[RUN_ID, run]]),
      onAlignmentFallback: vi.fn(),
    })
  ).result.current;
}

describe('cohort event bands', () => {
  it('places an absolute event against the run origin, not its start boundary', () => {
    const result = panelsFor(
      runSummary({ origin_ts_utc: '2025-01-01T00:00:00Z', origin_kind: 'derived' })
    );

    expect(result.eventBands).toEqual([{ label: 'Induction', from: 24, to: 24 }]);
  });

  it('drops the bands of a run the server could not anchor', () => {
    const result = panelsFor(
      runSummary({ origin_ts_utc: '2025-01-01T00:00:00Z', origin_kind: 'derived' }),
      [{ code: 'missing_anchor', message: 'no inoculation', detail: { run_id: RUN_ID } }]
    );

    expect(result.eventBands).toEqual([]);
  });

  it('draws no absolute band for a run with no origin', () => {
    const result = panelsFor(runSummary({ origin_ts_utc: null, origin_kind: null }));

    expect(result.eventBands).toEqual([]);
  });
});

describe('cohort diagnostics', () => {
  const missingAnchor = {
    code: 'missing_anchor' as const,
    message: 'no inoculation',
    detail: { run_id: RUN_ID },
  };

  function missing(reason: string): RunComparisonResponse['missing_series'] {
    return [
      {
        descriptor: null,
        run_id: RUN_ID,
        variable_name: 'titer',
        reason,
      },
    ] as RunComparisonResponse['missing_series'];
  }

  it('reports an anchorless run whose metrics were dropped for another reason', () => {
    const result = panelsFor(runSummary({}), [missingAnchor], missing('no_numeric_measurements'));

    expect(result.exclusions).toEqual([]);
    expect(result.diagnostics.map((group) => group.code)).toEqual(['missing_anchor']);
  });

  it('leaves the anchor warning to the exclusion sentence that states it', () => {
    const result = panelsFor(runSummary({}), [missingAnchor], missing('missing_anchor'));

    expect(result.exclusions.map((group) => group.reason)).toEqual(['missing_anchor']);
    expect(result.diagnostics).toEqual([]);
  });
});
