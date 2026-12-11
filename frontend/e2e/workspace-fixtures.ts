import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { promisify } from 'node:util';
import { type APIRequestContext, expect, request } from '@playwright/test';
import type { components } from '../src/lib/api/generated/openapi';
import { test as base } from './browser-errors';

type Schema = components['schemas'];
type Run = { id: string; name: string };
type Workspace = { api: APIRequestContext; headers: Record<string, string> };
type StudyEdit =
  | ['POST', 'runs', Schema['ExecutionBindingBatch']]
  | ['PUT', 'factors', Schema['FactorBatch']]
  | ['PUT', 'conditions', Schema['ConditionBatch']]
  | ['PUT', 'responses', Schema['ResponseBatch']];

const slug = 'browser-journey';
const runFixture = promisify(execFile);
const csvFixtures = resolve('../backend/tests/fixtures/scientific_regression');

export const test = base.extend<
  object,
  {
    workspace: Workspace;
    runs: { comparison: [Run, Run]; assay: Run };
    study: { id: string; name: string };
  }
>({
  workspace: [
    async ({}, use, workerInfo) => {
      const { baseURL } = workerInfo.project.use;
      const password = process.env.BROWSER_JOURNEY_PASSWORD;
      if (!baseURL || !password) throw new Error('Run with make ci-browser-journey');

      const api = await request.newContext({ baseURL });
      const login = await api.post('/api/auth/login', {
        data: { email: `${slug}@example.test`, password },
      });
      await expect(login).toBeOK();
      const principal: Schema['Principal'] = await login.json();
      const workspace = principal.workspaces.find((entry) => entry.slug === slug);
      if (!workspace) throw new Error(`Missing workspace ${slug}`);
      await use({ api, headers: { 'X-Workspace-ID': workspace.id } });
      await api.dispose();
    },
    { scope: 'worker' },
  ],

  storageState: async ({ workspace }, use) => {
    await use(await workspace.api.storageState());
  },

  runs: [
    async ({}, use) => {
      const files = ['aligned-clock.csv', 'edge.csv', 'aligned.csv'];
      const { stdout } = await runFixture(
        'uv',
        [
          'run',
          'python',
          '-m',
          'tests.browser_journey',
          'upload',
          slug,
          ...files.map((file) => resolve(csvFixtures, file)),
        ],
        { cwd: resolve('../backend'), timeout: 30_000 }
      );
      const [first, second, assay]: [Run, Run, Run] = JSON.parse(stdout);
      await use({ comparison: [first, second], assay });
    },
    { scope: 'worker' },
  ],

  study: [
    async ({ workspace: { api, headers }, runs }, use) => {
      const name = `Temperature study ${randomUUID().slice(0, 8)}`;
      const created = await api.post('/api/experiments', {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { name, experiment_type: 'optimization' },
      });
      await expect(created).toBeOK();
      const { result }: Schema['CommandReceiptRead'] = await created.json();
      const path = `/api/experiments/${result.id}`;

      async function edit(...[method, suffix, data]: StudyEdit) {
        const current = await api.get(path, { headers });
        await expect(current).toBeOK();
        const revision = current.headers().etag;
        if (!revision) throw new Error('Experiment read did not return an ETag');
        const changed = await api.fetch(`${path}/${suffix}`, {
          method,
          headers: { ...headers, 'Idempotency-Key': randomUUID(), 'If-Match': revision },
          data,
        });
        await expect(changed).toBeOK();
      }

      await edit('POST', 'runs', {
        bindings: runs.comparison.map(({ id }, index) => ({
          run_id: id,
          unit: {
            position: index + 1,
            sample_role: 'treatment',
            design_role: 'factorial',
            replicate_kind: 'independent',
          },
        })),
      });
      await edit('PUT', 'factors', {
        factors: [{ name: 'Feed setting', position: 1, kind: 'numeric', dimensionless: true }],
      });

      const [factors, design, temperature] = await Promise.all([
        api.get(`${path}/factors`, { headers }),
        api.get(`${path}/design-units`, { headers }),
        api.get('/api/metrics/temperature', { headers }),
      ]);
      for (const response of [factors, design, temperature]) await expect(response).toBeOK();
      const {
        factors: [factor],
      }: Schema['FactorListResponse'] = await factors.json();
      const { units }: Schema['UnitListResponse'] = await design.json();
      const metric: Schema['MetricResponse'] = await temperature.json();

      await edit('PUT', 'conditions', {
        assignments: units.map((unit) => ({
          unit_id: unit.id,
          factor_id: factor.id,
          kind: 'planned',
          value_numeric: String(unit.position * 2),
        })),
      });
      await edit('PUT', 'responses', {
        responses: [
          {
            label: 'Peak temperature',
            position: 1,
            is_primary: true,
            spec: {
              input: { metric_id: metric.id, source_kind: 'measurements' },
              calculation: { method: 'max:v1' },
              output: { unit_id: metric.default_unit_id },
            },
          },
        ],
      });
      await use({ id: result.id, name });
    },
    { scope: 'worker' },
  ],
});
