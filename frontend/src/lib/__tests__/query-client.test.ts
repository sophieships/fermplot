import { describe, expect, it, vi } from 'vitest';
import { APIError, NetworkError, ValidationError } from '../api/errors';
import { makeQueryClient, retryUnlessRefused } from '../query-client';

describe('query retries', () => {
  it('retries once except for nominal access refusals', () => {
    for (const status of [401, 403, 404]) {
      expect(retryUnlessRefused(0, new APIError(status, 'Refused'))).toBe(false);
    }
    for (const error of [
      new APIError(412, 'Changed'),
      new APIError(500, 'Failed'),
      new NetworkError('Offline'),
      new ValidationError('Invalid response', []),
      { status: 403 },
      new Error('Unknown'),
    ]) {
      expect(retryUnlessRefused(0, error)).toBe(true);
      expect(retryUnlessRefused(1, error)).toBe(false);
    }
  });
});

describe('query failure records', () => {
  it('leaves an explicitly handled refusal unlogged and records other failures', async () => {
    const client = makeQueryClient();
    const recorded = vi.spyOn(console, 'error').mockImplementation(() => {});

    try {
      for (const status of [404, 500]) {
        await expect(
          client.fetchQuery({
            queryKey: ['run-detail'],
            queryFn: () => Promise.reject(new APIError(status, 'Refused')),
            retry: false,
            meta: { handledErrorStatus: 404 },
          })
        ).rejects.toThrow(`API Error: ${status} Refused`);
      }
      expect(recorded).toHaveBeenCalledTimes(1);
      expect(recorded).toHaveBeenCalledWith(
        'Error occurred: APIError: API Error: 500 Refused',
        expect.any(Object)
      );
    } finally {
      recorded.mockRestore();
    }
  });

  it('writes one record per failed query, and none for a cancelled one', async () => {
    const client = makeQueryClient();
    const recorded = vi.spyOn(console, 'error').mockImplementation(() => {});

    await expect(
      client.fetchQuery({
        queryKey: ['failing'],
        queryFn: () => Promise.reject(new Error('read failed')),
        retry: 1,
        retryDelay: 0,
      })
    ).rejects.toThrow('read failed');
    expect(recorded).toHaveBeenCalledTimes(1);

    recorded.mockClear();
    await expect(
      client.fetchQuery({
        queryKey: ['cancelled'],
        queryFn: () => Promise.reject(new DOMException('Request aborted', 'AbortError')),
        retry: false,
      })
    ).rejects.toThrow('Request aborted');
    expect(recorded).not.toHaveBeenCalled();

    recorded.mockRestore();
  });
});
