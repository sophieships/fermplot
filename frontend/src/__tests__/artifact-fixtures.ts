import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { SeriesPayloadSchema, type SeriesPayload } from '@/lib/validation/artifacts.schema';

const FIXTURES = path.resolve(__dirname, '../../../docs/contracts/fixtures/artifact-payloads');

export const SUPPORTED_FIXTURES = [
  'timeseries-v1',
  'timeseries-missing-series',
  'response-table-v1',
  'kpi-v1',
  'markdown-v1',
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

/** Return stored fixtures and generated cases so the validation inventory cannot skip either. */
export function artifactFixtureNames(): string[] {
  return [
    ...readdirSync(FIXTURES)
      .filter((name) => name.endsWith('.json'))
      .map((name) => name.replace(/\.json$/, '')),
    ...Object.keys(TIMESERIES_VARIANTS),
  ].sort();
}
