import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { comparisonResponseFixture, runDetailFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { openapiRequest } from '../../openapi-client';
import { type RunListResponse, type RunsListParams, runsAPI } from '../runs';

describe('runsAPI request options', () => {
  const mockFetch = vi.fn<typeof fetch>();
  const runDetailResponse = runDetailFixture();
  const emptyRunList: RunListResponse = { runs: [], total: 0, limit: 25, offset: 0 };

  beforeEach(() => {
    mockFetch.mockReset();
    vi.stubGlobal('fetch', mockFetch);
  });

  afterEach(() => vi.unstubAllGlobals());

  it('preserves headers supplied as tuples', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(emptyRunList));

    await runsAPI.list(undefined, { headers: [['X-Caller-Tag', 'review']] });

    expect(new Headers(mockFetch.mock.lastCall?.[1]?.headers).get('X-Caller-Tag')).toBe('review');
  });

  it.each([
    ['an escaped string', { search: 'a b~!*+' }, '?search=a+b%7E%21*%2B'],
    ['repeated keys', { tag: ['first', 'second tag'] }, '?tag=first&tag=second+tag'],
    ['an empty string', { search: '' }, '?search='],
    ['an empty array', { tag: [] }, ''],
    ['an undefined value', { search: undefined }, ''],
    ['a false boolean', { flagged: false }, '?flagged=false'],
  ] satisfies [string, RunsListParams, string][])(
    'serializes %s byte for byte',
    async (_name, query, suffix) => {
      mockFetch.mockResolvedValueOnce(jsonResponse(emptyRunList));

      await runsAPI.list(query);

      expect(mockFetch.mock.lastCall?.[0]).toBe(`http://localhost:3100/api/runs${suffix}`);
    }
  );

  it('sends JSON even when a comparison caller supplies a form content type', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(comparisonResponseFixture()));

    await runsAPI.compare(
      { run_ids: ['aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'], metrics: ['OD600'] },
      { headers: { 'Content-Type': 'application/x-www-form-urlencoded' } }
    );

    const request = mockFetch.mock.lastCall?.[1];
    expect(new Headers(request?.headers).get('Content-Type')).toBe('application/json');
    expect(JSON.parse(String(request?.body))).toMatchObject({
      run_ids: ['aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'],
      metrics: ['OD600'],
    });
  });

  it('forwards config query options for a detail read and uses the list filter on list', async () => {
    mockFetch
      .mockResolvedValueOnce(jsonResponse(runDetailResponse))
      .mockResolvedValueOnce(jsonResponse(emptyRunList));
    const config = { params: { extra: 'yes' } };

    await runsAPI.get('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', config);
    await runsAPI.list({ search: 'Run A' }, config);

    expect(mockFetch.mock.calls[0][0]).toBe(
      'http://localhost:3100/api/runs/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa?extra=yes'
    );
    expect(requestUrl(String(mockFetch.mock.calls[1][0])).params).toEqual({ search: 'Run A' });
  });

  it('applies a caller response schema to both detail reads', async () => {
    const schema = z.object({ name: z.string().transform((name) => name.toUpperCase()) });
    mockFetch
      .mockResolvedValueOnce(jsonResponse(runDetailResponse))
      .mockResolvedValueOnce(jsonResponse(runDetailResponse, { headers: { ETag: 'W/"r7"' } }));

    await expect(runsAPI.get('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', { schema })).resolves.toEqual({
      name: 'RUN A',
    });
    await expect(
      runsAPI.getConditional('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', undefined, { schema })
    ).resolves.toEqual({
      notModified: false,
      etag: '"r7"',
      data: { name: 'RUN A' },
    });
  });

  it('combines the typed operation signal with the caller and workspace signals', async () => {
    const caller = new AbortController();
    const operation = new AbortController();
    operation.abort();
    mockFetch.mockImplementationOnce(async (_url, init) => {
      init?.signal?.throwIfAborted();
      return jsonResponse(emptyRunList);
    });

    await expect(
      openapiRequest(
        'get',
        '/api/runs',
        { signal: operation.signal },
        {
          signal: caller.signal,
        }
      )
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(mockFetch.mock.lastCall?.[1]?.signal?.aborted).toBe(true);
  });

  it('does not replay an unkeyed typed PATCH under the default policy', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ detail: 'Write outcome is unknown' }, { status: 500 })
    );

    const result = openapiRequest(
      'patch',
      '/api/runs/{run_id}',
      {
        params: { path: { run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa' } },
        body: { name: 'New name', change_reason: 'correction' },
      },
      { retry: { times: 2, delay: 0 } }
    );

    await expect(result).rejects.toMatchObject({
      name: 'APIError',
      status: 500,
      body: { detail: 'Write outcome is unknown' },
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(mockFetch.mock.lastCall?.[1]?.method).toBe('PATCH');
    expect(new Headers(mockFetch.mock.lastCall?.[1]?.headers).has('Idempotency-Key')).toBe(false);
  });

  it('rejects a hidden fetch override before dispatching a keyed PATCH', async () => {
    const override = vi.fn(async () => new Response());
    const options = {
      body: { name: 'New name', change_reason: 'correction' as const },
      params: {
        path: { run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa' },
        header: { 'Idempotency-Key': 'rename' },
      },
      fetch: override,
    };
    const init: Pick<typeof options, 'body' | 'params'> = options;

    await expect(
      openapiRequest('patch', '/api/runs/{run_id}', init, { workspaceId: 'workspace-a' })
    ).rejects.toThrow('OpenAPI transport owns fetch');
    expect(override).not.toHaveBeenCalled();
    expect(mockFetch).not.toHaveBeenCalled();
  });
});
