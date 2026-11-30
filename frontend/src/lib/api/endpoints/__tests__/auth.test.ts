// @vitest-environment happy-dom

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { apiClient } from '../../client';
import { ValidationError } from '../../errors';
import { accessRequestsAPI } from '../access-requests';
import { apiTokensAPI } from '../api-tokens';
import { authAPI } from '../auth';
import { usersAPI } from '../users';

const fetchMock = vi.fn();
global.fetch = fetchMock;

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100', pathname: '/login', search: '' },
  writable: true,
});

const workspace = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'lab',
  name: 'Lab',
  role: 'admin',
};

const principal = {
  id: '00000000-0000-0000-0000-000000000200',
  display_name: 'Ada',
  principal_type: 'user',
  roles: ['admin'],
  email: 'ada@example.com',
  platform_roles: [],
  workspaces: [workspace],
  active_workspace: workspace,
  demo: false,
  example_workspace_id: null,
  context_required: false,
};

function lastRequest(): { url: string; init: RequestInit } {
  const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit];
  return { url, init };
}

beforeEach(() => {
  fetchMock.mockReset();
  apiClient.setActiveWorkspace(null);
});

describe('authAPI', () => {
  it('posts parsed credentials to /auth/login with no workspace header', async () => {
    apiClient.setActiveWorkspace(workspace.id);
    fetchMock.mockResolvedValueOnce(jsonResponse(principal));

    const result = await authAPI.login({ email: ' Ada@Example.com ', password: 'secret' });

    const { url, init } = lastRequest();
    expect(url).toBe('http://localhost:3100/api/auth/login');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      email: 'Ada@Example.com',
      password: 'secret',
    });
    expect(new Headers(init.headers).has('X-Workspace-ID')).toBe(false);
    expect(result.display_name).toBe('Ada');
    expect(result.active_workspace?.name).toBe('Lab');
  });

  it.each([
    ['/auth/login', () => authAPI.login({ email: 'ada@example.com', password: 'secret' })],
    [
      '/auth/request-access',
      () =>
        authAPI.requestAccess({
          email: 'new@example.com',
          display_name: 'New',
          organization: null,
          reason: null,
        }),
    ],
  ])('does not retry a 429 from %s', async (_route, call) => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'rate limited' }, { status: 429 }));

    await expect(call()).rejects.toMatchObject({ status: 429 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('refuses an invalid email before fetching', () => {
    expect(() => authAPI.login({ email: 'not-an-email', password: 'x' })).toThrow(ValidationError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('resolves logout to null on a 204', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(authAPI.logout()).resolves.toBeNull();
    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/logout');
  });

  it('parses a service principal with nullable email and no active workspace', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ...principal,
        principal_type: 'service',
        email: null,
        roles: ['custom-platform-role'],
        platform_roles: ['custom-platform-role'],
        workspaces: [],
        active_workspace: null,
      })
    );

    const result = await authAPI.me();

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/me');
    expect(result).toMatchObject({ id: principal.id, principal_type: 'service', email: null });
  });

  it('rejects a login response with a malformed active workspace', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        ...principal,
        active_workspace: { ...workspace, id: 'not-a-uuid' },
      })
    );

    await expect(authAPI.login({ email: 'ada@example.com', password: 'secret' })).rejects.toThrow(
      ValidationError
    );
  });

  it('posts an access request and accepts the 202 acknowledgement', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ status: 'received' }, { status: 202 }));

    await authAPI.requestAccess({
      email: 'new@example.com',
      display_name: 'New Person',
      organization: null,
      reason: 'Curious',
    });

    const { url, init } = lastRequest();
    expect(url).toBe('http://localhost:3100/api/auth/request-access');
    expect(JSON.parse(init.body as string)).toEqual({
      email: 'new@example.com',
      display_name: 'New Person',
      organization: null,
      reason: 'Curious',
    });
  });

  it.each([
    ['invite', (token: string) => authAPI.invitePreview(token), 'invite'],
    ['password reset', (token: string) => authAPI.passwordResetPreview(token), 'password-reset'],
  ])('passes the %s token as a query parameter', async (_name, preview, route) => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ email: 'ada@example.com', display_name: 'Ada' })
    );

    const result = await preview('abc.def');

    expect(lastRequest().url).toBe(`http://localhost:3100/api/auth/${route}?token=abc.def`);
    expect(result.email).toBe('ada@example.com');
  });

  it.each([
    ['accepting an invite', () => authAPI.acceptInvite({ token: 'abc', password: 'short' })],
    ['resetting', () => authAPI.resetPassword({ token: 'abc', password: 'short' })],
  ])('refuses a too-short password before %s', (_name, call) => {
    expect(call).toThrow(ValidationError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([
    [
      'accepts an invite',
      () => authAPI.acceptInvite({ token: 'abc', password: 'a-long-enough-pw' }),
      'accept-invite',
    ],
    [
      'resets the password',
      () => authAPI.resetPassword({ token: 'abc', password: 'a-long-enough-pw' }),
      'password-reset',
    ],
  ])('%s and returns the principal', async (_name, call, route) => {
    fetchMock.mockResolvedValueOnce(jsonResponse(principal));

    const result = await call();

    expect(lastRequest().url).toBe(`http://localhost:3100/api/auth/${route}`);
    expect(result.email).toBe('ada@example.com');
  });

  it('posts a forgot-password request and accepts the 202 acknowledgement', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ status: 'received' }, { status: 202 }));

    const result = await authAPI.forgotPassword({ email: '  Ada@Example.com ' });

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/forgot-password');
    expect(JSON.parse(lastRequest().init?.body as string)).toEqual({
      email: 'Ada@Example.com',
    });
    expect(result).toEqual({ status: 'received' });
  });
});

