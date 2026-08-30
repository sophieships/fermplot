import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import { APIError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
import type { RunDetail, RunEventsResponse } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';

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
  // The active tab lives in the URL, so a test that wants a tab open sets `state.search`
  // instead of clicking: router.replace is mocked, so a click cannot move the real one.
  useSearchParams: () => new URLSearchParams(state.search),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: state.get,
    // The run-detail hook reads conditionally; delegate to the `get` stub these tests drive,
    // forwarding the abort signal so the request-ownership assertions still see it.
    getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
      notModified: false as const,
      data: await state.get(id, config),
      etag: undefined,
    })),
    getEvents: state.getEvents,
  },
}));

// The overview's latest-analysis line reads this; the request ownership under test belongs to
// the run and event loads.
vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: { list: state.listAnalysisRuns },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

function renderPage(): RenderResult {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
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
    data_revision: '0',
    created_at: '2026-07-17T00:00:00Z',
    updated_at: '2026-07-17T00:00:00Z',
    run_metadata: {},
  };
}

describe('RunDetailPage request ownership', () => {
  beforeEach(() => {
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

  it('hides a prior 404 state in the route-change render', async () => {
    const secondRun = deferred<RunDetail>();
    state.get.mockImplementation((runId: string) =>
      runId === 'run-a' ? Promise.reject(new APIError(404, 'Not Found')) : secondRun.promise
    );

    const view = renderPage();
    expect(await screen.findByText('Run not found')).toBeInTheDocument();

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);

    expect(screen.queryByText('Run not found')).not.toBeInTheDocument();
  });

  it('hides a prior error state in the route-change render', async () => {
    const secondRun = deferred<RunDetail>();
    state.get.mockImplementation((runId: string) =>
      runId === 'run-a' ? Promise.reject(new Error('Run A failed')) : secondRun.promise
    );

    const view = renderPage();
    expect(await screen.findByText('Run A failed')).toBeInTheDocument();

    state.runId = 'run-b';
    view.rerender(<RunDetailPage />);

    expect(screen.queryByText('Run A failed')).not.toBeInTheDocument();
  });
});
