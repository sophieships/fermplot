import { readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { workspaceSafeHref } from '../workspace-safe-href';

const dashboardDir = path.resolve(__dirname, '../../app/(dashboard)');

function dashboardPageRoutes(): string[] {
  return readdirSync(dashboardDir, { recursive: true, encoding: 'utf8' })
    .filter((file) => path.basename(file) === 'page.tsx')
    .map((file) => {
      const dir = path.dirname(file).split(path.sep).join('/');
      return dir === '.' ? '/' : `/${dir}`;
    });
}

describe('workspaceSafeHref', () => {
  it.each([
    ['/runs/9f1c', '/runs'],
    ['/boards/9f1c', '/boards'],
    ['/artifacts/9f1c', '/artifacts'],
    ['/reports/9f1c', '/reports'],
    ['/experiments/9f1c/imports', '/experiments'],
    ['/templates', '/templates'],
    ['/data-library/metrics', '/data-library/metrics'],
    ['/data-library/source-profiles/9f1c', '/data-library/source-profiles'],
    ['/settings/agent-credentials', '/settings/agent-credentials'],
    ['/admin/access-requests', '/admin/access-requests'],
    ['/analytics/compare', '/analytics/compare'],
    ['/settings', '/'],
    ['/', '/'],
  ])('sends a switch from %s to %s', (pathname, expected) => {
    expect(workspaceSafeHref(pathname)).toBe(expected);
  });

  it.each(['/login', '/invite/accept', '/demo'])('leaves the auth page %s in place', (pathname) => {
    expect(workspaceSafeHref(pathname)).toBeNull();
  });

  it('keeps every static dashboard page and sends every detail page to a static page', () => {
    const routes = dashboardPageRoutes();
    const staticRoutes = routes.filter((route) => !route.includes('['));
    expect(routes.length).toBeGreaterThan(staticRoutes.length);

    for (const route of routes) {
      const concrete = route.replace(/\[[^\]]+\]/g, 'other-workspace-object');
      const landing = workspaceSafeHref(concrete);
      if (route.includes('[')) {
        expect(staticRoutes, `${route} lands on ${landing}`).toContain(landing);
        expect(landing).not.toBe('/');
      } else {
        expect(landing).toBe(route);
      }
    }
  });
});
