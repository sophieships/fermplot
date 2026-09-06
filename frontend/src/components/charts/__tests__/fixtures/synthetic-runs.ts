import {
  fixtureRunReadFields,
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
// Golden run inputs for the chart tests, one per axis shape.
import type { RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';

function ramp(count: number, start: number, step: number): RunDataVariable['values'] {
  return Array.from({ length: count }, (_, idx) => start + idx * step);
}

/** Hourly cadence with no gaps: the server's cadence fields for a synthetic fixture. */
function continuous(
  variable: Omit<RunDataVariable, 'median_interval_hours' | 'gap_after' | 'qualities'>
): RunDataVariable {
  return {
    ...variable,
    qualities: variable.times.map(() => 'good'),
    median_interval_hours: 1,
    gap_after: variable.times.map(() => false),
  };
}

function hours(count: number): number[] {
  return Array.from({ length: count }, (_, idx) => idx);
}

export const fourUnitRun: RunDataResponse = {
  ...fixtureRunReadFields,
  run_id: 'run-four-units',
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
  unified_time: [0, 1, 2, 3],
  variables: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: '%' }),
      observation_origins: [0, 1, 2, 3].map((_, index) => fixtureOrigin(index)),
      series_id: 'DO',
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: [0, 1, 2, 3],
      values: [98, 71, 42, 30],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'pH' }),
      observation_origins: [0, 1, 2, 3].map((_, index) => fixtureOrigin(index)),
      series_id: 'pH',
      variable_name: 'pH',
      variable_display_name: 'pH',
      unit: 'pH',
      times: [0, 1, 2, 3],
      values: [7.0, 6.9, null, 6.8],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'AU' }),
      observation_origins: [0, 1, 2, 3].map((_, index) => fixtureOrigin(index)),
      series_id: 'OD600',
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2, 3],
      values: [0.1, 0.4, 1.2, 3.1],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: '°C' }),
      observation_origins: [0, 1, 2, 3].map((_, index) => fixtureOrigin(index)),
      series_id: 'TEMP',
      variable_name: 'TEMP',
      variable_display_name: 'Temperature',
      unit: '°C',
      times: [0, 1, 2, 3],
      values: [37, 37.1, 37, 36.9],
    },
  ].map(continuous),
  quality_filter: ['good', 'suspect'],
  quality_exclusions: [],
  warnings: [],
};

/** One unit; the first series has more than 50 non-null points, the marker cutoff. */
export const singleUnitRun: RunDataResponse = {
  ...fixtureRunReadFields,
  run_id: 'run-single-unit',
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
  unified_time: hours(60),
  variables: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: '%' }),
      observation_origins: hours(60).map((_, index) => fixtureOrigin(index)),
      series_id: 'DO',
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: hours(60),
      values: ramp(60, 100, -1),
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: '%' }),
      observation_origins: [0, 1, 2, 3].map((_, index) => fixtureOrigin(index)),
      series_id: 'CO2',
      variable_name: 'CO2',
      variable_display_name: 'Off-gas CO2',
      unit: '%',
      times: [0, 1, 2, 3],
      values: [0.1, 0.5, 1.4, 2.0],
    },
  ].map(continuous),
  quality_filter: ['good', 'suspect'],
  quality_exclusions: [],
  warnings: [],
};

/** Six unit groups, one of them the no-unit key: the fifth and sixth fold into axis 4. */
export const sixUnitRun: RunDataResponse = {
  ...fixtureRunReadFields,
  run_id: 'run-six-units',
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
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: '%' }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'DO',
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: [0, 1, 2],
      values: [98, 71, 42],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'pH' }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'pH',
      variable_name: 'pH',
      variable_display_name: 'pH',
      unit: 'pH',
      times: [0, 1, 2],
      values: [7.0, 6.9, 6.8],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'AU' }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'OD600',
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2],
      values: [0.1, 0.4, 1.2],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: '°C' }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'TEMP',
      variable_name: 'TEMP',
      variable_display_name: 'Temperature',
      unit: '°C',
      times: [0, 1, 2],
      values: [37, 37.1, 37],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'g/L' }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'GLC',
      variable_name: 'GLC',
      variable_display_name: 'Glucose',
      unit: 'g/L',
      times: [0, 1, 2],
      values: [20, 12, 4],
    },
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: null }),
      observation_origins: [0, 1, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'AGITATION',
      variable_name: 'AGITATION',
      variable_display_name: 'Agitation',
      unit: null,
      times: [0, 1, 2],
      values: [200, 400, 600],
    },
  ].map(continuous),
  quality_filter: ['good', 'suspect'],
  quality_exclusions: [],
  warnings: [],
};

export const narrowBandRun: RunDataResponse = {
  ...fixtureRunReadFields,
  run_id: 'run-narrow-band',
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
  unified_time: [0, 1, 2, 3],
  variables: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'AU' }),
      observation_origins: [0, 1, 2, 3].map((_, index) => fixtureOrigin(index)),
      series_id: 'OD600',
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      times: [0, 1, 2, 3],
      values: [0.2, 0.5, 0.7, 0.9],
    },
  ].map(continuous),
  quality_filter: ['good', 'suspect'],
  quality_exclusions: [],
  warnings: [],
};

export const syntheticRuns = [fourUnitRun, singleUnitRun, sixUnitRun];
