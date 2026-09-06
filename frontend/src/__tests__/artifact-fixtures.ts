import { readFileSync } from 'node:fs';
import path from 'node:path';

/** The fixtures `backend/tests/test_artifact_payload_fixtures.py` validates against Pydantic. */
const FIXTURES = path.resolve(
  __dirname,
  '../../../docs/contracts/fixtures/artifact-payloads'
);

export const SUPPORTED_FIXTURES = [
  'timeseries-v1',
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
