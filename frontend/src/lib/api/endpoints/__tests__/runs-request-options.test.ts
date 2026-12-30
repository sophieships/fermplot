import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { openapiRequest } from '../../openapi-client';
import { type RunListResponse, type RunsListParams, runsAPI } from '../runs';

describe('runsAPI request options', () => {
  const mockFetch = vi.fn<typeof fetch>();
  const emptyRunList: RunListResponse = { runs: [], total: 0, limit: 25, offset: 0 };

  beforeEach(() => {
    mockFetch.mockReset();
    vi.stubGlobal('fetch', mockFetch);
  });

  afterEach(() => vi.unstubAllGlobals());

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
});
