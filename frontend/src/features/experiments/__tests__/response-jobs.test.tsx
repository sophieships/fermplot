import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/__tests__/test-utils';
import { FAST_POLL_MS, SLOW_POLL_AFTER_MS, SLOW_POLL_MS } from '@/hooks/use-active-poll-interval';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import {
  experimentResponsesAPI,
  type ResponseJobPage,
} from '@/lib/api/endpoints/experiment-responses';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { APIError } from '@/lib/api/errors';
import { StudyResults } from '../components/study-results';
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

vi.mock(
  '@/lib/api/endpoints/study-results',
  () =>
    ({
      studyResultsAPI: { matrix: vi.fn(), summary: vi.fn(), exportMatrix: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/study-results')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: {
        list: vi.fn(),
        jobs: vi.fn(),
        job: vi.fn(),
        cancelJob: vi.fn(),
        recompute: vi.fn(),
        refresh: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({
      experimentActionsAPI: { references: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { factors: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => true,
    retains: () => true,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
const signedInAs = { role: 'scientist' } as const;

const jobs = vi.mocked(experimentResponsesAPI.jobs);
const page = (rows: ResponseJobPage['jobs']): ResponseJobPage => ({
  jobs: rows,
  total: rows.length,
  limit: 50,
  offset: 0,
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(studyResultsAPI.matrix).mockResolvedValue(study());
  jobs.mockResolvedValue(page([job()]));
  vi.mocked(experimentResponsesAPI.job).mockResolvedValue(job());
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: { responses: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
});

afterEach(() => {
  vi.useRealTimers();
});

async function openJobs() {
  const user = userEvent.setup();
  await renderWithProviders(<StudyResults experiment={experiment} active />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Run A/ });
  await user.click(screen.getByRole('tab', { name: 'Jobs' }));
  await screen.findByRole('region', { name: 'Job list' });
  return user;
}

describe('Response job control', () => {
  it.each([
    ['waiting_for_input', 'Waiting for input'],
    ['constructor', 'Constructor'],
  ])('shows a neutral label for %s and offers no cancellation', async (state, label) => {
    jobs.mockResolvedValue(page([job({ state: state as ReturnType<typeof job>['state'] })]));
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
    vi.mocked(experimentResponsesAPI.cancelJob).mockResolvedValue(jobReceipt());
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
    await screen.findByText(/Cancellation requested/);
    const [jobId, key, etag] = vi.mocked(experimentResponsesAPI.cancelJob).mock.calls[0];
    expect(jobId).toBe(ids.job);
    expect(key).toMatch(/^ui-/);
    expect(etag).toBe(`"response_job:${ids.job}:9007199254740993"`);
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
      jobs.mockResolvedValue(page([job({ state: before })]));
      const user = await openJobs();
      vi.mocked(experimentResponsesAPI.cancelJob).mockResolvedValue(jobReceipt());
      vi.mocked(experimentResponsesAPI.job).mockResolvedValue(
        job({ state: after, finished_at: '2026-09-05T01:00:00Z' })
      );
      await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(screen.queryByText(/next checkpoint/)).toBeNull();
    }
  );

  it('asks for a reload when the job control revision moved under a cancel', async () => {
    const user = await openJobs();
    vi.mocked(experimentResponsesAPI.cancelJob).mockRejectedValue(
      new APIError(412, 'Precondition Failed')
    );
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));
    expect(await screen.findByText(/This job changed/)).toBeInTheDocument();
  });

  it('reports the server refusal without claiming anything was cancelled', async () => {
    const user = await openJobs();
    vi.mocked(experimentResponsesAPI.cancelJob).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })
    );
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
    jobs.mockResolvedValue(page([succeeded]));
    vi.mocked(experimentResponsesAPI.job).mockResolvedValue(succeeded);
    const user = await openJobs();
    expect(screen.queryByRole('button', { name: 'Cancel job for Run A' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Inspect job for Run A' }));
    const detail = await screen.findByLabelText('Job detail');
    expect(detail).toHaveTextContent(ids.analysisResult);
  });

  it('shows a failed job read and refetches it on Retry', async () => {
    vi.mocked(experimentResponsesAPI.job).mockRejectedValue(new Error('connection reset'));
    const user = await openJobs();
    await user.click(screen.getByRole('button', { name: 'Inspect job for Run A' }));
    expect(await screen.findByText('connection reset')).toBeVisible();
    vi.mocked(experimentResponsesAPI.job).mockResolvedValue(job());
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
    jobs.mockResolvedValue(page([refused]));
    vi.mocked(experimentResponsesAPI.job).mockResolvedValue(refused);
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
    await renderWithProviders(<StudyResults experiment={experiment} active />, {
      auth: signedInAs,
    });
    await screen.findByRole('row', { name: /Run A/ });
    await user.click(screen.getByRole('tab', { name: 'Jobs' }));
    await screen.findByRole('region', { name: 'Job list' });
    const first = jobs.mock.calls.length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(FAST_POLL_MS + 100);
    });
    expect(jobs.mock.calls.length).toBeGreaterThan(first);

    const beforeSlow = jobs.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_AFTER_MS);
    });
    const fastPolls = jobs.mock.calls.length - beforeSlow;
    const slowStart = jobs.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_MS + 100);
    });
    expect(jobs.mock.calls.length - slowStart).toBeLessThan(fastPolls);

    jobs.mockResolvedValue(
      page([job({ state: 'cancelled', finished_at: '2026-09-05T01:00:00Z' })])
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_MS + 100);
    });
    await waitFor(() =>
      expect(screen.getByRole('row', { name: /Run A/ })).toHaveTextContent('Canceled')
    );
    const terminal = jobs.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_POLL_MS * 4);
    });
    expect(jobs.mock.calls.length).toBe(terminal);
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
    vi.mocked(studyResultsAPI.matrix).mockResolvedValue(withRefresh('needed'));
    vi.mocked(experimentResponsesAPI.refresh).mockRejectedValue(new APIError(503, 'Unavailable'));
    const first = await renderWithProviders(<StudyResults experiment={experiment} active />, {
      auth: signedInAs,
    });
    await screen.findByRole('button', { name: 'Retry the saved refresh request' });
    first.unmount();

    vi.mocked(studyResultsAPI.matrix).mockResolvedValue(withRefresh('queued'));
    await renderWithProviders(<StudyResults experiment={experiment} active />, {
      auth: signedInAs,
    });
    await screen.findByText('Refreshing this selection…');

    expect(experimentResponsesAPI.refresh).toHaveBeenCalledTimes(1);
    expect(experimentResponsesAPI.recompute).not.toHaveBeenCalled();
  });
});

