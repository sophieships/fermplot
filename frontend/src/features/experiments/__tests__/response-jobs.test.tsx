import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { FAST_POLL_MS, SLOW_POLL_AFTER_MS, SLOW_POLL_MS } from '@/hooks/use-active-poll-interval';
import type { ResponseJobPage } from '@/lib/api/endpoints/experiment-responses';
import { StudyResults } from '../components/study-results';
import { command, connectionLost, renderStudy } from './api-fixtures';
import {
  cell,
  experiment,
  ids,
  job,
  jobReceipt,
  recomputeReceipt,
  run,
  study,
} from './study-results-fixtures';
import { MATRIX, openStudyResults, serveStudyResults } from './study-results-harness';

const JOBS = '/api/experiments/{experiment_id}/response-jobs';
const JOB = '/api/response-jobs/{job_id}';
const CANCEL = '/api/response-jobs/{job_id}/cancel';
const REFRESH = '/api/experiments/{experiment_id}/responses/refresh';
const RECOMPUTE = '/api/experiments/{experiment_id}/responses/recompute';
let api: ApiFetchStub;
const serveJobs = (...rows: ResponseJobPage['jobs']) => api.on('get', JOBS, page(rows));
const jobReads = () => api.requestsTo('get', JOBS).length;
const cancels = () => api.requestsTo('post', CANCEL).map(command);
const page = (rows: ResponseJobPage['jobs']): ResponseJobPage => ({
  jobs: rows,
  total: rows.length,
  limit: 50,
  offset: 0,
});

beforeEach(() => {
  api = serveStudyResults();
  serveJobs(job());
  api.on('get', JOB, job());
});

afterEach(() => {
  vi.useRealTimers();
});

async function openJobs() {
  const { user } = await openStudyResults('Jobs');
  await screen.findByRole('region', { name: 'Job list' });
  await screen.findByRole('row', { name: /Run A/ });
  return user;
}

describe('Response job control', () => {
  it.each([
    ['waiting_for_input', 'Waiting for input'],
    ['constructor', 'Constructor'],
  ])('shows a neutral label for %s and offers no cancellation', async (state, label) => {
    serveJobs(job({ state: state as ReturnType<typeof job>['state'] }));
    await openJobs();
    expect(await screen.findByText(label)).toBeVisible();
    expect(screen.queryByRole('button', { name: /Cancel job/ })).toBeNull();
  });

  it('names the run and response of each job and its durable state', async () => {
    await openJobs();
    const row = screen.getByRole('row', { name: /Run A/ });
    expect(row).toHaveTextContent('Peak titer');
    expect(row).toHaveTextContent('Running');
  });

  it('cancels at the job control ETag and never at the study revision', async () => {
    const user = await openJobs();
    api.on('post', CANCEL, jobReceipt());
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
    await screen.findByText(/Cancellation requested/);
    expect(cancels()).toEqual([
      expect.objectContaining({
        path: `/api/response-jobs/${ids.job}/cancel`,
        key: expect.stringMatching(/^ui-/),
        revision: `"response_job:${ids.job}:9007199254740993"`,
      }),
    ]);
  });

  it.each([
    ['queued', 'cancelled', 'Job canceled.'],
    ['running', 'succeeded', 'Nothing was canceled: the job already succeeded.'],
    [
      'running',
      'future_state' as ReturnType<typeof job>['state'],
      'Reload the jobs to confirm the cancellation status.',
    ],
  ] as const)(
    'reports a %s job that is %s after the cancel commits',
    async (before, after, message) => {
      serveJobs(job({ state: before }));
      const user = await openJobs();
      api.on('post', CANCEL, jobReceipt());
      api.on('get', JOB, job({ state: after, finished_at: '2026-09-05T01:00:00Z' }));
      await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(screen.queryByText(/next checkpoint/)).toBeNull();
    }
  );

  it('asks for a reload when the job control revision moved under a cancel', async () => {
    const user = await openJobs();
    api.on('post', CANCEL, refusal(412, 'Precondition Failed'));
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
    expect(await screen.findByText(/This job changed/)).toBeInTheDocument();
  });

  it('reports the server refusal without claiming anything was cancelled', async () => {
    const user = await openJobs();
    api.on('post', CANCEL, refusal(409, { code: 'command_busy' }));
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
    expect(await screen.findByText(/Another command is still running/)).toBeInTheDocument();
    expect(screen.queryByText(/Cancellation requested/)).toBeNull();
  });

  it('shows a succeeded job with its execution identifiers and no cancel action', async () => {
    const succeeded = job({
      state: 'succeeded',
      finished_at: '2026-09-05T01:00:00Z',
      result: { analysis_run_id: ids.analysisRun, analysis_result_id: ids.analysisResult },
    });
    serveJobs(succeeded);
    api.on('get', JOB, succeeded);
    const user = await openJobs();
    expect(screen.queryByRole('button', { name: 'Cancel job for Run A' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Inspect job for Run A' }));
    const detail = await screen.findByLabelText('Job detail');
    expect(detail).toHaveTextContent(ids.analysisResult);
  });

  it('shows a failed job read and refetches it on Retry', async () => {
    api.on('get', JOB, connectionLost);
    const user = await openJobs();
    await user.click(screen.getByRole('button', { name: 'Inspect job for Run A' }));
    expect(await screen.findByText('Network request failed')).toBeVisible();
    api.on('get', JOB, job());
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByLabelText('Job detail')).toBeVisible();
  });

  it('explains a storage refusal in plain words in the list and the detail', async () => {
    const refused = job({
      state: 'failed',
      failure_code: 'storage_refused',
      failure_detail: { refusal: 'retained_capacity_unconfigured' },
      finished_at: '2026-09-05T01:00:00Z',
    });
    serveJobs(refused);
    api.on('get', JOB, refused);
    const user = await openJobs();
    const message = /no storage allowance left for results\. Ask your administrator to raise it\./;
    expect(screen.getByRole('row', { name: /Run A/ })).toHaveTextContent(message);
    await user.click(screen.getByRole('button', { name: 'Inspect job for Run A' }));
    expect(await screen.findByLabelText('Job detail')).toHaveTextContent(message);
    expect(screen.queryByText('storage_refused')).toBeNull();
  });
});

describe('Response job polling', () => {
  it('polls an active job quickly, slows down and stops once every job is terminal', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderStudy(<StudyResults experiment={experiment} active />);
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    await screen.findByRole('region', { name: 'Job list' });
    const first = jobReads();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(FAST_POLL_MS + 100);
    });
    expect(jobReads()).toBeGreaterThan(first);

    const beforeSlow = jobReads();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_AFTER_MS);
    });
    const fastPolls = jobReads() - beforeSlow;
    const slowStart = jobReads();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_MS + 100);
    });
    expect(jobReads() - slowStart).toBeLessThan(fastPolls);

    serveJobs(job({ state: 'cancelled', finished_at: '2026-09-05T01:00:00Z' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_MS + 100);
    });
    await waitFor(() =>
      expect(screen.getByRole('row', { name: /Run A/ })).toHaveTextContent('Canceled')
    );
    const terminal = jobReads();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_MS * 4);
    });
    expect(jobReads()).toBe(terminal);
  });
});

