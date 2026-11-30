import { readFileSync } from 'node:fs';
import path from 'node:path';
import { expect, it } from 'vitest';
import { SessionCapabilitiesSchema } from '../validation/capabilities.schema';

it('parses the backend-pinned scientist session with every capability disabled', () => {
  const fixture = JSON.parse(
    readFileSync(
      path.resolve(__dirname, '../../../../docs/contracts/fixtures/capabilities-v1.json'),
      'utf8'
    )
  );
  const parsed = SessionCapabilitiesSchema.parse(fixture);
  expect(parsed.delegated).toBeNull();
  expect(parsed.capabilities.planning.operations).toEqual([
    'experiments.export',
    'experiments.read',
  ]);
  expect(Object.values(parsed.capabilities).map((state) => state.enabled)).toEqual([
    false,
    false,
    false,
    false,
    false,
  ]);
});
