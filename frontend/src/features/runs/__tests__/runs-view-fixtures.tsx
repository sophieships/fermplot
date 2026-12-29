import { vi } from 'vitest';
import { type RecordedRequest, stubApiFetch } from '@/__tests__/fetch-stub';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import type { TestUser } from '@/__tests__/test-auth';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import RunsView from '../runs-view';

export const RUNS = '/api/runs';
export const RUN = '/api/runs/{run_id}';
export const FACETS = '/api/runs/facets';
export const SUMMARY = '/api/runs/summary';
export const METRICS = '/api/metrics';

export const runNamed = (name: string, overrides: Partial<RunListItem> = {}) =>
  runListItemFixture({ id: name.toLowerCase().replaceAll(' ', '-'), name, ...overrides });

export const emptyFacets = { facets: emptyRunFacets, total: 0 };
export const emptySummary = { sparkline_metric: null, columns: [], runs: [] };

export const listPage = (runs: RunListItem[], { total = runs.length, offset = 0 } = {}) => ({
  runs,
  total,
  limit: 50,
  offset,
});

/** Answers the list by the requested offset with one row out of `total`. */
export const oneRowPages =
  (total: number, rowAt: (offset: number) => RunListItem) =>
  ({ query }: RecordedRequest) => {
    const offset = Number(query.get('offset'));
    return listPage([rowAt(offset)], { total, offset });
  };

/** Serves a workspace holding these runs, with no facet, summary, metric or unit. */
export function serveRuns(...runs: RunListItem[]) {
  const api = stubApiFetch();
  api.on('get', RUNS, listPage(runs));
  api.on('get', FACETS, emptyFacets);
  api.on('get', SUMMARY, emptySummary);
  api.on('get', METRICS, { metrics: [], total: 0, limit: 200, offset: 0 });
  api.on('get', '/api/units', []);
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
  return api;
}

export function renderRuns(search = '', auth: TestUser = {}) {
  return renderWithProviders(<RunsView />, {
    auth: { role: 'admin', ...auth },
    url: search ? `/runs?${search}` : '/runs',
  });
}

/** Gives the page a working store: the shared setup stubs one that keeps nothing. */
export function stubStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => store.set(key, value),
    removeItem: (key: string) => store.delete(key),
    clear: () => store.clear(),
  });
  return store;
}
