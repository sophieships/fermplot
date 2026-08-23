import { type NextRequest, NextResponse } from 'next/server';

/**
 * Name of the backend's access cookie (backend/app/core/auth.py JWT_ACCESS_COOKIE).
 * httpOnly, so only server-side code such as this can see it.
 */
export const ACCESS_COOKIE = 'fermplot_access';

const PUBLIC_PREFIXES = [
  '/login',
  '/request-access',
  '/invite',
  '/forgot-password',
  '/reset-password',
  '/api',
  '/_next',
] as const;
const PUBLIC_FILES = ['/favicon.ico', '/fermplot_logo.png'] as const;

function sessionAuthEnabled(): boolean {
  return process.env.NEXT_PUBLIC_AUTH_MODE === 'jwt';
}

function isPublicPath(pathname: string): boolean {
  if (PUBLIC_FILES.includes(pathname as (typeof PUBLIC_FILES)[number])) return true;
  if (PUBLIC_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`))) {
    return true;
  }
  // Anything with an extension is a static asset (images, fonts, manifests),
  // not a page a person has to be signed in to see.
  return /\.[a-z0-9]+$/i.test(pathname);
}

/**
 * Decide, from the presence of the access cookie alone, whether a request may
 * reach the app or must go to /login first.
 *
 * Presence, not validity: verifying the signature here would put JWT_SECRET in
 * the frontend image. So an expired-but-present cookie still reaches the app,
 * where the API client's refresh-once-then-redirect handles it — the two
 * layers are deliberately complementary: this one spares a signed-out visitor
 * the flash of an empty shell, that one handles everything else.
 *
 * Gated on NEXT_PUBLIC_AUTH_MODE=jwt so `disabled`-mode development, which
 * has no cookie to check, keeps working unchanged.
 */
export function middleware(request: NextRequest): NextResponse {
  if (!sessionAuthEnabled()) return NextResponse.next();

  const { pathname, search } = request.nextUrl;
  // No /login -> /runs bounce for a visitor who carries a cookie: the cookie
  // may be dead, and a dead cookie plus that bounce is a loop with the login
  // page. The login page itself sends an already-signed-in visitor on, and
  // keeps ?next= while doing so.
  if (isPublicPath(pathname)) return NextResponse.next();
  if (request.cookies.has(ACCESS_COOKIE)) return NextResponse.next();

  const loginUrl = new URL('/login', request.url);
  loginUrl.searchParams.set('next', `${pathname}${search}`);
  return NextResponse.redirect(loginUrl);
}

export const config = {
  // Everything except Next's internals and static files; the function above
  // re-checks the public list so a change there needs no matcher edit.
  matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'],
};
