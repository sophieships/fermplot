import { describe, expect, it } from 'vitest';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  type FixtureReading,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureSeriesColumns,
} from '@/lib/validation/__tests__/series-fixtures';
import {
  type CohortPanel,
  cohortPanelFootnote,
  cohortPanels,
  cohortUnitNote,
  cohortXDomain,
  panelUnit,
  sortHoverRows,
} from '../lib/compare-cohort';
import { aggregateSamples, columnTieCount } from '../lib/compare-summary';

const RUN_A = 'run-a';
const RUN_B = 'run-b';
const RUN_C = 'run-c';

function series(
  runId: string,
  overrides: {
    unit?: string | null;
    points?: FixtureReading[];
    original?: number;
    downsampled?: boolean;
    variable?: string;
    gapAfter?: boolean[];
    medianInterval?: number | null;
  } = {}
): RunComparisonSeries {
  const points = overrides.points ?? [
    { time_hours: 0, value: 1 },
    { time_hours: 12, value: 5 },
  ];
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(runId, {
      unit_symbol: overrides.unit === undefined ? 'g/L' : overrides.unit,
    }),
    series_id: overrides.variable ?? 'titer',
    run_id: runId,
    variable_name: overrides.variable ?? 'titer',
    variable_display_name: 'Titer (g/L)',
    unit: overrides.unit === undefined ? 'g/L' : overrides.unit,
    ...fixtureSeriesColumns(points),
    median_interval_hours: overrides.medianInterval === undefined ? 1 : overrides.medianInterval,
    gap_after: overrides.gapAfter ?? points.map(() => false),
    original_point_count: overrides.original ?? points.length,
    downsampled: overrides.downsampled ?? false,
    frame: 'run_relative',
    anchor_event_type: null,
  };
}

function comparisonOf(entries: ReturnType<typeof series>[]): RunComparisonResponse {
  return comparisonResponseFixture({
    eligibility_exclusions: [],
    request: comparisonRequestFixture({
      run_ids: [...new Set(entries.map((entry) => entry.run_id))],
      alignment: 'relative',
      max_points_per_series: 10,
    }),
    runs: [...new Set(entries.map((entry) => entry.run_id))].map((id) =>
      runListItemFixture({ id, name: id })
    ),
    metrics: [
      {
        variable_name: 'titer',
        variable_display_name: 'Titer (g/L)',
        units: ['g/L'],
        run_ids: [],
        measurement_category: null,
      },
    ],
    series: entries,
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    missing_series: [],
    warnings: [],
  });
}

const NAMES = new Map([
  [RUN_A, 'run_a'],
  [RUN_B, 'run_b'],
  [RUN_C, 'run_c'],
]);

function panelsOf(
  entries: ReturnType<typeof series>[],
  units: 'strict' | 'warn' = 'strict',
  mode: 'relative' | 'clock' = 'relative'
): CohortPanel[] {
  const runIds = [...new Set(entries.map((entry) => entry.run_id))];
  return cohortPanels({
    comparison: comparisonOf(entries),
    metricCodes: ['titer'],
    runIds,
    runStyles: new Map(runIds.map((runId, slot) => [runId, { slot, dash: 0, condition: null }])),
    runNames: NAMES,
    units,
    mode,
    offlineCodes: new Set(),
  });
}

describe('panelUnit', () => {
  it('draws the panel in the unit most of the cohort stores the metric in', () => {
    expect(panelUnit(['g/L', 'g/L', 'mg/L'])).toBe('g/L');
  });

  it('breaks a tie on cohort order, which is the order the reader added them', () => {
    expect(panelUnit(['g/L', 'mg/L'])).toBe('g/L');
  });
});

describe('cohortPanels — unit reconciliation', () => {
  it('keeps a run with a different stored unit off the panel under strict', () => {
    const [panel] = panelsOf([series(RUN_A), series(RUN_B), series(RUN_C, { unit: 'cells/mL' })]);

    expect(panel.series.map((entry) => entry.runId)).toEqual([RUN_A, RUN_B]);
    expect(panel.excluded).toEqual([{ runId: RUN_C, runName: 'run_c', unit: 'cells/mL' }]);
    expect(cohortUnitNote(panel, 'strict')).toContain('run_c reports cells/mL');
  });

  it('separates incompatible units into their own axes under warn', () => {
    const [panel, other] = panelsOf(
      [series(RUN_A), series(RUN_B), series(RUN_C, { unit: 'cells/mL' })],
      'warn'
    );

    expect(panel.series).toHaveLength(2);
    expect(other.unit).toBe('cells/mL');
    expect(other.series.map((entry) => entry.runId)).toEqual([RUN_C]);
    expect(cohortUnitNote(panel, 'warn')).toMatch(/separate unit panels/);
  });

  it('says nothing when the cohort agrees', () => {
    const [panel] = panelsOf([series(RUN_A), series(RUN_B)]);

    expect(cohortUnitNote(panel, 'strict')).toBeNull();
    expect(cohortUnitNote(panel, 'warn')).toBeNull();
  });
});

