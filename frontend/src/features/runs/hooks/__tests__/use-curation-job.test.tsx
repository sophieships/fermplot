import { notifyManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { APIError } from '@/lib/api/errors';
import { useCurationJob } from '../use-curation-job';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { get: mocks.get } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace-a' }),
}));

const JOB_ID = '11111111-1111-1111-1111-111111111111';

function job(status: string) {
  return { id: JOB_ID, status };
}

function setup(jobId: string | null, onSettled = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook(({ id }) => useCurationJob(id, onSettled), {
    wrapper,
    initialProps: { id: jobId },
  });
  return { view, onSettled };
}

async function advance(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
    await vi.advanceTimersByTimeAsync(0);
  });
}

describe('useCurationJob', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    notifyManager.setScheduler((callback) => {
      void Promise.resolve().then(callback);
    });
    mocks.get.mockReset();
    vi.spyOn(Math, 'random').mockReturnValue(0);
  });
  afterEach(() => {
    notifyManager.setScheduler((callback) => setTimeout(callback, 0));
    vi.mocked(Math.random).mockRestore();
    vi.useRealTimers();
  });

  it('reads nothing without a job', async () => {
    const { view } = setup(null);
    await advance(10_000);

    expect(mocks.get).not.toHaveBeenCalled();
    expect(view.result.current.active).toBe(false);
  });

  it('polls every 2 s until the job ends, then settles once and stops', async () => {
    mocks.get.mockResolvedValueOnce(job('pending')).mockResolvedValueOnce(job('running'));
    mocks.get.mockResolvedValue(job('completed'));
    const { view, onSettled } = setup(JOB_ID);
    await advance();
    expect(view.result.current.active).toBe(true);

    await advance(1999);
    expect(mocks.get).toHaveBeenCalledTimes(1);
    await advance(1);
    await advance(2000);
    await advance(60_000);

    expect(mocks.get).toHaveBeenCalledTimes(3);
    expect(mocks.get).toHaveBeenCalledWith(JOB_ID, expect.any(Object));
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(onSettled).toHaveBeenCalledWith({ job: job('completed') });
    expect(view.result.current.active).toBe(false);
  });

  it('keeps polling through a transient failure', async () => {
    mocks.get.mockRejectedValueOnce(new APIError(503, 'Service Unavailable'));
    mocks.get.mockResolvedValue(job('dead_letter'));
    const { onSettled } = setup(JOB_ID);
    await advance();
    expect(onSettled).not.toHaveBeenCalled();

    await advance(60_000);

    expect(onSettled).toHaveBeenCalledWith({ job: job('dead_letter') });
  });

  it('stops and settles with the refusal when access is refused', async () => {
    const refusal = new APIError(404, 'Not Found');
    mocks.get.mockRejectedValue(refusal);
    const { view, onSettled } = setup(JOB_ID);
    await advance();
    await advance(60_000);

    expect(mocks.get).toHaveBeenCalledTimes(1);
    expect(onSettled).toHaveBeenCalledWith({ error: refusal });
    expect(view.result.current.active).toBe(false);
  });
});
