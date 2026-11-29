import {
  fixtureRunReadFields,
  fixtureAssayReadFields,
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { describe, expect, it } from 'vitest';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import type { RunAssayResult, RunDataResponse } from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/validation/samples.schema';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import type { YAxisScale } from '../metric-panel-option';
import {
  buildRunAssayScatterSeries,
  buildRunFlaggedScatterSeries,
  buildRunTimeSeriesSeries,
  runTimeSeriesLogOmissions,
} from '../run-time-series-options';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun } from './fixtures/synthetic-runs';

function layoutFor(data: RunDataResponse) {
  return defaultAxisAssignment(data.variables);
}

const runData: RunDataResponse = {
  ...fixtureRunReadFields,
  run_id: 'run-1',
  downsampled: false,
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '0',
  origin_ts_utc: '2026-01-01T00:00:00Z',
  origin_kind: 'derived',
  samples: [],
  assay_results: [],
  sample_total: 0,
  assay_result_total: 0,
  assay_censored_results: [],
  assay_censored_total: 0,
  events: [],
  phases: [],
  metric_definitions: [],
  unified_time: [0, 1, 2],
  variables: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'AU' }),
      observation_origins: [0, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'OD600',
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      terminal_gap_reason: null,
      times: [0, 2],
      values: [0.1, 0.8],
      qualities: ['good', 'good'],
      median_interval_hours: 2,
      gap_after: [false, false],
      gap_reasons: [null, null],
      original_point_count: 2,
      downsampled: false,
    },
  ],
  quality_filter: ['good', 'suspect'],
  quality_exclusions: [],
  warnings: [],
};

const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function makeSample(overrides: Partial<SampleRead> = {}): SampleRead {
  return {
    id: SAMPLE_ID,
    run_id: 'run-1',
    sample_code: 'S-001',
    sample_time_hours: 1,
    time_source: 'manual',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
    ...overrides,
  };
}