describe('cohortPanels — the shared extent', () => {
  it('is the union of the plotted runs', () => {
    const [panel] = panelsOf([
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 0.4 },
          { time_hours: 12, value: 3.1 },
        ],
      }),
      series(RUN_B, {
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 12, value: 8.7 },
        ],
      }),
    ]);

    expect(panel.yDomain).toEqual([0.4, 8.7]);
  });

  it('ignores a run strict units kept off the panel', () => {
    const [panel] = panelsOf([
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 12, value: 5 },
        ],
      }),
      series(RUN_B, {
        unit: 'cells/mL',
        points: [
          { time_hours: 0, value: 1e6 },
          { time_hours: 12, value: 5e6 },
        ],
      }),
    ]);

    expect(panel.yDomain?.[1]).toBeLessThan(10);
  });
});

describe('cohortXDomain', () => {
  it('is the cohort’s longest run, so every panel holds one domain', () => {
    const panels = panelsOf([
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 48, value: 2 },
        ],
      }),
      series(RUN_B, {
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 312, value: 2 },
        ],
      }),
    ]);

    expect(cohortXDomain(panels)).toEqual([0, 312]);
  });
});

describe('cohortPanels — clock time', () => {
  it('plots hours since the epoch, so one value axis carries wall-clock labels', () => {
    const at = '2026-08-18T02:00:00Z';
    const [panel] = panelsOf(
      [series(RUN_A, { points: [{ time_hours: 0, value: 1, ts_utc: at }] })],
      'strict',
      'clock'
    );

    expect(panel.series[0].samples[0].hours).toBe(Date.parse(at) / 3_600_000);
  });

  it('drops a point that carries no timestamp rather than placing it at hour zero', () => {
    const [panel] = panelsOf(
      [
        series(RUN_A, {
          points: [
            { time_hours: 0, value: 1, ts_utc: '2026-08-18T02:00:00Z' },
            { time_hours: 12, value: 2 },
          ],
        }),
      ],
      'strict',
      'clock'
    );

    expect(panel.series[0].samples).toHaveLength(1);
  });
});

describe('cohortPanels — clock-time final value', () => {
  const LAST = { metricCode: 'titer', aggregation: 'last' as const };

  function clockSamples(points: { time_hours: number; value: number; ts_utc: string }[]) {
    const [panel] = panelsOf([series(RUN_A, { points })], 'strict', 'clock');
    return panel.series[0].samples;
  }

  it('gives the later reading when two readings fall within one displayed millisecond', () => {
    const samples = clockSamples([
      { time_hours: 10, value: 1, ts_utc: '2026-08-18T02:00:00.000100Z' },
      { time_hours: 10.0000000278, value: 2, ts_utc: '2026-08-18T02:00:00.000200Z' },
    ]);

    expect(columnTieCount(samples, LAST)).toBe(1);
    expect(aggregateSamples(samples, LAST)).toBe(2);
  });

  it('withholds the final value when two readings share the native final time', () => {
    const samples = clockSamples([
      { time_hours: 10, value: 1, ts_utc: '2026-08-18T02:00:00.000100Z' },
      { time_hours: 10, value: 2, ts_utc: '2026-08-18T02:00:00.000100Z' },
    ]);

    expect(columnTieCount(samples, LAST)).toBe(2);
    expect(aggregateSamples(samples, LAST)).toBeNull();
  });
});

describe('cohortPanels — server-marked gaps', () => {
  it('keeps observations separate from the comparison chart break and span', () => {
    const [panel] = panelsOf([
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 1, value: 2 },
          { time_hours: 7, value: 3 },
        ],
        gapAfter: [false, true, false],
      }),
    ]);

    expect(panel.series[0].samples.map((sample) => sample.hours)).toEqual([0, 1, 7]);
    expect(panel.series[0].points).toEqual([
      [0, 1],
      [1, 2],
      [7, null],
      [7, 3],
    ]);
    expect(panel.series[0].gapSpans).toEqual([{ from: 1, to: 7 }]);
  });
});

describe('cohortPanels — flagged points', () => {
  it('marks every non-good sample with the quality the server gave it', () => {
    const [panel] = panelsOf([
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 1 },
          {
            observation_origin: fixtureOrigin(),
            time_hours: 6,
            value: 4,
            quality: 'suspect',
          },
          {
            observation_origin: fixtureOrigin(),
            time_hours: 12,
            value: 5,
            quality: 'bad',
          },
        ],
      }),
    ]);

    expect(panel.series[0].flaggedPoints).toEqual([
      { hours: 6, value: 4, quality: 'suspect' },
      { hours: 12, value: 5, quality: 'bad' },
    ]);
  });

  it('leaves an offline metric to its assay scatter, which already splits by quality', () => {
    const entries = [
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 1 },
          {
            observation_origin: fixtureOrigin(),
            time_hours: 6,
            value: 4,
            quality: 'suspect',
          },
        ],
      }),
    ];
    entries.forEach((entry) => {
      entry.descriptor.acquisition.source_kind = 'assay';
    });
    const [panel] = cohortPanels({
      comparison: comparisonOf(entries),
      metricCodes: ['titer'],
      runIds: [RUN_A],
      runStyles: new Map([[RUN_A, { slot: 0, dash: 0, condition: null }]]),
      runNames: NAMES,
      units: 'strict',
      mode: 'relative',
      offlineCodes: new Set(['titer']),
    });

    expect(panel.series[0].flaggedPoints).toEqual([]);
    expect(panel.series[0].assayPoints).toHaveLength(2);
  });
});

