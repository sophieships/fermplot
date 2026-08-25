/**
 * The header's trail, derived from the route.
 *
 * This replaces a single title string built by lower-casing the pathname and replacing its
 * first hyphen, which read `/analytics/compare` as "Analytics/compare" and could not name
 * a record at all. A trail is the honest shape: nested routes have a parent worth going
 * back to, and the reader should be able to click it.
 */

/** A uuid or a bare integer — an opaque record id, never a label. */
const ID_SEGMENT = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^\d+$/i;

/**
 * Labels for the segments the app actually routes to.
 *
 * The sidebar spells the same destinations the same way on purpose: a header reading
 * "Access Requests" over a nav reading "Access requests" is drift a reader has to resolve.
 */
const SEGMENT_LABELS: Record<string, string> = {
  admin: 'Admin',
  'access-requests': 'Access Requests',
  analytics: 'Analytics',
  compare: 'Compare',
  'data-library': 'Data Library',
  equipment: 'Equipment',
  metrics: 'Metrics',
  projects: 'Projects',
  reports: 'Reports',
  runs: 'Runs',
  team: 'Team',
  upload: 'Upload',
};

/** Segments that group routes without being one. `/admin` has no page to link to. */
const NON_ROUTE_SEGMENTS = new Set(['admin']);

export interface Crumb {
  label: string;
  /** Where the crumb goes. Absent on the current page, and on a segment with no route. */
  href?: string;
}

function titleCase(segment: string): string {
  return segment
    .split('-')
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

/**
 * The trail for `pathname`, ending in the current page.
 *
 * `resolvedIdLabel` is the human name the page has published for the record its url ends
 * in — a run's name on `/runs/<uuid>`, see `usePublishBreadcrumbTitle`. Until it arrives
 * the id crumb is left out rather than shown raw: "Runs" alone for a moment is true, and a
 * flash of `4f7587a0-8f7c-…` is only noise.
 *
 * A query string is tolerated and ignored — `/runs/<id>?tab=data` is the same page as
 * `/runs/<id>`, and tab state belongs to the page, not to the trail.
 */
export function buildBreadcrumbs(pathname: string, resolvedIdLabel?: string | null): Crumb[] {
  const [path = ''] = pathname.split(/[?#]/);
  const segments = path.split('/').filter(Boolean);
  if (segments.length === 0) return [{ label: 'Dashboard' }];

  const label = resolvedIdLabel?.trim();
  const crumbs: Crumb[] = [];
  let href = '';

  for (const segment of segments) {
    href += `/${segment}`;
    if (ID_SEGMENT.test(segment)) {
      if (label) crumbs.push({ label, href });
      continue;
    }
    crumbs.push({
      label: SEGMENT_LABELS[segment] ?? titleCase(segment),
      ...(NON_ROUTE_SEGMENTS.has(segment) ? {} : { href }),
    });
  }

  // Nothing but an unresolved id: no route does that today, but an empty trail would
  // leave the header with a bare separator, so it falls back to the app's root.
  if (crumbs.length === 0) return [{ label: 'Dashboard' }];

  // The page you are on is not a place to navigate to.
  const last = crumbs[crumbs.length - 1];
  crumbs[crumbs.length - 1] = { label: last.label };
  return crumbs;
}
