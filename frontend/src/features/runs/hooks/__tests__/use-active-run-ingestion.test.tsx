import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { ingestionSummary } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { useActiveRunIngestion } from '../use-active-run-ingestion';

const RUN_INGESTIONS = '/api/runs/{run_id}/ingestions';
const RUN_ID = 'run-1';

const jobs = (status: 'running' | 'completed') => ({
  run_id: RUN_ID,
  jobs: [ingestionSummary({ status })],
});

describe('useActiveRunIngestion', () => {
  afterEach(() => vi.useRealTimers());

  it('drops the open job once a poll is refused', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = stubApiFetch();
    api.on('get', RUN_INGESTIONS, inTurn(jobs('running'), refusal(404, 'Not Found')));
    const { result } = renderHook(() => useActiveRunIngestion(RUN_ID, vi.fn()), {
      wrapper: testQueryWrapper(),
    });

    await waitFor(() => expect(result.current.job?.status).toBe('running'));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(api.requestsTo('get', RUN_INGESTIONS)).toHaveLength(2);
    expect(api.lastRequest('get', RUN_INGESTIONS).pathParams).toEqual({ run_id: RUN_ID });
    await waitFor(() => expect(result.current.job).toBeNull());
    expect(result.current.unreadable).toBe(false);
  });

  it('stops after ten failed reads, keeps the open job, and reads again on request', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const onSettled = vi.fn();
    const api = stubApiFetch();
    api.on('get', RUN_INGESTIONS, inTurn(jobs('running'), refusal(503, 'Service Unavailable')));
    const { result } = renderHook(() => useActiveRunIngestion(RUN_ID, onSettled), {
      wrapper: testQueryWrapper(),
    });
    const advance = () => act(async () => void (await vi.advanceTimersByTimeAsync(600_000)));
    await advance();

    expect(api.requestsTo('get', RUN_INGESTIONS)).toHaveLength(11);
    expect(result.current.unreadable).toBe(true);
    expect(result.current.job?.status).toBe('running');
    await advance();
    expect(api.requestsTo('get', RUN_INGESTIONS)).toHaveLength(11);

    api.on('get', RUN_INGESTIONS, jobs('completed'));
    act(() => result.current.recheck());
    await waitFor(() => expect(result.current.job).toBeNull());
    expect(result.current.unreadable).toBe(false);
    expect(onSettled).toHaveBeenCalledTimes(1);
  });
});
