// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../../client';
import { ValidationError } from '../../errors';
import { accessRequestsAPI } from '../access-requests';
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
  context_required: false,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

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
  });

  it('does not retry a 429 from /auth/login', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'rate limited' }, 429));

    await expect(
      authAPI.login({ email: 'ada@example.com', password: 'secret' })
    ).rejects.toMatchObject({ status: 429 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does not retry a 429 from /auth/request-access', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'rate limited' }, 429));

    await expect(
      authAPI.requestAccess({
        email: 'new@example.com',
        display_name: 'New',
        organization: null,
        reason: null,
      })
    ).rejects.toMatchObject({ status: 429 });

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

  it('parses the refreshed principal', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(principal));

    const result = await authAPI.refresh();

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/refresh');
    expect(result.id).toBe(principal.id);
  });

  it('posts an access request and accepts the 202 acknowledgement', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ status: 'received' }, 202));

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

  it('passes the invite token as a query parameter', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ email: 'new@example.com', display_name: 'New' })
    );

    const preview = await authAPI.invitePreview('abc.def');

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/invite?token=abc.def');
    expect(preview.email).toBe('new@example.com');
  });

  it('refuses a too-short password before accepting an invite', () => {
    expect(() => authAPI.acceptInvite({ token: 'abc', password: 'short' })).toThrow(
      ValidationError
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('accepts an invite and returns the principal', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(principal));

    const result = await authAPI.acceptInvite({ token: 'abc', password: 'a-long-enough-pw' });

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/accept-invite');
    expect(result.email).toBe('ada@example.com');
  });

  it('posts a forgot-password request and accepts the 202 acknowledgement', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ status: 'received' }, 202));

    const result = await authAPI.forgotPassword({ email: '  Ada@Example.com ' });

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/forgot-password');
    expect(JSON.parse(lastRequest().init?.body as string)).toEqual({
      email: 'Ada@Example.com',
    });
    expect(result).toEqual({ status: 'received' });
  });

  it('passes the reset token as a query parameter', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ email: 'ada@example.com', display_name: 'Ada' })
    );

    const preview = await authAPI.passwordResetPreview('abc.def');

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/password-reset?token=abc.def');
    expect(preview.display_name).toBe('Ada');
  });

  it('refuses a too-short password before resetting', () => {
    expect(() => authAPI.resetPassword({ token: 'abc', password: 'short' })).toThrow(
      ValidationError
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('resets the password and returns the principal', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(principal));

    const result = await authAPI.resetPassword({ token: 'abc', password: 'a-long-enough-pw' });

    expect(lastRequest().url).toBe('http://localhost:3100/api/auth/password-reset');
    expect(result.email).toBe('ada@example.com');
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

    const result = await accessRequestsAPI.approve(request.id, {
      platform_admin: false,
      grant_demo_workspace: true,
      workspace_name: 'Acme',
    });

    const { url, init } = lastRequest();
    expect(url).toBe(`http://localhost:3100/api/access-requests/${request.id}/approve`);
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
