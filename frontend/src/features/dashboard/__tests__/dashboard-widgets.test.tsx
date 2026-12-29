import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { deferredReply, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import { ingestionListItem } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { ActivityEvent } from '@/lib/api/endpoints/activity';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { ExperimentsOverview } from '../components/experiments-overview';
import { NeedsAttention } from '../components/needs-attention';
import { RecentActivity } from '../components/recent-activity';
import { StatsCards } from '../components/stats-cards';

let api: ReturnType<typeof stubApiFetch>;

beforeEach(() => {
  api = stubApiFetch();
});

const itemTexts = (scope = screen.getByRole('list')) =>
  within(scope)
    .getAllByRole('listitem')
    .map((item) => item.textContent);

describe('ExperimentsOverview', () => {
  const experiment = (id: string, overrides: Partial<Experiment> = {}) =>
    experimentFixture({ id, name: id, ...overrides });

  /** Answers the list endpoint from `workspace`, newest first, as the server filters and pages it. */
  function serve(workspace: Experiment[]) {
    api.on('get', '/api/experiments', ({ query }) => {
      const statuses = query.getAll('status');
      const matching = workspace.filter(({ status }) => statuses.includes(status));
      const limit = Number(query.get('limit'));
      return {
        experiments: matching.slice(0, limit),
        total: matching.length,
        limit,
        offset: 0,
      };
    });
  }

  const names = async () => {
    await screen.findByRole('list');
    return screen
      .getAllByRole('listitem')
      .map((item) => within(item).getByRole('link').getAttribute('href')?.split('/').at(-1));
  };

  it('links each experiment and shows its status, runs and start', async () => {
    serve([
      experiment('e1', {
        name: 'Titre ramp',
        status: 'active',
        program: 'Pichia',
        run_count: 1,
        started_at: '2026-08-03T08:00:00Z',
      }),
      experiment('e2', { name: 'Feed screen', created_at: '2026-08-01T10:00:00Z' }),
    ]);
    await renderApp(<ExperimentsOverview />);

    expect(await screen.findByText('1 active')).toBeInTheDocument();
    const rows = screen.getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('Titre ramp');
    expect(rows[0]).toHaveTextContent('Pichia');
    expect(rows[0]).toHaveTextContent('Active');
    expect(rows[0]).toHaveTextContent('1 run');
    expect(rows[0]).toHaveTextContent('Started 3 Aug 2026');
    expect(rows[1]).toHaveTextContent('Planned');
    expect(rows[1]).toHaveTextContent('0 runs');
    expect(rows[1]).toHaveTextContent('Created 1 Aug 2026');
    expect(screen.getByRole('link', { name: /Titre ramp/ })).toHaveAttribute(
      'href',
      '/experiments/e1'
    );
  });

  it('lists planned and completed experiments behind ten newer archived ones when none is active', async () => {
    serve([
      ...Array.from({ length: 10 }, (_, index) =>
        experiment(`archived-${index}`, { status: 'archived' })
      ),
      experiment('completed-1', { status: 'completed' }),
      experiment('planned-1'),
    ]);
    await renderApp(<ExperimentsOverview />);

    expect(await names()).toEqual(['completed-1', 'planned-1']);
    expect(screen.queryByText(/\d active$/)).toBeNull();
    expect(api.requestsTo('get', '/api/experiments').map(({ query }) => [...query])).toEqual([
      [
        ['status', 'active'],
        ['limit', '5'],
      ],
      [
        ['status', 'planned'],
        ['status', 'completed'],
        ['limit', '5'],
      ],
    ]);
  });

  it('puts active experiments first and stops at five', async () => {
    serve([
      ...['p1', 'p2', 'p3', 'p4', 'p5'].map((id) => experiment(id)),
      ...['a1', 'a2', 'a3'].map((id) => experiment(id, { status: 'active' })),
    ]);
    await renderApp(<ExperimentsOverview />);

    expect(await names()).toEqual(['a1', 'a2', 'a3', 'p1', 'p2']);
  });

  it('lists an experiment once when it is in both snapshots', async () => {
    api.on('get', '/api/experiments', ({ query }) => {
      const ids = query.get('status') === 'active' ? ['p1'] : ['p1', 'p2', 'p3', 'p4', 'p5'];
      return {
        experiments: ids.map((id) => experiment(id)),
        total: ids.length,
        limit: 5,
        offset: 0,
      };
    });
    await renderApp(<ExperimentsOverview />);

    expect(await names()).toEqual(['p1', 'p2', 'p3', 'p4', 'p5']);
  });

  it('offers to create an experiment when there are none', async () => {
    serve([]);
    await renderApp(<ExperimentsOverview />);

    expect(await screen.findByText('No experiments yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Create an experiment' })).toHaveAttribute(
      'href',
      '/experiments'
    );
  });

  it('offers a retry when the experiments fail to load', async () => {
    api.on('get', '/api/experiments', refusal(500, 'Experiments unreachable'));
    await renderApp(<ExperimentsOverview />);

    expect(await screen.findByText('Experiments unreachable')).toBeInTheDocument();
    expect(screen.queryByText('No experiments yet')).toBeNull();

    serve([experiment('e1', { name: 'Titre ramp' })]);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: /Titre ramp/ })).toBeInTheDocument();
  });
});

