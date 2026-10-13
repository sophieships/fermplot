import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { RunDetail } from '@/lib/validation/runs.schema';
import { runDataQueryKey } from '../../lib/run-data-query';
import { RUN_DATA_REVISION_CHANNEL } from '../../lib/run-data-revision-sync';
import { useRunDetail } from '../use-run-detail';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'workspace-1' }),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: vi.fn(),
    getConditional: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

function run(dataRevision: string) {
  return {
    id: RUN_ID,
    name: 'Run A',
    status: 'completed',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: dataRevision,
    created_at: '2026-08-01T00:00:00Z',
    updated_at: '2026-08-02T00:00:00Z',
    run_metadata: null,
  } as never;
}

class FakeBroadcastChannel {
  static instances: FakeBroadcastChannel[] = [];
  readonly name: string;
  readonly postMessage = vi.fn();
  readonly close = vi.fn();
  onmessage: ((event: MessageEvent) => void) | null = null;

  constructor(name: string) {
    this.name = name;
    FakeBroadcastChannel.instances.push(this);
  }
}

function wrapperFor(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

describe('useRunDetail revision freshness', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    FakeBroadcastChannel.instances = [];
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  });

  it('installs a mutation revision, drops the old cache, and broadcasts it', async () => {
    vi.mocked(runsAPI.getConditional).mockResolvedValue({
      notModified: false,
      data: run('7'),
      etag: '"run-7"',
    });
    const client = createTestQueryClient();
    const oldKey = runDataQueryKey('workspace-1', RUN_ID, { rev: '7' });
    client.setQueryData(oldKey, { stale: true });
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });

    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
    act(() => result.current.refreshData('8' as never));

    await waitFor(() => expect(result.current.run?.data_revision).toBe('8'));
    await waitFor(() => expect(client.getQueryData(oldKey)).toBeUndefined());
    expect(FakeBroadcastChannel.instances[0].name).toBe(RUN_DATA_REVISION_CHANNEL);
    expect(FakeBroadcastChannel.instances[0].postMessage).toHaveBeenCalledWith({
      scopeKey: 'workspace-1',
      runId: RUN_ID,
      dataRevision: '8',
    });
  });

  it('uses the ETag on focus and keeps the current record after a 304', async () => {
    vi.mocked(runsAPI.getConditional)
      .mockResolvedValueOnce({ notModified: false, data: run('7'), etag: '"run-7"' })
      .mockResolvedValueOnce({ notModified: true, etag: '"run-7"' });
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));

    act(() => window.dispatchEvent(new Event('focus')));

    await waitFor(() => expect(runsAPI.getConditional).toHaveBeenCalledTimes(2));
    expect(runsAPI.getConditional).toHaveBeenLastCalledWith(
      RUN_ID,
      '"run-7"',
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    );
    expect(result.current.run?.data_revision).toBe('7');
  });

  it('revalidates metadata after an equal-revision rename without an ETag', async () => {
    const current = Object.assign({}, run('7'), { name: 'B' });
    vi.mocked(runsAPI.getConditional)
      .mockResolvedValueOnce({ notModified: false, data: current, etag: '"B"' })
      .mockImplementationOnce(async (_runId, etag) => etag === '"B"'
        ? { notModified: true, etag }
        : { notModified: false, data: current, etag: '"B"' });
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.name).toBe('B'));

    act(() => result.current.installRunDetail(Object.assign({}, run('7'), { name: 'A' })));
    await act(async () => window.dispatchEvent(new Event('focus')));

    expect(result.current.run?.name).toBe('B');
  });

  it('ignores a stale rename or restore response after revision 8 is installed', async () => {
    vi.mocked(runsAPI.getConditional).mockResolvedValueOnce({
      notModified: false, data: run('7'), etag: '"r7"',
    });
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
    act(() => result.current.refreshData('8'));

    act(() => result.current.installRunDetail(Object.assign({}, run('7'), { name: 'Stale name' })));

    expect(result.current.run?.data_revision).toBe('8');
    expect(result.current.run?.name).toBe('Run A');
  });

  it('accepts a newer same-workspace cross-tab revision and ignores other scopes', async () => {
    vi.mocked(runsAPI.getConditional).mockResolvedValue({
      notModified: false,
      data: run('7'),
      etag: '"run-7"',
    });
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
    const channel = FakeBroadcastChannel.instances[0];

    act(() => {
      channel.onmessage?.(
        new MessageEvent('message', {
          data: { scopeKey: 'other-workspace', runId: RUN_ID, dataRevision: '99' },
        })
      );
      channel.onmessage?.(
        new MessageEvent('message', {
          data: { scopeKey: 'workspace-1', runId: RUN_ID, dataRevision: '12' },
        })
      );
    });

    await waitFor(() => expect(result.current.run?.data_revision).toBe('12'));
    expect(channel.postMessage).not.toHaveBeenCalled();
  });
});

it('keeps the broadcast revision and its ETag when an older detail refresh resolves late', async () => {
  vi.mocked(runsAPI.getConditional).mockReset();
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  let finishRefresh: ((value: unknown) => void) | undefined;
  vi.mocked(runsAPI.getConditional)
    .mockResolvedValueOnce({ notModified: false, data: run('7'), etag: '"run-7"' })
    .mockImplementationOnce(() => new Promise((resolve) => { finishRefresh = resolve; }) as never)
    .mockResolvedValueOnce({ notModified: true, etag: '"run-7"' });
  const client = createTestQueryClient();
  const removeQueries = vi.spyOn(client, 'removeQueries');
  const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
  await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
  act(() => window.dispatchEvent(new Event('focus')));
  act(() => result.current.refreshData('8'));
  await waitFor(() => expect(removeQueries).toHaveBeenCalledTimes(1));
  removeQueries.mockClear();

  await act(async () => finishRefresh?.({ notModified: false, data: run('7'), etag: '"stale-7"' }));

  expect(result.current.run?.data_revision).toBe('8');
  expect(removeQueries).not.toHaveBeenCalled();
  act(() => window.dispatchEvent(new Event('focus')));
  await waitFor(() => expect(runsAPI.getConditional).toHaveBeenCalledTimes(3));
  expect(runsAPI.getConditional).toHaveBeenLastCalledWith(
    RUN_ID,
    '"run-7"',
    expect.objectContaining({ signal: expect.any(AbortSignal) })
  );
});

it('keeps the newer rename when two rename responses resolve newest first', async () => {
  vi.mocked(runsAPI.getConditional).mockReset();
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  vi.mocked(runsAPI.getConditional).mockResolvedValueOnce({
    notModified: false, data: run('7'), etag: '"run-7"',
  });
  const client = createTestQueryClient();
  const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
  await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
  const firstRename = Promise.withResolvers<RunDetail>();
  const secondRename = Promise.withResolvers<RunDetail>();
  const firstInstalled = firstRename.promise.then((detail) => result.current.installRunDetail(detail));
  const secondInstalled = secondRename.promise.then((detail) => result.current.installRunDetail(detail));

  await act(async () => {
    secondRename.resolve(Object.assign({}, run('9'), { name: 'Second name' }));
    await secondInstalled;
  });
  await act(async () => {
    firstRename.resolve(Object.assign({}, run('8'), { name: 'First name' }));
    await firstInstalled;
  });

  expect(result.current.run?.data_revision).toBe('9');
  expect(result.current.run?.name).toBe('Second name');
});
