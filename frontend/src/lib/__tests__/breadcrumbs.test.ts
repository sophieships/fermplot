import { describe, expect, it } from 'vitest';

import { buildBreadcrumbs } from '@/lib/breadcrumbs';

const RUN_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';

describe('buildBreadcrumbs', () => {
  it.each([
    ['/', [{ label: 'Dashboard' }]],
    ['/runs', [{ label: 'Runs' }]],
    ['/upload', [{ label: 'Upload' }]],
    ['/analytics', [{ label: 'Analytics' }]],
    ['/data-library', [{ label: 'Data Library' }]],
    ['/analytics/compare', [{ label: 'Analytics', href: '/analytics' }, { label: 'Compare' }]],
    [
      '/data-library/metrics',
      [{ label: 'Data Library', href: '/data-library' }, { label: 'Metrics' }],
    ],
    // `/admin` has no page of its own, so the grouping crumb is a label, not a link.
    ['/admin/access-requests', [{ label: 'Admin' }, { label: 'Access Requests' }]],
  ])('builds the trail for %s', (pathname, expected) => {
    expect(buildBreadcrumbs(pathname)).toEqual(expected);
  });

  it('names the run once its page has resolved the name', () => {
    expect(buildBreadcrumbs(`/runs/${RUN_ID}`, 'CHO-118-B4')).toEqual([
      { label: 'Runs', href: '/runs' },
      { label: 'CHO-118-B4' },
    ]);
  });

  it('leaves the id out until the name arrives, rather than showing the uuid', () => {
    expect(buildBreadcrumbs(`/runs/${RUN_ID}`)).toEqual([{ label: 'Runs' }]);
    expect(buildBreadcrumbs(`/runs/${RUN_ID}`, '   ')).toEqual([{ label: 'Runs' }]);
  });

  it('ignores the query string: a tab is not a place', () => {
    expect(buildBreadcrumbs(`/runs/${RUN_ID}?tab=data`, 'CHO-118-B4')).toEqual([
      { label: 'Runs', href: '/runs' },
      { label: 'CHO-118-B4' },
    ]);
    expect(buildBreadcrumbs('/data-library?page=3')).toEqual([{ label: 'Data Library' }]);
  });

  it('ignores a resolved label on a route with no id to replace', () => {
    expect(buildBreadcrumbs('/runs', 'CHO-118-B4')).toEqual([{ label: 'Runs' }]);
  });

  it('title-cases a route it has no label for', () => {
    expect(buildBreadcrumbs('/service-principals/audit-log')).toEqual([
      { label: 'Service Principals', href: '/service-principals' },
      { label: 'Audit Log' },
    ]);
  });

  it('never links the last crumb — it is the page you are on', () => {
    for (const pathname of ['/', '/runs', '/analytics/compare', '/admin/access-requests']) {
      const crumbs = buildBreadcrumbs(pathname);
      expect(crumbs[crumbs.length - 1].href).toBeUndefined();
    }
  });
});
