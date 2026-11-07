import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { useActiveRunIngestion } from '../use-active-run-ingestion';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { testQueryWrapper } from '@/__tests__/query-client';

const mocks = vi.hoisted(() => ({ listForRun: vi.fn() }));
vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { listForRun: mocks.listForRun } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace-a' }),
}));

const RUN_ID = 'run-1';

describe('useActiveRunIngestion', () => {
  beforeEach(() => {
    mocks.listForRun.mockReset();
  });

  it('drops the open job once a poll is refused', async () => {
    mocks.listForRun
      .mockResolvedValueOnce({ run_id: RUN_ID, jobs: [{ id: 'job-1', status: 'running' }] })
      .mockRejectedValue(new APIError(404, 'Not Found'));
    const { result } = renderHook(() => useActiveRunIngestion(RUN_ID, vi.fn()), {
      wrapper: testQueryWrapper(),
    });

    await waitFor(() => expect(result.current?.status).toBe('running'));
    await waitFor(() => expect(mocks.listForRun).toHaveBeenCalledTimes(2), { timeout: 4000 });
    await waitFor(() => expect(result.current).toBeNull());
  });
});
