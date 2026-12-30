import { screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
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
});
