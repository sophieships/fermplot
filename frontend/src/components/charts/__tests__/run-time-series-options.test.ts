import { describe, expect, it } from 'vitest';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import {
  buildRunAssayScatterSeries,
  buildRunTimeSeriesSeries,
  hasRunTimeSeriesPoints,
} from '../run-time-series-options';

const runData: RunDataResponse = {
  run_id: 'run-1',
  run_name: 'Run 1',
  unified_time: [0, 1, 2],
  variables: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 2],
      values: [0.1, 0.8],
    },
  ],
  metadata: {},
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
    const [series] = buildRunTimeSeriesSeries(runData, ['#000']);

    expect(series.data).toEqual([
      [0, 0.1],
      [2, 0.8],
    ]);
  });

  it('detects when variables exist but contain no chartable points', () => {
    expect(
      hasRunTimeSeriesPoints({
        ...runData,
        variables: [{ ...runData.variables[0], times: [], values: [] }],
      })
    ).toBe(false);
  });
});

describe('assay scatter overlay', () => {
  it('builds a scatter series for analytes matching a continuous variable', () => {
    const series = buildRunAssayScatterSeries(runData, ['#000'], {
      results: [makeAssay({ value_numeric: 0.5 })],
      samples: [makeSample({ sample_time_hours: 1 })],
    });

    expect(series).toHaveLength(1);
    expect(series[0].type).toBe('scatter');
    expect(series[0].data).toEqual([[1, 0.5]]);
  });

  it('excludes analytes with no continuous counterpart', () => {
    const series = buildRunAssayScatterSeries(runData, ['#000'], {
      results: [makeAssay({ metric_code: 'lactate', metric_display_name: 'Lactate' })],
      samples: [makeSample()],
    });

    expect(series).toHaveLength(0);
  });

  it('skips assay points whose sample has no time anchor', () => {
    const series = buildRunAssayScatterSeries(runData, ['#000'], {
      results: [makeAssay()],
      samples: [makeSample({ sample_time_hours: null })],
    });

    expect(series).toHaveLength(0);
  });

  it('appends scatter series after line series when an overlay is provided', () => {
    const series = buildRunTimeSeriesSeries(runData, ['#000'], {
      results: [makeAssay()],
      samples: [makeSample()],
    });

    expect(series.map((s) => s.type)).toEqual(['line', 'scatter']);
  });

  it('excludes matching results that carry no numeric value', () => {
    const series = buildRunAssayScatterSeries(runData, ['#000'], {
      results: [makeAssay({ value_numeric: null, value_text: 'trace' })],
      samples: [makeSample()],
    });

    expect(series).toHaveLength(0);
  });

  it('sorts scatter points chronologically by sample time', () => {
    const series = buildRunAssayScatterSeries(runData, ['#000'], {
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
        { variable_name: 'OD600', variable_display_name: 'OD600', times: [0], values: [0.1] },
        { variable_name: 'pH', variable_display_name: 'pH', times: [0], values: [7] },
      ],
    };

    const series = buildRunAssayScatterSeries(twoVariableData, ['#aaa', '#bbb'], {
      results: [makeAssay({ metric_code: 'pH', metric_display_name: 'pH' })],
      samples: [makeSample()],
    });

    expect(series).toHaveLength(1);
    expect(series[0].name).toBe('pH (assay)');
    expect(series[0].itemStyle.color).toBe('#bbb');
  });
});
