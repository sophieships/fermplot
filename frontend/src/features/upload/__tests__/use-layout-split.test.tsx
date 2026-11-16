import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  seriesListing,
  splitOutcome,
  splitReceipt,
} from '@/lib/validation/__tests__/source-file-fixtures';
import { useLayoutSplit } from '../hooks/use-layout-split';

const api = vi.hoisted(() => ({ series: vi.fn(), split: vi.fn(), readSplit: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

afterEach(() => {
  vi.useRealTimers();
});

it('reads the split again until no series is still ingesting', async () => {
  const ended = splitOutcome(['R1', 'R2'], { R2: 'layout_cell_invalid' });
  const running = {
    ...ended,
    active: 1,
    series: ended.series.map((one) => ({ ...one, status: 'running', failure: null })),
    failures: [],
  };
  api.series.mockResolvedValue(seriesListing(['R1', 'R2']));
  api.split.mockResolvedValue(splitReceipt);
  api.readSplit.mockResolvedValueOnce(running).mockResolvedValue(ended);
  const client = createTestQueryClient();
  const { result } = renderHook(() => useLayoutSplit('staged', { target: 'timeseries' }, 'UTC'), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  await waitFor(() => expect(result.current.rows).toHaveLength(2));
  act(() => result.current.placeEmpty((label) => `plate ${label}`));

  vi.useFakeTimers();
  await act(async () => {
    await result.current.submit();
  });
  await act(async () => vi.advanceTimersByTimeAsync(0));
  expect(result.current.outcome.data?.active).toBe(1);
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(result.current.outcome.data?.failures).toEqual(ended.failures);
  expect(api.readSplit).toHaveBeenCalledTimes(2);
});
