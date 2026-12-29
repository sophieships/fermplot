import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionStore } from '@/__tests__/session-storage';
import { TestAuthProvider } from '@/__tests__/test-app';
import {
  seriesListing,
  splitOutcome,
  splitReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { NetworkError } from '@/lib/api/errors';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { useLayoutSplit } from '../hooks/use-layout-split';

const api = vi.hoisted(() => ({ series: vi.fn(), split: vi.fn(), readSplit: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({ sourceFilesAPI: api }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/source-files')
    >
);

const TIMESERIES: LayoutFields = { target: 'timeseries' };

beforeEach(() => {
  for (const mock of Object.values(api)) mock.mockReset();
  sessionStore();
});

afterEach(() => {
  vi.useRealTimers();
});

function renderSplit(profile = TIMESERIES) {
  const client = createTestQueryClient();
  return renderHook(() => useLayoutSplit('staged', profile, 'UTC'), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <TestAuthProvider>{children}</TestAuthProvider>
      </QueryClientProvider>
    ),
  });
}

async function loseSplit() {
  api.series.mockResolvedValue(seriesListing(['R1', 'R2']));
  api.split.mockRejectedValueOnce(new NetworkError('Response lost'));
  const first = renderSplit();
  await waitFor(() => expect(first.result.current.rows).toHaveLength(2));
  act(() => first.result.current.placeEmpty((label) => `plate ${label}`));
  await act(() => first.result.current.submit());
  expect(first.result.current.error).toMatch(/could not be confirmed/);
  first.unmount();
}

it('sends a lost split once more under its key on the next mount and follows its outcome', async () => {
  const ended = splitOutcome(['R1', 'R2'], {});
  api.readSplit.mockResolvedValue(ended);
  await loseSplit();

  api.split.mockResolvedValueOnce(splitReceipt);
  const second = renderSplit();
  await waitFor(() =>
    expect(
      second.result.current.outcome.data?.series.map(({ series, status }) => [series, status])
    ).toEqual([
      ['R1', 'completed'],
      ['R2', 'completed'],
    ])
  );
  expect(api.split).toHaveBeenCalledTimes(2);
  expect(api.split.mock.calls[1]).toEqual(api.split.mock.calls[0]);
});

it('holds a lost split back while the layout differs from the one it was sent under', async () => {
  api.readSplit.mockResolvedValue(splitOutcome(['R1', 'R2'], {}));
  await loseSplit();

  api.split.mockResolvedValueOnce(splitReceipt);
  const other = renderSplit({ target: 'timeseries', series: null });
  await waitFor(() => expect(other.result.current.rows).toHaveLength(2));
  expect(api.split).toHaveBeenCalledTimes(1);
  other.unmount();

  renderSplit();
  await waitFor(() => expect(api.split).toHaveBeenCalledTimes(2));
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
      <QueryClientProvider client={client}>
        <TestAuthProvider>{children}</TestAuthProvider>
      </QueryClientProvider>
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
