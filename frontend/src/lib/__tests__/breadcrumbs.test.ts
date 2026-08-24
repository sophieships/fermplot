import { describe, expect, it } from 'vitest';
import { breadcrumbSegments } from '../breadcrumbs';

function labels(pathname: string, override?: string | null): string[] {
  return breadcrumbSegments(pathname, override).map((segment) => segment.label);
}

describe('breadcrumbSegments', () => {
  it('names the root route Dashboard', () => {
    expect(breadcrumbSegments('/')).toEqual([{ label: 'Dashboard', href: null }]);
  });

  it('uses the navigation labels rather than a casing rule', () => {
    // "Data Library" is title case in the sidebar and "Access requests" is sentence case;
    // one transform cannot produce both, which is why the labels are a table.
    expect(labels('/data-library')).toEqual(['Data Library']);
    expect(labels('/data-library/metrics')).toEqual(['Data Library', 'Metrics']);
    expect(labels('/admin/access-requests')).toEqual(['Admin', 'Access requests']);
    expect(labels('/analytics/compare')).toEqual(['Analytics', 'Compare']);
  });

  it('shows an unnamed run as a truncated id, with the hyphens intact', () => {
    expect(labels('/runs/4f7587a0-8f7c-4454-9d0e-2a4e2b6b7c11')).toEqual(['Runs', '4f7587a0…']);
  });

  it('prefers a title the page published for its own segment', () => {
    expect(labels('/runs/4f7587a0-8f7c-4454-9d0e-2a4e2b6b7c11', 'Fed-batch 12')).toEqual([
      'Runs',
      'Fed-batch 12',
    ]);
  });

  it('links ancestors that have a page, and never the current crumb', () => {
    expect(breadcrumbSegments('/runs/abc')).toEqual([
      { label: 'Runs', href: '/runs' },
      { label: 'Abc', href: null },
    ]);
    // /admin groups the operator routes in the URL but has no page of its own.
    expect(breadcrumbSegments('/admin/access-requests')[0]).toEqual({
      label: 'Admin',
      href: null,
    });
  });

  it('falls back to sentence case for a route it does not know', () => {
    expect(labels('/quality-review')).toEqual(['Quality review']);
  });
});
