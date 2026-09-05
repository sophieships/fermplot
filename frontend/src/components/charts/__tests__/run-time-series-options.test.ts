import { describe, expect, it } from 'vitest';
import { assayPointsByMetric } from '@/features/runs/lib/run-panel-data';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import {
  buildRunAssayScatterSeries,
  buildRunFlaggedScatterSeries,
  buildRunTimeSeriesSeries,
  hasRunTimeSeriesPoints,
} from '../run-time-series-options';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun, singleUnitRun } from './fixtures/synthetic-runs';

function layoutFor(data: RunDataResponse) {
  return defaultAxisAssignment(data.variables);
}

const runData: RunDataResponse = {
  run_id: 'run-1',
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '0',
  origin_ts_utc: '2026-01-01T00:00:00Z',
  origin_kind: 'derived',
  samples: [],
  assay_results: [],
  sample_total: 0,
  assay_result_total: 0,
  events: [],
  phases: [],
  metric_definitions: [],
  unified_time: [0, 1, 2],
  variables: [
    {
      series_id: 'OD600',
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 2],
      values: [0.1, 0.8],
      qualities: ['good', 'good'],
      median_interval_hours: 2,
      gap_after: [false, false],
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

function makeAssay(overrides: Partial<AssayResultRead> = {}): AssayResultRead {
  return {
    id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
    sample_id: SAMPLE_ID,
    run_id: 'run-1',
    measurement_type_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
    metric_code: 'OD600',
    metric_display_name: 'OD600',
    canonical_status: 'no_canonical_unit',
    value_numeric: 0.5,
    unit_symbol: 'AU',
    quality: 'good',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
    ...overrides,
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
          series_id: 'AGITATION',
          variable_name: 'AGITATION',
          variable_display_name: 'Agitation (RPM)',
          unit: 'RPM',
          times: [0, 2],
          values: [100, 200],
          qualities: ['good', 'good'],
          median_interval_hours: 2,
          gap_after: [false, false],
        },
      ],
    };
    const [series] = buildRunTimeSeriesSeries(doubled, TEST_CHART_THEME, layoutFor(doubled));

    expect(series.name).toBe('Agitation (RPM)');
  });

  it('detects when variables exist but contain no chartable points', () => {
    expect(
      hasRunTimeSeriesPoints({
        ...runData,
        variables: [{ ...runData.variables[0], times: [], values: [] }],
      })
    ).toBe(false);
  });

  it('breaks and shades a server-marked gap in the run overlay', () => {
    const withGap: RunDataResponse = {
      ...runData,
      samples: [],
      assay_results: [],
      sample_total: 0,
      assay_result_total: 0,
      events: [],
      phases: [],
      metric_definitions: [],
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
      samples: [],
      assay_results: [],
      sample_total: 0,
      assay_result_total: 0,
      events: [],
      phases: [],
      metric_definitions: [],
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

    const [series] = buildRunTimeSeriesSeries(
      continuous,
      TEST_CHART_THEME,
      layoutFor(continuous)
    );

    expect(series.data).not.toContainEqual([expect.any(Number), null]);
    expect('markArea' in series).toBe(false);
  });
});

