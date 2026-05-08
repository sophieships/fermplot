import { describe, expect, it } from 'vitest';
import { RunDataResponseSchema } from '../runs.schema';

const baseRunData = {
  run_id: 'run-1',
  run_name: 'Run 1',
  unified_time: [0, 1, 2],
  variables: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2],
      values: [0.1, 0.4, 0.8],
    },
  ],
  metadata: {},
};

describe('RunDataResponseSchema', () => {
  it('accepts sparse variable series on the unified run timeline', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          baseRunData.variables[0],
          {
            variable_name: 'temperature',
            variable_display_name: 'Temperature',
            unit: 'C',
            times: [0, 2],
            values: [37, 36.8],
          },
        ],
      })
    ).not.toThrow();
  });

  it('rejects variables whose times and values are not paired', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            variable_name: 'OD600',
            variable_display_name: 'OD600',
            unit: 'AU',
            times: [0, 1],
            values: [0.1],
          },
        ],
      })
    ).toThrow(/must match times length/);
  });

  it('rejects variable timestamps outside the unified run timeline', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            variable_name: 'OD600',
            variable_display_name: 'OD600',
            unit: 'AU',
            times: [0, 3],
            values: [0.1, 1.1],
          },
        ],
      })
    ).toThrow(/must be present in unified_time/);
  });

  it('rejects variable timestamps that are not sorted', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        variables: [
          {
            variable_name: 'OD600',
            variable_display_name: 'OD600',
            unit: 'AU',
            times: [1, 0],
            values: [0.4, 0.1],
          },
        ],
      })
    ).toThrow(/sorted in ascending order/);
  });

  it('rejects unified_time when it is not a sorted union', () => {
    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        unified_time: [1, 0],
        variables: [],
      })
    ).toThrow(/sorted and unique/);

    expect(() =>
      RunDataResponseSchema.parse({
        ...baseRunData,
        unified_time: [0, 0],
        variables: [],
      })
    ).toThrow(/sorted and unique/);
  });
});
