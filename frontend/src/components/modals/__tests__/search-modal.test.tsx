import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import type {
  RunFacetField,
  RunFacets,
  RunFacetsResponse,
  RunListItem,
  RunListResponse,
} from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';
import { SearchModal } from '../search-modal';

const mocks = vi.hoisted(() => ({
  closeModal: vi.fn(),
  enabled: vi.fn(),
  listExperiments: vi.fn(),
  listIngestions: vi.fn(),
  listMetrics: vi.fn(),
  listBoards: vi.fn(),
  listArtifacts: vi.fn(),
  listReports: vi.fn(),
}));

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ enabled: mocks.enabled, isLoading: false, error: null }),
}));
vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { list: mocks.listExperiments },
}));
vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { list: mocks.listMetrics } }));
vi.mock('@/lib/api/endpoints/ingestions', () => ({
  ingestionsAPI: { list: mocks.listIngestions },
}));
vi.mock('@/lib/api/endpoints/boards', () => ({ boardsAPI: { list: mocks.listBoards } }));
vi.mock('@/lib/api/endpoints/artifacts', () => ({ artifactsAPI: { list: mocks.listArtifacts } }));
vi.mock('@/lib/api/endpoints/reports', () => ({ reportsAPI: { list: mocks.listReports } }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

vi.mock('@/components/keyboard-shortcuts-provider', () => ({
  useKeyboardShortcuts: () => ({
    isModalOpen: (modalId: string) => modalId === 'search',
    closeModal: mocks.closeModal,
  }),
}));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), facets: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

const { runsAPI } = await import('@/lib/api/endpoints/runs');
const listRuns = vi.mocked(runsAPI.list);
const getFacets = vi.mocked(runsAPI.facets);

const EMPTY_FACET: RunFacetField = { buckets: [], missing_count: 0 };

function facetsResponse(fields: Partial<RunFacets> = {}): RunFacetsResponse {
  return {
    total: 0,
    facets: {
      program: EMPTY_FACET,
      site: EMPTY_FACET,
      scale_l: EMPTY_FACET,
      organism: EMPTY_FACET,
      product: EMPTY_FACET,
      model_key: EMPTY_FACET,
      operation_mode: EMPTY_FACET,
      campaign: EMPTY_FACET,
      seed: EMPTY_FACET,
      tags: EMPTY_FACET,
      ...fields,
    },
  };
}

function run(id: string, name: string): RunListItem {
  return {
    origin_ts_utc: null,
    origin_kind: null,
    duration_hours: null,
    id,
    name,
    status: RunStatus.COMPLETED,
    data_revision: '0',
    timezone: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    created_at: '2026-08-01T00:00:00Z',
    experiment_id: null,
    experiment_name: null,
    program: null,
    site: null,
    scale_l: null,
    organism: null,
    product: null,
    model_key: null,
    operation_mode: null,
    campaign: null,
    seed: null,
    tags: null,
  };
}

function runList(runs: RunListItem[]): RunListResponse {
  return { runs, total: runs.length, limit: 8, offset: 0 };
}

async function renderPalette() {
  const client = createTestQueryClient();
  const { router } = await renderAt(
    '/',
    <QueryClientProvider client={client}>
      <SearchModal />
    </QueryClientProvider>,
    { route: '/_dashboard' }
  );
  return { input: screen.getByRole('combobox') as HTMLInputElement, router };
}

function lastStoredHistory(): unknown {
  const [, written] = vi.mocked(window.localStorage.setItem).mock.lastCall ?? [];
  return JSON.parse(String(written));
}

/** Type into the palette input. `fireEvent` keeps the 250 ms debounce on real timers. */
function type(input: HTMLInputElement, value: string): void {
  fireEvent.change(input, { target: { value } });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(window.localStorage.getItem).mockReturnValue(null);
  getFacets.mockResolvedValue(facetsResponse());
  listRuns.mockResolvedValue(runList([]));
  mocks.enabled.mockReturnValue(true);
  mocks.listExperiments.mockResolvedValue({ experiments: [] });
  mocks.listIngestions.mockResolvedValue({ jobs: [] });
  mocks.listMetrics.mockResolvedValue({ metrics: [] });
  mocks.listBoards.mockResolvedValue({ items: [] });
  mocks.listArtifacts.mockResolvedValue({ items: [] });
  mocks.listReports.mockResolvedValue({ items: [] });
});

