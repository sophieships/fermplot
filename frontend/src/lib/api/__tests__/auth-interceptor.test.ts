// @vitest-environment happy-dom

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { withTabStorage } from '@/__tests__/session-storage';
import { setAuthMode } from '@/lib/auth-mode';
import {
  isAuthRoute,
  loginHref,
  resetSessionRefreshForTests,
  safeNextPath,
  shouldAttemptRefresh,
} from '../auth-session';
import { apiClient } from '../client';
import { APIError, NetworkError, TimeoutError } from '../errors';

const fetchMock = vi.fn();
global.fetch = fetchMock;

const assign = vi.fn();
const location = {
  origin: 'http://localhost:3100',
  pathname: '/runs/abc',
  search: '?tab=data',
  assign,
};
Object.defineProperty(window, 'location', { value: location, writable: true });

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function unauthorized(): Response {
  return json({ detail: 'Invalid session token' }, 401);
}

function calledUrls(): string[] {
  return fetchMock.mock.calls.map(([url]) => String(url));
}

beforeEach(() => {
  setAuthMode('jwt');
  fetchMock.mockReset();
  assign.mockReset();
  location.pathname = '/runs/abc';
  location.search = '?tab=data';
  resetSessionRefreshForTests();
});

describe('refresh-once-on-401', () => {
  it('refreshes once and retries the original request on success', async () => {
    fetchMock
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(json({ id: 'principal' }))
      .mockResolvedValueOnce(json({ ok: true }));

    const result = await apiClient.get<{ ok: boolean }>('/runs');

    expect(result).toEqual({ ok: true });
    expect(calledUrls()).toEqual([
      'http://localhost:3100/api/runs',
      '/api/auth/refresh',
      'http://localhost:3100/api/runs',
    ]);
    expect(assign).not.toHaveBeenCalled();
  });

  it('redirects to /login with the current location when the refresh is refused', async () => {
    fetchMock
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(json({ detail: { code: 'invalid_refresh_token' } }, 401));

    await expect(apiClient.get('/runs')).rejects.toBeInstanceOf(APIError);

    expect(assign).toHaveBeenCalledWith('/login?next=%2Fruns%2Fabc%3Ftab%3Ddata');
  });

  it('goes to /login without a refresh when the request carried no session', async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: 'Missing session token' }, 401));

    await expect(apiClient.get('/runs')).rejects.toBeInstanceOf(APIError);

    expect(calledUrls()).toEqual(['http://localhost:3100/api/runs']);
    expect(assign).toHaveBeenCalledWith('/login?next=%2Fruns%2Fabc%3Ftab%3Ddata');
  });

  it('marks a refused workspace request as an expired session on return to sign-in', async () => {
    apiClient.setActiveWorkspace('workspace');
    try {
      fetchMock.mockResolvedValueOnce(json({ detail: 'Missing session token' }, 401));
      await expect(apiClient.get('/runs')).rejects.toBeInstanceOf(APIError);
      const target = new URL(assign.mock.calls[0][0], location.origin);
      expect(target.searchParams.get('expired')).toBe('1');
      expect(target.searchParams.get('next')).toBe('/runs/abc?tab=data');
    } finally {
      apiClient.setActiveWorkspace(null);
    }
  });

  it('removes the signed-in entries of a session whose refresh was refused', async () => {
    const tab = new Map([
      ['fermplot.signed-in.alice:ws-1.command.source_files.split.s1', '{"key":"k"}'],
      ['other-tab-state', '1'],
    ]);
    fetchMock
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(json({ detail: { code: 'invalid_refresh_token' } }, 401));

    await withTabStorage(tab, () => expect(apiClient.get('/runs')).rejects.toThrow());

    expect([...tab.keys()]).toEqual(['other-tab-state']);
  });

  it('stays signed in and reports a network error when the refresh cannot be sent', async () => {
    fetchMock
      .mockResolvedValueOnce(unauthorized())
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(apiClient.get('/runs', { retry: { times: 1 } })).rejects.toBeInstanceOf(
      NetworkError
    );

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(assign).not.toHaveBeenCalled();
  });

  it.each([
    [503, 'auth_service_busy'],
    [429, 'rate_limited'],
  ])(
    'stays signed in, keeping the tab, when refresh answers %s and recovers once it ends',
    async (status, code) => {
      const held = 'fermplot.signed-in.alice:ws-1.command.source_files.split.s1';
      const tab = new Map([[held, '{"key":"k"}']]);
      let busy = true;
      fetchMock.mockImplementation((url: string) => {
        if (String(url).endsWith('/auth/refresh')) {
          return Promise.resolve(
            busy ? json({ detail: { code } }, status) : json({ id: 'principal' })
          );
        }
        return Promise.resolve(busy ? unauthorized() : json({ ok: true }));
      });

      const callers = await withTabStorage(tab, () =>
        Promise.allSettled([
          apiClient.get('/runs', { retry: { times: 1 } }),
          apiClient.get('/runs', { retry: { times: 1 } }),
        ])
      );

      for (const caller of callers) {
        expect(caller.status).toBe('rejected');
        expect(caller.status === 'rejected' && caller.reason).toBeInstanceOf(NetworkError);
      }
      expect(assign).not.toHaveBeenCalled();
      expect([...tab.keys()]).toEqual([held]);

      busy = false;
      await expect(apiClient.get('/runs')).resolves.toEqual({ ok: true });
      expect(assign).not.toHaveBeenCalled();
    }
  );

  it('stays signed in and reports a timeout when the refresh times out', async () => {
    fetchMock
      .mockResolvedValueOnce(unauthorized())
      .mockRejectedValueOnce(new DOMException('The operation timed out', 'TimeoutError'));

    await expect(apiClient.get('/runs', { retry: { times: 1 } })).rejects.toBeInstanceOf(
      TimeoutError
    );

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(assign).not.toHaveBeenCalled();
  });

  it('shares one refresh across concurrent 401s', async () => {
    let resolveRefresh: (response: Response) => void = () => undefined;
    const refreshGate = new Promise<Response>((resolve) => {
      resolveRefresh = resolve;
    });
    fetchMock.mockImplementation((url: string) => {
      if (String(url).endsWith('/auth/refresh')) return refreshGate;
      return Promise.resolve(
        fetchMock.mock.calls.filter(([u]) => String(u).endsWith('/api/runs')).length > 3
          ? json({ ok: true })
          : unauthorized()
      );
    });

    const pending = Promise.all([
      apiClient.get('/runs'),
      apiClient.get('/runs'),
      apiClient.get('/runs'),
    ]);
    // Let all three first attempts fail and queue on the refresh.
    await new Promise((resolve) => setTimeout(resolve, 0));
    resolveRefresh(json({ id: 'principal' }));
    await pending;

    expect(calledUrls().filter((url) => url.endsWith('/auth/refresh'))).toHaveLength(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it('passes a 401 from /auth/login through without refreshing', async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: { code: 'invalid_credentials' } }, 401));

    await expect(
      apiClient.post('/auth/login', { email: 'a@b.co', password: 'x' })
    ).rejects.toMatchObject({ status: 401 });

    expect(calledUrls()).toEqual(['http://localhost:3100/api/auth/login']);
    expect(assign).not.toHaveBeenCalled();
  });

  it('does not loop when the retried request is refused again', async () => {
    fetchMock
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(json({ id: 'principal' }))
      .mockResolvedValueOnce(unauthorized());

    await expect(apiClient.get('/runs')).rejects.toBeInstanceOf(APIError);

    expect(calledUrls().filter((url) => url.endsWith('/auth/refresh'))).toHaveLength(1);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(assign).toHaveBeenCalledWith('/login?next=%2Fruns%2Fabc%3Ftab%3Ddata');
  });

  it('neither refreshes nor redirects on an auth route', async () => {
    for (const pathname of [
      '/login',
      '/request-access',
      '/invite/accept',
      '/forgot-password',
      '/reset-password',
    ]) {
      fetchMock.mockReset();
      location.pathname = pathname;
      location.search = '';
      fetchMock.mockResolvedValueOnce(unauthorized());

      await expect(apiClient.get('/auth/me'), pathname).rejects.toBeInstanceOf(APIError);

      expect(calledUrls(), pathname).toEqual(['http://localhost:3100/api/auth/me']);
      expect(assign).not.toHaveBeenCalled();
    }
  });

  it('bounds the refresh call with a timeout signal', async () => {
    fetchMock.mockResolvedValueOnce(unauthorized()).mockResolvedValueOnce(unauthorized());

    await expect(apiClient.get('/runs')).rejects.toBeInstanceOf(APIError);

    const refreshCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/auth/refresh'));
    expect(refreshCall).toBeDefined();
    const init = refreshCall?.[1] as RequestInit;
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });

  it('leaves 401s alone outside jwt mode', async () => {
    setAuthMode('disabled');
    fetchMock.mockResolvedValueOnce(unauthorized());

    await expect(apiClient.get('/runs')).rejects.toBeInstanceOf(APIError);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('auth-session helpers', () => {
  it('classifies refreshable endpoints', () => {
    expect(shouldAttemptRefresh('http://localhost:3100/api/runs')).toBe(true);
    expect(shouldAttemptRefresh('/api/auth/me')).toBe(true);
    expect(shouldAttemptRefresh('/api/auth/refresh')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/logout')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/accept-invite')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/request-access')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/invite?token=x')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/forgot-password')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/password-reset')).toBe(false);
    expect(shouldAttemptRefresh('/api/auth/password-reset?token=x')).toBe(false);

    location.pathname = '/invite/accept';
    expect(shouldAttemptRefresh('/api/runs')).toBe(false);
    location.pathname = '/reset-password';
    expect(shouldAttemptRefresh('/api/runs')).toBe(false);
  });

  it('recognises the auth route group', () => {
    expect(isAuthRoute('/login')).toBe(true);
    expect(isAuthRoute('/invite/accept')).toBe(true);
    expect(isAuthRoute('/request-access')).toBe(true);
    expect(isAuthRoute('/forgot-password')).toBe(true);
    expect(isAuthRoute('/reset-password')).toBe(true);
    expect(isAuthRoute('/runs')).toBe(false);
    expect(isAuthRoute('/loginator')).toBe(false);
  });

  it('builds a login href that remembers where the user was', () => {
    expect(loginHref('/runs/abc?x=1')).toBe('/login?next=%2Fruns%2Fabc%3Fx%3D1');
    expect(loginHref(null)).toBe('/login');
    expect(loginHref('/login')).toBe('/login');
  });

  it('accepts only same-origin relative next paths', () => {
    expect(safeNextPath('/runs/abc')).toBe('/runs/abc');
    expect(safeNextPath('/analytics?x=1')).toBe('/analytics?x=1');
    expect(safeNextPath('https://evil.example')).toBe('/runs');
    expect(safeNextPath('//evil.example')).toBe('/runs');
    expect(safeNextPath('/\\evil.example')).toBe('/runs');
    expect(safeNextPath('/\t/evil.example')).toBe('/runs');
    expect(safeNextPath('/\n/evil.example')).toBe('/runs');
    expect(safeNextPath('/\\\t\\evil.example')).toBe('/runs');
    expect(safeNextPath('/.//evil.example')).toBe('/runs');
    expect(safeNextPath('/..//evil.example')).toBe('/runs');
    expect(safeNextPath('/%2e//evil.example')).toBe('/runs');
    expect(safeNextPath('/runs/./abc/../def')).toBe('/runs/def');
    expect(safeNextPath('/login')).toBe('/runs');
    expect(safeNextPath('/login?next=%2Fruns')).toBe('/runs');
    expect(safeNextPath(null)).toBe('/runs');
    expect(safeNextPath('')).toBe('/runs');
  });
});
