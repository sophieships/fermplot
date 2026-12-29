import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { preloadRunsTable } from '@/features/runs/__tests__/runs-table-preload';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  METRICS,
  RUNS,
  renderRuns,
  runNamed,
  SUMMARY,
  serveRuns,
  stubStorage,
} from './runs-view-fixtures';

const TITER = metricFixture('titer', 'Titer', { measurement_category: 'offline_assay' });
const metricPage = (metrics: (typeof TITER)[], total = metrics.length) => ({
  metrics,
  total,
  limit: 200,
  offset: 0,
});

preloadRunsTable();

afterEach(() => vi.unstubAllGlobals());

function serve() {
  const api = serveRuns(runNamed('Run 1'));
  api.on('get', METRICS, metricPage([TITER]));
  return api;
}

const expectColumns = (api: ApiFetchStub, columns: string[]) =>
  waitFor(() => expect(api.lastRequest('get', SUMMARY).query.getAll('columns')).toEqual(columns));

const storedTiter = () => stubStorage({ runs_metric_columns: JSON.stringify(['titer:last']) });

describe('metric columns and the URL', () => {
  it.each([
    ['the columns it names', 'column=titer:last&column=vcd:max', ['titer:last', 'vcd:max']],
    ['no malformed column', 'column=titer:median&column=vcd:max', ['vcd:max']],
  ])('asks the summary route for %s', async (_case, search, columns) => {
    const api = serve();
    await renderRuns(search);

    await expectColumns(
      api,
      columns.map((column) => `metric:${column}`)
    );
    expect(await screen.findByRole('link', { name: 'Run 1' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('asks for every run on the page in a single call', async () => {
    const names = Array.from({ length: 12 }, (_, index) => `Run ${index}`);
    const api = serveRuns(...names.map((name) => runNamed(name)));
    await renderRuns();

    await screen.findByRole('link', { name: 'Run 11' });
    await waitFor(() => expect(api.requestsTo('get', SUMMARY)).toHaveLength(1));
    expect(api.lastRequest('get', SUMMARY).query.getAll('ids')).toHaveLength(12);
  });

  it('keeps the stored columns when a URL that names none arrives', async () => {
    storedTiter();
    const api = serve();
    const { router } = await renderRuns();
    await expectColumns(api, ['metric:titer:last']);

    await act(() => router.navigate({ href: '/runs?program=Upstream' }));

    await waitFor(() => expect(api.lastRequest('get', RUNS).query.get('program')).toBe('Upstream'));
    await expectColumns(api, ['metric:titer:last']);
  });
});

describe('metric column picker', () => {
  const openPicker = async () =>
    userEvent.click(await screen.findByRole('button', { name: 'Add column' }));

  it('puts a metric with an unfamiliar category under Other', async () => {
    const category = 'sensor' as typeof TITER.measurement_category;
    serve().on('get', METRICS, metricPage([{ ...TITER, measurement_category: category }]));
    await renderRuns();

    await openPicker();

    const group = await screen.findByText('Other', { exact: true });
    expect(within(group.parentElement!).getByRole('option', { name: /^Titer/ })).toBeVisible();
  });

  it('unticks a column and drops it from the URL', async () => {
    storedTiter();
    serve();
    const { router } = await renderRuns('column=titer:last');

    await openPicker();
    await userEvent.click(await screen.findByRole('option', { name: /^Titer/ }));
    const row = await screen.findByRole('option', { name: /Titer · last/ });
    expect(row).toHaveAttribute('aria-selected', 'true');
    await userEvent.click(row);

    await waitFor(() => expect(router.state.location.href).not.toContain('column=titer'));
  });

  it('searches the server for a column metric that is on no first page', async () => {
    serve().on('get', METRICS, ({ query }) =>
      query.get('search') === 'tit' ? metricPage([TITER]) : metricPage([], 201)
    );
    const { router } = await renderRuns();

    await openPicker();
    await userEvent.type(screen.getByRole('combobox', { name: 'Search metrics' }), 'tit');
    await userEvent.click(await screen.findByRole('option', { name: /^Titer/ }));
    await userEvent.click(await screen.findByRole('option', { name: /Titer · last/ }));

    await waitFor(() => expect(router.state.location.href).toContain('column=titer%3Alast'));
  });

  it('removes a column from its header, and clears the stored set with the last one', async () => {
    const store = storedTiter();
    serve();
    const { router } = await renderRuns('column=titer:last');

    await userEvent.click(await screen.findByRole('button', { name: /^Remove the Titer/ }));

    await waitFor(() => expect(router.state.location.href).not.toContain('column=titer'));
    await waitFor(() => expect(store.has('runs_metric_columns')).toBe(false));
  });
});
