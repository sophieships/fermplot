import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';

/**
 * The fixtures `backend/tests/test_artifact_payload_fixtures.py` validates against Pydantic.
 * They live once in the repository and the backend regenerates them, so the suite reads
 * them where they are written rather than keeping a copy that can drift.
 */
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

export function artifactFixture(name: string): unknown {
  return JSON.parse(readFileSync(path.join(FIXTURES, `${name}.json`), 'utf8'));
}

/** Every fixture on disk, so one the backend adds or renames is never silently skipped. */
export function artifactFixtureNames(): string[] {
  return readdirSync(FIXTURES)
    .filter((name) => name.endsWith('.json'))
    .map((name) => name.replace(/\.json$/, ''))
    .sort();
}
