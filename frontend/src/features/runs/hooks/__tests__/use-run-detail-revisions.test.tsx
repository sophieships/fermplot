import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import type { ConditionalGetResult } from '@/lib/api/client';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { RUN_DATA_REVISION_CHANNEL } from '@/lib/run-data-revision-sync';
import { runKeys } from '@/lib/run-query-keys';
import { useRunDetail } from '../use-run-detail';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: vi.fn(),
        getConditional: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

function run(dataRevision: string) {
  return runDetailFixture({
    id: RUN_ID,
    data_revision: dataRevision,
  });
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
    return (
      <QueryClientProvider client={client}>
        <TestAuthProvider auth={{ scopeKey: 'workspace-1' }}>{children}</TestAuthProvider>
      </QueryClientProvider>
    );
  };
}

function refocus() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
}

describe('useRunDetail revision freshness', () => {
  beforeEach(() => {
    vi.mocked(runsAPI.getConditional).mockReset();
    FakeBroadcastChannel.instances = [];
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  });

  afterEach(() => {
    focusManager.setFocused(undefined);
  });

  it('caches the record under the run key and installs a mutation revision over it', async () => {
    vi.mocked(runsAPI.getConditional).mockResolvedValue({
      notModified: false,
      data: run('7'),
      etag: '"run-7"',
    });
    const client = createTestQueryClient();
    const oldKey = runKeys.data('workspace-1', RUN_ID, { rev: '7' });
    client.setQueryData(oldKey, { stale: true });
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });

    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
    expect(client.getQueryData(runKeys.detail('workspace-1', RUN_ID))).toMatchObject({
      run: { id: RUN_ID, name: 'Run A', data_revision: '7' },
      etag: '"run-7"',
    });
    act(() => result.current.refreshData('8'));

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

    refocus();

    await waitFor(() => expect(runsAPI.getConditional).toHaveBeenCalledTimes(2));
    expect(runsAPI.getConditional).toHaveBeenLastCalledWith(
      RUN_ID,
      '"run-7"',
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    );
    expect(result.current.run?.data_revision).toBe('7');
  });

  it('refetches the record when a command invalidates the run key', async () => {
    vi.mocked(runsAPI.getConditional)
      .mockResolvedValueOnce({ notModified: false, data: run('7'), etag: '"run-7"' })
      .mockResolvedValueOnce({
        notModified: false,
        data: Object.assign({}, run('7'), { name: 'Renamed' }),
        etag: '"run-7b"',
      });
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.name).toBe('Run A'));

    await act(async () => {
      await client.invalidateQueries({ queryKey: runKeys.detail('workspace-1', RUN_ID) });
    });

    await waitFor(() => expect(result.current.run?.name).toBe('Renamed'));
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

  it('keeps the installed revision and its ETag when an older read resolves late', async () => {
    let finishRefresh: ((value: ConditionalGetResult<RunDetail>) => void) | undefined;
    vi.mocked(runsAPI.getConditional)
      .mockResolvedValueOnce({ notModified: false, data: run('7'), etag: '"run-7"' })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishRefresh = resolve;
          })
      )
      .mockResolvedValueOnce({ notModified: true, etag: '"run-7"' });
    const client = createTestQueryClient();
    const removeQueries = vi.spyOn(client, 'removeQueries');
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
    refocus();
    await waitFor(() => expect(finishRefresh).toBeDefined());
    act(() => result.current.refreshData('8'));
    await waitFor(() => expect(removeQueries).toHaveBeenCalledTimes(1));
    removeQueries.mockClear();

    await act(async () =>
      finishRefresh?.({ notModified: false, data: run('7'), etag: '"stale-7"' })
    );

    expect(result.current.run?.data_revision).toBe('8');
    expect(removeQueries).not.toHaveBeenCalled();
    refocus();
    await waitFor(() => expect(runsAPI.getConditional).toHaveBeenCalledTimes(3));
    expect(runsAPI.getConditional).toHaveBeenLastCalledWith(
      RUN_ID,
      '"run-7"',
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    );
  });

  it('reports a 404 as not found', async () => {
    vi.mocked(runsAPI.getConditional).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'not_found' } })
    );
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });

    await waitFor(() => expect(result.current.notFound).toBe(true));
    expect(result.current.error).toBeNull();
    expect(runsAPI.getConditional).toHaveBeenCalledTimes(1);
  });
});
