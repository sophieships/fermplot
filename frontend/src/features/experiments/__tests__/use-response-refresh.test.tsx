import { act, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { FAST_POLL_MS } from '@/hooks/use-active-poll-interval';
import type { PreparedCell } from '@/lib/api/endpoints/study-results';
import { cell, ids, recomputeReceipt, run, study } from './study-results-fixtures';
import { MATRIX, openStudyResults, serveStudyResults } from './study-results-harness';

const EFFECTS = '/api/experiments/{experiment_id}/effects';
const REFRESH = '/api/experiments/{experiment_id}/responses/refresh';

afterEach(() => vi.useRealTimers());

it('replaces a withheld fit in the open Effects tab when the refresh jobs finish', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  type RefreshStatus = NonNullable<PreparedCell['refresh']>['status'];
  let status: RefreshStatus = 'needed';
  const matrix = () =>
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
    });
  const [fitted, , , withheld] = structuredClone(effectsPayload).responses;
  const { response_id, label } = fitted;
  const api = serveStudyResults();
  api.on('get', MATRIX, matrix);
  api.on('get', EFFECTS, () => ({
    ...effectsPayload,
    responses: [status === 'current' ? fitted : { ...withheld, response_id, label }],
  }));
  api.on('post', REFRESH, () => {
    status = 'queued';
    return { ...recomputeReceipt(), operation: 'experiment.responses.refresh' as const };
  });

  await openStudyResults('Effects');
  const effects = await screen.findByRole('region', { name: `Effects of ${label}` });
  expect(within(effects).getByRole('heading', { name: 'Fit withheld' })).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(FAST_POLL_MS));
  expect(api.requestsTo('post', REFRESH)).toHaveLength(1);
  expect(within(effects).getByRole('heading', { name: 'Fit withheld' })).toBeVisible();

  status = 'current';
  await act(() => vi.advanceTimersByTimeAsync(FAST_POLL_MS));

  expect(await screen.findByRole('region', { name: `Terms for ${label}` })).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Fit withheld' })).not.toBeInTheDocument();
});
