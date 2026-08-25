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

  it('passes a client-side navigation through on the strength of the cookie alone', () => {
    // The contract with backend/app/api/endpoints/auth.py `_set_session_cookies`:
    // the access cookie's Max-Age comes from the *refresh* lifetime, so it is
    // still here after the token inside it lapses. This check must therefore
    // let the request reach the app — where one /auth/refresh repairs the
    // session — instead of reading a lapsed token as a sign-out. The refresh
    // cookie is scoped to /api/auth and is never sent with a request like this
    // one, so it is not available to check as well.
    expect(redirectTarget('/runs/abc?tab=data&_rsc=1f2e3d', { cookie: true })).toBeNull();
  });

  it('keeps Next internals out of the next it hands the login page', () => {
    // A client-side navigation asks for its destination with `_rsc` appended;
    // returning to that URL after sign-in would serve a payload, not a page.
    expect(redirectTarget('/runs/abc?tab=data&_rsc=1f2e3d')).toBe(
      '/login?next=%2Fruns%2Fabc%3Ftab%3Ddata'
    );
    expect(redirectTarget('/runs/abc?_rsc=1f2e3d')).toBe('/login?next=%2Fruns%2Fabc');
  });

  it('leaves a visitor with a cookie on /login alone (the page handles it)', () => {
    // A dead cookie plus a middleware bounce to /runs would loop with the
    // login page; the page itself moves a live session on and keeps ?next=.
    expect(redirectTarget('/login', { cookie: true })).toBeNull();
    expect(redirectTarget('/login?next=%2Fruns', { cookie: true })).toBeNull();
  });

  it('leaves the public routes alone with or without the cookie', () => {
    for (const path of [
      '/login',
      '/request-access',
      '/invite/accept?token=abc',
      '/forgot-password',
      '/reset-password?token=abc',
      '/api/auth/me',
      '/api/runs',
      '/_next/static/chunk.js',
      '/favicon.ico',
      '/apple-touch-icon.png',
      '/brand/fermplot-mark.svg',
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

    vi.stubEnv('NEXT_PUBLIC_AUTH_MODE', '');
    expect(redirectTarget('/runs')).toBeNull();
  });
});
