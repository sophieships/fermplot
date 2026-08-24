/**
 * Header-breadcrumb labels derived from the pathname.
 *
 * The labels have to agree with the sidebar's, which is why they are a table rather than a
 * transform: the nav says "Data Library" but "Access requests", and no single casing rule
 * produces both. Anything absent from the table falls back to sentence case, which is the
 * right shape for a route added without touching this file.
 */
const SEGMENT_LABELS: Readonly<Record<string, string>> = {
  admin: 'Admin',
  'access-requests': 'Access requests',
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

/**
 * Routes an ancestor crumb may link to. `/admin` is deliberately absent: it groups the
 * operator pages in the URL but has no page of its own, and a crumb linking to a 404 is
 * worse than a crumb that is only a label.
 */
const LINKABLE_PATHS: ReadonlySet<string> = new Set([
  '/',
  '/analytics',
  '/data-library',
  '/runs',
  '/upload',
]);

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Characters of an opaque id kept when no human-readable name is available. */
const ID_PREFIX_LENGTH = 8;

export interface BreadcrumbSegment {
  label: string;
  /** The route this crumb links to, or null when it is a label only. */
  href: string | null;
}

function sentenceCase(segment: string): string {
  const spaced = segment.replaceAll('-', ' ').replaceAll('_', ' ').trim();
  if (spaced.length === 0) return segment;
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

function segmentLabel(segment: string): string {
  const known = SEGMENT_LABELS[segment];
  if (known) return known;
  // An id is shown truncated and whole — never run through the label transform, which
  // would turn the first hyphen of a UUID into a space and read as two mangled words.
  if (UUID_PATTERN.test(segment)) return `${segment.slice(0, ID_PREFIX_LENGTH)}…`;
  return sentenceCase(segment);
}

/**
 * The crumbs for `pathname`, outermost first.
 *
 * The dashboard is not prefixed onto every trail: the sidebar lists it as a sibling of
 * Runs and Analytics, not their parent, and a "Dashboard / Runs" crumb would assert a
 * hierarchy the navigation does not have.
 *
 * `lastSegmentLabel` replaces the label of the deepest crumb when a page has published a
 * real name for it (see `useBreadcrumbTitleOverride`); the derived label is used otherwise.
 */
export function breadcrumbSegments(
  pathname: string,
  lastSegmentLabel?: string | null
): BreadcrumbSegment[] {
  const parts = pathname.split('/').filter((part) => part.length > 0);
  if (parts.length === 0) return [{ label: 'Dashboard', href: null }];

  return parts.map((part, index) => {
    const href = `/${parts.slice(0, index + 1).join('/')}`;
    const isLast = index === parts.length - 1;
    return {
      label: isLast && lastSegmentLabel ? lastSegmentLabel : segmentLabel(part),
      // The current page is never a link to itself.
      href: !isLast && LINKABLE_PATHS.has(href) ? href : null,
    };
  });
}
