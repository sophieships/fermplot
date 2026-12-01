import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { testQueryWrapper } from '@/__tests__/query-client';
import { ingestionSummary } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { APIError } from '@/lib/api/errors';
import { useActiveRunIngestion } from '../use-active-run-ingestion';

const mocks = vi.hoisted(() => ({ listForRun: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { listForRun: mocks.listForRun } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace-a' }),
}));

const RUN_ID = 'run-1';

describe('useActiveRunIngestion', () => {
  beforeEach(() => {
    mocks.listForRun.mockReset();
  });
  afterEach(() => vi.useRealTimers());

  it('drops the open job once a poll is refused', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.listForRun
      .mockResolvedValueOnce({ run_id: RUN_ID, jobs: [ingestionSummary({ status: 'running' })] })
      .mockRejectedValue(new APIError(404, 'Not Found'));
    const { result } = renderHook(() => useActiveRunIngestion(RUN_ID, vi.fn()), {
      wrapper: testQueryWrapper(),
    });

    await waitFor(() => expect(result.current.job?.status).toBe('running'));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(mocks.listForRun).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(result.current.job).toBeNull());
    expect(result.current.unreadable).toBe(false);
  });

  it('stops after ten failed reads, keeps the open job, and reads again on request', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const onSettled = vi.fn();
    mocks.listForRun
      .mockResolvedValueOnce({ run_id: RUN_ID, jobs: [ingestionSummary({ status: 'running' })] })
      .mockRejectedValue(new APIError(503, 'Service Unavailable'));
    const { result } = renderHook(() => useActiveRunIngestion(RUN_ID, onSettled), {
      wrapper: testQueryWrapper(),
    });
    const advance = () => act(async () => void (await vi.advanceTimersByTimeAsync(600_000)));
    await advance();

    expect(mocks.listForRun).toHaveBeenCalledTimes(11);
    expect(result.current.unreadable).toBe(true);
    expect(result.current.job?.status).toBe('running');
    await advance();
    expect(mocks.listForRun).toHaveBeenCalledTimes(11);

    mocks.listForRun.mockResolvedValue({
      run_id: RUN_ID,
      jobs: [ingestionSummary({ status: 'completed' })],
    });
    act(() => result.current.recheck());
    await waitFor(() => expect(result.current.job).toBeNull());
    expect(result.current.unreadable).toBe(false);
    expect(onSettled).toHaveBeenCalledTimes(1);
  });
});