describe('assay scatter overlay', () => {
  it('shares canonical values and unit exclusions with Panels', () => {
    const data = { ...runData, variables: [{ ...runData.variables[0], unit: 'g/L' }] };
    const results = [
      makeAssay({ value_numeric: 1000, unit_symbol: 'mg/L', canonical_status: 'converted', canonical_value_numeric: 1, canonical_unit_symbol: 'g/L' }),
      makeAssay({ value_numeric: 37, unit_symbol: '°C', canonical_status: 'unconvertible' }),
      makeAssay({ value_numeric: 2, unit_symbol: 'mg/L' }),
    ];
    const samples = [makeSample()];
    const panels = assayPointsByMetric(results, samples, [{ code: 'OD600', unit: 'g/L' }]);
    const overlay = buildRunAssayScatterSeries(data, TEST_CHART_THEME, layoutFor(data), { results, samples });
    expect(overlay).toHaveLength(1);
    expect(overlay[0].data).toEqual(panels.pointsByMetric.get('OD600')?.map(({ hours, value }) => [hours, value]));
    expect(overlay[0].data).toEqual([[1, 1]]);
    expect(panels.excluded.map(({ reason }) => reason)).toEqual(['axis_unit_mismatch', 'unconvertible']);
  });

  it('builds a scatter series for analytes matching a continuous variable', () => {
    const series = buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), {
      results: [makeAssay({ value_numeric: 0.5 })],
      samples: [makeSample({ sample_time_hours: 1 })],
    });

    expect(series).toHaveLength(1);
    expect(series[0].type).toBe('scatter');
    expect(series[0].data).toEqual([[1, 0.5]]);
  });

  it('excludes analytes with no continuous counterpart', () => {
    const series = buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), {
      results: [makeAssay({ metric_code: 'lactate', metric_display_name: 'Lactate' })],
      samples: [makeSample()],
    });

    expect(series).toHaveLength(0);
  });

  it('skips assay points whose sample has no time anchor', () => {
    const series = buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), {
      results: [makeAssay()],
      samples: [makeSample({ sample_time_hours: null })],
    });

    expect(series).toHaveLength(0);
  });

  it('appends scatter series after line series when an overlay is provided', () => {
    const series = buildRunTimeSeriesSeries(runData, TEST_CHART_THEME, layoutFor(runData), {
      results: [makeAssay()],
      samples: [makeSample()],
    });

    expect(series.map((s) => s.type)).toEqual(['line', 'scatter']);
  });

  it('excludes matching results that carry no numeric value', () => {
    const series = buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), {
      results: [makeAssay({ value_numeric: null, value_text: 'trace' })],
      samples: [makeSample()],
    });

    expect(series).toHaveLength(0);
  });

  it('sorts scatter points chronologically by sample time', () => {
    const series = buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), {
      results: [
        makeAssay({ id: 'late', sample_id: 'late', value_numeric: 0.9 }),
        makeAssay({ id: 'early', sample_id: 'early', value_numeric: 0.2 }),
      ],
      samples: [
        makeSample({ id: 'late', sample_time_hours: 5 }),
        makeSample({ id: 'early', sample_time_hours: 1 }),
      ],
    });

    expect(series[0].data).toEqual([
      [1, 0.2],
      [5, 0.9],
    ]);
  });

  it('names and colors scatter to match the second variable it overlays', () => {
    const twoVariableData: RunDataResponse = {
      ...runData,
      variables: [
        {
          series_id: 'OD600',
          variable_name: 'OD600',
          variable_display_name: 'OD600',
          times: [0],
          values: [0.1],
          qualities: ['good'],
          median_interval_hours: null,
          gap_after: [false],
        },
        {
          series_id: 'pH',
          variable_name: 'pH',
          variable_display_name: 'pH',
          times: [0],
          values: [7],
          qualities: ['good'],
          median_interval_hours: null,
          gap_after: [false],
        },
      ],
    };

    const series = buildRunAssayScatterSeries(
      twoVariableData,
      TEST_CHART_THEME,
      layoutFor(twoVariableData),
      {
        results: [makeAssay({ metric_code: 'pH', metric_display_name: 'pH', unit_symbol: null })],
        samples: [makeSample()],
      }
    );

    expect(series).toHaveLength(1);
    expect(series[0].name).toBe('pH (assay)');
    expect(series[0]).toMatchObject({ itemStyle: { color: TEST_CHART_THEME.series[1] } });
  });
});

