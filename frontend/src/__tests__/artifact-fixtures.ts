import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import type { RenderOptions } from '@/lib/render/artifact-rendering';
import {
  RENDERER_PROFILE,
  type SeriesPayload,
  SeriesPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runListItemFixture,
} from './fixtures/run';

const FIXTURES = path.resolve(__dirname, '../../../docs/contracts/fixtures/artifact-payloads');

export const artifactRenderOptions: RenderOptions = {
  width: 1024,
  height: 320,
  theme: UNSTYLED_CHART_THEME,
  locale: 'en-US',
  timeZone: 'UTC',
  profile: RENDERER_PROFILE,
};

export const SUPPORTED_FIXTURES = [
  'timeseries-v1',
  'timeseries-v1-conditions',
  'timeseries-missing-series',
  'response-table-v1',
  'kpi-v1',
  'kpi-v1-before-all-blocks',
  'kpi-v1-before-run-labels',
  'markdown-v1',
  'treatment-comparison-v1',
] as const;

export const REFUSED_FIXTURES = [
  'timeseries-unequal-lengths',
  'timeseries-unordered-times',
  'timeseries-miscounted-points',
  'timeseries-unsupported-schema',
  'markdown-raw-html',
  'markdown-remote-asset',
  'markdown-callback-attribute',
] as const;

const TIMESERIES_VARIANTS: Partial<Record<string, (payload: SeriesPayload) => unknown>> = {
  'timeseries-unequal-lengths': (payload) => {
    payload.series[0].values = [1, 3];
    return payload;
  },
  'timeseries-unordered-times': (payload) => {
    payload.series[0].times = [2, 1, 0];
    return payload;
  },
  'timeseries-miscounted-points': (payload) => {
    payload.series[0].excluded_point_count = 1;
    return payload;
  },
  'timeseries-unsupported-schema': (payload) => ({ ...payload, schema_version: 2 }),
};

export function artifactFixture(name: string): unknown {
  const variant = TIMESERIES_VARIANTS[name];
  const source = variant ? 'timeseries-v1' : name;
  const document: unknown = JSON.parse(readFileSync(path.join(FIXTURES, `${source}.json`), 'utf8'));
  return variant ? variant(SeriesPayloadSchema.parse(document)) : document;
}

/** The timeseries fixture with one reading flagged: a table states a quality only when it
 *  is not good, so a view asserting on that badge needs a payload that carries one. */
export function flaggedSeriesFixture(): Record<string, unknown> {
  const document = artifactFixture('timeseries-v1') as {
    series: { qualities: string[] }[];
  };
  document.series[0].qualities = ['good', 'suspect', 'good'];
  return document as unknown as Record<string, unknown>;
}

/** Return stored fixtures and generated cases so the validation inventory cannot skip either. */
export function artifactFixtureNames(): string[] {
  return [
    ...readdirSync(FIXTURES)
      .filter((name) => name.endsWith('.json'))
      .map((name) => name.replace(/\.json$/, '')),
    ...Object.keys(TIMESERIES_VARIANTS),
  ].sort();
}

export function comparisonFromSeriesFixture(payload: SeriesPayload): RunComparisonResponse {
  return comparisonResponseFixture({
    request: comparisonRequestFixture({
      run_ids: payload.series.map((series) => series.run_id),
      max_points_per_series: 250,
    }),
    runs: payload.series.map((series) =>
      runListItemFixture({ id: series.run_id, name: series.run_id })
    ),
    series: payload.series.map((series) => ({
      run_id: series.run_id,
      series_id: series.series_id,
      acquisition_id: series.descriptor.acquisition.id,
      descriptor: series.descriptor,
      variable_name: series.variable_name,
      variable_display_name: series.variable_display_name,
      unit: series.unit,
      observation_origins: [],
      times: [],
      source_time_hours: [],
      timestamps: [],
      values: [],
      qualities: [],
      median_interval_hours: series.median_interval_hours,
      gap_after: [],
      original_point_count: 0,
      summary: null,
      downsampled: false,
      frame: series.frame,
      anchor_event_type: series.anchor_event_type,
    })),
  });
}
