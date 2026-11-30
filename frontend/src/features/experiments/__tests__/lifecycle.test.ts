import { readFileSync } from 'node:fs';
import path from 'node:path';
import { expect, it } from 'vitest';
import { z } from 'zod';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { snapshotVocabulary } from '@/lib/validation/__tests__/openapi-snapshot';
import { ExperimentDetailSchema } from '@/lib/validation/experiments.schema';
import { transitionAvailable, transitionLabels } from '../lib/lifecycle';

const declared = z
  .record(z.string(), z.array(z.string()))
  .parse(
    JSON.parse(
      readFileSync(
        path.resolve(
          __dirname,
          '../../../../../docs/contracts/fixtures/golden/experiment-actions.json'
        ),
        'utf8'
      )
    )
  );
const statuses = z
  .array(ExperimentDetailSchema.shape.status)
  .parse(snapshotVocabulary({ schema: 'ExperimentDetail', property: 'status' }));

it('offers the same lifecycle actions as the backend declaration', () => {
  expect(Object.keys(transitionLabels).sort()).toEqual(Object.keys(declared).sort());
  const offered = Object.fromEntries(
    Object.keys(declared).map((action) => [
      action,
      statuses
        .filter((status) =>
          transitionAvailable(
            experimentFixture({ status }),
            action as keyof typeof transitionLabels
          )
        )
        .sort(),
    ])
  );
  expect(offered).toEqual(declared);
});
