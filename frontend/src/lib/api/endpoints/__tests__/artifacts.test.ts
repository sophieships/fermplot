import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { ids } from '@/features/artifacts/__tests__/artifact-test-fixtures';
import { APIError } from '../../errors';
import { artifactsAPI } from '../artifacts';

afterEach(() => vi.unstubAllGlobals());

it('retries a keyed refresh with the same workspace and precondition and returns the final refusal', async () => {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }))
    .mockResolvedValueOnce(
      jsonResponse(
        { detail: { code: 'precondition_failed' } },
        { status: 412, statusText: 'Precondition Failed' }
      )
    );
  vi.stubGlobal('fetch', fetch);

  const result = artifactsAPI.refresh(
    ids.artifact,
    'inline',
    'refresh-key',
    '"artifact:11111111-1111-4111-8111-111111111111:3"',
    { workspaceId: 'workspace-7', retry: { times: 2, delay: 0 } }
  );

  await expect(result).rejects.toBeInstanceOf(APIError);
  await expect(result).rejects.toMatchObject({
    message: 'API Error: 412 Precondition Failed',
    body: { detail: { code: 'precondition_failed' } },
  });
  expect(fetch).toHaveBeenCalledTimes(2);
  for (const [url, init] of fetch.mock.calls) {
    const headers = new Headers(init?.headers);
    expect(requestUrl(url).path).toBe(
      '/api/artifacts/11111111-1111-4111-8111-111111111111/refresh'
    );
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe('{"preparation":"inline"}');
    expect(headers.get('Content-Type')).toBe('application/json');
    expect(headers.get('Idempotency-Key')).toBe('refresh-key');
    expect(headers.get('If-Match')).toBe('"artifact:11111111-1111-4111-8111-111111111111:3"');
    expect(headers.get('X-Workspace-ID')).toBe('workspace-7');
  }
});
