import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { promisify } from 'node:util';
import { expect } from '@playwright/test';
import type { components } from '../src/lib/api/generated/openapi';
import {
  test as base,
  createStudy,
  type Run,
  uploadRuns,
  type Workspace,
} from './workspace-fixtures';

type Schema = components['schemas'];

const run = promisify(execFile);
const METRIC = 'product_concentration';

// Peaks of 3 and 3.2 at feed 2 and of 4 and 4.2 at feed 4 give a between-setting sum of squares
// of 1 on 1 df and a residual mean square of 0.04 / 2, so F(1, 2) = 50 and p = 0.0194.
const REPLICATES = [
  { feedSetting: '2', peak: 3 },
  { feedSetting: '2', peak: 3.2 },
  { feedSetting: '4', peak: 4 },
  { feedSetting: '4', peak: 4.2 },
] as const;

/** Wait until the run's newest ingestion job completes, with `jobs` recorded in all. */
export async function expectIngested({ api, headers }: Workspace, { id }: Run, jobs = 1) {
  await expect
    .poll(
      async () => {
        const response = await api.get(`/api/runs/${id}/ingestions`, { headers });
        await expect(response).toBeOK();
        const history: Schema['RunIngestionHistoryResponse'] = await response.json();
        return { jobs: history.jobs.length, newest: history.jobs[0]?.status };
      },
      { timeout: 20_000 }
    )
    .toEqual({ jobs, newest: 'completed' });
}

async function operatorCommand(module: string, ...args: string[]) {
  const { stdout } = await run('uv', ['run', 'python', '-m', module, ...args], {
    cwd: resolve('../backend'),
    timeout: 30_000,
    maxBuffer: 32 * 1024 * 1024,
  });
  return JSON.parse(stdout);
}

/**
 * Activate a plan, without which no response is computed. It approves only the metric measured
 * here because `experiments.spec.ts` expects the temperature study to stay withheld.
 */
async function approveMetric({ api, headers }: Workspace, directory: string) {
  const response = await api.get(`/api/metrics/${METRIC}`, { headers });
  await expect(response).toBeOK();
  const metric: Schema['MetricResponse'] = await response.json();
  const { catalogue_digest }: { catalogue_digest: string } =
    await operatorCommand('app.db.pilot_catalogue');
  const plan = join(directory, 'plan.json');
  await writeFile(
    plan,
    JSON.stringify({
      schema_version: 2,
      expected_catalogue_digest: catalogue_digest,
      reviewer: 'Browser journey',
      reviewed_at: '2026-01-01T00:00:00Z',
      metrics: [
        {
          metric_id: metric.id,
          canonical_unit_id: metric.default_unit_id,
          absent_unit: 'withhold',
          source_unit_ids: [metric.default_unit_id],
          conversions: [
            { source_unit_id: metric.default_unit_id, input_value: '1', expected_value: '1' },
          ],
          rationale: 'Synthetic browser journey data',
        },
      ],
    })
  );
  await operatorCommand(
    'app.db.pilot_catalogue',
    '--plan',
    plan,
    '--activate',
    '--actor',
    'browser-journey'
  );
}

/** Give the workspace retained storage, without which the worker refuses every response job. */
export async function allowRetainedStorage(workspaceId: string, directory: string) {
  const command = ['app.db.retained_storage', '--workspace', workspaceId] as const;
  const output = join(directory, 'storage');
  const measured: { capacity_configured: boolean; budget_configured: boolean } =
    await operatorCommand(...command, '--output', output);
  if (measured.capacity_configured && measured.budget_configured) return;
  const template: object = JSON.parse(await readFile(join(output, 'plan-template.json'), 'utf8'));
  // The digest covers compact JSON with sorted keys; the template's keys are already sorted.
  const document = JSON.stringify({
    ...template,
    minimum_free_bytes: 0,
    retained_limit_bytes: 1024 ** 3,
    rationale: 'Synthetic browser journey data',
  });
  const plan = join(directory, 'storage-plan.json');
  await writeFile(plan, document);
  await operatorCommand(
    ...command,
    '--apply',
    plan,
    '--expected-digest',
    createHash('sha256').update(document).digest('hex'),
    '--actor',
    'browser-journey',
    '--reason',
    'Browser journey setup'
  );
}

export const test = base.extend<object, { replicatedStudy: { id: string; name: string } }>({
  // `workspace-workflows.spec.ts` expects the default workspace to hold no artifact or report.
  workspaceSlug: ['browser-journey-other', { scope: 'worker' }],

  replicatedStudy: [
    async ({ workspace, workspaceSlug }, use) => {
      const directory = await mkdtemp(join(tmpdir(), 'fermplot-replicates-'));
      try {
        await Promise.all([
          approveMetric(workspace, directory),
          allowRetainedStorage(workspace.headers['X-Workspace-ID'], directory),
        ]);
        const files = REPLICATES.map((_, index) => join(directory, `${index}.csv`));
        await Promise.all(
          REPLICATES.map(({ peak }, index) =>
            writeFile(files[index], `Time (h),Product Concentration (g/L)\n0,1\n1,${peak}\n2,2\n`)
          )
        );
        const runs = await uploadRuns(workspaceSlug, ...files);
        await Promise.all(runs.map((uploaded) => expectIngested(workspace, uploaded)));
        await use(
          await createStudy(
            workspace,
            { label: 'Peak product', metric: METRIC },
            runs.map(({ id }, index) => ({ id, feedSetting: REPLICATES[index].feedSetting }))
          )
        );
      } finally {
        await rm(directory, { recursive: true });
      }
    },
    { scope: 'worker' },
  ],
});
