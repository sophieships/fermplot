import { isAuthRoute } from '@/lib/api/auth-session';

// Every page under app/(dashboard) whose path has no dynamic segment. A workspace switch
// walks the current path up to the nearest of these, so it never stays on a page that
// names an object from the previous workspace.
const STATIC_DASHBOARD_ROUTES = new Set([
  '/',
  '/admin/access-requests',
  '/analytics',
  '/analytics/compare',
  '/artifacts',
  '/boards',
  '/data-library',
  '/data-library/metrics',
  '/data-library/source-profiles',
  '/experiments',
  '/reports',
  '/runs',
  '/settings/agent-credentials',
  '/settings/audit-log',
  '/templates',
  '/upload',
]);

/** Where a workspace switch from `pathname` lands; `null` leaves an auth page in place. */
export function workspaceSafeHref(pathname: string): string | null {
  if (isAuthRoute(pathname)) return null;
  const segments = pathname.split('/').filter(Boolean);
  for (let depth = segments.length; depth > 0; depth -= 1) {
    const candidate = `/${segments.slice(0, depth).join('/')}`;
    if (STATIC_DASHBOARD_ROUTES.has(candidate)) return candidate;
  }
  return '/';
}