describe('a command after an unconfirmed recompute', () => {
  const recompute = vi.mocked(experimentResponsesAPI.recompute);
  const recomputeKeys = () => recompute.mock.calls.map((call) => call[2]);

  async function recomputeUnconfirmed() {
    const user = userEvent.setup();
    vi.mocked(studyResultsAPI.matrix).mockResolvedValue(
      study({ rows: [run(), run({ id: ids.secondRun, name: 'Run B' })] })
    );
    recompute.mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    await renderWithProviders(<StudyResults experiment={experiment} active />, {
      auth: signedInAs,
    });
    await screen.findByRole('row', { name: /Run B/ });
    await user.click(screen.getByRole('checkbox', { name: 'Select run Run A' }));
    await user.click(screen.getByRole('button', { name: 'Recompute 1 run' }));
    await screen.findByText(/could not be confirmed/);
    return user;
  }

  it('retries the same selection under its key and a changed one under a new key', async () => {
    const user = await recomputeUnconfirmed();
    recompute.mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    await user.click(screen.getByRole('button', { name: 'Retry the saved request' }));
    await waitFor(() => expect(recompute).toHaveBeenCalledTimes(2));
    await screen.findByRole('button', { name: 'Retry the saved request' });

    recompute.mockResolvedValue(recomputeReceipt());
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
    vi.mocked(experimentResponsesAPI.cancelJob).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })
    );
    await user.click(screen.getByRole('tab', { name: 'Jobs' }));
    await screen.findByRole('region', { name: 'Job list' });
    const jobReads = jobs.mock.calls.length;
    await user.click(screen.getByRole('button', { name: 'Cancel job for Run A' }));

    expect(await screen.findByText(/job list shows whether it was queued/)).toBeInTheDocument();
    expect(vi.mocked(experimentResponsesAPI.cancelJob).mock.calls[0][1]).not.toBe(
      recomputeKeys()[0]
    );
    await waitFor(() => expect(jobs.mock.calls.length).toBeGreaterThan(jobReads));
  });
});
