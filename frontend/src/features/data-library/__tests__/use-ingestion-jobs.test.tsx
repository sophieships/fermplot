import { notifyManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { TestAuthProvider } from '@/__tests__/test-app';
import { useIngestionJobs } from '@/features/upload/hooks/use-ingestion-jobs';
import { ingestionListItem } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionJobListResponse } from '@/lib/api/endpoints/ingestions';
import { APIError } from '@/lib/api/errors';
import { pollingFailureDelay } from '@/lib/ingestion-polling';

const mocks = vi.hoisted(() => ({ list: vi.fn(), scopeKey: 'user:workspace-a' }));
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { list: mocks.list } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
const signedInAs = () => ({ scopeKey: mocks.scopeKey });

function listing(
  statuses: IngestionJobListResponse['jobs'][number]['status'][]
): IngestionJobListResponse {
  return {
    jobs: statuses.map((status, i) => ingestionListItem({ id: `job-${i}`, status })),
    total: statuses.length,
    limit: 25,
    offset: 0,
    has_more: false,
  };
}

function setup(limit = 25) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>{children}</TestAuthProvider>
    </QueryClientProvider>
  );
  return renderHook(() => ({ ...useIngestionJobs({ limit }) }), { wrapper });
}

async function advance(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
    await vi.advanceTimersByTimeAsync(0);
  });
}

describe('durable ingestion list polling', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    notifyManager.setScheduler((callback) => {
      void Promise.resolve().then(callback);
    });
    mocks.list.mockReset();
    mocks.scopeKey = 'user:workspace-a';
    vi.spyOn(Math, 'random').mockReturnValue(0);
  });
  afterEach(() => {
    notifyManager.setScheduler((callback) => setTimeout(callback, 0));
    vi.mocked(Math.random).mockRestore();
    vi.useRealTimers();
  });

  it.each([5, 25])(
    'rediscovers multiple active jobs on a fresh %s-row surface and stops at completion',
    async (limit) => {
      mocks.list.mockResolvedValue(listing(['running', 'pending']));
      const view = setup(limit);
      await advance();
      expect(mocks.list).toHaveBeenCalledTimes(1);
      for (const delay of [1000, 2000, 4000, 5000]) {
        const previousCalls = mocks.list.mock.calls.length;
        await advance(delay - 1);
        expect(mocks.list).toHaveBeenCalledTimes(previousCalls);
        await advance(1);
        expect(mocks.list).toHaveBeenCalledTimes(previousCalls + 1);
      }
      mocks.list.mockResolvedValue(listing(['completed', 'failed']));
      await advance(5000);
      await advance(60000);
      expect(mocks.list).toHaveBeenCalledTimes(6);
      expect(view.result.current.data?.jobs.map((job) => job.status)).toEqual([
        'completed',
        'failed',
      ]);
      expect(mocks.list.mock.calls[0]).toEqual([{ limit, offset: 0 }, expect.any(Object)]);
    }
  );

  it('shows the unfamiliar job state without scheduling another list read', async () => {
    const page = listing(['running']);
    Reflect.set(page.jobs[0], 'status', 'archived_by_worker');
    mocks.list.mockResolvedValue(page);
    const view = setup();

    await advance();
    await advance(60000);

    expect(view.result.current.data?.jobs[0].status).toBe('archived_by_worker');
    expect(mocks.list).toHaveBeenCalledTimes(1);
  });

  it('backs off unavailable reads while retaining data and resets after recovery', async () => {
    mocks.list
      .mockResolvedValueOnce(listing(['running']))
      .mockRejectedValue(new APIError(429, 'Rate limited'));
    const view = setup();
    await advance();
    await advance(1000);
    expect(view.result.current.data?.jobs[0].status).toBe('running');
    expect(view.result.current.isError).toBe(true);
    for (const delay of [1600, 3200, 6400, 12800, 24000, 24000]) {
      const calls = mocks.list.mock.calls.length;
      await advance(delay - 1);
      expect(mocks.list).toHaveBeenCalledTimes(calls);
      await advance(1);
      expect(mocks.list).toHaveBeenCalledTimes(calls + 1);
    }
    mocks.list.mockResolvedValue(listing(['running']));
    await advance(24000);
    expect(view.result.current.isError).toBe(false);
    const calls = mocks.list.mock.calls.length;
    await advance(2000);
    expect(mocks.list).toHaveBeenCalledTimes(calls + 1);
  });

  it.each([401, 403, 404])('pauses automatic %s reads until explicit retry', async (status) => {
    mocks.list.mockRejectedValue(new APIError(status, 'Unavailable'));
    const view = setup();
    await advance();
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
    });
    await advance(60000);
    expect(mocks.list).toHaveBeenCalledTimes(1);
    mocks.list.mockResolvedValue(listing(['completed']));
    await act(async () => {
      await view.result.current.refetch();
    });
    await advance();
    expect(view.result.current.isError).toBe(false);
  });

  it('recovers an initial outage and refreshes on focus, visibility and reconnect', async () => {
    mocks.list.mockRejectedValueOnce(new Error('Offline')).mockResolvedValue(listing(['running']));
    const view = setup();
    await advance();
    expect(view.result.current.isError).toBe(true);
    await advance(1600);
    expect(view.result.current.data?.jobs[0].status).toBe('running');
    for (const [target, event] of [
      [window, 'focus'],
      [document, 'visibilitychange'],
      [window, 'online'],
    ] as const) {
      const calls = mocks.list.mock.calls.length;
      await act(async () => {
        target.dispatchEvent(new Event(event));
      });
      await advance();
      expect(mocks.list).toHaveBeenCalledTimes(calls + 1);
    }
  });

  it('aborts old workspace reads and never carries its page into a new workspace', async () => {
    mocks.list
      .mockResolvedValueOnce(listing(['running']))
      .mockImplementation(() => new Promise(() => {}));
    const view = setup();
    await advance();
    await advance(1000);
    const oldSignal = mocks.list.mock.calls[1][1].signal as AbortSignal;
    mocks.scopeKey = 'user:workspace-b';
    view.rerender();
    await advance();
    expect(oldSignal.aborted).toBe(true);
    expect(view.result.current.data).toBeUndefined();
    const currentSignal = mocks.list.mock.calls[2][1].signal as AbortSignal;
    view.unmount();
    expect(currentSignal.aborted).toBe(true);
  });

  it('keeps jitter at the failure cap', () => {
    expect(pollingFailureDelay(100)).toBe(24000);
    vi.mocked(Math.random).mockReturnValue(0.5);
    expect(pollingFailureDelay(100)).toBe(27000);
  });
});
