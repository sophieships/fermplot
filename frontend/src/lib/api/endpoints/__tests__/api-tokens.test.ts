// @vitest-environment happy-dom
import { jsonResponse } from '@/__tests__/json-response';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../../client';
import { apiTokensAPI } from '../api-tokens';
import { usersAPI } from '../users';

const fetchMock = vi.fn();
global.fetch = fetchMock;

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100', pathname: '/settings', search: '' },
  writable: true,
});

const WORKSPACE = '00000000-0000-0000-0000-000000000100';
const HOLDER = '00000000-0000-0000-0000-000000000200';

const revoked = {
  id: '33333333-3333-3333-3333-333333333333',
  name: 'local agent',
  fingerprint: '0123456789abcdef',
  workspace_id: WORKSPACE,
  role_ceiling: 'viewer',
  resource_mode: 'workspace',
  scopes: ['data:read'],
  run_ids: [],
  includes_future_study_runs: true,
  status: 'revoked',
  issued_at: '2026-11-01T00:00:00Z',
  expires_at: '2026-12-01T00:00:00Z',
  revoked_at: '2026-11-06T00:00:00Z',
  last_used_at: null,
};

function lastRequest(): { url: string; init: RequestInit } {
  const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit];
  return { url, init };
}

beforeEach(() => {
  fetchMock.mockReset();
  apiClient.setActiveWorkspace(WORKSPACE);
});

describe('admin credential revocation', () => {
  it('revokes a member credential in the active workspace', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(revoked));

    const result = await apiTokensAPI.revokeInWorkspace(revoked.id);

    const { url, init } = lastRequest();
    expect(url).toBe(`http://localhost:3100/api/workspace-api-tokens/${revoked.id}/revoke`);
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('X-Workspace-ID')).toBe(WORKSPACE);
    expect(result.status).toBe('revoked');
  });

  it('revokes any account credential with no workspace header', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(revoked));

    const result = await usersAPI.revokeApiToken(HOLDER, revoked.id);

    const { url, init } = lastRequest();
    expect(url).toBe(`http://localhost:3100/api/users/${HOLDER}/api-tokens/${revoked.id}/revoke`);
    expect(new Headers(init.headers).has('X-Workspace-ID')).toBe(false);
    expect(result.revoked_at).toBe(revoked.revoked_at);
  });
});