function makeAssay(overrides: Partial<RunAssayResult> = {}): RunAssayResult {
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

function explicitLayout(results: RunAssayResult[], samples: SampleRead[]) {
  const groups = assaySeriesForSnapshot(results, samples).series;
  return {
    axes: [
      { id: 1 as const, unit: 'AU', variables: [runData.variables[0].series_id] },
      ...groups.map((group) => ({ id: 2 as const, unit: group.unit, variables: [group.key] })),
    ],
    hidden: [],
  };
}

describe('run time-series chart options', () => {
  it('pairs variable values with variable times instead of unified_time indexes', () => {
    const [series] = buildRunTimeSeriesSeries(runData, TEST_CHART_THEME, layoutFor(runData));

    expect(series.data).toEqual([
      [0, 0.1],
      [2, 0.8],
    ]);
  });

  it('names a legend entry once when the CSV column already carried its unit', () => {
    // #537: `Agitation (RPM) (RPM)` in the run-detail legend.
    const doubled: RunDataResponse = {
      ...runData,
      variables: [
        {
          acquisition_id: FIXTURE_ACQUISITION_ID,
          descriptor: fixtureDescriptor(undefined, { unit_symbol: 'RPM' }),
          observation_origins: [0, 2].map((_, index) => fixtureOrigin(index)),
          series_id: 'AGITATION',
          variable_name: 'AGITATION',
          variable_display_name: 'Agitation (RPM)',
          unit: 'RPM',
          times: [0, 2],
          values: [100, 200],
          qualities: ['good', 'good'],
          median_interval_hours: 2,
          gap_after: [false, false],
          gap_reasons: [null, null],
          terminal_gap_reason: null,
          original_point_count: 2,
          downsampled: false,
        },
      ],
    };
    const [series] = buildRunTimeSeriesSeries(doubled, TEST_CHART_THEME, layoutFor(doubled));

    expect(series.name).toBe('Agitation (RPM)');
  });

  it('breaks and shades a server-marked gap in the run overlay', () => {
    const withGap: RunDataResponse = {
      ...runData,
      unified_time: [0, 1, 7, 8],
      variables: [
        {
          ...runData.variables[0],
          times: [0, 1, 7, 8],
          values: [1, 2, 3, 4],
          median_interval_hours: 1,
          gap_after: [false, true, false, false],
        },
      ],
    };

    const [series] = buildRunTimeSeriesSeries(withGap, TEST_CHART_THEME, layoutFor(withGap));

    expect(series).toMatchObject({
      data: [
        [0, 1],
        [1, 2],
        [7, null],
        [7, 3],
        [8, 4],
      ],
      markArea: { data: [[{ xAxis: 1 }, { xAxis: 7 }]] },
    });
  });

  it('adds no break or span to an irregular continuous run overlay', () => {
    const continuous: RunDataResponse = {
      ...runData,
      unified_time: [0, 1, 3, 6],
      variables: [
        {
          ...runData.variables[0],
          times: [0, 1, 3, 6],
          values: [1, 2, 3, 4],
          median_interval_hours: 1.5,
          gap_after: [false, false, false, false],
        },
      ],
    };

    const [series] = buildRunTimeSeriesSeries(continuous, TEST_CHART_THEME, layoutFor(continuous));

    expect(series.data).not.toContainEqual([expect.any(Number), null]);
    expect('markArea' in series).toBe(false);
  });
});

describe('assay scatter overlay', () => {
  it('requires its own acquisition key and does not infer an overlay from a matching metric', () => {
    const overlay = { results: [makeAssay()], samples: [makeSample()] };
    expect(
      buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), overlay)
    ).toEqual([]);
    const series = buildRunAssayScatterSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );
    expect(series).toHaveLength(1);
    expect(series[0]).toMatchObject({ type: 'scatter', yAxisIndex: 1, data: [[1, 0.5]] });
  });

  it('plots independent assays with no continuous counterpart and retains repeated times', () => {
    const overlay = {
      results: [
        makeAssay({ metric_code: 'other' }),
        makeAssay({
          id: 'second',
          metric_code: 'other',
          value_numeric: 2,
          canonical_value_numeric: 2,
        }),
      ],
      samples: [makeSample()],
    };
    const series = buildRunTimeSeriesSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );
    expect(series.map((entry) => entry.type)).toEqual(['line', 'scatter']);
    expect(series[1].data).toEqual([
      [1, 0.5],
      [1, 2],
    ]);
  });

  it('rings a suspect assay result outside a good one at the same time and value', () => {
    const overlay = {
      results: [makeAssay(), makeAssay({ id: 'second', quality: 'suspect' })],
      samples: [makeSample()],
    };
    const [good, suspect] = buildRunAssayScatterSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );

    expect(good.data).toEqual([[1, 0.5]]);
    expect(suspect.data).toEqual([[1, 0.5]]);
    expect(Number(suspect.symbolSize)).toBeGreaterThan(Number(good.symbolSize));
  });

  it('uses canonical values and leaves unconvertible results out', () => {
    const overlay = {
      results: [
        makeAssay({
          canonical_status: 'converted',
          value_numeric: 1000,
          canonical_value_numeric: 1,
        }),
        makeAssay({ canonical_status: 'unconvertible' }),
      ],
      samples: [makeSample()],
    };
    const series = buildRunAssayScatterSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );
    expect(series[0].data).toEqual([[1, 1]]);
    expect(
      assaySeriesForSnapshot(overlay.results, overlay.samples).excluded.map(({ reason }) => reason)
    ).toEqual(['unconvertible']);
  });

  it.each<[string, RunAssayResult, SampleRead]>([
    [
      'nonnumeric',
      makeAssay({
        canonical_status: 'no_value',
        value_numeric: null,
        canonical_value_numeric: null,
      }),
      makeSample(),
    ],
    ['untimed', makeAssay(), makeSample({ sample_time_hours: null })],
  ])('does not plot a %s assay', (_name, result, sample) => {
    const overlay = { results: [result], samples: [sample] };
    expect(
      buildRunAssayScatterSeries(
        runData,
        TEST_CHART_THEME,
        explicitLayout(overlay.results, overlay.samples),
        overlay
      )
    ).toEqual([]);
  });
});

describe('axis assignment', () => {
  it('counts only non-null points towards the marker cutoff', () => {
    const sparse: RunDataResponse = {
      ...runData,
      unified_time: Array.from({ length: 60 }, (_, index) => index),
      variables: [
        {
          ...runData.variables[0],
          observation_origins: Array.from({ length: 60 }, (_, index) => index).map((_, index) =>
            fixtureOrigin(index)
          ),
          times: Array.from({ length: 60 }, (_, index) => index),
          values: Array.from({ length: 60 }, (_, index) => (index % 3 === 0 ? null : index / 10)),
          qualities: Array.from({ length: 60 }, () => 'good' as const),
          median_interval_hours: 1,
          gap_after: Array.from({ length: 60 }, () => false),
        },
      ],
    };

    const [series] = buildRunTimeSeriesSeries(sparse, TEST_CHART_THEME, layoutFor(sparse));

    expect(sparse.variables[0].values.filter((value) => value !== null)).toHaveLength(40);
    expect('showSymbol' in series && series.showSymbol).toBe(true);
  });

  it('hides an explicitly assigned assay acquisition after proving it is visible', () => {
    const overlay = { results: [makeAssay()], samples: [makeSample()] };
    const layout = explicitLayout(overlay.results, overlay.samples);
    const visible = buildRunTimeSeriesSeries(runData, TEST_CHART_THEME, layout, overlay);
    expect(visible.map((entry) => [entry.type, entry.data])).toEqual([
      [
        'line',
        [
          [0, 0.1],
          [2, 0.8],
        ],
      ],
      ['scatter', [[1, 0.5]]],
    ]);

    const hidden = buildRunTimeSeriesSeries(
      runData,
      TEST_CHART_THEME,
      {
        ...layout,
        hidden: layout.axes[1].variables,
      },
      overlay
    );
    expect(hidden.map((entry) => [entry.type, entry.data])).toEqual([
      [
        'line',
        [
          [0, 0.1],
          [2, 0.8],
        ],
      ],
    ]);
  });
});

