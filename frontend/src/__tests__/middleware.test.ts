// @vitest-environment node
//
// happy-dom's Headers treats `cookie` as a forbidden request header and drops
// it, which would make every "with cookie" case below look cookieless. The
// middleware runs in Node/edge anyway.
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ACCESS_COOKIE, middleware } from '../middleware';

function request(path: string, { cookie = false }: { cookie?: boolean } = {}): NextRequest {
  const headers = new Headers();
  if (cookie) headers.set('cookie', `${ACCESS_COOKIE}=token`);
  return new NextRequest(new URL(path, 'https://beta.fermplot.com'), { headers });
}

function redirectTarget(path: string, options?: { cookie?: boolean }): string | null {
  const response = middleware(request(path, options));
  const location = response.headers.get('location');
  if (!location) return null;
  const url = new URL(location);
  return `${url.pathname}${url.search}`;
}

describe('middleware', () => {
  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'jwt');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('sends a cookieless visitor on a workspace route to /login with next', () => {
    expect(redirectTarget('/runs/abc?tab=data')).toBe('/login?next=%2Fruns%2Fabc%3Ftab%3Ddata');
    expect(redirectTarget('/')).toBe('/login?next=%2F');
  });

  it('passes a visitor with the cookie through', () => {
    expect(redirectTarget('/runs', { cookie: true })).toBeNull();
    expect(redirectTarget('/', { cookie: true })).toBeNull();
  });

  it('sends a signed-in visitor on /login to /runs', () => {
    expect(redirectTarget('/login', { cookie: true })).toBe('/runs');
  });

  it('leaves the public routes alone with or without the cookie', () => {
    for (const path of [
      '/login',
      '/request-access',
      '/invite/accept?token=abc',
      '/api/auth/me',
      '/api/runs',
      '/_next/static/chunk.js',
      '/favicon.ico',
      '/fermplot_logo.png',
      '/some-asset.webmanifest',
    ]) {
      expect(redirectTarget(path), path).toBeNull();
    }
    expect(redirectTarget('/request-access', { cookie: true })).toBeNull();
  });

  it('does not confuse a look-alike path with a public prefix', () => {
    expect(redirectTarget('/loginator')).toBe('/login?next=%2Floginator');
    expect(redirectTarget('/apis')).toBe('/login?next=%2Fapis');
  });

  it('is inert outside jwt mode', () => {
    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', 'disabled');
    expect(redirectTarget('/runs')).toBeNull();
    expect(redirectTarget('/login', { cookie: true })).toBeNull();

    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', '');
    expect(redirectTarget('/runs')).toBeNull();
  });
});
