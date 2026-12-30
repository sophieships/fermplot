// @vitest-environment happy-dom

import { assert, beforeEach, describe, expect, it, vi } from 'vitest';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { jsonResponse } from '@/__tests__/json-response';
import { apiClient } from '../../client';
import { APIError, ValidationError } from '../../errors';
import type { components } from '../../generated/openapi';
import { problemCode } from '../../problem';
import { apiTokensAPI, type DelegatedCredentialSummary } from '../api-tokens';
import { authAPI, type WorkspaceAccess } from '../auth';
import { usersAPI } from '../users';

type Schemas = components['schemas'];

const fetchMock = vi.fn();
global.fetch = fetchMock;

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100', pathname: '/login', search: '' },
  writable: true,
});

const workspace: WorkspaceAccess = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'lab',
  name: 'Lab',
  role: 'admin',
};

const principal = principalFixture({
  roles: ['admin'],
  workspaces: [workspace],
  active_workspace: workspace,
});

function lastRequest(): { url: string; init: RequestInit } {
  const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit];
  return { url, init };
}

beforeEach(() => {
  fetchMock.mockReset();
  apiClient.setActiveWorkspace(null);
});

describe('authAPI', () => {
  it.each([['/auth/login', () => authAPI.login({ email: 'ada@example.com', password: 'secret' })]])(
    'does not retry a 429 from %s',
    async (_route, call) => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'rate limited' }, { status: 429 }));

      await expect(call()).rejects.toMatchObject({ status: 429 });

      expect(fetchMock).toHaveBeenCalledTimes(1);
    }
  );
});

describe('credential management', () => {
  const revoked: DelegatedCredentialSummary = {
    id: '33333333-3333-3333-3333-333333333333',
    name: 'local agent',
    fingerprint: '0123456789abcdef',
    workspace_id: workspace.id,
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

  beforeEach(() => {
    apiClient.setActiveWorkspace(workspace.id);
  });

  it('revokes a member credential in the active workspace', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(revoked));
    const result = await apiTokensAPI.revokeInWorkspace(revoked.id);

    const { url, init } = lastRequest();
    expect(url).toBe(
      'http://localhost:3100/api/workspace-api-tokens/33333333-3333-3333-3333-333333333333/revoke'
    );
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('X-Workspace-ID')).toBe(
      '00000000-0000-0000-0000-000000000100'
    );
    expect(result.status).toBe('revoked');
  });

  it('revokes any account credential with no workspace header', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(revoked));
    const result = await usersAPI.revokeApiToken(principal.id, revoked.id);

    const { url, init } = lastRequest();
    expect(url).toBe(
      'http://localhost:3100/api/users/00000000-0000-0000-0000-000000000200/api-tokens/33333333-3333-3333-3333-333333333333/revoke'
    );
    expect(new Headers(init.headers).has('X-Workspace-ID')).toBe(false);
    expect(result.revoked_at).toBe('2026-11-06T00:00:00Z');
  });

  const mint = {
    name: 'Local agent',
    scopes: ['data:read'],
    resource_mode: 'workspace',
    role_ceiling: 'viewer',
    run_ids: [],
    expires_in_days: 30,
  } satisfies Parameters<typeof apiTokensAPI.create>[0];

  it('sends the mint key and never retries a failed show-once request', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { detail: { code: 'rate_limited', message: 'Try again later.' } },
        { status: 429, statusText: 'Too Many Requests' }
      )
    );

    const error: unknown = await apiTokensAPI
      .create(mint, 'ui-mint-key', { retry: { times: 2, delay: 0 } })
      .catch((failure: unknown) => failure);

    assert(error instanceof APIError);
    expect(error.status).toBe(429);
    expect(error.message).toBe('API Error: 429 Too Many Requests');
    expect(problemCode(error.body)).toBe('rate_limited');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const { url, init } = lastRequest();
    expect(url).toBe('http://localhost:3100/api/api-tokens');
    expect(init.method).toBe('POST');
    expect(init.cache).toBe('no-store');
    const headers = new Headers(init.headers);
    expect(headers.get('Idempotency-Key')).toBe('ui-mint-key');
    expect(headers.get('X-Workspace-ID')).toBe('00000000-0000-0000-0000-000000000100');
  });

  it.each([
    [null, true, 'secret_available'],
    ['fp_invalid', true, 'secret'],
  ])('rejects a malformed or inconsistent show-once secret', async (secret, available, field) => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          credential: revoked,
          secret,
          secret_available: available,
        } satisfies Schemas['DelegatedCredentialCreated'],
        { status: 201 }
      )
    );

    const result = apiTokensAPI.create(mint, 'ui-mint-key');

    await expect(result).rejects.toBeInstanceOf(ValidationError);
    await expect(result).rejects.toThrow('Response validation failed');
    await expect(result).rejects.toMatchObject({
      errors: { issues: [expect.objectContaining({ path: [field] })] },
    });
  });
});
