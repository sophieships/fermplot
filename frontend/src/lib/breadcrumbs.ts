const ID_SEGMENT = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^\d+$/i;

const SEGMENT_LABELS: Record<string, string> = {
  admin: 'Admin',
  'access-requests': 'Access requests',
  analytics: 'Analytics',
  compare: 'Compare',
  'data-library': 'Data library',
  metrics: 'Metrics',
  reports: 'Reports',
  runs: 'Runs',
  settings: 'Settings',
  'agent-credentials': 'Agent credentials',
  upload: 'Upload',
};

const NON_ROUTE_SEGMENTS = new Set(['admin', 'settings']);

export interface Crumb {
  label: string;
  href?: string;
}

function sentenceCase(segment: string): string {
  const words = segment.replace(/-/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Until `resolvedIdLabel` arrives the id crumb is left out rather than shown raw. */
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
      label: SEGMENT_LABELS[segment] ?? sentenceCase(segment),
      ...(NON_ROUTE_SEGMENTS.has(segment) ? {} : { href }),
    });
  }

  // An empty trail would leave the header with a bare separator.
  if (crumbs.length === 0) return [{ label: 'Dashboard' }];

  const last = crumbs[crumbs.length - 1];
  crumbs[crumbs.length - 1] = { label: last.label };
  return crumbs;
}
