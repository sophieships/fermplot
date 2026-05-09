import { describe, expect, it } from 'vitest';
import type { RunDataResponse } from '@/lib/validation/runs.schema';
import { buildRunTimeSeriesSeries, hasRunTimeSeriesPoints } from '../run-time-series-options';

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
