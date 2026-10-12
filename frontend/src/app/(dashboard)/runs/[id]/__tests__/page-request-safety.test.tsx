import userEvent from '@testing-library/user-event';
import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { RunStatus } from '@/features/runs/types';
import { APIError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
import type { RunDetail, RunEventsResponse } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const state = vi.hoisted(() => ({
  runId: 'run-a',
  search: '',
  push: vi.fn(),
  replace: vi.fn(),
  get: vi.fn(),
  getEvents: vi.fn(),
  listAnalysisRuns: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: state.runId }),
  usePathname: () => `/runs/${state.runId}`,
  useRouter: () => ({ push: state.push, replace: state.replace }),
  // router.replace is mocked, so a test opens a tab by setting `state.search`, not by clicking.
  useSearchParams: () => new URLSearchParams(state.search),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: state.get,
    getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
      notModified: false as const,
      data: await state.get(id, config),
      etag: null,
    })),
    getEvents: state.getEvents,
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: { list: state.listAnalysisRuns },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

function renderPage(): RenderResult {
  const client = createTestQueryClient();
  return render(<RunDetailPage />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function run(id: string, name: string): RunDetail {
  return {
    id,
    name,
    status: RunStatus.COMPLETED,
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    created_at: '2026-07-17T00:00:00Z',
    updated_at: '2026-07-17T00:00:00Z',
    run_metadata: {},
  };
}

describe('RunDetailPage request ownership', () => {
  beforeEach(() => {
    vi.mocked(toast.error).mockClear();
    state.runId = 'run-a';
    state.search = '';
    state.get.mockReset();
    state.getEvents.mockReset();
    state.getEvents.mockResolvedValue({
      run_id: state.runId,
      events: [],
      total: 0,
    });
    state.push.mockReset();
    state.replace.mockReset();
    state.listAnalysisRuns.mockReset();
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
  });

  it('keeps the run readable and warns when chart events cannot be loaded', async () => {
    state.get.mockResolvedValue(run('run-a', 'Run A'));
    state.getEvents.mockRejectedValue(new Error('Events unavailable'));

    renderPage();

    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not load events: Events unavailable');
    const before = state.getEvents.mock.calls.length;
    await userEvent.setup().click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(state.getEvents.mock.calls.length).toBeGreaterThan(before));
    expect(screen.getByRole('tab', { name: /^Events$/ })).toBeInTheDocument();
  });

  it('aborts and ignores a prior run response after navigation', async () => {
    const first = deferred<RunDetail>();
    const second = deferred<RunDetail>();
    let firstSignal: AbortSignal | undefined;
    state.get.mockImplementation((runId: string, config?: { signal?: AbortSignal }) => {
      if (runId === 'run-a') {
        firstSignal = config?.signal;
        return first.promise;
      }
      return second.promise;
    });

    const view = renderPage();
    await waitFor(() => expect(state.get).toHaveBeenCalledWith('run-a', expect.anything()));

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);
    await waitFor(() => expect(state.get).toHaveBeenCalledWith('run-b', expect.anything()));
    expect(firstSignal?.aborted).toBe(true);

    second.resolve(run('run-b', 'Run B'));
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run B');

    first.resolve(run('run-a', 'Run A'));
    await waitFor(() => expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Run B'));
  });

  it('aborts and ignores prior event responses after navigation', async () => {
    state.search = 'tab=events';
    const first = deferred<RunEventsResponse>();
    const second = deferred<RunEventsResponse>();
    let firstSignal: AbortSignal | undefined;
    state.get.mockImplementation((runId: string) =>
      Promise.resolve(run(runId, runId === 'run-a' ? 'Run A' : 'Run B'))
    );
    state.getEvents.mockImplementation((runId: string, config?: { signal?: AbortSignal }) => {
      if (runId === 'run-a') {
        firstSignal = config?.signal;
        return first.promise;
      }
      return second.promise;
    });

    const view = renderPage();
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    await waitFor(() => expect(state.getEvents).toHaveBeenCalledWith('run-a', expect.anything()));

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);
    await waitFor(() => expect(firstSignal?.aborted).toBe(true));
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run B');
    await waitFor(() => expect(state.getEvents).toHaveBeenCalledWith('run-b', expect.anything()));

    second.resolve({
      run_id: 'run-b',
      events: [
        {
          id: 'event-b',
          event_type: 'sample',
          event_ts_utc: '2026-07-17T01:00:00Z',
          time_source: 'recorded',
          description: 'Run B event',
          created_at: '2026-07-17T01:00:00Z',
          created_by: 'tester',
        },
      ],
      total: 1,
    });
    expect(await screen.findByText('Run B event')).toBeInTheDocument();

    first.resolve({
      run_id: 'run-a',
      events: [
        {
          id: 'event-a',
          event_type: 'sample',
          event_ts_utc: '2026-07-17T00:00:00Z',
          time_source: 'recorded',
          description: 'Run A event',
          created_at: '2026-07-17T00:00:00Z',
          created_by: 'tester',
        },
      ],
      total: 1,
    });
    await waitFor(() => expect(screen.queryByText('Run A event')).not.toBeInTheDocument());
    expect(screen.getByText('Run B event')).toBeInTheDocument();
  });

  it('hides prior detail and event state in the route-change render', async () => {
    state.search = 'tab=events';
    const secondRun = deferred<RunDetail>();
    state.get.mockImplementation((runId: string) =>
      runId === 'run-a' ? Promise.resolve(run('run-a', 'Run A')) : secondRun.promise
    );
    state.getEvents.mockResolvedValue({
      run_id: 'run-a',
      events: [
        {
          id: 'event-a',
          event_type: 'sample',
          event_ts_utc: '2026-07-17T00:00:00Z',
          time_source: 'recorded',
          description: 'Run A event',
          created_at: '2026-07-17T00:00:00Z',
          created_by: 'tester',
        },
      ],
      total: 1,
    });

    const view = renderPage();
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    expect(await screen.findByText('Run A event')).toBeInTheDocument();

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);

    expect(screen.queryByTestId('run-detail-title')).not.toBeInTheDocument();
    expect(screen.queryByText('Run A event')).not.toBeInTheDocument();
  });

  it.each([
    ['404', new APIError(404, 'Not Found'), 'Run not found'],
    ['error', new Error('Run A failed'), 'Run A failed'],
  ])('hides a prior %s state in the route-change render', async (_case, failure, shown) => {
    const secondRun = deferred<RunDetail>();
    state.get.mockImplementation((runId: string) =>
      runId === 'run-a' ? Promise.reject(failure) : secondRun.promise
    );

    const view = renderPage();
    expect(await screen.findByText(shown)).toBeInTheDocument();

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);

    expect(screen.queryByText(shown)).not.toBeInTheDocument();
  });
});
