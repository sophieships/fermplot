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

/**
 * The path to return to after signing in, as this request's URL describes it.
 *
 * `_rsc` is dropped. A client-side navigation asks for its destination as an
 * RSC payload — `/runs/abc?tab=data&_rsc=1f2e3d` — and that is the URL this
 * middleware sees when it bounces one, so a naive `next` carries Next's
 * internal cache-busting parameter back into the address bar after sign-in and
 * lands the person on a URL that answers with a payload rather than a page.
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
 * That split only holds while the cookie outlives the token inside it, which is
 * why the backend sets this cookie's Max-Age from the *refresh* lifetime
 * (`backend/app/api/endpoints/auth.py` `_set_session_cookies`). It is the only
 * session evidence reachable here — the refresh cookie is path-scoped to
 * `/api/auth` and is never sent with a page or RSC request — so a cookie that
 * expired with its access token made every client-side navigation after the
 * token lapsed a redirect to /login, for a session one refresh would have
 * repaired. Do not shorten it back.
 *
 * Gated on NEXT_PUBLIC_AUTH_MODE=jwt so `disabled`-mode development, which
 * has no cookie to check, keeps working unchanged.
 */
export function middleware(request: NextRequest): NextResponse {
  if (!sessionAuthEnabled()) return NextResponse.next();

  const { pathname } = request.nextUrl;
  // No /login -> /runs bounce for a visitor who carries a cookie: the cookie
  // may be dead, and a dead cookie plus that bounce is a loop with the login
  // page. The login page itself sends an already-signed-in visitor on, and
  // keeps ?next= while doing so.
  if (isPublicPath(pathname)) return NextResponse.next();
  if (request.cookies.has(ACCESS_COOKIE)) return NextResponse.next();

  const loginUrl = new URL('/login', request.url);
  loginUrl.searchParams.set('next', nextParam(request.nextUrl));
  return NextResponse.redirect(loginUrl);
}

export const config = {
  // Everything except Next's internals and static files; the function above
  // re-checks the public list so a change there needs no matcher edit.
  matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'],
};
