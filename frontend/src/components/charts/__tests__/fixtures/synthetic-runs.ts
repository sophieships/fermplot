/**
 * Golden inputs for the multi-axis chart tests: one run per interesting axis
 * shape, so the axis count a test expects is readable from the fixture's name.
 * Reused by #465 and #466.
 */
import type { RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';

function ramp(count: number, start: number, step: number): RunDataVariable['values'] {
  return Array.from({ length: count }, (_, idx) => start + idx * step);
}

function hours(count: number): number[] {
  return Array.from({ length: count }, (_, idx) => idx);
}

/** Four distinct units, so the default assignment fills all four axes. */
export const fourUnitRun: RunDataResponse = {
  run_id: 'run-four-units',
  data_revision: '0',
  run_name: 'Four unit run',
  unified_time: [0, 1, 2, 3],
  variables: [
    {
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: [0, 1, 2, 3],
      values: [98, 71, 42, 30],
    },
    {
      variable_name: 'pH',
      variable_display_name: 'pH',
      unit: 'pH',
      times: [0, 1, 2, 3],
      values: [7.0, 6.9, null, 6.8],
    },
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2, 3],
      values: [0.1, 0.4, 1.2, 3.1],
    },
    {
      variable_name: 'TEMP',
      variable_display_name: 'Temperature',
      unit: '°C',
      times: [0, 1, 2, 3],
      values: [37, 37.1, 37, 36.9],
    },
  ],
  metadata: {},
};

/**
 * One unit, so the chart keeps the single-axis geometry it had before the
 * layout engine. The first series carries more than 50 non-null points -- the
 * legacy marker cutoff -- so the length rule is exercised alongside a short
 * series on the same axis.
 */
export const singleUnitRun: RunDataResponse = {
  run_id: 'run-single-unit',
  data_revision: '0',
  run_name: 'Single unit run',
  unified_time: hours(60),
  variables: [
    {
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: hours(60),
      values: ramp(60, 100, -1),
    },
    {
      variable_name: 'CO2',
      variable_display_name: 'Off-gas CO2',
      unit: '%',
      times: [0, 1, 2, 3],
      values: [0.1, 0.5, 1.4, 2.0],
    },
  ],
  metadata: {},
};

/** Six unit groups, one of them the no-unit key: the fifth and sixth fold into axis 4. */
export const sixUnitRun: RunDataResponse = {
  run_id: 'run-six-units',
  data_revision: '0',
  run_name: 'Six unit run',
  unified_time: [0, 1, 2],
  variables: [
    {
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: [0, 1, 2],
      values: [98, 71, 42],
    },
    {
      variable_name: 'pH',
      variable_display_name: 'pH',
      unit: 'pH',
      times: [0, 1, 2],
      values: [7.0, 6.9, 6.8],
    },
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2],
      values: [0.1, 0.4, 1.2],
    },
    {
      variable_name: 'TEMP',
      variable_display_name: 'Temperature',
      unit: '°C',
      times: [0, 1, 2],
      values: [37, 37.1, 37],
    },
    {
      variable_name: 'GLC',
      variable_display_name: 'Glucose',
      unit: 'g/L',
      times: [0, 1, 2],
      values: [20, 12, 4],
    },
    {
      variable_name: 'AGITATION',
      variable_display_name: 'Agitation',
      unit: null,
      times: [0, 1, 2],
      values: [200, 400, 600],
    },
  ],
  metadata: {},
};

/**
 * One series in a narrow band well away from zero, for the extent rule: a value
 * axis that anchors at zero drops the top of this curve into a flat line across
 * the top of the plot, and the rendered tick labels are the only place that
 * shows.
 */
export const narrowBandRun: RunDataResponse = {
  run_id: 'run-narrow-band',
  data_revision: '0',
  run_name: 'Narrow band run',
  unified_time: [0, 1, 2, 3],
  variables: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2, 3],
      values: [0.2, 0.5, 0.7, 0.9],
    },
  ],
  metadata: {},
};

export const syntheticRuns = [fourUnitRun, singleUnitRun, sixUnitRun];
