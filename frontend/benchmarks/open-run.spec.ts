import { createHash, randomUUID } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect } from '@playwright/test';
import { test } from '../e2e/workspace-fixtures';
import type { components } from '../src/lib/api/generated/openapi';
import { type Arm, delay, observe, verifyData } from './open-run';
import { compare, type Sample } from './report';

type Schema = components['schemas'];

const arms = ['reference', 'self', 'server', 'render'] as const;
const samples: Sample[] = [];
let traceFrames: { name: string; ms: number }[] = [];
const seed = 920;
const fixture = '2e8f3c2152626bc2d84bf295bb9bd60a75c4f01a3c1676211a44ceff0bae6921';
let failure: { trial: string; status: string } | undefined;
let target: string;
let swapped: Schema['RunDataResponse'];

test.describe.configure({ mode: 'serial' });

test.beforeAll(async ({ workspace: { api, headers } }) => {
  const rows = [
    [0.7, 1, 2, 4, 5],
    [5, 4, 3, 1, 0.7],
    ...Array.from({ length: 10 }, (_, i) => [i + 3, i + 4, i + 5, i + 6, i + 7]),
  ];
  const files = rows.map(
    (row) =>
      'Time (h),Product Concentration (g/L)\n' +
      row.map((value, i) => i + ',' + value + '\n').join('')
  );
  expect(createHash('sha256').update(files.join('')).digest('hex')).toBe(fixture);
  const ids: string[] = [];
  for (const [i, csv] of files.entries()) {
    const name = 'pilot-' + String(i + 1).padStart(2, '0') + '.csv';
    const accepted = await api.post('/api/upload', {
      headers: { ...headers, 'Idempotency-Key': randomUUID() },
      multipart: { file: { name, mimeType: 'text/csv', buffer: Buffer.from(csv) } },
    });
    await expect(accepted).toBeOK();
    const job: Schema['IngestionAcceptedResponse'] = await accepted.json();
    ids.push(job.run_id);
  }
  expect(new Set(ids).size).toBe(12);
  await expect
    .poll(
      async () => {
        const response = await api.get('/api/runs', { headers });
        await expect(response).toBeOK();
        const { runs }: Schema['RunListResponse'] = await response.json();
        return runs.filter((run) => run.status === 'completed' && run.data_revision === '1').length;
      },
      { timeout: 60000 }
    )
    .toBe(12);
  target = ids[0];
  const data = async (id: string) => {
    const response = await api.get('/api/runs/' + id + '/data', {
      params: { series_representation: 'acquisition-v2', rev: '1', max_points: 1000 },
      headers,
    });
    await expect(response).toBeOK();
    return response.json() as Promise<Schema['RunDataResponse']>;
  };
  verifyData(await data(target), target, [0.7, 1, 2, 4, 5]);
  swapped = await data(ids[1]);
  verifyData(swapped, ids[1], [5, 4, 3, 1, 0.7]);
});

function trial(arm: Arm, round: number, repeat: number) {
  test([round, repeat, arm].join(' '), async ({ page }, info) => {
    page.setDefaultTimeout(6000);
    const trace = arm === 'warmup' ? await page.context().newCDPSession(page) : null;
    const events: { name: string; ts: number }[] = [];
    if (trace) {
      trace.on('Tracing.dataCollected', ({ value }) => {
        for (const e of value) {
          if (
            [
              'Paint',
              'DrawFrame',
              'drawing',
              'curve',
              'plot-frame',
              'pointer',
              'hover',
              'usable',
            ].includes(e.name)
          )
            events.push({ name: e.name, ts: Number(e.ts) });
        }
      });
      await trace.send('Tracing.start', {
        categories:
          'blink.user_timing,devtools.timeline,disabled-by-default-devtools.timeline.frame',
      });
    }
    const observation = await observe(page, arm, target, swapped);
    if (trace) {
      const done = new Promise<void>((resolve) =>
        trace.once('Tracing.tracingComplete', () => resolve())
      );
      await trace.send('Tracing.end');
      await done;
      const start = events.find((e) => e.name === 'drawing')?.ts;
      if (!start) throw new Error('Trace did not capture drawing');
      traceFrames = events
        .filter((e) => e.ts >= start)
        .map((e) => ({ name: e.name, ms: (e.ts - start) / 1000 }));
    }
    samples.push({ round, repeat, ...observation });
    if (arm === 'warmup' || arm === 'wrong') {
      await page.screenshot({ path: join(info.project.outputDir, arm + '.png') });
    }
  });
}

trial('warmup', 0, 0);
trial('wrong', 0, 0);
for (const round of [1, 2, 3]) {
  for (const repeat of [1, 2, 3]) {
    const key = (arm: Arm) =>
      createHash('sha256').update([seed, round, repeat, arm].join('/')).digest('hex');
    for (const arm of [...arms].sort((a, b) => key(a).localeCompare(key(b))))
      trial(arm, round, repeat);
  }
}

test.afterEach(async ({}, info) => {
  if (info.status && info.status !== 'passed') failure = { trial: info.title, status: info.status };
});

test.afterAll(async ({ browser }, info) => {
  const report = !failure && samples.length === 38 ? compare(samples) : null;
  const result = {
    workload: 'open-run-v2',
    fixture,
    seed,
    failure,
    delay,
    chromium: browser.version(),
    samples,
    report,
    traceFrames,
  };
  writeFileSync(join(info.project.outputDir, 'pilot.json'), JSON.stringify(result, null, 2));
});
