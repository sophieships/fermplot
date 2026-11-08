import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { groupByExperiment } from '../lib/grouping';
import RunsView from '../runs-view';
import { RunStatus } from '@/lib/run-status';
import { generateTestRuns, renderWithProviders } from './test-utils';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';
import { toast } from '@/__tests__/toast-mock';

const authMocks = vi.hoisted(() => ({
  role: 'admin' as string | undefined,
  workspaces: [] as { id: string; slug: string; name: string; role: string }[],
  exampleWorkspaceId: null as string | null,
  selectWorkspace: vi.fn(async () => {}),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    list: vi.fn(),
    facets: vi.fn(),
    archive: vi.fn(),
    summary: vi.fn(),
  },
  metricColumnParam: (code: string, aggregation: string) => `metric:${code}:${aggregation}`,
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn(async () => ({ metrics: [], total: 0, limit: 200, offset: 0 })) },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);

vi.mock('@/lib/api/endpoints/units', () => ({
  unitsAPI: { list: vi.fn(async () => []) },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>);

vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));

// next/dynamic would transform the table inside the first test's timeout.
beforeAll(async () => {
  await import('@/features/runs/components/runs-table');
});

beforeEach(() => {
  navigation.pathname = '/runs';
});

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isSwitching: false,
    selectWorkspace: authMocks.selectWorkspace,
    principal: {
      active_workspace: { id: 'active-workspace', role: authMocks.role },
      workspaces: authMocks.workspaces,
      example_workspace_id: authMocks.exampleWorkspaceId,
    },
  }),
}));

const EMPTY_LIST_RESPONSE = { runs: [], total: 0, limit: 50, offset: 0 };
const archiveReceipt = {
  receipt_id: '11111111-1111-4111-8111-111111111111',
  operation: 'run.archive' as const,
  idempotency_key: 'ui-test',
  status_code: 200,
  committed_at: '2026-08-17T00:00:00Z',
  result: { kind: 'run' as const, id: '22222222-2222-4222-8222-222222222222', data_revision: '0' },
};
const EMPTY_SUMMARY_RESPONSE = { sparkline_metric: null, columns: [], runs: [] };
const EMPTY_FACET_FIELD = { buckets: [], missing_count: 0 };
const EMPTY_FACETS_RESPONSE = {
  facets: {
    program: EMPTY_FACET_FIELD,
    site: EMPTY_FACET_FIELD,
    scale_l: EMPTY_FACET_FIELD,
    organism: EMPTY_FACET_FIELD,
    product: EMPTY_FACET_FIELD,
    model_key: EMPTY_FACET_FIELD,
    operation_mode: EMPTY_FACET_FIELD,
    anomaly_profile: EMPTY_FACET_FIELD,
    campaign: EMPTY_FACET_FIELD,
    seed: EMPTY_FACET_FIELD,
    tags: EMPTY_FACET_FIELD,
  },
  total: 0,
};

