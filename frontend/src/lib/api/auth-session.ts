/**
 * Session-cookie plumbing shared by the API client and the auth provider.
 *
 * Under `NEXT_PUBLIC_AUTH_MODE=jwt` the backend issues a short-lived access
 * cookie and a longer refresh cookie. A 401 therefore usually means "the access
 * cookie expired", which one `POST /api/auth/refresh` repairs silently — so the
 * client retries once after a refresh, and only sends the user to /login when
 * the refresh itself is refused.
 */

const AUTH_ROUTE_PREFIXES = [
  '/login',
  '/request-access',
  '/invite',
  '/forgot-password',
  '/reset-password',
] as const;

// Endpoints whose own 401 is an answer, not an expired session. Refreshing on
// a refused login would turn "wrong password" into a redirect; refreshing on a
// refused refresh would loop.
const NO_REFRESH_ENDPOINTS = [
  '/auth/login',
  '/auth/refresh',
  '/auth/logout',
  '/auth/accept-invite',
  '/auth/request-access',
  '/auth/invite',
  '/auth/forgot-password',
  '/auth/password-reset',
] as const;

function apiBase(): string {
  return process.env.NEXT_PUBLIC_API_URL || '/api';
}

/** Whether this build talks to a backend that signs people in with cookies. */
export function sessionAuthEnabled(): boolean {
  return process.env.NEXT_PUBLIC_AUTH_MODE === 'jwt';
}

/** Whether a pathname belongs to the unauthenticated `(auth)` route group. */
export function isAuthRoute(pathname: string): boolean {
  return AUTH_ROUTE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
  );
}

/**
 * Whether a 401 from this request URL should trigger one refresh-and-retry.
 *
 * Matched on the path suffix rather than a full URL because `baseURL` may be
 * relative (`/api`) or absolute (`NEXT_PUBLIC_API_URL`), and tests pass either.
 */
export function shouldAttemptRefresh(url: string): boolean {
  if (!sessionAuthEnabled()) return false;
  // On the auth routes (/login, /request-access, /invite, /forgot-password,
  // /reset-password) the visitor is expected to be anonymous; refreshing there
  // would turn every visit into a refused refresh (a backend warning and a
  // rate-limit hit) for nothing.
  if (typeof window !== 'undefined' && isAuthRoute(window.location.pathname)) return false;
  let pathname: string;
  try {
    pathname = new URL(url, 'http://placeholder.invalid').pathname;
  } catch {
    return false;
  }
  return !NO_REFRESH_ENDPOINTS.some((endpoint) => pathname.endsWith(endpoint));
}

/** The sign-in URL that returns to `next` afterwards. */
export function loginHref(next: string | null): string {
  return next && next !== '/login' ? `/login?next=${encodeURIComponent(next)}` : '/login';
}

/**
 * Validate a `next` value read from the query string.
 *
 * Only a same-origin relative path starting with a single `/` is accepted:
 * `//evil.example` and `https://evil.example` are both how an open redirect on
 * a login page is built, and a backslash is how some browsers spell `//`.
 */
export function safeNextPath(candidate: string | null | undefined, fallback = '/runs'): string {
  if (!candidate) return fallback;
  if (!candidate.startsWith('/') || candidate.startsWith('//') || candidate.startsWith('/\\')) {
    return fallback;
  }
  if (isAuthRoute(candidate)) return fallback;
  return candidate;
}

const REFRESH_TIMEOUT_MS = 30_000;

let inflightRefresh: Promise<boolean> | null = null;

/**
 * Rotate the session cookies, once, however many callers ask at the same time.
 *
 * Ten parallel queries that all 401 when the access cookie expires must produce
 * one refresh, not ten: the first caller starts it, the rest await the same
 * promise. The raw `fetch` is deliberate — going through `apiClient` would
 * re-enter the 401 handling this function exists to serve.
 */
export function refreshSession(): Promise<boolean> {
  if (inflightRefresh) return inflightRefresh;
  inflightRefresh = (async () => {
    try {
      const response = await fetch(`${apiBase()}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // Every 401'd request awaits this one promise, so a hung refresh would
        // hang all of them; the timeout matches the client's default.
        signal: AbortSignal.timeout(REFRESH_TIMEOUT_MS),
      });
      return response.ok;
    } catch {
      return false;
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
}

/**
 * Send the browser to /login, remembering where it was.
 *
 * A hard navigation rather than the router: this runs from inside the API
 * client, outside any React tree, and a full reload is also what guarantees
 * every in-memory query cache from the dead session is dropped. No-op outside
 * jwt mode and on the auth routes themselves, so a 401 on /login never loops.
 */
export function redirectToLogin(): void {
  if (!sessionAuthEnabled() || typeof window === 'undefined') return;
  const { pathname, search } = window.location;
  if (isAuthRoute(pathname)) return;
  window.location.assign(loginHref(`${pathname}${search}`));
}

/** Test seam: forget an in-flight refresh between cases. */
export function resetSessionRefreshForTests(): void {
  inflightRefresh = null;
}
