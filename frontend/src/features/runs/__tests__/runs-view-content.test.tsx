import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply, inTurn, type RecordedRequest, refusal } from '@/__tests__/fetch-stub';
import { toast } from '@/__tests__/toast-mock';
import { preloadRunsTable } from '@/features/runs/__tests__/runs-table-preload';
import type { RunListResponse, RunSummaryResponse } from '@/lib/api/endpoints/runs';
import {
  emptyFacets,
  emptySummary,
  FACETS,
  listPage,
  oneRowPages,
  RUNS,
  renderRuns,
  runNamed,
  SUMMARY,
  serveRuns,
  stubStorage,
} from './runs-view-fixtures';

vi.mock('echarts-for-react/lib/core', () => ({ default: () => null }));

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

preloadRunsTable();

afterEach(() => vi.unstubAllGlobals());

describe('runs list', () => {
  it('shows a skeleton, then the returned run', async () => {
    const list = deferredReply<RunListResponse>();
    serveRuns().on('get', RUNS, list.promise);
    await renderRuns();
    expect(screen.getByTestId('runs-skeleton')).toBeInTheDocument();

    list.resolve(listPage([runNamed('Loaded run', { operation_mode: 'fed_batch' })]));

    expect(await screen.findByRole('link', { name: 'Loaded run' })).toHaveAttribute(
      'href',
      '/runs/loaded-run'
    );
    expect(screen.getByRole('columnheader', { name: 'Operation mode' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'fed_batch' })).toBeInTheDocument();
  });

  it.each([
    ['list', RUNS, listPage([runNamed('Run 1')])],
    ['filters', FACETS, emptyFacets],
    ['summaries', SUMMARY, emptySummary],
  ] as const)(
    'reports %s that cannot be read, and reads them again on retry',
    async (name, route, reply) => {
      serveRuns(runNamed('Run 1')).on(
        'get',
        new RegExp(`^${route}$`),
        inTurn<unknown>(refusal(500, `${name} unavailable`), reply)
      );
      await renderRuns();

      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent(`${name} unavailable`);
      await userEvent.click(within(alert).getByRole('button', { name: 'Retry' }));

      await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
      expect(await screen.findByRole('link', { name: 'Run 1' })).toBeInTheDocument();
    }
  );

  it('keeps the last good rows when a later page fails, with a banner and Retry', async () => {
    const api = serveRuns();
    api.on('get', RUNS, listPage([runNamed('Kept Run')], { total: 120 }));
    await renderRuns();
    await screen.findByRole('link', { name: 'Kept Run' });
    api.on('get', RUNS, refusal(504, 'gateway timeout'));

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('gateway timeout');
    expect(screen.getByRole('link', { name: 'Kept Run' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('requests the next server page and compares runs selected across pages', async () => {
    const api = serveRuns();
    api.on(
      'get',
      RUNS,
      oneRowPages(51, (offset) => runNamed(offset === 50 ? 'Page Two' : 'Page One'))
    );
    const { router } = await renderRuns();

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Page One' }));
    await userEvent.click(screen.getByRole('button', { name: /next/i }));
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Page Two' }));

    expect(Object.fromEntries(api.lastRequest('get', RUNS).query)).toMatchObject({
      limit: '50',
      offset: '50',
    });
    expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('2 of 12 selected');
    expect(screen.getByRole('table').parentElement?.parentElement).toHaveTextContent(
      'Showing 51–51 of 51 runs'
    );
    expect(screen.getByRole('link', { name: 'Page Two' })).toHaveAttribute(
      'href',
      '/runs/page-two'
    );

    await userEvent.click(screen.getByTestId('compare-runs-button'));
    await waitFor(() =>
      expect(router.state.location.href).toBe('/analytics/compare?runs=page-one%2Cpage-two')
    );
    expect(router.history.length).toBe(3);
  });

  it('remembers the density the reader picked', async () => {
    const store = stubStorage();
    serveRuns(runNamed('Dense Run', { program: 'FP-MAB-411', site: 'Basel pilot' }));

    const { unmount } = await renderRuns();
    expect(await screen.findByText('FP-MAB-411 · Basel pilot')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('radio', { name: 'Compact' }));
    expect(screen.queryByText('FP-MAB-411 · Basel pilot')).not.toBeInTheDocument();
    expect(store.get('runs_density')).toBe('compact');

    unmount();
    await renderRuns();
    await screen.findByRole('link', { name: 'Dense Run' });
    expect(screen.queryByText('FP-MAB-411 · Basel pilot')).not.toBeInTheDocument();
  });

  it('keeps focus on a run link when the run summaries arrive', async () => {
    const summary = deferredReply<RunSummaryResponse>();
    serveRuns(runNamed('Focused Run')).on('get', SUMMARY, summary.promise);

    const { queryClient } = await renderRuns();
    const link = await screen.findByRole('link', { name: 'Focused Run' });
    act(() => link.focus());

    await act(async () => summary.resolve(emptySummary));
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));

    expect(screen.getByRole('link', { name: 'Focused Run' })).toHaveFocus();
  });
});

describe('empty workspace', () => {
  const active = { id: 'w', slug: 'acme-bio', name: 'Acme Bio', role: 'admin' };
  const demo = { id: 'demo-workspace', slug: 'alpha', name: 'Alpha Studies', role: 'viewer' };

  it('replaces the whole list with onboarding when the workspace has no runs', async () => {
    serveRuns();
    await renderRuns();

    expect(await screen.findByText('Plot your first run')).toBeInTheDocument();
    expect(screen.queryByText('No runs yet in this workspace')).not.toBeInTheDocument();
    expect(screen.queryByTestId('runs-filter-chips')).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Upload' })).not.toBeInTheDocument();
  });

  it('offers the demo workspace when the reader is a member of it', async () => {
    const selectWorkspace = vi.fn(async () => {});
    serveRuns();
    await renderRuns('', {
      selectWorkspace,
      principal: { workspaces: [active, demo], example_workspace_id: demo.id },
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Open example project' }));
    await userEvent.click(screen.getByRole('button', { name: 'Open shared workspace' }));

    expect(selectWorkspace).toHaveBeenCalledWith('demo-workspace');
  });

  it.each([
    ['the reader holds no demo membership', null],
    ['the empty workspace is itself the demo one', active.id],
  ])('omits the demo action when %s', async (_case, example_workspace_id) => {
    serveRuns();
    await renderRuns('', { principal: { workspaces: [active], example_workspace_id } });

    expect(await screen.findByText('Plot your first run')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Open example project' }));
    expect(screen.queryByRole('button', { name: 'Open shared workspace' })).not.toBeInTheDocument();
  });

  it('keeps the filters and the table header when the filters match nothing', async () => {
    serveRuns();
    await renderRuns('status=archived');

    expect(await screen.findByTestId('runs-no-matches')).toBeInTheDocument();
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Archived');
    expect(screen.getAllByRole('columnheader').length).toBeGreaterThan(0);
    expect(screen.queryByText('Plot your first run')).not.toBeInTheDocument();
  });
});

describe('CSV export', () => {
  const FILTER = 'status=completed&strain=MG1655&medium=Demo-Y&strain_medium_match=or';
  const EXPORT_LIMIT = 200;
  // The screen gets three rows of the matching total, so a case pays for the export walk
  // rather than for rendering a full page of the table.
  const SCREEN_ROWS = 3;
  const saved: Blob[] = [];

  beforeEach(() => {
    saved.length = 0;
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
      saved.push(blob as Blob);
      return 'blob:export';
    });
  });

  function serveMatching(count: number, exportPage?: (offset: number) => unknown) {
    const matching = Array.from({ length: count }, (_, index) =>
      runNamed(`Filtered Run ${index}`, {
        strain: 'MG1655',
        medium: 'Rich',
        experiment_name: 'Autumn screen',
        timezone: 'Europe/Zurich',
        run_start_ts_utc: '2026-10-02T15:00:00Z',
      })
    );
    const pageAt = (limit: number, offset: number) => ({
      ...listPage(matching.slice(offset, offset + limit), { total: count, offset }),
      limit,
    });
    const api = serveRuns();
    api.on('get', '/api/seed-links', {
      runs: [{ id: 'filtered-run-1', name: 'Filtered Run 1', strain: null, status: 'completed' }],
      links: [
        {
          id: 'link',
          run_id: 'filtered-run-1',
          bank: 'Working bank',
          lot: '3',
          passage: 0,
          volume_ml: 10,
        },
      ],
    });
    api.on('get', /^\/api\/runs$/, ({ query }: RecordedRequest) => {
      if (Number(query.get('limit')) !== EXPORT_LIMIT) return pageAt(SCREEN_ROWS, 0);
      const offset = Number(query.get('offset'));
      return exportPage?.(offset) ?? pageAt(EXPORT_LIMIT, offset);
    });
    const exportQueries = () =>
      api
        .requestsTo('get', RUNS)
        .map(({ query }) => Object.fromEntries(query))
        .filter(({ limit }) => limit === String(EXPORT_LIMIT));
    return { pageAt, exportQueries };
  }

  async function savedLines() {
    await waitFor(() => expect(saved).toHaveLength(1));
    return (await saved[0].text()).split('\n');
  }

  it('writes every row of a three-page filter to one CSV', async () => {
    const lastPage = deferredReply<RunListResponse>();
    const { pageAt, exportQueries } = serveMatching(401, (offset) =>
      offset === 400 ? lastPage.promise : undefined
    );
    await renderRuns(FILTER);
    const exportButton = await screen.findByRole('button', { name: 'Export CSV' });
    expect(exportButton).toHaveAttribute(
      'title',
      'Exports every run matching the current filters to one CSV file.'
    );

    await userEvent.click(exportButton);

    await waitFor(() => expect(exportQueries()).toHaveLength(3));
    expect(screen.getByRole('button', { name: 'Exporting CSV…' })).toBeDisabled();
    const filter = {
      status: 'completed',
      strain: 'MG1655',
      medium: 'Demo-Y',
      strain_medium_match: 'or',
      sort: 'start_time',
      order: 'desc',
    };
    expect(exportQueries()).toEqual(
      ['0', '200', '400'].map((offset) => expect.objectContaining({ ...filter, offset }))
    );

    lastPage.resolve(pageAt(EXPORT_LIMIT, 400));

    const lines = await savedLines();
    expect(lines).toHaveLength(402);
    expect(lines[401]).toContain('Filtered Run 400,completed,2026-10-02T15:00:00.000Z');
    expect(lines[401]).toContain('Autumn screen,MG1655,Rich,Europe/Zurich,');
    expect(lines[401]).toContain('""strain_medium_match"":""or""');
    expect(await screen.findByRole('button', { name: 'Export CSV' })).toBeEnabled();
  });

  it('writes no file and re-enables the button when a page fails', async () => {
    serveMatching(201, (offset) =>
      offset === 200 ? refusal(500, 'second page failed') : undefined
    );
    await renderRuns(FILTER);

    await userEvent.click(await screen.findByRole('button', { name: 'Export CSV' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringMatching(/^Could not export runs: API Error: 500\s*$/)
      )
    );
    expect(saved).toHaveLength(0);
    expect(await screen.findByRole('button', { name: 'Export CSV' })).toBeEnabled();
  });

  it('exports only the selected runs, without walking the filter', async () => {
    const { exportQueries } = serveMatching(120);
    await renderRuns(FILTER);

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Filtered Run 1' }));
    await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

    const lines = await savedLines();
    expect(lines).toHaveLength(2);
    expect(lines[1]).toContain(
      'Working bank · Lot 3 · Passage 0 → Filtered Run 1 (filtered-run-1) · 10 mL'
    );
    expect(exportQueries()).toHaveLength(0);
  });

  it('tells the user when the selected-runs export fails', async () => {
    vi.mocked(URL.createObjectURL).mockImplementation(() => {
      throw new Error('download blocked');
    });
    serveMatching(3);
    await renderRuns(FILTER);

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Select Filtered Run 1' }));
    await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Could not export runs: download blocked')
    );
  });
});