describe('accessRequestsAPI and usersAPI', () => {
  const request = {
    id: '11111111-1111-1111-1111-111111111111',
    email: 'new@example.com',
    display_name: 'New Person',
    organization: 'Acme',
    reason: null,
    status: 'pending',
    created_at: '2026-08-23T00:00:00Z',
    decided_at: null,
    decided_by_user_id: null,
    user_id: null,
  };

  it('lists requests by status with no workspace header', async () => {
    apiClient.setActiveWorkspace(workspace.id);
    fetchMock.mockResolvedValueOnce(jsonResponse({ requests: [request], total: 1 }));

    const result = await accessRequestsAPI.list('pending');

    const { url, init } = lastRequest();
    expect(url).toBe('http://localhost:3100/api/access-requests?status=pending');
    expect(new Headers(init.headers).has('X-Workspace-ID')).toBe(false);
    expect(result.total).toBe(1);
  });

  it('approves with the parsed options and returns the invite link', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        request: { ...request, status: 'approved' },
        user: {
          id: '22222222-2222-2222-2222-222222222222',
          email: 'new@example.com',
          display_name: 'New Person',
          is_active: true,
          platform_roles: [],
          memberships: [],
        },
        invite_url: 'https://beta.fermplot.com/invite/accept?token=abc',
        invite_expires_at: '2026-08-30T00:00:00Z',
      })
    );

    const result = await accessRequestsAPI.approve(
      request.id,
      { platform_admin: false, grant_demo_workspace: true, workspace_name: 'Acme' },
      'ui-approve-key'
    );

    const { url, init } = lastRequest();
    expect(url).toBe(`http://localhost:3100/api/access-requests/${request.id}/approve`);
    expect(new Headers(init.headers).get('Idempotency-Key')).toBe('ui-approve-key');
    expect(JSON.parse(init.body as string)).toEqual({
      platform_admin: false,
      grant_demo_workspace: true,
      workspace_name: 'Acme',
    });
    expect(result.invite_url).toContain('/invite/accept?token=');
  });

  it('declines a request', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ request: { ...request, status: 'declined' } }));

    const result = await accessRequestsAPI.decline(request.id);

    expect(lastRequest().url).toBe(
      `http://localhost:3100/api/access-requests/${request.id}/decline`
    );
    expect(result.request.status).toBe('declined');
  });

  it('re-issues an invite for a user', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        invite_url: 'https://beta.fermplot.com/invite/accept?token=new',
        invite_expires_at: '2026-08-30T00:00:00Z',
      })
    );

    const result = await usersAPI.invite('22222222-2222-2222-2222-222222222222');

    expect(lastRequest().url).toBe(
      'http://localhost:3100/api/users/22222222-2222-2222-2222-222222222222/invite'
    );
    expect(result.invite_url).toContain('token=new');
  });
});

describe('admin credential revocation', () => {
  const revoked = {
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
    fetchMock.mockResolvedValueOnce(jsonResponse(revoked));
  });

  it('revokes a member credential in the active workspace', async () => {
    const result = await apiTokensAPI.revokeInWorkspace(revoked.id);

    const { url, init } = lastRequest();
    expect(url).toBe(`http://localhost:3100/api/workspace-api-tokens/${revoked.id}/revoke`);
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('X-Workspace-ID')).toBe(workspace.id);
    expect(result.status).toBe('revoked');
  });

  it('revokes any account credential with no workspace header', async () => {
    const result = await usersAPI.revokeApiToken(principal.id, revoked.id);

    const { url, init } = lastRequest();
    expect(url).toBe(
      `http://localhost:3100/api/users/${principal.id}/api-tokens/${revoked.id}/revoke`
    );
    expect(new Headers(init.headers).has('X-Workspace-ID')).toBe(false);
    expect(result.revoked_at).toBe(revoked.revoked_at);
  });
});
