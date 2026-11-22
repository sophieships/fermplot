import { readFileSync } from 'node:fs';
import path from 'node:path';
import { expect, it } from 'vitest';
import { RunDataSourceListResponseSchema } from '../data-sources.schema';

const recorded: unknown = JSON.parse(
  readFileSync(
    path.resolve(__dirname, '../../../../../docs/contracts/fixtures/golden/run-data-sources.json'),
    'utf8'
  )
);

it('parses the run data sources the server answers without dropping or changing a field', () => {
  expect(RunDataSourceListResponseSchema.parse(recorded)).toEqual(recorded);
});
