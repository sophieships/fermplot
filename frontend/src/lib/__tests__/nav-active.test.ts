import { describe, expect, it } from 'vitest';

import { activeNavUrl } from '@/lib/nav-active';

const NAV_URLS = [
  '/',
  '/runs',
  '/analytics/compare',
  '/analytics',
  '/upload',
  '/data-library',
  '/data-library/metrics',
  '/admin/access-requests',
];

describe('activeNavUrl', () => {
  it.each([
    ['/', '/'],
    ['/runs', '/runs'],
    ['/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '/runs'],
    ['/analytics', '/analytics'],
    ['/analytics/compare', '/analytics/compare'],
    ['/data-library', '/data-library'],
    ['/data-library/metrics', '/data-library/metrics'],
    ['/upload', '/upload'],
    ['/admin/access-requests', '/admin/access-requests'],
  ])('resolves %s to %s', (pathname, expected) => {
    expect(activeNavUrl(pathname, NAV_URLS)).toBe(expected);
  });

  it('never lets the dashboard claim another route', () => {
    expect(activeNavUrl('/settings', NAV_URLS)).toBeNull();
  });

  it('matches only whole segments', () => {
    expect(activeNavUrl('/runs-archive', NAV_URLS)).toBeNull();
  });

  it('returns null when no destination owns the route', () => {
    expect(activeNavUrl('/analytics/compare', [])).toBeNull();
  });
});
