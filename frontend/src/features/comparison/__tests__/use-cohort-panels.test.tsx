import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';

vi.mock('../hooks/use-cohort-metrics', () => ({
  useCohortMetrics: () => ({
    metrics: [{ code: 'titer', name: 'Titer', unit: 'g/L', category: null }],
    offlineCodes: new Set<string>(),
    loading: false,
  }),
}));

vi.mock('../hooks/use-run-conditions', () => ({ useRunConditions: () => NO_CONDITIONS }));
const NO_CONDITIONS = new Map();

vi.mock('../hooks/use-comparison-data', () => ({
  useComparisonData: () => ({
    comparison: {
      ...COMPARISON,
      events: { [RUN_ID]: current.events, ...current.otherRunEvents },
      series: current.series,
      runs: [RUN, RUN_B],
      warnings: current.warnings,
      missing_series: current.missingSeries,
    },
    loading: false,
    error: null,
    fallbackNotice: null,
    reload: vi.fn(),
  }),
}));

import type { RunComparisonMissingReason, RunComparisonResponse } from '@/lib/api/endpoints/runs';
import type { SeriesDescriptor } from '@/lib/validation/series.schema';
import { useCohortPanels } from '../hooks/use-cohort-panels';

const RUN_ID = 'run-a';
const RUN_B_ID = 'run-b';
const ORIGIN = '2025-01-01T00:00:00Z';
const ANCHOR_EVENT_ID = '00000000-0000-4000-8000-0000000000a2';

type Series = RunComparisonResponse['series'][number];
type RunEvents = NonNullable<RunComparisonResponse['events']>[string];

const COMPARISON = comparisonResponseFixture({
  eligibility_exclusions: [],
  request: comparisonRequestFixture({ run_ids: [RUN_ID], max_points_per_series: 2000 }),
  metrics: [
    {
      variable_name: 'titer',
      variable_display_name: 'Titer',
      units: ['g/L'],
      run_ids: [RUN_ID],
      measurement_category: null,
    },
  ],
  alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
});

const RUN = runListItemFixture({
  id: RUN_ID,
  name: 'Run A',
  status: 'completed',
  data_revision: '0',
  origin_ts_utc: ORIGIN,
  origin_kind: 'declared',
  run_start_ts_utc: '2025-01-01T12:00:00Z',
  run_end_ts_utc: '2025-01-04T00:00:00Z',
  created_at: ORIGIN,
});

const RUN_B = { ...RUN, id: RUN_B_ID, name: 'Run B' };

const ANCHORED_VIEW: SeriesDescriptor['view'] = {
  frame: 'anchor_relative',
  run_origin_ts_utc: ORIGIN,
  run_origin_kind: 'declared',
  anchor_event_id: ANCHOR_EVENT_ID,
  anchor_event_type: 'inoculation',
  anchor_ts_utc: '2025-01-01T02:00:00Z',
};

const UNANCHORED_VIEW: SeriesDescriptor['view'] = {
  frame: 'run_relative',
  run_origin_ts_utc: null,
  run_origin_kind: null,
  anchor_event_id: null,
  anchor_event_type: null,
  anchor_ts_utc: null,
};

function titerSeries(view: SeriesDescriptor['view']): Series {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(RUN_ID, { unit_symbol: 'g/L', view }),
    series_id: 'titer',
    run_id: RUN_ID,
    variable_name: 'titer',
    variable_display_name: 'Titer',
    unit: 'g/L',
    observation_origins: [fixtureOrigin(), fixtureOrigin()],
    times: [0, 48],
    source_time_hours: [0, 48],
    timestamps: [null, null],
    values: [1, 5],
    qualities: ['good', 'good'],
    summary: { last: 5, min: 1, max: 5, mean: 3, last_tie_count: 1 },
    original_point_count: 2,
    downsampled: false,
    median_interval_hours: 48,
    gap_after: [false, false],
    frame: view.frame,
    anchor_event_type: view.anchor_event_type,
  };
}

