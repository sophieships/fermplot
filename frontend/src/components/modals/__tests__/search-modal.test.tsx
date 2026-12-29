import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { openModalId, renderInChrome } from '@/__tests__/app-chrome';
import { type ApiFetchStub, type Reply, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { artifactRead, page } from '@/__tests__/fixtures/artifact-test-fixtures';
import { boardPage, boardRead } from '@/__tests__/fixtures/board-test-fixtures';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { reportDetail } from '@/features/reports/__tests__/report-test-fixtures';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { ingestionListItem } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { RunFacets, RunListItem, RunListResponse } from '@/lib/api/endpoints/runs';
import { SearchModal } from '../search-modal';

const workspaceId = 'ffffffff-1111-4222-8333-444444444444';
const RECORD_LISTS = [
  '/api/experiments',
  '/api/ingestions',
  '/api/metrics',
  '/api/boards',
  '/api/artifacts',
  '/api/report-publications',
] as const;

let api: ApiFetchStub;

const run = (id: string, name: string) => runListItemFixture({ id, name });

function runList(runs: RunListItem[]): RunListResponse {
  return { runs, total: runs.length, limit: 8, offset: 0 };
}

const answerRuns = (reply: Reply<RunListResponse>) => api.on('get', '/api/runs', reply);

function answerFacets(fields: Partial<RunFacets> = {}) {
  api.on('get', '/api/runs/facets', { total: 0, facets: { ...emptyRunFacets, ...fields } });
}

function answerMetrics(...names: [code: string, name: string][]) {
  const metrics = names.map(([code, name]) => metricFixture(code, name));
  api.on('get', '/api/metrics', { metrics, total: metrics.length, limit: 5, offset: 0 });
}

function answerExperiments(...names: string[]) {
  const experiments = names.map((name, index) =>
    experimentFixture({ id: `experiment-${index + 1}`, name })
  );
  const total = experiments.length;
  api.on('get', '/api/experiments', { experiments, total, limit: 5, offset: 0 });
}

function answerCapabilities(enabled: boolean) {
  const capability = { enabled, operations: [] };
  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({
      workspaceId,
      capabilities: { artifacts: capability, reports: capability },
    })
  );
}

async function renderPalette() {
  const { router } = await renderInChrome(<SearchModal />, {
    auth: { scopeKey: 'principal:workspace', workspaceId },
    route: '/_dashboard',
    open: 'search',
  });
  return { input: paletteInput(), router };
}

const paletteInput = () => screen.getByRole<HTMLInputElement>('combobox');

/** Choosing a result closes the palette; ⌘K opens it again. */
function reopenPalette(): HTMLInputElement {
  fireEvent.keyDown(document.body, { key: 'k', metaKey: true });
  return paletteInput();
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
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  vi.mocked(window.localStorage.getItem).mockReturnValue(null);
  api = stubApiFetch();
  answerCapabilities(true);
  answerFacets();
  answerRuns(runList([]));
  answerExperiments();
  answerMetrics();
  api.on('get', '/api/ingestions', { jobs: [], total: 0, limit: 5, offset: 0, has_more: false });
  api.on('get', '/api/boards', boardPage([]));
  api.on('get', '/api/artifacts', page([]));
  api.on('get', '/api/report-publications', { schema_version: 1, items: [], next_cursor: null });
  return () => vi.restoreAllMocks();
});

