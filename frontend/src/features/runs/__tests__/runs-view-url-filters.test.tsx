import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  type RecordedRequest,
  refusal,
} from '@/__tests__/fetch-stub';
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

const localMidnight = (year: number, month: number, day: number) =>
  new Date(year, month - 1, day).toISOString();

async function openFilter(name: RegExp) {
  await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));
  await userEvent.click(await screen.findByRole('option', { name }));
}

describe('runs list request from the URL', () => {
  it.each([
    ['', {}],
    ['sort=start_time&order=asc', { order: 'asc' }],
    [
      'organism=E.+coli&product=mAb-1&campaign=C-7',
      { organism: 'E. coli', product: 'mAb-1', campaign: 'C-7' },
    ],
    ['page=3', { offset: '100' }],
    ['scale_l=250', { scale_l_min: '250', scale_l_max: '250' }],
    [`experiment_id=${EXPERIMENT_ID}`, { experiment_id: EXPERIMENT_ID }],
    [
      'status=completed&status=archived&started_after=2024-07-01&started_before=2025-07-01',
      {
        status: ['completed', 'archived'],
        started_after: localMidnight(2024, 7, 1),
        started_before: localMidnight(2025, 7, 2),
      },
    ],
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

  it.each([
    'sort=workspace_id&order=asc',
    'scale_l=big',
    'experiment_id=not-a-uuid',
    'started_after=last-tuesday',
  ])('drops the malformed "%s" instead of turning the list into an error', async (search) => {
    const api = serve();
    await renderRuns(search);

    expect(await screen.findByRole('link', { name: 'Filterable Run' })).toBeInTheDocument();
    await expectListQuery(api, {});
    expect(screen.queryByRole('alert')).toBeNull();
    expect(api.requestsTo('get', EXPERIMENTS)).toHaveLength(0);
  });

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
    ['Duration', 'sort=duration_hours&order=asc', 'duration_hours', 'desc', ''],
    ['Duration', 'sort=duration_hours&order=desc', 'duration_hours', 'asc', ''],
    ['Started', 'sort=duration_hours&order=asc', 'start_time', 'asc', 'Duration'],
    ['Started', 'sort=start_time&order=asc', 'start_time', 'desc', ''],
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
  it('offers filters for recorded run attributes', async () => {
    serve();
    await renderRuns();

    await userEvent.click(await screen.findByRole('button', { name: 'Filter' }));

    const options = within(await screen.findByRole('listbox')).getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual([
      'Status',
      'Experiment',
      'Seed source',
      'Started',
      'Flagged points',
      'Program',
      'Site',
      'Scale',
      'Model',
      'Organism',
      'Product',
      'Campaign',
      'Tag',
    ]);
  });

  it('retains a readable seed label when other filters hide all matches', async () => {
    const api = serve();
    api.on('get', FACETS, ({ query }) =>
      query.has('seed_source')
        ? emptyFacets
        : {
            total: 1,
            facets: {
              ...emptyRunFacets,
              seed_source: {
                buckets: [
                  {
                    label: 'Flask A · 11111111',
                    value: '11111111-2222-4333-8444-555555555555',
                    count: 1,
                  },
                ],
                missing_count: 0,
              },
            },
          }
    );
    await renderRuns('seed_source=11111111-2222-4333-8444-555555555555&site=missing');
    await waitFor(() =>
      expect(screen.getByTestId('filter-chip-seed-source')).toHaveTextContent('Flask A · 11111111')
    );
  });

  it.each([
    ['Unknown source', emptyFacets],
    ['Source unavailable', refusal(403, 'Denied')],
  ] as const)('distinguishes a pending seed lookup from %s', async (label, answer) => {
    const lookup = deferredReply<typeof emptyFacets>();
    const api = serve();
    api.on('get', FACETS, ({ query }) => (query.has('seed_source') ? emptyFacets : lookup.promise));
    await renderRuns('seed_source=11111111-2222-4333-8444-555555555555');
    const chip = await screen.findByTestId('filter-chip-seed-source');
    expect(chip).toHaveTextContent('Loading source…');
    lookup.resolve(answer);
    await waitFor(() => expect(chip).toHaveTextContent(label));
    if (answer instanceof Response) {
      api.on('get', FACETS, {
        total: 1,
        facets: {
          ...emptyRunFacets,
          seed_source: {
            buckets: [
              { label: 'Seed vessel', value: '11111111-2222-4333-8444-555555555555', count: 1 },
            ],
            missing_count: 0,
          },
        },
      });
      await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
      await waitFor(() => expect(chip).toHaveTextContent('Seed vessel'));
    }
  });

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

  it('adds the flagged filter to the list and the URL', async () => {
    const api = serve();
    const { router } = await renderRuns();

    await openFilter(/^Flagged points/);

    await expectListQuery(api, { flagged: 'true' });
    await waitFor(() => expect(router.state.location.href).toBe('/runs?flagged=true'));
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

  it('reports a failed experiment list and reads it again on retry', async () => {
    serve().on(
      'get',
      EXPERIMENTS,
      inTurn(refusal(500, 'Experiments are offline.'), experimentPage([experiment]))
    );
    await renderRuns();

    await openFilter(/^Experiment/);
    expect(await screen.findByRole('alert')).toHaveTextContent('Experiments are offline.');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('option', { name: /Glucose feed screen/ })).toBeInTheDocument();
  });

  it('says the experiments are still being read rather than that there are none', async () => {
    serve().on('get', EXPERIMENTS, () => new Promise(() => {}));
    await renderRuns();

    await openFilter(/^Experiment/);

    expect(await screen.findByText('Reading experiments…')).toBeInTheDocument();
    expect(screen.queryByText('No experiments in this workspace.')).toBeNull();
  });
});

describe('runs filter chips', () => {
  it('turns three URL filters into three chips', async () => {
    serve();
    await renderRuns('status=completed&status=archived&site=Basel+pilot&started_after=2024-07-01');

    const chips = await screen.findByTestId('runs-filter-chips');
    expect(chips.querySelectorAll('[data-testid^="filter-chip-"]')).toHaveLength(3);
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Completed, Archived');
    expect(screen.getByTestId('filter-chip-site')).toHaveTextContent('Basel pilot');
    expect(screen.getByTestId('filter-chip-started-after')).toHaveTextContent('2024-07-01');
  });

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

  it('names the filter chip by the experiment', async () => {
    serve();
    await renderRuns(`experiment_id=${EXPERIMENT_ID}`);

    await waitFor(() =>
      expect(screen.getByTestId('filter-chip-experiment')).toHaveTextContent(
        'ExperimentisGlucose feed screen'
      )
    );
  });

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

  it('names the filter chip for an experiment past the first page', async () => {
    const api = serveOlder();
    await renderRuns(`experiment_id=${OLDER_ID}`);

    await olderChipNamed();
    expect(api.requestsTo('get', EXPERIMENT)).toHaveLength(1);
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

  it('keeps the id prefix when that experiment cannot be read', async () => {
    const api = serveOlder();
    api.on('get', EXPERIMENT, refusal(404, 'Not Found'));
    await renderRuns(`experiment_id=${OLDER_ID}`);

    await waitFor(() => expect(api.requestsTo('get', EXPERIMENT)).not.toHaveLength(0));
    expect(await screen.findByTestId('filter-chip-experiment')).toHaveTextContent('eeeeeeee');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
