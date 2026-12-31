// Under the jwt auth mode a 401 usually means the access cookie expired: the client
// refreshes once and retries, and goes to /login only when the refresh is refused.

import { z } from 'zod';
import { authMode, oidcMode } from '@/lib/auth-mode';
import { removeSignedInStorage } from '@/lib/storage';
import { type APIError, NetworkError, TimeoutError } from './errors';
import { problemDetail } from './problem';

const AUTH_ROUTE_PREFIXES = [
  '/login',
  '/request-access',
  '/invite',
  '/forgot-password',
  '/reset-password',
  '/demo',
] as const;

// Endpoints whose 401 is an answer, not an expired session: refreshing on a refused login
// would turn "wrong password" into a redirect, and on a refused refresh would loop.
const NO_REFRESH_ENDPOINTS = [
  '/auth/login',
  '/auth/refresh',
  '/auth/logout',
  '/auth/accept-invite',
  '/auth/request-access',
  '/auth/invite',
  '/auth/forgot-password',
  '/auth/password-reset',
  '/auth/demo',
] as const;

const PLACEHOLDER_ORIGIN = 'http://placeholder.invalid';

export function sessionAuthEnabled(): boolean {
  return authMode() === 'jwt';
}

export function isAuthRoute(pathname: string): boolean {
  return AUTH_ROUTE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
  );
}

export function oidcResult(): string | null {
  if (!oidcMode() || typeof window === 'undefined' || window.location.pathname !== '/login')
    return null;
  return new URLSearchParams(window.location.search).get('oidc');
}

/**
 * Whether a 401 from this URL triggers one refresh-and-retry. Matched on the path suffix:
 * `baseURL` may be relative (`/api`) or absolute, and tests pass either.
 */
export function shouldAttemptRefresh(url: string): boolean {
  if (!sessionAuthEnabled()) return false;
  if (!URL.canParse(url, PLACEHOLDER_ORIGIN)) return false;
  const { pathname } = new URL(url, PLACEHOLDER_ORIGIN);
  // Linking returns to login with a live session even if the access token expired at the provider.
  if (typeof window !== 'undefined' && isAuthRoute(window.location.pathname)) {
    return oidcResult() !== null && pathname.endsWith('/auth/me');
  }
  return !NO_REFRESH_ENDPOINTS.some((endpoint) => pathname.endsWith(endpoint));
}

/**
 * The request carried no access cookie. That cookie lives as long as the refresh cookie
 * (`backend/app/api/session_cookies.py`), so a refresh would only be refused.
 */
export function sentNoSession(error: APIError): boolean {
  return problemDetail(error.body, z.string()) === 'Missing session token';
}

export function loginHref(next: string | null): string {
  return next && next !== '/login' ? `/login?next=${encodeURIComponent(next)}` : '/login';
}

/**
 * Checked after the URL parser has normalised it, as the browser will: the parser drops tabs
 * and newlines, reads a backslash as `/` and resolves dot segments, so `/\t/evil.example` and
 * `/.//evil.example` both become `//evil.example`.
 */
export function safeNextPath(candidate: string | null | undefined, fallback = '/runs'): string {
  if (!candidate?.startsWith('/') || !URL.canParse(candidate, PLACEHOLDER_ORIGIN)) {
    return fallback;
  }
  const target = new URL(candidate, PLACEHOLDER_ORIGIN);
  if (
    target.origin !== PLACEHOLDER_ORIGIN ||
    target.pathname.startsWith('//') ||
    isAuthRoute(target.pathname)
  ) {
    return fallback;
  }
  return `${target.pathname}${target.search}${target.hash}`;
}

const REFRESH_TIMEOUT_MS = 30_000;

let inflightRefresh: Promise<boolean> | null = null;

function refreshTransportFailure(error: unknown): Error {
  if (error instanceof DOMException && error.name === 'TimeoutError') {
    return new TimeoutError(
      `Session refresh timed out after ${REFRESH_TIMEOUT_MS}ms`,
      REFRESH_TIMEOUT_MS
    );
  }
  return new NetworkError('Session refresh failed', error);
}

/**
 * Rotate the session cookies once however many callers ask: parallel 401s share one
 * promise. Raw `fetch`, because `apiClient` would re-enter the 401 handling this serves.
 * `true` refreshed, `false` the server refused, and it throws when the server was never
 * reached or answered 503 or 429: none of them says the session ended.
 */
export function refreshSession(): Promise<boolean> {
  if (inflightRefresh) return inflightRefresh;
  inflightRefresh = (async () => {
    let response: Response;
    try {
      response = await fetch('/api/auth/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // Every 401'd request awaits this one promise, so a hung refresh would hang all of them.
        signal: AbortSignal.timeout(REFRESH_TIMEOUT_MS),
      });
    } catch (error) {
      throw refreshTransportFailure(error);
    } finally {
      inflightRefresh = null;
    }
    if (response.status === 503 || response.status === 429) {
      throw new NetworkError('Session refresh is unavailable');
    }
    return response.ok;
  })();
  return inflightRefresh;
}

/**
 * Hard navigation, not the router: this runs outside any React tree, and a reload drops the
 * dead session's query caches. No-op on the auth routes, so a 401 on /login never loops.
 */
export function redirectToLogin(expired: boolean): void {
  if (!sessionAuthEnabled() || typeof window === 'undefined') return;
  const { pathname, search } = window.location;
  if (isAuthRoute(pathname)) return;
  removeSignedInStorage();
  const href = loginHref(`${pathname}${search}`);
  window.location.assign(expired ? href + '&expired=1' : href);
}

export function resetSessionRefreshForTests(): void {
  inflightRefresh = null;
}