describe('buildRunFlaggedScatterSeries', () => {
  function withQualities(qualities: ('good' | 'suspect' | 'bad')[]): RunDataResponse {
    return {
      ...runData,
      quality_filter: ['good', 'suspect', 'bad'],
      variables: [
        {
          ...runData.variables[0],
          times: [0, 1, 2],
          values: [0.1, 0.4, 0.8],
          qualities,
          gap_after: [false, false, false],
        },
      ],
    };
  }

  // Without these the overlay draws a default read's `suspect` points as ordinary data.
  it('marks suspect and invalidated points on separate symbols', () => {
    const series = buildRunFlaggedScatterSeries(
      withQualities(['good', 'suspect', 'bad']),
      TEST_CHART_THEME,
      layoutFor(runData)
    );

    expect(series.map((entry) => entry.data)).toEqual([[[1, 0.4]], [[2, 0.8]]]);
    expect(series[0].symbol).not.toBe(series[1].symbol);
    expect(series.every((entry) => entry.itemStyle?.color === 'transparent')).toBe(true);
  });

  it('marks nothing when every retained point is good', () => {
    expect(
      buildRunFlaggedScatterSeries(
        withQualities(['good', 'good', 'good']),
        TEST_CHART_THEME,
        layoutFor(runData)
      )
    ).toEqual([]);
  });

  it('skips a variable the layout hides', () => {
    const data = withQualities(['good', 'suspect', 'bad']);
    expect(
      buildRunFlaggedScatterSeries(data, TEST_CHART_THEME, {
        axes: [],
        hidden: ['OD600'],
      })
    ).toEqual([]);
  });
});

describe('mixed-unit series', () => {
  it('keeps mixed units on separate axes and places a converted assay on its assigned unit axis', () => {
    const data: RunDataResponse = {
      ...runData,
      variables: [
        {
          ...runData.variables[0],
          series_id: 'od-g',
          descriptor: fixtureDescriptor('run-1', { unit_symbol: 'g/L' }),
          unit: 'g/L',
          times: [0],
          values: [1],
          qualities: ['good'],
          gap_after: [false],
        },
        {
          ...runData.variables[0],
          series_id: 'od-mg',
          descriptor: fixtureDescriptor('run-1', { unit_symbol: 'mg/L' }),
          unit: 'mg/L',
          times: [0],
          values: [1000],
          qualities: ['good'],
          gap_after: [false],
        },
      ],
    };
    const overlay = {
      results: [
        makeAssay({
          value_numeric: 1000,
          unit_symbol: 'mg/L',
          canonical_status: 'converted',
          canonical_value_numeric: 1,
          canonical_unit_symbol: 'g/L',
          descriptor: fixtureDescriptor('run-1', { unit_symbol: 'g/L' }),
        }),
      ],
      samples: [makeSample()],
    };
    const layout = layoutFor(data);
    const [assay] = assaySeriesForSnapshot(overlay.results, overlay.samples).series;
    layout.axes[0].variables.push(assay.key);
    const all = buildRunTimeSeriesSeries(data, TEST_CHART_THEME, layout, overlay);
    expect(all.map((entry) => entry.yAxisIndex)).toEqual([0, 1, 0]);
    expect(all.map((entry) => entry.data)).toEqual([[[0, 1]], [[0, 1000]], [[1, 1]]]);
    const hidden = buildRunTimeSeriesSeries(
      data,
      TEST_CHART_THEME,
      {
        ...layout,
        hidden: ['od-mg'],
      },
      overlay
    );
    expect(hidden.map((entry) => entry.data)).toEqual([[[0, 1]], [[1, 1]]]);
  });
});

describe('runTimeSeriesLogOmissions', () => {
  it('counts each axis on its own, and reports only the logarithmic ones', () => {
    const data: RunDataResponse = {
      ...fourUnitRun,
      variables: [
        fourUnitRun.variables[0],
        { ...fourUnitRun.variables[1], values: [7, 0, -1, 6.8] },
      ],
    };

    expect(
      runTimeSeriesLogOmissions(data, layoutFor(data), new Map<AxisId, YAxisScale>([[2, 'log']]))
    ).toEqual([{ axisId: 2, omitted: 2, drawn: 2 }]);
  });

  it('reports a log axis with nothing positive on it', () => {
    const data: RunDataResponse = {
      ...fourUnitRun,
      variables: [{ ...fourUnitRun.variables[1], values: [0, -1, -2, 0] }],
    };

    expect(
      runTimeSeriesLogOmissions(data, layoutFor(data), new Map<AxisId, YAxisScale>([[1, 'log']]))
    ).toEqual([{ axisId: 1, omitted: 4, drawn: 0 }]);
  });
});