describe('axis assignment', () => {
  it('sends each unit group to its own axis', () => {
    const series = buildRunTimeSeriesSeries(fourUnitRun, TEST_CHART_THEME, layoutFor(fourUnitRun));

    expect(series.map((entry) => entry.yAxisIndex)).toEqual([0, 1, 2, 3]);
  });

  it('keeps every variable of a shared unit on one axis', () => {
    const series = buildRunTimeSeriesSeries(
      singleUnitRun,
      TEST_CHART_THEME,
      layoutFor(singleUnitRun)
    );

    expect(series.map((entry) => entry.yAxisIndex)).toEqual([0, 0]);
  });

  it('drops markers on series past the legacy 50-point cutoff', () => {
    const series = buildRunTimeSeriesSeries(
      singleUnitRun,
      TEST_CHART_THEME,
      layoutFor(singleUnitRun)
    );

    expect(series.map((entry) => 'showSymbol' in entry && entry.showSymbol)).toEqual([false, true]);
  });

  it('gives two series on the same axis different marker symbols', () => {
    const series = buildRunTimeSeriesSeries(
      singleUnitRun,
      TEST_CHART_THEME,
      layoutFor(singleUnitRun)
    );

    expect(series.map((entry) => 'symbol' in entry && entry.symbol)).toEqual(['circle', 'rect']);
  });

  it('counts only non-null points towards the marker cutoff', () => {
    const sparse: RunDataResponse = {
      ...runData,
      samples: [],
      assay_results: [],
      sample_total: 0,
      assay_result_total: 0,
      events: [],
      phases: [],
      metric_definitions: [],
      unified_time: Array.from({ length: 60 }, (_, index) => index),
      variables: [
        {
          series_id: 'OD600',
          variable_name: 'OD600',
          variable_display_name: 'OD600',
          unit: 'AU',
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

  it('anchors an assay overlay to the axis of the variable it overlays', () => {
    const layout = layoutFor(fourUnitRun);
    const series = buildRunAssayScatterSeries(fourUnitRun, TEST_CHART_THEME, layout, {
      results: [makeAssay({ metric_code: 'OD600', metric_display_name: 'OD600' })],
      samples: [makeSample()],
    });

    expect(series[0].yAxisIndex).toBe(2);
  });

  it('leaves hidden variables and their overlay out of the chart', () => {
    const layout = { ...layoutFor(fourUnitRun), hidden: ['OD600'] };
    const series = buildRunTimeSeriesSeries(fourUnitRun, TEST_CHART_THEME, layout, {
      results: [makeAssay({ metric_code: 'OD600', metric_display_name: 'OD600' })],
      samples: [makeSample()],
    });

    expect(series.map((entry) => entry.name)).toEqual([
      'Dissolved Oxygen (%)',
      'pH (pH)',
      'Temperature (°C)',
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
  it('keeps one metric on distinct unit axes and overlays only matching assay units', () => {
    const data: RunDataResponse = { ...runData, variables: [
      { ...runData.variables[0], series_id: 'od-g', unit: 'g/L', times: [0], values: [1], qualities: ['good'], gap_after: [false] },
      { ...runData.variables[0], series_id: 'od-mg', unit: 'mg/L', times: [0], values: [1000], qualities: ['good'], gap_after: [false] },
    ] };
    const layout = layoutFor(data);
    const all = buildRunTimeSeriesSeries(data, TEST_CHART_THEME, layout, {
      results: [makeAssay({ value_numeric: 1000, unit_symbol: 'mg/L', canonical_status: 'converted', canonical_value_numeric: 1, canonical_unit_symbol: 'g/L' })],
      samples: [makeSample()],
    });
    expect(all.map((entry) => entry.yAxisIndex)).toEqual([0, 1, 0]);
    expect(all.map((entry) => entry.data)).toEqual([[[0, 1]], [[0, 1000]], [[1, 1]]]);
    const hidden = buildRunTimeSeriesSeries(data, TEST_CHART_THEME, { ...layout, hidden: ['od-mg'] });
    expect(hidden).toHaveLength(1);
    expect(hidden[0].data).toEqual([[0, 1]]);
  });
});
