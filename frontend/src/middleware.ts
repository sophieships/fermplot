import { type NextRequest, NextResponse } from 'next/server';

/** The backend's access cookie name (`backend/app/core/auth.py`, JWT_ACCESS_COOKIE). */
export const ACCESS_COOKIE = 'fermplot_access';

const PUBLIC_PREFIXES = [
  '/login',
  '/request-access',
  '/invite',
  '/forgot-password',
  '/reset-password',
  '/demo',
  '/api',
  '/_next',
] as const;
const PUBLIC_FILES = ['/favicon.ico'] as const;

function sessionAuthEnabled(): boolean {
  return process.env.NEXT_PUBLIC_AUTH_MODE === 'jwt';
}

/**
 * The `next` path for /login. `_rsc` is dropped: a bounced client-side navigation carries
 * Next's RSC cache-buster, and keeping it lands on a URL that answers with a payload, not a page.
 */
function nextParam(url: URL): string {
  const params = new URLSearchParams(url.search);
  params.delete('_rsc');
  const search = params.toString();
  return search ? `${url.pathname}?${search}` : url.pathname;
}

function isPublicPath(pathname: string): boolean {
  if (PUBLIC_FILES.includes(pathname as (typeof PUBLIC_FILES)[number])) return true;
  if (PUBLIC_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`))) {
    return true;
  }
  return /\.[a-z0-9]+$/i.test(pathname);
}

/**
 * Cookie presence, not validity: verifying the signature here would put JWT_SECRET in the
 * frontend image. An expired-but-present cookie reaches the app, where the API client refreshes
 * once; that holds only because the backend sets this cookie's Max-Age from the refresh lifetime.
 */
export function middleware(request: NextRequest): NextResponse {
  if (!sessionAuthEnabled()) return NextResponse.next();

  const { pathname } = request.nextUrl;
  // No /login -> /runs bounce for a cookie holder: the cookie may be dead, and a dead cookie
  // plus that bounce is a loop with the login page.
  if (isPublicPath(pathname)) return NextResponse.next();
  if (request.cookies.has(ACCESS_COOKIE)) return NextResponse.next();

  const loginUrl = new URL('/login', request.url);
  loginUrl.searchParams.set('next', nextParam(request.nextUrl));
  return NextResponse.redirect(loginUrl);
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'],
};
