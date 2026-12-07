import type { Quality } from '../common.schema';
import type { ObservationOrigin, SeriesDescriptor } from '../series.schema';

const FIXTURE_RUN_ID = '123e4567-e89b-42d3-a456-426614174000';
export const FIXTURE_ACQUISITION_ID = '123e4567-e89b-42d3-a456-426614174001';
const FIXTURE_SOURCE_ID = '123e4567-e89b-42d3-a456-426614174002';
const FIXTURE_METRIC_ID = '123e4567-e89b-42d3-a456-426614174003';
export const FIXTURE_SERIES_ID = `acquisition-v1:${'1'.repeat(64)}`;

export function fixtureOrigin(rowIndex = 0): ObservationOrigin {
  return {
    kind: 'source_cell',
    data_source_id: FIXTURE_SOURCE_ID,
    row_index: rowIndex,
    column_name: 'value',
  };
}

export interface FixtureReading {
  time_hours: number;
  value: number;
  ts_utc?: string | null;
  quality?: Quality;
  observation_origin?: ObservationOrigin;
}

/** The columns of a comparison series holding `readings`, in order. */
export function fixtureSeriesColumns(readings: readonly FixtureReading[]) {
  return {
    observation_origins: readings.map((reading) => reading.observation_origin ?? fixtureOrigin()),
    times: readings.map((reading) => reading.time_hours),
    timestamps: readings.map((reading) => reading.ts_utc ?? null),
    values: readings.map((reading) => reading.value),
    qualities: readings.map((reading) => reading.quality ?? ('good' as const)),
  };
}

export function fixtureDescriptor(
  runId = FIXTURE_RUN_ID,
  overrides: Partial<SeriesDescriptor> = {}
): SeriesDescriptor {
  return {
    acquisition: {
      id: FIXTURE_ACQUISITION_ID,
      run_id: runId,
      source_kind: 'timeseries',
      identity_status: 'recorded',
      native_origin: { schema_version: 1, kind: 'absolute_utc' },
      instrument_label: null,
      channel_label: null,
      technical_replicate_label: null,
    },
    metric_id: FIXTURE_METRIC_ID,
    metric_version: 1,
    unit_symbol: null,
    method: null,
    basis: null,
    catalog_fingerprint: 'a'.repeat(64),
    view: {
      frame: 'run_relative',
      run_origin_ts_utc: '2026-01-01T00:00:00Z',
      run_origin_kind: 'derived',
      anchor_event_id: null,
      anchor_event_type: null,
      anchor_ts_utc: null,
    },
    ...overrides,
    unit_id:
      overrides.unit_id ??
      (overrides.unit_symbol
        ? `00000000-0000-4000-8000-${Array.from(overrides.unit_symbol)
            .reduce((sum, char) => (sum * 31 + char.charCodeAt(0)) >>> 0, 0)
            .toString(16)
            .padStart(12, '0')}`
        : null),
  };
}

export const fixtureRunReadFields = {
  series_representation: 'acquisition-v1' as const,
  eligibility_exclusions: [],
  downsample_method: null,
  assay_projection_count: 0,
  assay_eligibility_exclusions: [],
  assay_quality_exclusions: [],
};

export const fixtureAssayReadFields = {
  aliquot: null,
  injection: null,
  repeat_ordinal: null,
  data_source_id: null,
  measurement_type_version: null,
  unit_id: null,
  canonical_unit_id: null,
  canonical_unit_symbol: null,
  measurement_id: null,
  censoring: null,
  value_text: null,
  value_json: null,
  method: null,
  preparation: null,
  dilution_factor: null,
  validation_flags: null,
  metadata: null,
};

export const fixtureRunSummaryFields = {
  timezone: null,
  origin_ts_utc: null,
  origin_kind: null,
  run_start_ts_utc: null,
  run_end_ts_utc: null,
  experiment_id: null,
  program: null,
  site: null,
  scale_l: null,
  organism: null,
  product: null,
  model_key: null,
  operation_mode: null,
  anomaly_profile: null,
  campaign: null,
  seed: null,
  tags: null,
  duration_hours: null,
};