describe('RunsViewContent', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  it('shows a filters failure and retries the request', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);
    vi.mocked(runsAPI.facets).mockRejectedValue(new Error('filters unavailable'));
    renderWithProviders(<RunsView />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not load filters: filters unavailable');
    const before = vi.mocked(runsAPI.facets).mock.calls.length;
    await userEvent.setup().click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(vi.mocked(runsAPI.facets).mock.calls.length).toBeGreaterThan(before));
  });

  it('shows loading skeleton initially', () => {
    vi.mocked(runsAPI.list).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<RunsView />);
    expect(screen.getByTestId('runs-skeleton')).toBeInTheDocument();
  });

  it('renders the returned run after loading', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      ...EMPTY_LIST_RESPONSE,
      total: 1,
      runs: [
        {
          id: 'loaded-run',
          name: 'Loaded run',
          status: 'completed',
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
    } as never);
    renderWithProviders(<RunsView />);
    expect(await screen.findByRole('link', { name: 'Loaded run' })).toHaveAttribute(
      'href',
      '/runs/loaded-run'
    );
  });

  it('shows error message when API call fails', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Network error'));
    renderWithProviders(<RunsView />);
    await waitFor(() => {
      expect(screen.getByText(/Could not load runs/)).toBeInTheDocument();
    });
    expect(screen.getByText(/Network error/)).toBeInTheDocument();
  });

  it('shows the failure when the run summaries cannot be read', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [
        {
          id: 'run-1',
          name: 'Run 1',
          status: RunStatus.COMPLETED,
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    } as never);
    vi.mocked(runsAPI.summary).mockRejectedValue(new Error('summary unavailable'));

    renderWithProviders(<RunsView />);

    expect(
      await screen.findByText('Could not read the run summaries: summary unavailable')
    ).toBeInTheDocument();
  });

  it('retries API call when retry button is clicked', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list)
      .mockRejectedValueOnce(new Error('First failure'))
      .mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    });

    const before = vi.mocked(runsAPI.list).mock.calls.length;
    await user.click(screen.getByRole('button', { name: /retry/i }));

    await waitFor(() => expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(before));
  });

  it('requests the next server page and keeps cross-page selections', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockImplementation(async (params) => ({
      runs:
        params?.offset === 50
          ? ([
              {
                id: 'page-two',
                name: 'Page Two Run',
                status: RunStatus.COMPLETED,
                created_at: '2026-01-02T00:00:00Z',
              },
            ] as never)
          : ([
              {
                id: 'page-one',
                name: 'Page One Run',
                status: RunStatus.COMPLETED,
                created_at: '2026-01-01T00:00:00Z',
              },
            ] as never),
      total: 51,
      limit: 50,
      offset: params?.offset ?? 0,
    }));

    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Page One Run' }));
    await user.click(screen.getByRole('button', { name: /next/i }));
    await user.click(await screen.findByRole('checkbox', { name: 'Select Page Two Run' }));

    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ limit: 50, offset: 50 }),
      expect.anything()
    );
    expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('2 of 12 selected');
    expect(screen.getByRole('table').parentElement?.parentElement).toHaveTextContent(
      'Showing 51–51 of 51 runs'
    );
    expect(screen.getByRole('link', { name: 'Page Two Run' })).toHaveAttribute(
      'href',
      '/runs/page-two'
    );

    await user.click(screen.getByTestId('compare-runs-button'));
    expect(navigation.push).toHaveBeenCalledWith(
      '/analytics/compare?runs=page-one%2Cpage-two'
    );
  });
});