describe('a remount after a refresh whose result was lost', () => {
  const withRefresh = (status: 'needed' | 'queued') =>
    study({
      rows: [
        run({
          cells: [
            cell({
              refresh: {
                dependency_digest: 'd'.repeat(64),
                status,
                job_id: status === 'queued' ? ids.job : null,
              },
            }),
          ],
        }),
      ],
    });

  it('queues nothing again once the matrix shows the first refresh queued', async () => {
    api.on('get', MATRIX, withRefresh('needed'));
    api.on('post', REFRESH, refusal(503, 'Unavailable'));
    const first = await openStudyResults();
    await screen.findByRole('button', { name: 'Retry the saved refresh request' });
    first.unmount();

    api.on('get', MATRIX, withRefresh('queued'));
    await openStudyResults();
    await screen.findByText('Refreshing this selection…');

    expect(api.requestsTo('post', REFRESH)).toHaveLength(1);
    expect(api.requestsTo('post', RECOMPUTE)).toHaveLength(0);
  });
});

describe('a command after an unconfirmed recompute', () => {
  const recomputeKeys = () => api.requestsTo('post', RECOMPUTE).map((sent) => command(sent).key);

  async function recomputeUnconfirmed() {
    api.on('get', MATRIX, study({ rows: [run(), run({ id: ids.secondRun, name: 'Run B' })] }));
    api.on('post', RECOMPUTE, refusal(503, 'Unavailable'));
    const { user } = await openStudyResults();
    await screen.findByRole('row', { name: /Run B/ });
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 run' }));
    await screen.findByText(/could not be confirmed/);
    return user;
  }

  it('retries the same selection under its key and a changed one under a new key', async () => {
    const user = await recomputeUnconfirmed();
    await user.click(screen.getByRole('button', { name: 'Retry the saved request' }));
    await waitFor(() => expect(recomputeKeys()).toHaveLength(2));
    await screen.findByRole('button', { name: 'Retry the saved request' });

    api.on('post', RECOMPUTE, recomputeReceipt());
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run B' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 2 runs' }));
    await screen.findByText(/Queued batch/);

    const [first, retry, changed] = recomputeKeys();
    expect(retry).toBe(first);
    expect(changed).not.toBe(first);
    expect(screen.getByText(/job list shows whether it was queued/)).toBeInTheDocument();
  });

  it('cancels under its own key and reads the job list for the earlier request', async () => {
    const user = await recomputeUnconfirmed();
    api.on('post', CANCEL, refusal(409, { code: 'command_busy' }));
    await user.click(screen.getByRole('tab', { name: 'Jobs' }));
    await screen.findByRole('region', { name: 'Job list' });
    const readsBefore = jobReads();
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));

    expect(await screen.findByText(/job list shows whether it was queued/)).toBeInTheDocument();
    expect(cancels()[0].key).not.toBe(recomputeKeys()[0]);
    await waitFor(() => expect(jobReads()).toBeGreaterThan(readsBefore));
  });
});
