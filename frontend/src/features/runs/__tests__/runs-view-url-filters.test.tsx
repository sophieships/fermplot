import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, type RecordedRequest, refusal } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { emptyRunFacets } from '@/__tests__/fixtures/run';
import { preloadRunsTable } from '@/features/runs/__tests__/runs-table-preload';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import {
  emptyFacets,
  FACETS,
  listPage,
  oneRowPages,
  RUNS,
  renderRuns,
  runNamed,
  serveRuns,
} from './runs-view-fixtures';

const EXPERIMENTS = '/api/experiments';
const EXPERIMENT = '/api/experiments/{experiment_id}';
const EXPERIMENT_ID = 'ffffffff-1111-4222-8333-444444444444';
const experiment = experimentFixture({ id: EXPERIMENT_ID, name: 'Glucose feed screen' });
const experimentPage = (experiments: ExperimentDetail[], total = experiments.length) => ({
  experiments,
  total,
  limit: 200,
  offset: 0,
});

preloadRunsTable();

// One run, not none: an empty workspace is the onboarding state, which has no filter bar.
function serve() {
  const api = serveRuns(runNamed('Filterable Run'));
  api.on('get', EXPERIMENTS, experimentPage([experiment]));
  return api;
}

const DEFAULTS = { limit: '50', offset: '0', sort: 'start_time', order: 'desc' };

const sent = ({ query }: RecordedRequest) =>
  Object.fromEntries(
    [...query.keys()].map((name) => {
      const values = query.getAll(name);
      return [name, values.length === 1 ? values[0] : values];
    })
  );

/** Expects the last page request, not the one-row probe for any run, to carry only these. */
const expectListQuery = (api: ApiFetchStub, params: Record<string, string | string[]>) =>
  waitFor(() => {
    const pages = api.requestsTo('get', RUNS).filter(({ query }) => query.get('limit') !== '1');
    expect(sent(pages.at(-1)!)).toEqual({ ...DEFAULTS, ...params });
  });

async function openFilter(name: RegExp) {
  await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
  await userEvent.click(await screen.findByRole('option', { name }));
}

describe('runs list request from the URL', () => {
  it.each([
    [
      'organism=E.+coli&product=mAb-1&campaign=C-7',
      { organism: 'E. coli', product: 'mAb-1', campaign: 'C-7' },
    ],
    ['page=3', { offset: '100' }],
  ])('forwards "%s"', async (search, params) => {
    const api = serve();
    api.on(
      'get',
      RUNS,
      oneRowPages(120, () => runNamed('Filterable Run'))
    );
    const { router } = await renderRuns(search);

    await screen.findByRole('link', { name: 'Filterable Run' });
    await expectListQuery(api, params);
    expect(router.history.length).toBe(1);
  });

  it.each(['scale_l=big', 'experiment_id=not-a-uuid'])(
    'drops the malformed "%s" instead of turning the list into an error',
    async (search) => {
      const api = serve();
      await renderRuns(search);

      expect(await screen.findByRole('link', { name: 'Filterable Run' })).toBeInTheDocument();
      await expectListQuery(api, {});
      expect(screen.queryByRole('alert')).toBeNull();
      expect(api.requestsTo('get', EXPERIMENTS)).toHaveLength(0);
    }
  );

  it('never sends the order to the facets route', async () => {
    const api = serve();
    await renderRuns('sort=name&order=desc&program=Upstream');

    await waitFor(() =>
      expect(sent(api.lastRequest('get', FACETS))).toEqual({ program: 'Upstream' })
    );
  });
});