describe('RunsViewContent filtered export', () => {
  const EXPORT_LIMIT = 200;
  // The screen request answers with three rows out of the matching total, so the case pays for
  // the export walk rather than for rendering a full page of the table.
  const SCREEN_ROWS = 3;

  function filteredRuns(count: number) {
    return Array.from({ length: count }, (_, index) => ({
      id: `filtered-${index}`,
      name: `Filtered Run ${index}`,
      status: RunStatus.COMPLETED,
      created_at: '2026-01-01T00:00:00Z',
    }));
  }

  function pageOf(runs: ReturnType<typeof filteredRuns>, limit: number, offset: number) {
    return { runs: runs.slice(offset, offset + limit), total: runs.length, limit, offset } as never;
  }

  function captureExportedBlob() {
    const captured: { blob: Blob | null } = { blob: null };
    vi.mocked(URL.createObjectURL).mockImplementationOnce((blob) => {
      captured.blob = blob as Blob;
      return 'mock-object-url';
    });
    return captured;
  }

  function exportPageCalls() {
    return vi
      .mocked(runsAPI.list)
      .mock.calls.map(([params]) => params)
      .filter((params) => params?.limit === EXPORT_LIMIT);
  }

  beforeEach(() => {
    vi.clearAllMocks();
    navigation.search = 'status=completed';
    authMocks.role = 'admin';
    authMocks.workspaces = [];
    authMocks.exampleWorkspaceId = null;
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  afterEach(() => {
    navigation.search = '';
  });

  it('writes every row of a three-page filter to one CSV', async () => {
    const user = userEvent.setup();
    const matching = filteredRuns(401);
    let releaseLastPage: ((response: never) => void) | undefined;
    const lastPage = new Promise<never>((resolve) => {
      releaseLastPage = resolve;
    });

    vi.mocked(runsAPI.list).mockImplementation(async (params) => {
      if (params?.limit !== EXPORT_LIMIT) return pageOf(matching, SCREEN_ROWS, 0);
      const offset = params.offset ?? 0;
      return offset === 400 ? lastPage : pageOf(matching, EXPORT_LIMIT, offset);
    });
    const captured = captureExportedBlob();

    renderWithProviders(<RunsView />);
    const exportButton = await screen.findByRole('button', { name: 'Export CSV' });
    expect(exportButton).toHaveAttribute(
      'title',
      'Exports every run matching the current filters to one CSV file.'
    );

    await user.click(exportButton);

    await waitFor(() => expect(exportPageCalls()).toHaveLength(3));
    expect(screen.getByRole('button', { name: 'Exporting CSV…' })).toBeDisabled();
    const filterParams = { status: [RunStatus.COMPLETED], sort: 'start_time', order: 'desc' };
    expect(exportPageCalls()).toEqual([
      expect.objectContaining({ ...filterParams, offset: 0 }),
      expect.objectContaining({ ...filterParams, offset: 200 }),
      expect.objectContaining({ ...filterParams, offset: 400 }),
    ]);

    releaseLastPage?.(pageOf(matching, EXPORT_LIMIT, 400));

    await waitFor(() => expect(captured.blob).not.toBeNull());
    const csv = await (captured.blob as unknown as Blob).text();
    expect(csv.split('\n')).toHaveLength(402);
    expect(await screen.findByRole('button', { name: 'Export CSV' })).toBeEnabled();
  });

  it('writes no file and re-enables the button when a page fails', async () => {
    const user = userEvent.setup();
    const matching = filteredRuns(201);

    vi.mocked(runsAPI.list).mockImplementation(async (params) => {
      if (params?.limit !== EXPORT_LIMIT) return pageOf(matching, SCREEN_ROWS, 0);
      if (params.offset === 200) throw new Error('second page failed');
      return pageOf(matching, EXPORT_LIMIT, params.offset ?? 0);
    });

    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('button', { name: 'Export CSV' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Could not export runs: second page failed')
    );
    expect(URL.createObjectURL).not.toHaveBeenCalled();
    expect(await screen.findByRole('button', { name: 'Export CSV' })).toBeEnabled();
  });

  it('exports only the selected runs, without walking the filter', async () => {
    const user = userEvent.setup();
    const matching = filteredRuns(120);
    vi.mocked(runsAPI.list).mockImplementation(async () => pageOf(matching, SCREEN_ROWS, 0));
    const captured = captureExportedBlob();

    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Filtered Run 1' }));
    await user.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() => expect(captured.blob).not.toBeNull());
    const csv = await (captured.blob as unknown as Blob).text();
    expect(csv.split('\n')).toHaveLength(2);
    expect(csv).toContain('Filtered Run 1');
    expect(exportPageCalls()).toHaveLength(0);
  });

  it('tells the user when the selected-runs export fails', async () => {
    const user = userEvent.setup();
    const matching = filteredRuns(3);
    vi.mocked(runsAPI.list).mockImplementation(async () => pageOf(matching, SCREEN_ROWS, 0));
    vi.mocked(URL.createObjectURL).mockImplementationOnce(() => {
      throw new Error('download blocked');
    });

    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Filtered Run 1' }));
    await user.click(screen.getByRole('button', { name: 'Export CSV' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Could not export runs: download blocked')
    );
  });
});

describe('RunsViewContent bulk archive', () => {
  function listOf(names: string[]) {
    return {
      runs: names.map((name, index) => ({
        id: `run-${index}`,
        name,
        status: RunStatus.COMPLETED,
        created_at: '2026-01-01T00:00:00Z',
      })),
      total: names.length,
      limit: 50,
      offset: 0,
    } as never;
  }

  async function selectAllAndOpenDialog(names: string[]) {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(names));
    renderWithProviders(<RunsView />);
    await screen.findByRole('checkbox', { name: `Select ${names.at(-1)}` });
    await user.click(screen.getByRole('checkbox', { name: 'Select all runs on this page' }));
    await user.click(screen.getByTestId('archive-runs-button'));
    await user.click(await screen.findByLabelText('Reason'));
    await user.paste('Superseded');
    return user;
  }

  beforeEach(() => {
    vi.clearAllMocks();
    authMocks.role = 'admin';
    authMocks.workspaces = [];
    authMocks.exampleWorkspaceId = null;
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('names the selected runs and archives nothing until confirmed', async () => {
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByText('Archive 2 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run One')).toBeInTheDocument();
    expect(within(dialog).getByText('Run Two')).toBeInTheDocument();
    expect(runsAPI.archive).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Archive runs' }));
    await waitFor(() => expect(runsAPI.archive).toHaveBeenCalledTimes(2));
  });

  it('counts the overflow instead of listing every selected run', async () => {
    await selectAllAndOpenDialog(Array.from({ length: 12 }, (_, i) => `Run ${i}`));

    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByText('Archive 12 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run 9')).toBeInTheDocument();
    expect(within(dialog).queryByText('Run 10')).not.toBeInTheDocument();
    expect(within(dialog).getByText('and 2 more')).toBeInTheDocument();
  });

  it('archives each run and refetches the list and its facets', async () => {
    vi.mocked(runsAPI.archive).mockResolvedValue(archiveReceipt);
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);
    const listCallsBefore = vi.mocked(runsAPI.list).mock.calls.length;
    const facetCallsBefore = vi.mocked(runsAPI.facets).mock.calls.length;

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() => expect(runsAPI.archive).toHaveBeenCalledTimes(2));
    expect(runsAPI.archive).toHaveBeenNthCalledWith(
      1,
      'run-0',
      expect.stringMatching(/^ui-/),
      'Superseded'
    );
    expect(runsAPI.archive).toHaveBeenNthCalledWith(
      2,
      'run-1',
      expect.stringMatching(/^ui-/),
      'Superseded'
    );
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(listCallsBefore)
    );
    expect(vi.mocked(runsAPI.facets).mock.calls.length).toBeGreaterThan(facetCallsBefore);
    expect(toast.success).toHaveBeenCalledWith('Archived 2 runs.');
  });

  it('summarises a partial failure rather than reporting nothing', async () => {
    vi.mocked(runsAPI.archive)
      .mockResolvedValueOnce(archiveReceipt)
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(archiveReceipt);
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two', 'Run Three']);
    const listCallsBefore = vi.mocked(runsAPI.list).mock.calls.length;

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Archived 2 of 3 runs. boom (Run Two)')
    );
    expect(toast.success).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(listCallsBefore)
    );
    expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('1 of 12 selected');
  });

  it('names every distinct failure cause instead of blaming the first', async () => {
    vi.mocked(runsAPI.archive)
      .mockRejectedValueOnce(new APIError(403, 'Forbidden', { detail: { code: 'x' } }))
      .mockRejectedValueOnce(new APIError(500, 'Internal Server Error', 'Internal Server Error'));
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Archived 0 of 2 runs. Archiving a run needs the admin role in this workspace. (Run One) The server could not complete that. Try again shortly. (Run Two)'
      )
    );
  });

  it('offers a viewer no archive control at all', async () => {
    authMocks.role = 'viewer';
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));

    expect(screen.getByTestId('runs-selection-toolbar')).toBeInTheDocument();
    expect(screen.queryByTestId('archive-runs-button')).not.toBeInTheDocument();
  });

  it('docks the selection bar under the table where the column cannot hold it', async () => {
    type Entry = {
      target: Element;
      contentRect: { width: number };
      borderBoxSize: { inlineSize: number; blockSize: number }[];
    };
    const observed: { callback: (entries: Entry[]) => void; targets: Element[] }[] = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        private readonly record: { callback: (entries: Entry[]) => void; targets: Element[] };
        constructor(callback: (entries: Entry[]) => void) {
          this.record = { callback, targets: [] };
          observed.push(this.record);
        }
        observe(target: Element) {
          this.record.targets.push(target);
        }
        unobserve() {}
        disconnect() {}
      }
    );
    const layout = (column: number, bar: number) =>
      act(() => {
        for (const { callback, targets } of observed) {
          callback(
            targets.map((target) => {
              const width =
                target.getAttribute('data-testid') === 'runs-selection-toolbar' ? bar : column;
              return {
                target,
                contentRect: { width },
                borderBoxSize: [{ inlineSize: width, blockSize: 0 }],
              };
            })
          );
        }
      });
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    const placement = () =>
      screen.getByTestId('runs-selection-toolbar').getAttribute('data-placement');
    expect(placement()).toBe('floating');

    layout(1128, 638);
    expect(placement()).toBe('floating');

    layout(965, 638);
    expect(placement()).toBe('docked');

    layout(966, 638);
    expect(placement()).toBe('floating');

    layout(966, 670);
    expect(placement()).toBe('docked');
  });

  it('keeps the confirm disabled until a reason is given', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    await user.click(screen.getByTestId('archive-runs-button'));

    expect(await screen.findByRole('button', { name: 'Archive run' })).toBeDisabled();

    await user.click(screen.getByLabelText('Reason'));
    await user.paste('Superseded');
    expect(screen.getByRole('button', { name: 'Archive run' })).toBeEnabled();
  });
});

