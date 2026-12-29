import { notifyManager, QueryClient } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { useIngestionJobs } from '@/features/upload/hooks/use-ingestion-jobs';
import { ingestionListItem } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionJobListResponse } from '@/lib/api/endpoints/ingestions';
import { pollingFailureDelay } from '@/lib/ingestion-polling';

let api: ReturnType<typeof stubApiFetch>;
let scopeKey: string;

const reads = () => api.requestsTo('get', '/api/ingestions');
const answer = (...replies: Parameters<typeof inTurn<IngestionJobListResponse>>) =>
  api.on('get', '/api/ingestions', inTurn(...replies));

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
  return renderHook(() => ({ ...useIngestionJobs({ limit }) }), {
    wrapper: testQueryWrapper(client, () => ({ scopeKey })),
  });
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
    api = stubApiFetch();
    scopeKey = 'user:workspace-a';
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
      answer(listing(['running', 'pending']));
      const view = setup(limit);
      await advance();
      expect(reads()).toHaveLength(1);
      for (const delay of [1000, 2000, 4000, 5000]) {
        const previousCalls = reads().length;
        await advance(delay - 1);
        expect(reads()).toHaveLength(previousCalls);
        await advance(1);
        expect(reads()).toHaveLength(previousCalls + 1);
      }
      answer(listing(['completed', 'failed']));
      await advance(5000);
      await advance(60000);
      expect(reads()).toHaveLength(6);
      expect(view.result.current.data?.jobs.map((job) => job.status)).toEqual([
        'completed',
        'failed',
      ]);
      expect(Object.fromEntries(reads()[0].query)).toEqual({ limit: `${limit}`, offset: '0' });
    }
  );

  it('shows the unfamiliar job state without scheduling another list read', async () => {
    const page = listing(['running']);
    Reflect.set(page.jobs[0], 'status', 'archived_by_worker');
    answer(page);
    const view = setup();

    await advance();
    await advance(60000);

    expect(view.result.current.data?.jobs[0].status).toBe('archived_by_worker');
    expect(reads()).toHaveLength(1);
  });

  it('backs off unavailable reads while retaining data and resets after recovery', async () => {
    answer(listing(['running']), refusal(429, 'Rate limited'));
    const view = setup();
    await advance();
    await advance(1000);
    expect(view.result.current.data?.jobs[0].status).toBe('running');
    expect(view.result.current.isError).toBe(true);
    for (const delay of [1600, 3200, 6400, 12800, 24000, 24000]) {
      const calls = reads().length;
      await advance(delay - 1);
      expect(reads()).toHaveLength(calls);
      await advance(1);
      expect(reads()).toHaveLength(calls + 1);
    }
    answer(listing(['running']));
    await advance(24000);
    expect(view.result.current.isError).toBe(false);
    const calls = reads().length;
    await advance(2000);
    expect(reads()).toHaveLength(calls + 1);
  });

  it.each([401, 403, 404])('pauses automatic %s reads until explicit retry', async (status) => {
    answer(refusal(status, 'Unavailable'));
    const view = setup();
    await advance();
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
    });
    await advance(60000);
    expect(reads()).toHaveLength(1);
    answer(listing(['completed']));
    await act(async () => {
      await view.result.current.refetch();
    });
    await advance();
    expect(view.result.current.isError).toBe(false);
  });

  it('recovers an initial outage and refreshes on focus, visibility and reconnect', async () => {
    answer(() => Promise.reject(new TypeError('Offline')), listing(['running']));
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
      const calls = reads().length;
      await act(async () => {
        target.dispatchEvent(new Event(event));
      });
      await advance();
      expect(reads()).toHaveLength(calls + 1);
    }
  });

  it('aborts old workspace reads and never carries its page into a new workspace', async () => {
    answer(listing(['running']), deferredReply<IngestionJobListResponse>().promise);
    const view = setup();
    await advance();
    await advance(1000);
    const oldSignal = reads()[1].signal;
    scopeKey = 'user:workspace-b';
    view.rerender();
    await advance();
    expect(oldSignal?.aborted).toBe(true);
    expect(view.result.current.data).toBeUndefined();
    const currentSignal = reads()[2].signal;
    view.unmount();
    expect(currentSignal?.aborted).toBe(true);
  });

  it('keeps jitter at the failure cap', () => {
    expect(pollingFailureDelay(100)).toBe(24000);
    vi.mocked(Math.random).mockReturnValue(0.5);
    expect(pollingFailureDelay(100)).toBe(27000);
  });
});
