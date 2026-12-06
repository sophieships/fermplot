import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import type { AppRouter } from '@/__tests__/memory-router';
import { renderPage } from '@/__tests__/run-detail-page';
import type { RunDetail, RunEventsResponse, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';

const state = vi.hoisted(() => ({
  get: vi.fn<typeof runsAPI.get>(),
  getEvents: vi.fn<typeof runsAPI.getEvents>(),
  listAnalysisRuns: vi.fn(),
}));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: state.get,
        getConditional: vi.fn<typeof runsAPI.getConditional>(async (id, _etag, config) => ({
          notModified: false,
          data: await state.get(id, config),
          etag: null,
        })),
        getEvents: state.getEvents,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: { list: state.listAnalysisRuns },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function openRunB(router: AppRouter) {
  return act(() =>
    router.navigate({ to: '/runs/$id', params: { id: 'run-b' }, search: (current) => current })
  );
}

function run(id: string, name: string): RunDetail {
  return {
    description: null,
    server_release: null,
    timezone: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    duration_hours: null,
    organism: null,
    operation_mode: null,
    operation_mode_origin: null,
    strain: null,
    experiment_id: null,
    id,
    name,
    status: RunStatus.COMPLETED,
    has_curated_generation: true,
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    created_at: '2026-07-17T00:00:00Z',
    updated_at: '2026-07-17T00:00:00Z',
    metadata: {},
  };
}

describe('RunDetailView request ownership', () => {
  beforeEach(() => {
    state.get.mockReset();
    state.getEvents.mockReset();
    state.getEvents.mockResolvedValue({
      run_id: 'run-a',
      events: [],
      total: 0,
    });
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

    await renderPage('/runs/run-a');

    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    const alert = (await screen.findByText('Events unavailable')).closest<HTMLElement>(
      '[role="alert"]'
    );
    if (!alert) throw new Error('The events failure is not in an alert');
    const before = state.getEvents.mock.calls.length;
    await userEvent.setup().click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(state.getEvents.mock.calls.length).toBeGreaterThan(before));
    expect(screen.getByRole('tab', { name: /^Events$/ })).toBeInTheDocument();
  });

  it('aborts and ignores a prior run response after navigation', async () => {
    const first = deferred<RunDetail>();
    const second = deferred<RunDetail>();
    let firstSignal: AbortSignal | null | undefined;
    state.get.mockImplementation((runId, config) => {
      if (runId === 'run-a') {
        firstSignal = config?.signal;
        return first.promise;
      }
      return second.promise;
    });

    const view = await renderPage('/runs/run-a');
    await waitFor(() => expect(state.get).toHaveBeenCalledWith('run-a', expect.anything()));

    await openRunB(view.router);
    await waitFor(() => expect(state.get).toHaveBeenCalledWith('run-b', expect.anything()));
    expect(firstSignal?.aborted).toBe(true);

    second.resolve(run('run-b', 'Run B'));
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run B');

    first.resolve(run('run-a', 'Run A'));
    await waitFor(() => expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Run B'));
  });

  it('aborts and ignores prior event responses after navigation', async () => {
    const first = deferred<RunEventsResponse>();
    const second = deferred<RunEventsResponse>();
    let firstSignal: AbortSignal | null | undefined;
    state.get.mockImplementation((runId: string) =>
      Promise.resolve(run(runId, runId === 'run-a' ? 'Run A' : 'Run B'))
    );
    state.getEvents.mockImplementation((runId, config) => {
      if (runId === 'run-a') {
        firstSignal = config?.signal;
        return first.promise;
      }
      return second.promise;
    });

    const view = await renderPage('/runs/run-a?tab=events');
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    await waitFor(() => expect(state.getEvents).toHaveBeenCalledWith('run-a', expect.anything()));

    await openRunB(view.router);
    await waitFor(() => expect(firstSignal?.aborted).toBe(true));
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run B');
    await waitFor(() => expect(state.getEvents).toHaveBeenCalledWith('run-b', expect.anything()));

    second.resolve({
      run_id: 'run-b',
      events: [
        {
          id: 'event-b',
          event_type: 'sample',
          event_kind: 'unassigned',
          kind_origin: {
            kind: 'default_rule',
            rule_id: 'event_kind_from_label',
            version: 1,
            source_label: 'sample',
          },
          trigger: null,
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
          event_kind: 'unassigned',
          kind_origin: {
            kind: 'default_rule',
            rule_id: 'event_kind_from_label',
            version: 1,
            source_label: 'sample',
          },
          trigger: null,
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
          event_kind: 'unassigned',
          kind_origin: {
            kind: 'default_rule',
            rule_id: 'event_kind_from_label',
            version: 1,
            source_label: 'sample',
          },
          trigger: null,
          event_ts_utc: '2026-07-17T00:00:00Z',
          time_source: 'recorded',
          description: 'Run A event',
          created_at: '2026-07-17T00:00:00Z',
          created_by: 'tester',
        },
      ],
      total: 1,
    });

    const view = await renderPage('/runs/run-a?tab=events');
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    expect(await screen.findByText('Run A event')).toBeInTheDocument();

    await openRunB(view.router);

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

    const view = await renderPage('/runs/run-a');
    expect(await screen.findByText(shown)).toBeInTheDocument();

    await openRunB(view.router);

    expect(screen.queryByText(shown)).not.toBeInTheDocument();
  });
});