function event(id: string, eventType: string, at: string | null): RunEvents[number] {
  return {
    id,
    event_type: eventType,
    event_kind: eventType.toLowerCase(),
    event_ts_utc: at,
    time_source: 'manual',
    created_at: ORIGIN,
    description: null,
    created_by: null,
  };
}

// An untimed `inoculation` listed first and the anchor stored as `Inoculation` two hours later.
const EVENTS: RunEvents = [
  event('untimed', 'inoculation', null),
  event(ANCHOR_EVENT_ID, 'Inoculation', '2025-01-01T02:00:00Z'),
  event('induction', 'induction', '2025-01-02T02:00:00Z'),
];

interface Response {
  events: RunEvents;
  series: Series[];
  warnings: RunComparisonResponse['warnings'];
  missingSeries: RunComparisonResponse['missing_series'];
  otherRunEvents: Record<string, RunEvents>;
}

let current: Response = {
  events: [],
  series: [],
  warnings: [],
  missingSeries: [],
  otherRunEvents: {},
};

function panelsFor(response: Partial<Response>, runIds: string[] = [RUN_ID]) {
  current = {
    events: EVENTS,
    series: [titerSeries(ANCHORED_VIEW)],
    warnings: [],
    missingSeries: [],
    otherRunEvents: {},
    ...response,
  };
  return renderHook(() =>
    useCohortPanels({
      runIds,
      selectedMetrics: ['titer'],
      preset: 'growth',
      showAll: false,
      alignment: 'inoculation',
      units: 'warn',
      runSlots: new Map([[RUN_ID, 0]]),
      runCache: new Map([[RUN_ID, RUN]]),
      onAlignmentFallback: vi.fn(),
    })
  ).result.current;
}

// Run A's bands, measured from its 02:00 anchor.
const RUN_A_BANDS = [
  { label: 'Inoculation', from: 0, to: 0, kind: 'inoculation', everyRun: true },
  { label: 'Induction', from: 24, to: 24, kind: 'induction', everyRun: true },
];

describe('cohort event bands', () => {
  it('places the bands at the anchor the server aligned the curves on', () => {
    const result = panelsFor({});

    expect(result.eventBands).toEqual(RUN_A_BANDS);
  });

  it('drops the bands of a run the server could not anchor', () => {
    const result = panelsFor({
      series: [],
      warnings: [{ code: 'missing_anchor', message: 'no inoculation', detail: { run_id: RUN_ID } }],
      missingSeries: missing('missing_anchor'),
    });

    expect(result.eventBands).toEqual([]);
  });

  it('draws no bands for a run that returned no series, whose anchor the client cannot know', () => {
    const result = panelsFor(
      { otherRunEvents: { [RUN_B_ID]: [event('feed', 'feed_start', '2025-01-01T06:00:00Z')] } },
      [RUN_ID, RUN_B_ID]
    );

    expect(result.eventBands).toEqual(RUN_A_BANDS);
  });

  it('draws no band for a series with no origin', () => {
    const result = panelsFor({ series: [titerSeries(UNANCHORED_VIEW)] });

    expect(result.eventBands).toEqual([]);
  });
});

function missing(reason: RunComparisonMissingReason): RunComparisonResponse['missing_series'] {
  return [
    {
      descriptor: null,
      run_id: RUN_ID,
      variable_name: 'titer',
      reason,
    },
  ];
}

describe('cohort diagnostics', () => {
  const missingAnchor = {
    code: 'missing_anchor' as const,
    message: 'no inoculation',
    detail: { run_id: RUN_ID },
  };

  it('reports an anchorless run whose metrics were dropped for another reason', () => {
    const result = panelsFor({
      warnings: [missingAnchor],
      missingSeries: missing('no_numeric_measurements'),
    });

    expect(result.exclusions).toEqual([]);
    expect(result.diagnostics.map((group) => group.code)).toEqual(['missing_anchor']);
  });

  it('leaves the anchor warning to the exclusion sentence that states it', () => {
    const result = panelsFor({
      warnings: [missingAnchor],
      missingSeries: missing('missing_anchor'),
    });

    expect(result.exclusions.map((group) => group.reason)).toEqual(['missing_anchor']);
    expect(result.diagnostics).toEqual([]);
  });
});
