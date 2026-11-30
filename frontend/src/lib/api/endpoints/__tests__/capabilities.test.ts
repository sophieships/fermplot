import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { capabilitiesAPI } from '../capabilities';

afterEach(() => vi.unstubAllGlobals());

it('reads capabilities without caching and sends the selected workspace', async () => {
  const workspaceId = 'ffffffff-1111-4222-8333-444444444444';
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockResolvedValueOnce(jsonResponse(sessionCapabilities({ workspaceId })));
  vi.stubGlobal('fetch', fetch);

  const result = await capabilitiesAPI.get({ workspaceId });

  expect(result.capabilities.planning.operations).toContain('experiments.read');
  const [url, request] = fetch.mock.calls[0];
  expect(new URL(String(url)).pathname).toBe('/api/capabilities');
  expect(request?.cache).toBe('no-store');
  expect(new Headers(request?.headers).get('X-Workspace-ID')).toBe(workspaceId);
});
