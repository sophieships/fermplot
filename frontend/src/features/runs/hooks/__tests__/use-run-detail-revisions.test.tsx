import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { RUN_DATA_REVISION_CHANNEL } from '@/lib/run-data-revision-sync';
import { runKeys } from '@/lib/run-query-keys';
import { useRunDetail } from '../use-run-detail';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

const RUN = '/api/runs/{run_id}';

function run(dataRevision: string, { etag = `"run-${dataRevision}"`, name = 'Run A' } = {}) {
  return jsonResponse(runDetailFixture({ id: RUN_ID, name, data_revision: dataRevision }), {
    headers: { ETag: etag },
  });
}

const notModified = (etag: string) => new Response(null, { status: 304, headers: { ETag: etag } });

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

const ifNoneMatch = (api: ApiFetchStub) =>
  api.requestsTo('get', RUN).map(({ headers }) => headers.get('If-None-Match'));

function refocus() {
  act(() => focusManager.setFocused(false));
  act(() => focusManager.setFocused(true));
}

describe('useRunDetail revision freshness', () => {
  beforeEach(() => {
    FakeBroadcastChannel.instances = [];
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  });

  afterEach(() => {
    focusManager.setFocused(undefined);
  });

  it('caches the record under the run key and installs a mutation revision over it', async () => {
    stubApiFetch().on('get', RUN, run('7'));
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
    const api = stubApiFetch();
    api.on('get', RUN, inTurn(run('7'), notModified('"run-7"')));
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));

    refocus();

    await waitFor(() => expect(api.requestsTo('get', RUN)).toHaveLength(2));
    expect(ifNoneMatch(api)).toEqual([null, '"run-7"']);
    expect(result.current.run?.data_revision).toBe('7');
  });

  it('refetches the record when a command invalidates the run key', async () => {
    const renamed = run('7', { etag: '"run-7b"', name: 'Renamed' });
    stubApiFetch().on('get', RUN, inTurn(run('7'), renamed));
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.name).toBe('Run A'));

    await act(async () => {
      await client.invalidateQueries({ queryKey: runKeys.detail('workspace-1', RUN_ID) });
    });

    await waitFor(() => expect(result.current.run?.name).toBe('Renamed'));
  });

  it('accepts a newer same-workspace cross-tab revision and ignores other scopes', async () => {
    stubApiFetch().on('get', RUN, run('7'));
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
    const refresh = deferredReply<RunDetail>();
    const api = stubApiFetch();
    api.on('get', RUN, inTurn(run('7'), refresh.promise, notModified('"run-7"')));
    const client = createTestQueryClient();
    const removeQueries = vi.spyOn(client, 'removeQueries');
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.run?.data_revision).toBe('7'));
    refocus();
    await waitFor(() => expect(api.requestsTo('get', RUN)).toHaveLength(2));
    act(() => result.current.refreshData('8'));
    await waitFor(() => expect(removeQueries).toHaveBeenCalledTimes(1));
    removeQueries.mockClear();

    await act(async () => refresh.resolve(run('7', { etag: '"stale-7"' })));
    await waitFor(() => expect(client.isFetching()).toBe(0));

    expect(result.current.run?.data_revision).toBe('8');
    expect(removeQueries).not.toHaveBeenCalled();
    refocus();
    await waitFor(() => expect(api.requestsTo('get', RUN)).toHaveLength(3));
    expect(ifNoneMatch(api)).toEqual([null, '"run-7"', '"run-7"']);
  });

  it('reports a 404 as not found', async () => {
    const api = stubApiFetch();
    api.on('get', RUN, refusal(404, { code: 'not_found' }));
    const client = createTestQueryClient();
    const { result } = renderHook(() => useRunDetail(RUN_ID), { wrapper: wrapperFor(client) });

    await waitFor(() => expect(result.current.notFound).toBe(true));
    expect(result.current.error).toBeNull();
    expect(api.requestsTo('get', RUN)).toHaveLength(1);
  });
});
