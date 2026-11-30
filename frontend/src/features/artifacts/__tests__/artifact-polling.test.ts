import { describe, expect, it, onTestFinished, vi } from 'vitest';
import { requestRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import { requestPollInterval } from '../hooks/use-artifacts';

describe('durable preparation polling', () => {
  it('polls while a request is still open', () => {
    expect(requestPollInterval('success', [requestRead({ state: 'queued' })], null)).toBe(4000);
    expect(requestPollInterval('success', [requestRead({ state: 'running' })], null)).toBe(4000);
  });

  it('stops once every request has finished', () => {
    expect(requestPollInterval('success', [requestRead({ state: 'succeeded' })], null)).toBe(false);
    expect(requestPollInterval('success', [], null)).toBe(false);
  });

  it('stops unbounded polling when the endpoint returns an unfamiliar request state', async () => {
    const request = requestRead();
    Reflect.set(request, 'state', 'waiting_for_worker');
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(
        jsonResponse({ schema_version: 1, items: [request], next_cursor: null })
      );
    vi.stubGlobal('fetch', fetch);
    onTestFinished(() => {
      vi.unstubAllGlobals();
    });

    const page = await artifactsAPI.requests({ artifact_id: request.artifact_id });

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(page.items[0].state).toBe('waiting_for_worker');
    expect(requestPollInterval('success', page.items, null)).toBe(false);
  });

  it('stops asking a route that has started refusing', () => {
    const refusal = new APIError(403, 'Forbidden');
    expect(requestPollInterval('error', [requestRead({ state: 'running' })], refusal)).toBe(false);
    expect(requestPollInterval('pending', undefined, null)).toBe(false);
  });

  it('asks again after a status check that failed for another reason', () => {
    const failure = new APIError(503, 'Unavailable');
    expect(requestPollInterval('error', undefined, failure)).toBe(4000);
    expect(requestPollInterval('error', [requestRead({ state: 'running' })], failure)).toBe(4000);
  });
});
