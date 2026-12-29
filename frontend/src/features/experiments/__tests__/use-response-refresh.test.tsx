import { act, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply } from '@/__tests__/fetch-stub';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { FAST_POLL_MS } from '@/hooks/use-active-poll-interval';
import type { PreparedCell, StudyEffectsRead } from '@/lib/api/endpoints/study-results';
import { cell, ids, recomputeReceipt, run, study } from './study-results-fixtures';
import { MATRIX, openStudyResults, serveStudyResults } from './study-results-harness';

const EFFECTS = '/api/experiments/{experiment_id}/effects';
const REFRESH = '/api/experiments/{experiment_id}/responses/refresh';

const [fitted, second, third, withheld] = effectsPayload.responses;
const { response_id, label } = fitted;
const before: StudyEffectsRead = {
  ...effectsPayload,
  responses: [{ ...withheld, response_id, label }, second, third, withheld],
};

let api: ApiFetchStub;
let status: NonNullable<PreparedCell['refresh']>['status'];

const poll = () => act(() => vi.advanceTimersByTimeAsync(FAST_POLL_MS));
const terms = () => screen.findByRole('region', { name: `Terms for ${label}` });
const withheldFit = () => screen.queryByRole('heading', { name: 'Fit withheld' });

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  status = 'needed';
  api = serveStudyResults();
  api.on('get', MATRIX, () =>
    study({
      rows: [
        run({
          cells: [
            cell({
              analysis_run_id: status === 'current' ? ids.analysisRun : null,
              refresh: { dependency_digest: 'd'.repeat(64), status, job_id: null },
            }),
          ],
        }),
      ],
    })
  );
  api.on('post', REFRESH, () => {
    status = 'queued';
    return { ...recomputeReceipt(), operation: 'experiment.responses.refresh' as const };
  });
});

afterEach(() => vi.useRealTimers());

it('replaces a withheld fit in the open Effects tab when the refresh jobs finish', async () => {
  api.on('get', EFFECTS, () => (status === 'current' ? effectsPayload : before));
  await openStudyResults('Effects');
  await screen.findByRole('region', { name: `Effects of ${label}` });
  await poll();
  expect(api.requestsTo('post', REFRESH)).toHaveLength(1);
  expect(withheldFit()).toBeVisible();

  status = 'current';
  await poll();

  expect(await terms()).toBeVisible();
  expect(withheldFit()).not.toBeInTheDocument();
});

it('discards a first Effects read that answers after the refresh jobs finish', async () => {
  const first = deferredReply<StudyEffectsRead>();
  api.on('get', EFFECTS, () => first.promise);
  await openStudyResults('Effects');
  await waitFor(() => expect(api.requestsTo('get', EFFECTS)).toHaveLength(1));
  await poll();

  api.on('get', EFFECTS, effectsPayload);
  status = 'current';
  await poll();
  await act(async () => first.resolve(before));

  expect(await terms()).toBeVisible();
  expect(api.requestsTo('get', EFFECTS)).toHaveLength(2);
  expect(withheldFit()).not.toBeInTheDocument();
});

it('keeps the selected response while Effects reloads', async () => {
  api.on('get', EFFECTS, effectsPayload);
  const { user } = await openStudyResults('Effects');
  await user.click(await screen.findByRole('radio', { name: withheld.label }));
  await poll();
  const reads = api.requestsTo('get', EFFECTS).length;
  const reload = deferredReply<StudyEffectsRead>();
  api.on('get', EFFECTS, () => reload.promise);

  status = 'current';
  await poll();
  await waitFor(() => expect(api.requestsTo('get', EFFECTS)).toHaveLength(reads + 1));
  await act(async () => reload.resolve(effectsPayload));

  const selected = await screen.findByRole('region', { name: `Effects of ${withheld.label}` });
  expect(within(selected).getByRole('heading', { name: 'Fit withheld' })).toBeVisible();
});