describe('SearchModal command palette', () => {
  it('debounces the run request and lists matching runs', async () => {
    answerRuns(runList([run('run-1', 'Fermentation 12')]));
    const { input } = await renderPalette();

    type(input, 'Ferm');
    type(input, 'Fermen');
    expect(api.requestsTo('get', '/api/runs')).toHaveLength(0);

    expect(await screen.findByRole('option', { name: /Fermentation 12/ })).toBeInTheDocument();
    const [request, ...others] = api.requestsTo('get', '/api/runs');
    expect(others).toEqual([]);
    expect(Object.fromEntries(request.query)).toEqual({ search: 'Fermen', limit: '8' });
  });

  it('groups methanol matches by kind, keeps runs first, and opens each record', async () => {
    const study = 'FP-510 methanol setpoint optimization';
    const review = `${study}: process review`;
    answerRuns(runList([run('run-1', 'Methanol trial')]));
    answerExperiments(study);
    answerMetrics(
      ['methanol_conc', 'Methanol concentration'],
      ['methanol_delivered', 'Methanol delivered']
    );
    const job = { id: 'job-1', filename: 'methanol.csv', run_id: 'run-2', run_name: 'Feed trial' };
    api.on('get', '/api/ingestions', {
      jobs: [ingestionListItem(job)],
      total: 1,
      limit: 5,
      offset: 0,
      has_more: false,
    });
    api.on('get', '/api/boards', boardPage([boardRead({ id: 'board-1', title: review })]));
    api.on(
      'get',
      '/api/artifacts',
      page([artifactRead({ id: 'artifact-1', title: 'FP-510 methanol overlay' })])
    );
    api.on('get', '/api/report-publications', {
      schema_version: 1,
      items: [{ ...reportDetail().publication, id: 'report-1', title: review }],
      next_cursor: null,
    });
    const { input, router } = await renderPalette();

    type(input, ' methanol ');
    await waitFor(() =>
      expect(screen.getAllByRole('group').map((group) => group.getAttribute('aria-label'))).toEqual(
        ['Runs', 'Experiments', 'Ingestions', 'Metrics', 'Boards', 'Artifacts', 'Reports']
      )
    );
    for (const list of RECORD_LISTS) {
      const query = Object.fromEntries(api.lastRequest('get', list).query);
      expect(query, list).toEqual({ search: 'methanol', limit: '5' });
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
      if (openModalId() === 'none') type(reopenPalette(), 'methanol');
      fireEvent.click(
        within(await screen.findByRole('group', { name: group })).getByRole('option', {
          name: label,
        })
      );
      await waitFor(() => expect(router.state.location.href).toBe(href));
    }
  });

  it('omits results whose destination capability is disabled', async () => {
    answerCapabilities(false);
    answerMetrics(['methanol_conc', 'Methanol concentration']);
    const { input } = await renderPalette();

    type(input, 'methanol');
    expect(await screen.findByRole('option', { name: 'Methanol concentration' })).toBeVisible();
    for (const list of ['/api/boards', '/api/artifacts', '/api/report-publications'] as const) {
      expect(api.requestsTo('get', list), list).toHaveLength(0);
    }
  });

  it('keeps matches from other kinds visible and retries a failed search', async () => {
    api.on('get', '/api/metrics', refusal(500, 'Metric search unavailable'));
    answerExperiments('Methanol study');
    const { input } = await renderPalette();

    type(input, 'methanol');
    expect(await screen.findByText('Metric search unavailable')).toBeVisible();
    expect(await screen.findByRole('option', { name: 'Methanol study' })).toBeVisible();

    answerMetrics(['methanol_conc', 'Methanol concentration']);
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('option', { name: 'Methanol concentration' })).toBeVisible();
    expect(api.requestsTo('get', '/api/experiments')).toHaveLength(1);
  });

  it('navigates to the highlighted run on Enter after arrow keys', async () => {
    answerRuns(runList([run('run-1', 'Fermentation 12'), run('run-2', 'Ferm B')]));
    const { input, router } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByRole('option', { name: /Ferm B/ });

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-2'));
    expect(router.history.length).toBe(2);
    expect(openModalId()).toBe('none');
  });

  it('offers a filter jump for a facet value that prefix-matches the query', async () => {
    answerFacets({
      program: { buckets: [{ value: 'Upstream', count: 3 }], missing_count: 0 },
    });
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
    answerRuns(runList([run('run-1', 'Fermentation 12'), run('run-2', 'Ferm B')]));
    const { input, router } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByRole('option', { name: /Ferm B/ });

    fireEvent.keyDown(input, { key: 'ArrowUp' });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(router.state.location.href).toBe('/runs/run-2'));

    answerRuns(runList([]));
    const reopened = reopenPalette();
    type(reopened, 'zzz');
    await screen.findByText(/No matches/);
    fireEvent.keyDown(reopened, { key: 'Enter' });
    expect(router.state.location.href).toBe('/runs/run-2');
    expect(router.history.length).toBe(2);
  });

  it('focuses the input when the palette opens', async () => {
    const { input } = await renderPalette();
    expect(input).toHaveFocus();
  });

  it('shows the run status and discovery chips beside each run', async () => {
    answerRuns(
      runList([{ ...run('run-1', 'Fermentation 12'), program: 'Upstream', campaign: 'C-7' }])
    );
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByText('completed · Upstream · C-7')).toBeInTheDocument();
  });

  it('closes on Escape and on a second ⌘K from inside the input', async () => {
    const { input } = await renderPalette();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(openModalId()).toBe('none');

    fireEvent.keyDown(reopenPalette(), { key: 'k', metaKey: true });
    expect(openModalId()).toBe('none');
  });

  it('shows an error row when the run search fails, and nothing that contradicts it', async () => {
    answerRuns(refusal(500, 'network down'));
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByText('network down')).toBeInTheDocument();
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();

    answerRuns(runList([run('run-1', 'Fermentation 12')]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('option', { name: /Fermentation 12/ })).toBeInTheDocument();
    expect(screen.queryByText('network down')).not.toBeInTheDocument();
  });

  it('waits for the facet suggestions before declaring that nothing matched', async () => {
    api.on('get', '/api/runs/facets', new Promise<Response>(() => {}));
    const { input } = await renderPalette();

    type(input, 'ups');

    expect(await screen.findByText('Searching…')).toBeInTheDocument();
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();
  });

  it('does not claim nothing matched when the facet request failed', async () => {
    api.on('get', '/api/runs/facets', refusal(500, 'facets down'));
    const { input } = await renderPalette();

    type(input, 'ups');

    expect(await screen.findByText('facets down')).toBeInTheDocument();
    await waitFor(() => expect(api.requestsTo('get', '/api/runs')).not.toHaveLength(0));
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();

    answerFacets({
      program: { buckets: [{ value: 'Upstream', count: 3 }], missing_count: 0 },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(
      await screen.findByRole('option', { name: /Filter runs by program: Upstream/ })
    ).toBeInTheDocument();
  });

  it('drops the error row as soon as the query it belongs to is replaced', async () => {
    answerRuns(refusal(500, 'network down'));
    const { input } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByText('network down');

    type(input, 'Fermentation');
    expect(screen.queryByText('network down')).not.toBeInTheDocument();
    expect(screen.getByText('Searching…')).toBeInTheDocument();
  });

  it('degrades to runs only when the facets request fails', async () => {
    api.on('get', '/api/runs/facets', refusal(500, 'facets down'));
    answerRuns(runList([run('run-1', 'Fermentation 12')]));
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByRole('option', { name: /Fermentation 12/ })).toBeInTheDocument();
    expect(screen.getByText('facets down')).toBeInTheDocument();
  });

  it('keeps searching while requests are unsettled, and cancels each on Escape', async () => {
    const lists = ['/api/runs', ...RECORD_LISTS] as const;
    for (const list of lists) api.on('get', list, new Promise<Response>(() => {}));
    const { input } = await renderPalette();

    type(input, 'Ferm');

    expect(await screen.findByText('Searching…')).toBeInTheDocument();
    expect(screen.queryByText(/No matches/)).not.toBeInTheDocument();

    await waitFor(() => {
      for (const list of lists) expect(api.requestsTo('get', list), list).toHaveLength(1);
    });
    const aborted = () => lists.map((list) => api.lastRequest('get', list).signal?.aborted);
    expect(aborted()).toEqual(lists.map(() => false));
    fireEvent.keyDown(input, { key: 'Escape' });
    await waitFor(() => expect(aborted()).toEqual(lists.map(() => true)));
  });

  it('never offers a run from the previous query while the debounce is pending', async () => {
    answerRuns(runList([run('run-1', 'Fermentation 12')]));
    const { input, router } = await renderPalette();

    type(input, 'Ferm');
    await screen.findByRole('option', { name: /Fermentation 12/ });

    type(input, 'Zymo');
    expect(screen.queryByRole('option', { name: /Fermentation 12/ })).not.toBeInTheDocument();

    fireEvent.keyDown(input, { key: 'Enter' });
    expect(router.state.location.href).not.toBe('/runs/run-1');
  });

  it('requests facets once per open and matches facet buckets as the user types', async () => {
    answerFacets({ product: { buckets: [{ value: 'A&B/2', count: 1 }], missing_count: 0 } });
    const { input, router } = await renderPalette();

    type(input, 'a');
    type(input, 'a&');
    fireEvent.click(await screen.findByRole('option', { name: /Filter runs by product: A&B\/2/ }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs?product=A%26B%2F2'));
    expect(api.requestsTo('get', '/api/runs/facets')).toHaveLength(1);
  });

  it('shows stored recent selections while the query is empty and records new ones', async () => {
    vi.mocked(window.localStorage.getItem).mockReturnValue(
      JSON.stringify([{ label: 'Fermentation 12', href: '/runs/run-1' }])
    );
    const { router } = await renderPalette();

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

    const input = reopenPalette();
    expect(screen.getByRole('option', { name: 'Fermentation 12' })).toBeInTheDocument();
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

    reopenPalette();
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