describe('cohortPanels — hover tolerance', () => {
  it('precomputes the downsample bucket tolerance from server cadence', () => {
    const [panel] = panelsOf([
      series(RUN_A, {
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 100, value: 2 },
        ],
        medianInterval: 1,
        original: 1_000,
        downsampled: true,
      }),
    ]);

    expect(panel.series[0].toleranceHours).toBe(12.5);
  });
});

describe('cohortPanelFootnote', () => {
  it('says how many points per run are drawn when the server thinned every run alike', () => {
    const [panel] = panelsOf([
      series(RUN_A, { original: 5214, downsampled: true }),
      series(RUN_B, { original: 5214, downsampled: true }),
    ]);

    expect(cohortPanelFootnote(panel)).toBe('2 of 5,214 points per run shown');
  });

  it('states a cohort total when the thinned runs disagree', () => {
    const [panel] = panelsOf([
      series(RUN_A, { original: 5214, downsampled: true }),
      series(RUN_B, {
        original: 900,
        downsampled: true,
        points: [
          { time_hours: 0, value: 1 },
          { time_hours: 6, value: 2 },
          { time_hours: 12, value: 3 },
        ],
      }),
    ]);

    expect(cohortPanelFootnote(panel)).toBe('5 of 6,114 points shown');
  });

  it('has nothing to say when every point is drawn', () => {
    const [panel] = panelsOf([series(RUN_A), series(RUN_B)]);

    expect(cohortPanelFootnote(panel)).toBeNull();
  });
});

describe('cohortPanels — series names (#894)', () => {
  function withAcquisition(
    runId: string,
    seriesId: string,
    acquisition: Partial<ReturnType<typeof fixtureDescriptor>['acquisition']>
  ) {
    const entry = series(runId);
    const base = fixtureDescriptor(runId, { unit_symbol: 'g/L' });
    return {
      ...entry,
      series_id: seriesId,
      descriptor: { ...base, acquisition: { ...base.acquisition, ...acquisition } },
    };
  }

  it('names a row by its run alone, with no acquisition id', () => {
    const [panel] = panelsOf([series(RUN_A), series(RUN_B)]);

    expect(panel.series.map((entry) => entry.seriesName)).toEqual(['run_a', 'run_b']);
    for (const entry of panel.series) {
      expect(entry.seriesName).not.toContain('Acquisition');
      expect(entry.seriesName).not.toContain(FIXTURE_ACQUISITION_ID.slice(0, 8));
    }
  });

  it('adds the instrument and channel labels only when a run brings several series', () => {
    const [panel] = panelsOf([
      withAcquisition(RUN_A, 'a-probe-1', { channel_label: 'probe 1' }),
      withAcquisition(RUN_A, 'a-probe-2', { channel_label: 'probe 2' }),
      series(RUN_B),
    ]);

    expect(panel.series.map((entry) => entry.seriesName)).toEqual([
      'run_a · probe 1',
      'run_a · probe 2',
      'run_b',
    ]);
  });

  it('counts the acquisitions off when they carry no labels to tell them apart', () => {
    const [panel] = panelsOf([
      withAcquisition(RUN_A, 'a-one', {}),
      withAcquisition(RUN_A, 'a-two', {}),
    ]);

    expect(panel.series.map((entry) => entry.seriesName)).toEqual([
      'run_a · acquisition 1',
      'run_a · acquisition 2',
    ]);
  });
});

describe('sortHoverRows', () => {
  const row = (
    code: string,
    slot: number,
    value: number | null,
    group?: string,
    nearby = true
  ) => ({
    code,
    name: code,
    unit: null,
    value,
    observationHours: 1,
    nearby,
    slot,
    group,
  });

  it('groups rows by condition in palette order, highest value first, missing values last', () => {
    const rows = sortHoverRows([
      row('a', 1, 3, '1 g/L'),
      row('b', 0, 2, '0.5 g/L'),
      row('c', 1, 9, '1 g/L'),
      row('d', 0, 5, '0.5 g/L', false),
      row('e', 0, 4, '0.5 g/L'),
    ]);

    expect(rows.map((entry) => entry.code)).toEqual(['e', 'b', 'd', 'c', 'a']);
  });

  it('sorts ungrouped rows by value alone', () => {
    const rows = sortHoverRows([row('a', 0, 1), row('b', 5, null), row('c', 3, 7)]);

    expect(rows.map((entry) => entry.code)).toEqual(['c', 'a', 'b']);
  });
});