describe('groupByExperiment with missing experimentId', () => {
  it('groups runs with undefined experimentId separately from named experiments', () => {
    const runs = generateTestRuns(3);
    runs[0].experimentId = 'exp-1';
    runs[1].experimentId = undefined;
    runs[2].experimentId = undefined;

    const groups = groupByExperiment(runs, new Set());
    const groupHeaders = groups.filter((r) => r.rowType === 'group');

    expect(groupHeaders).toHaveLength(2);
    const keys = groupHeaders.map((g) => g.groupKey);
    expect(keys).toContain('experiment-exp-1');
    expect(keys).toContain('experiment-no-experiment');
    expect(groupHeaders.find((g) => g.groupKey === 'experiment-no-experiment')?.groupCount).toBe(2);
  });
});

describe('RunsView empty and failed states', () => {
  // happy-dom's localStorage does not round-trip, so the density test drives a real one.
  const store = new Map<string, string>();

  beforeEach(() => {
    vi.clearAllMocks();
    store.clear();
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => store.set(key, value),
      removeItem: (key: string) => store.delete(key),
      clear: () => store.clear(),
    });
    navigation.search = '';
    authMocks.role = 'admin';
    authMocks.workspaces = [];
    authMocks.exampleWorkspaceId = null;
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  it('replaces the whole list with onboarding when the workspace has no runs', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
    expect(screen.queryByText('No runs yet in this workspace')).not.toBeInTheDocument();
    expect(screen.queryByTestId('runs-filter-chips')).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Upload' })).not.toBeInTheDocument();
  });

  it('offers the demo workspace in the header when the reader is a member of it', async () => {
    const user = userEvent.setup();
    authMocks.workspaces = [
      { id: 'active-workspace', slug: 'acme-bio', name: 'Acme Bio', role: 'admin' },
      { id: 'demo-workspace', slug: 'alpha-studies', name: 'Alpha Studies', role: 'viewer' },
    ];
    authMocks.exampleWorkspaceId = 'demo-workspace';
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    await user.click(await screen.findByRole('button', { name: 'See a demo run' }));

    expect(authMocks.selectWorkspace).toHaveBeenCalledWith('demo-workspace');
  });

  it('omits the demo action when the reader holds no demo membership', async () => {
    authMocks.workspaces = [
      { id: 'active-workspace', slug: 'acme-bio', name: 'Acme Bio', role: 'admin' },
    ];
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'See a demo run' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'See a demo run' })).not.toBeInTheDocument();
  });

  it('omits the demo action when the empty workspace is itself the demo one', async () => {
    authMocks.workspaces = [
      { id: 'active-workspace', slug: 'demo-lab', name: 'Demo Lab', role: 'viewer' },
    ];
    authMocks.exampleWorkspaceId = 'active-workspace';
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'See a demo run' })).not.toBeInTheDocument();
  });

  it('keeps the filters and the table header when the filters match nothing', async () => {
    navigation.search = 'status=archived';
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('runs-no-matches')).toBeInTheDocument();
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Archived');
    expect(screen.getAllByRole('columnheader').length).toBeGreaterThan(0);
    expect(screen.queryByText('No runs yet')).not.toBeInTheDocument();
  });

  it('keeps the last good rows when a reload fails, with a banner and Retry', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValueOnce({
      runs: [
        {
          id: 'kept',
          name: 'Kept Run',
          status: RunStatus.COMPLETED,
          created_at: '2026-01-01T00:00:00Z',
        },
      ] as never,
      total: 120,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<RunsView />);
    await screen.findByRole('link', { name: 'Kept Run' });

    vi.mocked(runsAPI.list).mockRejectedValue(new Error('gateway timeout'));
    await user.click(screen.getByRole('button', { name: 'Next' }));

    expect(await screen.findByText(/Could not refresh the list/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Kept Run' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('remembers the density the reader picked', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [
        {
          id: 'dense',
          name: 'Dense Run',
          status: RunStatus.COMPLETED,
          created_at: '2026-01-01T00:00:00Z',
          program: 'FP-MAB-411',
          site: 'Basel pilot',
        },
      ] as never,
      total: 1,
      limit: 50,
      offset: 0,
    });

    const { unmount } = renderWithProviders(<RunsView />);
    await screen.findByRole('link', { name: 'Dense Run' });
    expect(await screen.findByText('FP-MAB-411 · Basel pilot')).toBeInTheDocument();

    await user.click(screen.getByRole('radio', { name: 'Compact' }));
    expect(screen.queryByText('FP-MAB-411 · Basel pilot')).not.toBeInTheDocument();
    expect(localStorage.getItem('runs_density')).toBe('compact');

    unmount();
    renderWithProviders(<RunsView />);
    await screen.findByRole('link', { name: 'Dense Run' });
    expect(screen.queryByText('FP-MAB-411 · Basel pilot')).not.toBeInTheDocument();
  });

  it('keeps focus on a run link when the run summaries arrive', async () => {
    let resolveSummary: (value: typeof EMPTY_SUMMARY_RESPONSE) => void = () => {};
    vi.mocked(runsAPI.summary).mockReturnValue(
      new Promise((resolve) => {
        resolveSummary = resolve;
      })
    );
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [
        {
          id: 'focused',
          name: 'Focused Run',
          status: RunStatus.COMPLETED,
          created_at: '2026-01-01T00:00:00Z',
        },
      ] as never,
      total: 1,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<RunsView />);
    const link = await screen.findByRole('link', { name: 'Focused Run' });
    act(() => link.focus());

    await act(async () => resolveSummary(EMPTY_SUMMARY_RESPONSE));

    expect(screen.getByRole('link', { name: 'Focused Run' })).toHaveFocus();
  });
});