describe('runs sort', () => {
  it.each([
    ['Run', '', 'name', 'asc', 'Started'],
    ['Duration', 'sort=name&order=asc', 'duration_hours', 'asc', 'Run'],
  ])(
    'clicking %s from "%s" sorts the server by %s %s alone and keeps the returned row order',
    async (label, query, sort, order, previous) => {
      const api = serveRuns(runNamed('Server Z'), runNamed('Server A'));
      await renderRuns(query);
      await screen.findByRole('link', { name: 'Server Z' });

      await userEvent.click(screen.getByRole('button', { name: label }));

      await expectListQuery(api, { sort, order });
      expect(screen.getByRole('columnheader', { name: new RegExp(label) })).toHaveAttribute(
        'aria-sort',
        order === 'asc' ? 'ascending' : 'descending'
      );
      if (previous) {
        expect(screen.getByRole('columnheader', { name: new RegExp(previous) })).toHaveAttribute(
          'aria-sort',
          'none'
        );
      }
      expect(
        screen.getAllByRole('link', { name: /^Server/ }).map((link) => link.textContent)
      ).toEqual(['Server Z', 'Server A']);
    }
  );

  it('clears the URL when a click returns to the default sort', async () => {
    serve();
    const { router } = await renderRuns('sort=start_time&order=asc');
    await screen.findByRole('link', { name: 'Filterable Run' });

    await userEvent.click(screen.getByRole('button', { name: 'Started' }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(2);
  });
});

describe('runs page', () => {
  it('pushes the page it moves to onto the URL and keeps the filters', async () => {
    const api = serve();
    api.on(
      'get',
      RUNS,
      oneRowPages(120, () => runNamed('Page Run'))
    );
    const { router } = await renderRuns('program=Upstream');

    await userEvent.click(await screen.findByRole('button', { name: /next/i }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs?program=Upstream&page=2'));
    expect(router.history.length).toBe(2);
    await expectListQuery(api, { program: 'Upstream', offset: '50' });
  });

  it('replaces, without a history entry, when it corrects a page past the end', async () => {
    serve().on(
      'get',
      RUNS,
      oneRowPages(120, () => runNamed('Page Run'))
    );
    const { router } = await renderRuns('page=99');

    await waitFor(() => expect(router.state.location.href).toBe('/runs?page=3'));
    expect(router.history.length).toBe(1);
  });
});

describe('runs filter builder', () => {
  it('offers the populated scale buckets and filters by the chosen one', async () => {
    const buckets = [2, 15, 250, 2000].map((value, index) => ({ value, count: index + 1 }));
    const api = serve();
    api.on('get', FACETS, {
      ...emptyFacets,
      facets: { ...emptyRunFacets, scale_l: { buckets, missing_count: 0 } },
    });
    await renderRuns();

    await openFilter(/^Scale/);
    expect(await screen.findByRole('option', { name: /250 L/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: /2000 L/ }));

    await expectListQuery(api, { scale_l_min: '2000', scale_l_max: '2000' });
    expect(screen.getByTestId('filter-chip-scale')).toHaveTextContent('2000 L');
  });

  it('adds a status filter and puts it in the URL', async () => {
    serve();
    const { router } = await renderRuns();

    await openFilter(/^Status/);
    await userEvent.click(await screen.findByRole('option', { name: 'Status is…' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Archived' }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs?status=archived'));
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Archived');
  });

  it('picks an experiment by name and puts its id in the URL', async () => {
    const api = serve();
    const { router } = await renderRuns();
    await screen.findByRole('link', { name: 'Filterable Run' });
    expect(api.requestsTo('get', EXPERIMENTS)).toHaveLength(0);

    await openFilter(/^Experiment/);
    expect(screen.queryByLabelText('Experiment id')).toBeNull();
    await userEvent.click(await screen.findByRole('option', { name: /Glucose feed screen/ }));

    await waitFor(() =>
      expect(router.state.location.href).toBe(`/runs?experiment_id=${EXPERIMENT_ID}`)
    );
    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent(
      'Glucose feed screen'
    );
  });

  it('finds an experiment by a pasted id', async () => {
    serve();
    await renderRuns();

    await openFilter(/^Experiment/);
    await userEvent.click(await screen.findByRole('combobox', { name: 'Choose an experiment' }));
    await userEvent.paste(EXPERIMENT_ID);

    expect(await screen.findByRole('option', { name: /Glucose feed screen/ })).toBeInTheDocument();
  });
});

describe('runs filter chips', () => {
  it.each([
    [
      'status=completed&site=Basel+pilot',
      'status is Completed',
      '/runs?site=Basel+pilot',
      { site: 'Basel pilot' },
    ],
    [`experiment_id=${EXPERIMENT_ID}`, 'experiment is Glucose feed screen', '/runs', {}],
    ['flagged=true', 'quality has flagged points', '/runs', {}],
  ])('removes one filter of "%s" from the URL and the request', async (search, chip, url, left) => {
    const api = serve();
    const { router } = await renderRuns(search);

    await userEvent.click(await screen.findByRole('button', { name: `Remove filter: ${chip}` }));

    await waitFor(() => expect(router.state.location.href).toBe(url));
    await expectListQuery(api, left);
  });

  it('asks the list and facets for flagged runs and names the chip', async () => {
    const api = serve();
    await renderRuns('flagged=true');

    expect(await screen.findByTestId('filter-chip-flagged')).toHaveTextContent(
      'Qualityhasflagged points'
    );
    await expectListQuery(api, { flagged: 'true' });
    expect(sent(api.lastRequest('get', FACETS))).toEqual({ flagged: 'true' });
  });

  it('keeps a status the run machine does not declare applied, matching no run', async () => {
    serve();
    const { router } = await renderRuns('status=failed');

    expect(await screen.findByTestId('runs-no-matches')).toBeInTheDocument();
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('failed');
    expect(screen.queryByText('Filterable Run')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Remove filter: status is failed' }));

    expect(await screen.findByText('Filterable Run')).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
  });

  it('sends only the declared statuses when the URL mixes in an undeclared one', async () => {
    const api = serve();
    await renderRuns('status=aborted&status=running');

    expect(await screen.findByTestId('filter-chip-status')).toHaveTextContent('Running, aborted');
    await expectListQuery(api, { status: 'running' });
  });

  it('drops every filter with Clear all', async () => {
    const api = serve();
    await renderRuns(`experiment_id=${EXPERIMENT_ID}&status=completed`);
    await screen.findByTestId('filter-chip-experiment');

    await userEvent.click(screen.getByRole('button', { name: /Clear all/ }));

    await waitFor(() => expect(screen.queryByTestId('filter-chip-experiment')).toBeNull());
    await expectListQuery(api, {});
  });
});

describe('experiment names', () => {
  const OLDER_ID = 'eeeeeeee-1111-4222-8333-444444444444';
  const older = { ...experiment, id: OLDER_ID, name: 'Older seed train' };

  /** Serves a run of an experiment that the first page of names leaves out. */
  function serveOlder() {
    const api = serve();
    const recent = Array.from({ length: 200 }, (_, index) => ({
      ...experiment,
      id: `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
      name: `Recent study ${index}`,
    }));
    api.on('get', EXPERIMENTS, experimentPage(recent, 201));
    api.on('get', EXPERIMENT, older);
    api.on('get', RUNS, listPage([runNamed('Filterable Run', { experiment_id: OLDER_ID })]));
    return api;
  }

  const olderChipNamed = () =>
    waitFor(() =>
      expect(screen.getByTestId('filter-chip-experiment')).toHaveTextContent('Older seed train')
    );

  it.each([
    ['is in no page it read', experimentPage([])],
    ['cannot be read', refusal(500, 'names unavailable')],
  ])('falls back to a prefix of the id when the name %s', async (_case, reply) => {
    const api = serve();
    api.on('get', EXPERIMENTS, reply);
    api.on('get', EXPERIMENT, refusal(404, 'Not Found'));
    await renderRuns(`experiment_id=${EXPERIMENT_ID}`);

    expect(await screen.findByRole('link', { name: 'Filterable Run' })).toBeInTheDocument();
    await waitFor(() => expect(api.requestsTo('get', EXPERIMENTS)).not.toHaveLength(0));
    expect(screen.getByTestId('filter-chip-experiment')).toHaveTextContent('ffffffff');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('names the group of an experiment past the first page', async () => {
    serveOlder();
    await renderRuns();

    await userEvent.click(await screen.findByRole('button', { name: 'No grouping' }));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Grouped by experiment' }));

    expect(
      await screen.findByRole('button', { name: 'Older seed train 1 run here' })
    ).toBeInTheDocument();
  });

  it('names the filter chip after one failed read of that experiment', async () => {
    const api = serveOlder();
    api.on('get', EXPERIMENT, inTurn(refusal(429, 'rate limited'), older));
    await renderRuns(`experiment_id=${OLDER_ID}`);

    await olderChipNamed();
    expect(api.requestsTo('get', EXPERIMENT)).toHaveLength(2);
  });
});