describe('SearchModal command palette', () => {
  it('debounces the run request and lists matching runs', async () => {
    listRuns.mockResolvedValue(runList([run('run-1', 'Fermentation 12')]));
    const { input } = await renderPalette();

    type(input, 'Ferm');
    type(input, 'Fermen');
    expect(listRuns).not.toHaveBeenCalled();

    expect(await screen.findByRole('option', { name: /Fermentation 12/ })).toBeInTheDocument();
    expect(listRuns).toHaveBeenCalledTimes(1);
    expect(listRuns).toHaveBeenCalledWith(
      { search: 'Fermen', limit: 8 },
      expect.objectContaining({ signal: expect.anything() })
    );
  });

  it('groups methanol matches by kind, keeps runs first, and opens each record', async () => {
    const study = 'FP-510 methanol setpoint optimization';
    const review = `${study}: process review`;
    listRuns.mockResolvedValue(runList([run('run-1', 'Methanol trial')]));
    mocks.listExperiments.mockResolvedValue({
      experiments: [{ id: 'experiment-1', name: study }],
    });
    mocks.listIngestions.mockResolvedValue({
      jobs: [{ id: 'job-1', filename: 'methanol.csv', run_id: 'run-2', run_name: 'Feed trial' }],
    });
    mocks.listMetrics.mockResolvedValue({
      metrics: [
        { code: 'methanol_conc', display_name: 'Methanol concentration' },
        { code: 'methanol_delivered', display_name: 'Methanol delivered' },
      ],
    });
    mocks.listBoards.mockResolvedValue({ items: [{ id: 'board-1', title: review }] });
    mocks.listArtifacts.mockResolvedValue({
      items: [{ id: 'artifact-1', title: 'FP-510 methanol overlay' }],
    });
    mocks.listReports.mockResolvedValue({ items: [{ id: 'report-1', title: review }] });
    const { input, router } = await renderPalette();

    type(input, ' methanol ');
    await waitFor(() =>
      expect(screen.getAllByRole('group').map((group) => group.getAttribute('aria-label'))).toEqual(
        ['Runs', 'Experiments', 'Ingestions', 'Metrics', 'Boards', 'Artifacts', 'Reports']
      )
    );
    for (const list of [
      mocks.listExperiments,
      mocks.listIngestions,
      mocks.listMetrics,
      mocks.listBoards,
      mocks.listArtifacts,
      mocks.listReports,
    ]) {
      expect(list).toHaveBeenCalledWith(
        { search: 'methanol', limit: 5 },
        expect.objectContaining({ signal: expect.anything() })
      );
    }
    for (const [group, label, href] of [
      ['Runs', 'Methanol trial completed', '/runs/run-1'],
      ['Experiments', study, '/experiments/experiment-1'],
      ['Ingestions', 'methanol.csv', '/data-library?ingestion=job-1'],
      ['Ingestions', 'Run: Feed trial', '/runs/run-2'],
      ['Metrics', 'Methanol concentration', '/data-library/metrics?metric=methanol_conc'],
      ['Metrics', 'Methanol delivered', '/data-library/metrics?metric=methanol_delivered'],
      ['Boards', review, '/boards/board-1'],
      ['Artifacts', 'FP-510 methanol overlay', '/artifacts/artifact-1'],
      ['Reports', review, '/reports/report-1'],
    ]) {
      fireEvent.click(
        within(screen.getByRole('group', { name: group })).getByRole('option', { name: label })
      );
      await waitFor(() => expect(router.state.location.href).toBe(href));
    }
  });

  it('omits results whose destination capability is disabled', async () => {
    mocks.enabled.mockReturnValue(false);
    mocks.listMetrics.mockResolvedValue({
      metrics: [{ code: 'methanol_conc', display_name: 'Methanol concentration' }],
    });
    const { input } = await renderPalette();

    type(input, 'methanol');
    expect(await screen.findByRole('option', { name: 'Methanol concentration' })).toBeVisible();
    expect(mocks.listBoards).not.toHaveBeenCalled();
    expect(mocks.listArtifacts).not.toHaveBeenCalled();
    expect(mocks.listReports).not.toHaveBeenCalled();
  });

  it('keeps matches from other kinds visible and retries a failed search', async () => {
    mocks.listMetrics.mockRejectedValue(new Error('Metric search unavailable'));
    mocks.listExperiments.mockResolvedValue({
      experiments: [{ id: 'experiment-1', name: 'Methanol study' }],
    });
    const { input } = await renderPalette();

    type(input, 'methanol');
    expect(await screen.findByText('Metric search unavailable')).toBeVisible();
    expect(await screen.findByRole('option', { name: 'Methanol study' })).toBeVisible();

    mocks.listMetrics.mockResolvedValue({
      metrics: [{ code: 'methanol_conc', display_name: 'Methanol concentration' }],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('option', { name: 'Methanol concentration' })).toBeVisible();
    expect(mocks.listExperiments).toHaveBeenCalledOnce();
  });

  it('navigates to the highlighted run on Enter after arrow keys', async () => {
    listRuns.mockResolvedValue(runList([run('run-1', 'Fermentation 12'), run('run-2', 'Ferm B')]));
    const { input, router } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByRole('option', { name: /Ferm B/ });

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-2'));
    expect(router.history.length).toBe(2);
    expect(mocks.closeModal).toHaveBeenCalledWith('search');
  });

  it('offers a filter jump for a facet value that prefix-matches the query', async () => {
    getFacets.mockResolvedValue(
      facetsResponse({
        program: { buckets: [{ value: 'Upstream', count: 3 }], missing_count: 0 },
      })
    );
    const { input, router } = await renderPalette();

    type(input, 'ups');
    const option = await screen.findByRole('option', { name: /Filter runs by program: Upstream/ });

    fireEvent.click(option);
    await waitFor(() => expect(router.state.location.href).toBe('/runs?program=Upstream'));
  });

  it('navigates to a page from the Pages section', async () => {
    const { input, router } = await renderPalette();

    type(input, 'comp');
    fireEvent.click(await screen.findByRole('option', { name: 'Compare' }));

    await waitFor(() => expect(router.state.location.href).toBe('/analytics/compare'));
  });

  it('wraps the highlight with the arrow keys and ignores Enter on an empty list', async () => {
    listRuns.mockResolvedValue(runList([run('run-1', 'Fermentation 12'), run('run-2', 'Ferm B')]));
    const { input, router } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByRole('option', { name: /Ferm B/ });

    fireEvent.keyDown(input, { key: 'ArrowUp' });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-2'));

    listRuns.mockResolvedValue(runList([]));
    type(input, 'zzz');
    await screen.findByText(/No matches/);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(router.state.location.href).toBe('/runs/run-2');
    expect(router.history.length).toBe(2);
  });

  it('focuses the input when the palette opens', async () => {
    const { input } = await renderPalette();
    expect(input).toHaveFocus();
  });

  it('shows the run status and discovery chips beside each run', async () => {
    listRuns.mockResolvedValue(
      runList([{ ...run('run-1', 'Fermentation 12'), program: 'Upstream', campaign: 'C-7' }])
    );
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByText('completed · Upstream · C-7')).toBeInTheDocument();
  });

  it('closes on Escape and on a second ⌘K from inside the input', async () => {
    const { input } = await renderPalette();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(mocks.closeModal).toHaveBeenCalledWith('search');

    mocks.closeModal.mockClear();
    fireEvent.keyDown(input, { key: 'k', metaKey: true });
    expect(mocks.closeModal).toHaveBeenCalledWith('search');
  });

  it('shows an error row when the run search fails, and nothing that contradicts it', async () => {
    listRuns.mockRejectedValue(new Error('network down'));
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByText('network down')).toBeInTheDocument();
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();

    listRuns.mockResolvedValue(runList([run('run-1', 'Fermentation 12')]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('option', { name: /Fermentation 12/ })).toBeInTheDocument();
    expect(screen.queryByText('network down')).not.toBeInTheDocument();
  });

  it('waits for the facet suggestions before declaring that nothing matched', async () => {
    getFacets.mockReturnValue(new Promise(() => {}));
    const { input } = await renderPalette();

    type(input, 'ups');

    expect(await screen.findByText('Searching…')).toBeInTheDocument();
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();
  });

  it('does not claim nothing matched when the facet request failed', async () => {
    getFacets.mockRejectedValue(new Error('facets down'));
    const { input } = await renderPalette();

    type(input, 'ups');

    expect(await screen.findByText('facets down')).toBeInTheDocument();
    await waitFor(() => expect(listRuns).toHaveBeenCalled());
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();

    getFacets.mockResolvedValue(
      facetsResponse({
        program: { buckets: [{ value: 'Upstream', count: 3 }], missing_count: 0 },
      })
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(
      await screen.findByRole('option', { name: /Filter runs by program: Upstream/ })
    ).toBeInTheDocument();
  });

  it('drops the error row as soon as the query it belongs to is replaced', async () => {
    listRuns.mockRejectedValue(new Error('network down'));
    const { input } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByText('network down');

    type(input, 'Fermentation');
    expect(screen.queryByText('network down')).not.toBeInTheDocument();
    expect(screen.getByText('Searching…')).toBeInTheDocument();
  });

  it('degrades to runs only when the facets request fails', async () => {
    getFacets.mockRejectedValue(new Error('facets down'));
    listRuns.mockResolvedValue(runList([run('run-1', 'Fermentation 12')]));
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByRole('option', { name: /Fermentation 12/ })).toBeInTheDocument();
    expect(screen.getByText('facets down')).toBeInTheDocument();
  });

  it('keeps searching rather than claiming no matches while the request is unsettled', async () => {
    listRuns.mockReturnValue(new Promise(() => {}));
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByText('Searching…')).toBeInTheDocument();
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();
  });

  it('never offers a run from the previous query while the debounce is pending', async () => {
    listRuns.mockResolvedValue(runList([run('run-1', 'Fermentation 12')]));
    const { input, router } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByRole('option', { name: /Fermentation 12/ });

    type(input, 'Zymo');
    expect(screen.queryByRole('option', { name: /Fermentation 12/ })).not.toBeInTheDocument();

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(router.state.location.href).not.toBe('/runs/run-1');
  });

  it('requests facets once per open and matches facet buckets as the user types', async () => {
    getFacets.mockResolvedValue(
      facetsResponse({ product: { buckets: [{ value: 'A&B/2', count: 1 }], missing_count: 0 } })
    );
    const { input, router } = await renderPalette();

    type(input, 'a');
    type(input, 'a&');
    fireEvent.click(await screen.findByRole('option', { name: /Filter runs by product: A&B\/2/ }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs?product=A%26B%2F2'));
    expect(getFacets).toHaveBeenCalledTimes(1);
  });

  it('shows stored recent selections while the query is empty and records new ones', async () => {
    vi.mocked(window.localStorage.getItem).mockReturnValue(
      JSON.stringify([{ label: 'Fermentation 12', href: '/runs/run-1' }])
    );
    const { input, router } = await renderPalette();

    const recent = await screen.findByRole('option', { name: 'Fermentation 12' });
    fireEvent.click(recent);

    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-1'));
    expect(window.localStorage.getItem).toHaveBeenCalledWith(
      'fermplot.signed-in.principal:workspace.palette.recent'
    );
    expect(window.localStorage.setItem).toHaveBeenCalledWith(
      'fermplot.signed-in.principal:workspace.palette.recent',
      JSON.stringify([{ label: 'Fermentation 12', href: '/runs/run-1' }])
    );

    type(input, 'zzz');
    await waitFor(() =>
      expect(screen.queryByRole('option', { name: 'Fermentation 12' })).not.toBeInTheDocument()
    );
  });

  it.each([
    ['unparseable storage', '{not json'],
    ['an entry of the wrong shape', '[{"label":1}]'],
    ['an off-app href', '[{"label":"Elsewhere","href":"https://elsewhere.example"}]'],
    ['a protocol-relative href', '[{"label":"Elsewhere","href":"//elsewhere.example"}]'],
    ['a backslash-escaped href', '[{"label":"Elsewhere","href":"/\\\\elsewhere.example"}]'],
    ['a tab-smuggled href', '[{"label":"Elsewhere","href":"/\\t/elsewhere.example"}]'],
  ])('renders with no history when storage holds %s', async (_case, stored) => {
    vi.mocked(window.localStorage.getItem).mockReturnValue(stored);

    await renderPalette();

    expect(await screen.findByRole('option', { name: 'Dashboard' })).toBeInTheDocument();
    expect(screen.queryByText('Recent')).not.toBeInTheDocument();
  });

  it('caps the stored history at five entries and never repeats one', async () => {
    const stored = [1, 2, 3, 4, 5].map((n) => ({ label: `Run ${n}`, href: `/runs/run-${n}` }));
    vi.mocked(window.localStorage.getItem).mockReturnValue(JSON.stringify(stored));
    await renderPalette();

    fireEvent.click(await screen.findByRole('option', { name: 'Run 3' }));

    expect(lastStoredHistory()).toEqual([
      { label: 'Run 3', href: '/runs/run-3' },
      { label: 'Run 1', href: '/runs/run-1' },
      { label: 'Run 2', href: '/runs/run-2' },
      { label: 'Run 4', href: '/runs/run-4' },
      { label: 'Run 5', href: '/runs/run-5' },
    ]);

    fireEvent.click(screen.getByRole('option', { name: 'Dashboard' }));
    expect(lastStoredHistory()).toEqual([
      { label: 'Dashboard', href: '/' },
      { label: 'Run 1', href: '/runs/run-1' },
      { label: 'Run 2', href: '/runs/run-2' },
      { label: 'Run 3', href: '/runs/run-3' },
      { label: 'Run 4', href: '/runs/run-4' },
    ]);
  });

  it('says so when nothing matches', async () => {
    const { input } = await renderPalette();

    type(input, 'zzz');

    expect(await screen.findByText('No matches for “zzz”.')).toBeInTheDocument();
  });
});