describe('NeedsAttention', () => {
  type Quality = { good: number; suspect: number; bad: number };

  function serveFailed(jobs: Parameters<typeof ingestionListItem>[0][], total = jobs.length) {
    api.on('get', '/api/ingestions', {
      jobs: jobs.map((job) => ingestionListItem({ status: 'failed', ...job })),
      total,
      limit: 5,
      offset: 0,
      has_more: total > jobs.length,
    });
  }

  function serveFlagged(runs: { id: string; name: string; quality: Quality }[], total?: number) {
    api.on('get', '/api/runs', {
      runs: runs.map(({ id, name }) => runListItemFixture({ id, name })),
      total: total ?? runs.length,
      limit: 5,
      offset: 0,
    });
    api.on('get', '/api/runs/summary', {
      sparkline_metric: null,
      columns: [],
      runs: runs.map(({ id, quality }) => ({
        run_id: id,
        quality,
        sparkline: null,
        mappings_to_review: 0,
        sparkline_series_count: 0,
        sparkline_unavailable_reason: null,
        metrics: [],
      })),
    });
  }

  async function sectionNamed(name: RegExp): Promise<HTMLElement> {
    const section = (await screen.findByRole('heading', { name })).closest('section');
    if (!section) throw new Error(`No section is headed ${name}`);
    return section;
  }

  beforeEach(() => {
    serveFailed([]);
    serveFlagged([]);
  });

  it('says what it checked when nothing failed and nothing is flagged', async () => {
    await renderApp(<NeedsAttention />);

    expect(await screen.findByText('No failed ingestions or flagged runs')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Flagged runs/ })).toBeNull();
    expect([...api.lastRequest('get', '/api/ingestions').query]).toEqual([
      ['status', 'failed'],
      ['status', 'dead_letter'],
      ['limit', '5'],
    ]);
    // There are no run ids to ask the point counts for.
    expect(api.requestsTo('get', '/api/runs/summary')).toEqual([]);
  });

  it('lists failed ingestions without a flagged section when no run is flagged', async () => {
    serveFailed(
      [
        { id: 'a', run_id: 'run-a', run_name: 'Run a', filename: 'a.csv' },
        { id: 'b', run_id: 'run-b', run_name: 'Fed-batch B', filename: '' },
      ],
      7
    );
    await renderApp(<NeedsAttention />);

    const section = await sectionNamed(/Failed ingestions/);
    expect(itemTexts(section)).toEqual(['a.csvRun a', 'Fed-batch B']);
    expect(within(section).getByRole('link', { name: '5 more' })).toHaveAttribute(
      'href',
      '/data-library'
    );
    expect(screen.queryByRole('heading', { name: /Flagged runs/ })).toBeNull();
    expect(screen.queryByText('No failed ingestions or flagged runs')).toBeNull();
  });

  it('links flagged runs and their point counts to Quality', async () => {
    serveFlagged([
      { id: 'r1', name: 'Fed-batch A', quality: { good: 900, suspect: 12, bad: 1 } },
      { id: 'r2', name: 'Fed-batch B', quality: { good: 10, suspect: 1, bad: 3 } },
    ]);
    await renderApp(<NeedsAttention />);

    await screen.findByText('12 suspect points, 1 bad point');
    const links = screen.getAllByRole('link');
    expect(links.map((link) => [link.getAttribute('href'), link.textContent])).toEqual([
      ['/runs/r1?tab=quality', 'Fed-batch A12 suspect points, 1 bad point'],
      ['/runs/r2?tab=quality', 'Fed-batch B1 suspect point, 3 bad points'],
    ]);
    const { query } = api.lastRequest('get', '/api/runs');
    expect(Object.fromEntries(query)).toEqual({
      flagged: 'true',
      sort: 'created_at',
      order: 'desc',
      limit: '5',
    });
    expect(api.lastRequest('get', '/api/runs/summary').query.getAll('ids')).toEqual(['r1', 'r2']);
  });

  it('links the flagged runs beyond the listed five to the library filtered to flagged runs', async () => {
    serveFlagged(
      ['r1', 'r2', 'r3', 'r4', 'r5'].map((id) => ({
        id,
        name: `Run ${id}`,
        quality: { good: 10, suspect: 1, bad: 0 },
      })),
      22
    );
    await renderApp(<NeedsAttention />);

    const section = await sectionNamed(/Flagged runs/);
    expect(within(section).getByRole('link', { name: '17 more' })).toHaveAttribute(
      'href',
      '/runs?flagged=true'
    );
  });

  it('retries failed lists without asking for point counts of no runs', async () => {
    api.on('get', '/api/ingestions', refusal(500, 'Ingestions unreachable'));
    await renderApp(<NeedsAttention />);

    expect(await screen.findByText('Ingestions unreachable')).toBeInTheDocument();
    expect(screen.queryByText('No failed ingestions or flagged runs')).toBeNull();

    serveFailed([]);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('No failed ingestions or flagged runs')).toBeInTheDocument();
    expect(api.requestsTo('get', '/api/runs/summary')).toEqual([]);
  });
});

