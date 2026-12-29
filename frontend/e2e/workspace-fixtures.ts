import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { type APIRequestContext, expect, request } from '@playwright/test';
import type { components } from '../src/lib/api/generated/openapi';
import { test as base } from './browser-errors';

type Schema = components['schemas'];
export type Run = { id: string; name: string };
export type Workspace = { api: APIRequestContext; headers: Record<string, string> };
type StudyEdit =
  | ['POST', 'runs', Schema['ExecutionBindingBatch']]
  | ['PUT', 'factors', Schema['FactorBatch']]
  | ['PUT', 'conditions', Schema['ConditionBatch']]
  | ['PUT', 'responses', Schema['ResponseBatch']];

export const csvFixtures = resolve('../backend/tests/fixtures/scientific_regression');

const sessions = new Map<string, Promise<Workspace>>();

async function signIn(slug: string): Promise<Workspace> {
  const baseURL = process.env.BROWSER_FRONTEND_ORIGIN;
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
  return { api, headers: { 'X-Workspace-ID': workspace.id } };
}

/** Sign in once per worker process, because the API allows ten sign-ins a minute. */
function workspaceSession(slug: string): Promise<Workspace> {
  const session = sessions.get(slug) ?? signIn(slug);
  sessions.set(slug, session);
  return session;
}

/** Upload each CSV as a new run, or one small optical density run when no file is named. */
export async function uploadRuns(slug: string, ...filenames: string[]): Promise<Run[]> {
  const { api, headers } = await workspaceSession(slug);
  const sources = filenames.length
    ? await Promise.all(filenames.map((filename) => readFile(filename)))
    : [Buffer.from('Time (h),OD 600\n0,0.1\n1,0.2\n')];
  const runs: Run[] = [];
  for (const buffer of sources) {
    const name = `browser-run-${randomUUID()}`;
    const uploaded = await api.post('/api/upload', {
      headers: { ...headers, 'Idempotency-Key': randomUUID() },
      multipart: { file: { name: `${name}.csv`, mimeType: 'text/csv', buffer } },
    });
    expect(uploaded.status()).toBe(202);
    const { run_id }: { run_id: string } = await uploaded.json();
    runs.push({ id: run_id, name });
  }
  return runs;
}

export async function createStudy(
  { api, headers }: Workspace,
  response: { label: string; metric: string },
  runs: readonly { id: string; feedSetting: string }[]
) {
  const name = `${response.label} study ${randomUUID().slice(0, 8)}`;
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
    bindings: runs.map(({ id }, index) => ({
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

  const [factors, design, measured] = await Promise.all([
    api.get(`${path}/factors`, { headers }),
    api.get(`${path}/design-units`, { headers }),
    api.get(`/api/metrics/${response.metric}`, { headers }),
  ]);
  for (const read of [factors, design, measured]) await expect(read).toBeOK();
  const {
    factors: [factor],
  }: Schema['FactorListResponse'] = await factors.json();
  const { units }: Schema['UnitListResponse'] = await design.json();
  const metric: Schema['MetricResponse'] = await measured.json();

  await edit('PUT', 'conditions', {
    assignments: units.map((unit) => ({
      unit_id: unit.id,
      factor_id: factor.id,
      kind: 'planned',
      value_numeric: runs[unit.position - 1].feedSetting,
    })),
  });
  await edit('PUT', 'responses', {
    responses: [
      {
        label: response.label,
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
  return { id: result.id, name };
}

export const test = base.extend<
  object,
  {
    workspaceSlug: string;
    workspace: Workspace;
    runs: { comparison: [Run, Run]; assay: Run };
    study: { id: string; name: string };
  }
>({
  workspaceSlug: ['browser-journey', { scope: 'worker', option: true }],

  workspace: [
    async ({ workspaceSlug }, use) => {
      await use(await workspaceSession(workspaceSlug));
    },
    { scope: 'worker' },
  ],

  storageState: async ({ workspace }, use) => {
    await use(await workspace.api.storageState());
  },

  runs: [
    async ({ workspaceSlug }, use) => {
      const files = ['aligned-clock.csv', 'edge.csv', 'aligned.csv'];
      const [first, second, assay] = await uploadRuns(
        workspaceSlug,
        ...files.map((file) => resolve(csvFixtures, file))
      );
      await use({ comparison: [first, second], assay });
    },
    { scope: 'worker' },
  ],

  study: [
    async ({ workspace, runs }, use) => {
      await use(
        await createStudy(
          workspace,
          { label: 'Peak temperature', metric: 'temperature' },
          runs.comparison.map(({ id }, index) => ({ id, feedSetting: String(index * 2 + 2) }))
        )
      );
    },
    { scope: 'worker' },
  ],
});