describe('RecentActivity', () => {
  function event(overrides: Partial<ActivityEvent>): ActivityEvent {
    return {
      kind: 'runs',
      count: 1,
      latest_at: '2026-08-14T09:00:00Z',
      earliest_at: '2026-08-14T09:00:00Z',
      run_id: null,
      label: null,
      ...overrides,
    };
  }

  it('shows a bulk load as one line and single events with their run', async () => {
    api.on('get', '/api/activity', {
      events: [
        event({
          kind: 'analyses',
          latest_at: '2026-08-15T12:00:00Z',
          run_id: 'r1',
          label: 'growth_rate',
        }),
        event({ latest_at: '2026-08-15T11:00:00Z', run_id: 'r1', label: 'Fed-batch A' }),
        event({ kind: 'analyses', count: 24, latest_at: '2026-08-15T10:00:00Z' }),
        event({ count: 180, latest_at: '2026-08-14T09:29:50Z' }),
      ],
    });
    await renderApp(<RecentActivity />);

    const texts = itemTexts(await screen.findByRole('list'));
    expect(texts[0]).toContain('Analysis run · Growth rate');
    expect(texts[1]).toContain('Run added · Fed-batch A');
    expect(texts[2]).toContain('24 analyses run');
    expect(texts[3]).toContain('180 runs added');
    expect(screen.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/runs/r1',
      '/runs/r1',
      '/runs',
    ]);
  });

  it('shows a neutral activity row for an unfamiliar event kind', async () => {
    const unfamiliar = event({ label: 'Workspace update' });
    Reflect.set(unfamiliar, 'kind', 'workspace_update');
    api.on('get', '/api/activity', { events: [unfamiliar] });
    await renderApp(<RecentActivity />);

    expect(await screen.findByRole('listitem')).toHaveTextContent(
      'Workspace activity · Workspace update'
    );
  });

  it('prints times without a zone and names the local zone once in the heading', async () => {
    api.on('get', '/api/activity', {
      events: [
        event({ latest_at: '2025-02-19T12:00:00Z', run_id: 'r1', label: 'A' }),
        event({ latest_at: '2025-02-18T12:00:00Z', run_id: 'r2', label: 'B' }),
      ],
    });
    await renderApp(<RecentActivity />);

    const times = (await screen.findAllByRole('listitem')).map(
      (item) => item.querySelector('time')?.textContent
    );
    expect(times[0]).toMatch(/^19 Feb 2025, \d{2}:\d{2}$/);
    expect(times[1]).toMatch(/^18 Feb 2025, \d{2}:\d{2}$/);
    expect(screen.getAllByText(/^Local time \(.+\)$/)).toHaveLength(1);
  });

  it('renders skeletons, then says an empty workspace has no activity and names no zone', async () => {
    const reply = deferredReply<{ events: ActivityEvent[] }>();
    api.on('get', '/api/activity', reply.promise);
    const { container } = await renderApp(<RecentActivity />);

    expect(container.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0);
    expect(screen.queryByText('No activity yet')).toBeNull();

    reply.resolve({ events: [] });
    expect(await screen.findByText('No activity yet')).toBeInTheDocument();
    expect(screen.queryByText(/^Local time/)).toBeNull();
  });

  it('offers a retry when the activity fails to load', async () => {
    api.on(
      'get',
      '/api/activity',
      inTurn(refusal(500, 'Activity unreachable'), { events: [event({ label: 'Fed-batch A' })] })
    );
    await renderApp(<RecentActivity />);

    expect(await screen.findByText('Activity unreachable')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('listitem')).toHaveTextContent('Run added · Fed-batch A');
  });
});

describe('StatsCards', () => {
  function linkFor(title: string): HTMLAnchorElement {
    const link = screen.getByText(title).closest('a');
    if (!link) throw new Error(`No link wraps the "${title}" card`);
    return link;
  }

  beforeEach(() => {
    api.on('get', '/api/runs/facets', ({ query }) => ({
      total: query.get('status') === 'completed' ? 17 : 42,
      facets: emptyRunFacets,
    }));
    api.on('get', '/api/ingestions', { jobs: [], total: 5, limit: 1, offset: 0, has_more: true });
  });

  it('links each of the three workspace KPIs to the view that reports the same number', async () => {
    await renderApp(<StatsCards />);

    await screen.findByText('42');
    expect(screen.getAllByRole('link')).toHaveLength(3);
    expect(within(linkFor('Runs in workspace')).getByText('42')).toBeInTheDocument();
    expect(within(linkFor('Completed runs')).getByText('17')).toBeInTheDocument();
    expect(within(linkFor('Ingestions, last 7 days')).getByText('5')).toBeInTheDocument();
    expect(linkFor('Runs in workspace')).toHaveAttribute('href', '/runs');
    expect(linkFor('Completed runs')).toHaveAttribute('href', '/runs?status=completed');
    expect(linkFor('Ingestions, last 7 days')).toHaveAttribute('href', '/upload');
  });

  it('renders skeletons instead of placeholder numbers while loading', async () => {
    api.on('get', '/api/ingestions', deferredReply<never>().promise);
    const { container } = await renderApp(<StatsCards />);

    await waitFor(() => expect(api.requests).toHaveLength(3));
    expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(3);
    expect(screen.queryByText('--')).not.toBeInTheDocument();
  });

  it('offers a retry rather than numbers when the workspace data fails to load', async () => {
    api.on(
      'get',
      '/api/ingestions',
      inTurn(refusal(500, 'Workspace unreachable'), {
        jobs: [],
        total: 5,
        limit: 1,
        offset: 0,
        has_more: true,
      })
    );
    await renderApp(<StatsCards />);

    expect(await screen.findByText('Workspace unreachable')).toBeInTheDocument();
    expect(screen.queryByText('42')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('42')).toBeInTheDocument();
  });
});
