import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { groupByExperiment } from '../lib/grouping';
import RunsView from '../runs-view';
import { RunStatus } from '../types';
import { generateTestRuns, renderWithProviders } from './test-utils';

const navigationMocks = vi.hoisted(() => ({
  push: vi.fn(),
  searchParams: new URLSearchParams(),
}));

const toastMocks = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}));

const authMocks = vi.hoisted(() => ({
  role: 'admin' as string | undefined,
  workspaces: [] as { id: string; slug: string; name: string; role: string }[],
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
}));

vi.mock('sonner', () => ({ toast: { success: toastMocks.success, error: toastMocks.error } }));

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn(async () => ({ metrics: [], total: 0, limit: 200, offset: 0 })) },
}));

vi.mock('@/lib/api/endpoints/units', () => ({
  unitsAPI: { list: vi.fn(async () => []) },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: navigationMocks.push, replace: vi.fn() }),
  usePathname: () => '/runs',
  useSearchParams: () => navigationMocks.searchParams,
}));

// RunsView gates its bulk archive on the workspace role. The gate is dormant here because
// NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED is unset, and the admin role below permits it
// either way -- these cases are about the archive flow, not the gate. The gate's own
// restricting behaviour is pinned separately below.
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    isSwitching: false,
    selectWorkspace: authMocks.selectWorkspace,
    principal: {
      active_workspace: { id: 'active-workspace', role: authMocks.role },
      workspaces: authMocks.workspaces,
    },
  }),
}));

const EMPTY_LIST_RESPONSE = { runs: [], total: 0, limit: 50, offset: 0 };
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
  vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  it('shows loading skeleton initially', () => {
    vi.mocked(runsAPI.list).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<RunsView />);
    expect(screen.getByTestId('runs-skeleton')).toBeInTheDocument();
  });

  it('renders runs table after successful load', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);
    renderWithProviders(<RunsView />);
    await waitFor(() => {
      expect(screen.queryByTestId('runs-skeleton')).not.toBeInTheDocument();
    });
  });

  it('shows error message when API call fails', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Network error'));
    renderWithProviders(<RunsView />);
    await waitFor(() => {
      expect(screen.getByText(/Could not load runs/)).toBeInTheDocument();
    });
    expect(screen.getByText(/Network error/)).toBeInTheDocument();
  });

  it('shows retry button on error', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Timeout'));
    renderWithProviders(<RunsView />);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    });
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

    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(before)
    );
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
    expect(navigationMocks.push).toHaveBeenCalledWith(
      '/analytics/compare?runs=page-one%2Cpage-two'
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
    for (const name of names) {
      await user.click(await screen.findByRole('checkbox', { name: `Select ${name}` }));
    }
    await user.click(screen.getByTestId('archive-runs-button'));
    // Every archive records why; the confirm button stays disabled until it has one.
    await user.type(await screen.findByLabelText('Reason'), 'Superseded');
    return user;
  }

  beforeEach(() => {
    vi.clearAllMocks();
    authMocks.role = 'admin';
    authMocks.workspaces = [];
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('names the selected runs and archives nothing until confirmed', async () => {
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    // Scoped to the dialog: the same names are on the grid rows behind it.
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
    vi.mocked(runsAPI.archive).mockResolvedValue(null);
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);
    const listCallsBefore = vi.mocked(runsAPI.list).mock.calls.length;
    const facetCallsBefore = vi.mocked(runsAPI.facets).mock.calls.length;

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() => expect(runsAPI.archive).toHaveBeenCalledTimes(2));
    expect(runsAPI.archive).toHaveBeenNthCalledWith(1, 'run-0', 'Superseded');
    expect(runsAPI.archive).toHaveBeenNthCalledWith(2, 'run-1', 'Superseded');
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(listCallsBefore)
    );
    expect(vi.mocked(runsAPI.facets).mock.calls.length).toBeGreaterThan(facetCallsBefore);
    expect(toastMocks.success).toHaveBeenCalledWith('Archived 2 runs.');
  });

  it('summarises a partial failure rather than reporting nothing', async () => {
    vi.mocked(runsAPI.archive)
      .mockResolvedValueOnce(null)
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce(null);
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two', 'Run Three']);
    const listCallsBefore = vi.mocked(runsAPI.list).mock.calls.length;

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      // The reason travels with the names: a bare list cannot tell a permission problem
      // from a dropped connection, and those want opposite responses.
      expect(toastMocks.error).toHaveBeenCalledWith('Archived 2 of 3 runs. boom (Run Two)')
    );
    expect(toastMocks.success).not.toHaveBeenCalled();
    // The list is refetched even though some archives failed: the successful ones already
    // left it, and rows that no longer exist invite a pointless second attempt.
    await waitFor(() =>
      expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(listCallsBefore)
    );
    // The failures stay selected so they can be retried without being hunted down again.
    expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('1 of 12 selected');
  });

  it('names every distinct failure cause instead of blaming the first', async () => {
    // A sequential bulk loop mixes causes routinely: one 429 from the write limiter, then
    // permission denials. Attributing the first reason to all of them states confidently
    // something true of only one.
    vi.mocked(runsAPI.archive)
      .mockRejectedValueOnce(new APIError(403, 'Forbidden', { detail: { code: 'x' } }))
      .mockRejectedValueOnce(new APIError(500, 'Server Error', { detail: 'boom' }));
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toastMocks.error).toHaveBeenCalledWith(
        'Archived 0 of 2 runs. Archiving a run needs the admin role in this workspace. (Run One) The server could not complete that. Try again shortly. (Run Two)'
      )
    );
  });

  // Absent, not disabled: a greyed-out Archive is a standing invitation to work out why,
  // and "you are not an admin" is not something a viewer can act on from this bar.
  it('offers a viewer no archive control at all once enforcement is on', async () => {
    vi.stubEnv('NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED', 'true');
    authMocks.role = 'viewer';
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));

    expect(screen.getByTestId('runs-selection-toolbar')).toBeInTheDocument();
    expect(screen.queryByTestId('archive-runs-button')).not.toBeInTheDocument();
  });

  // Where the content column cannot hold the bar centred beside the footer's paging
  // controls, the bar docks under the table instead of sitting on the way to the next
  // page. The bar is measured, so a wider bar docks in a column a narrower one floats in.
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

    layout(957, 638);
    expect(placement()).toBe('docked');

    layout(958, 638);
    expect(placement()).toBe('floating');

    // Two more digits in the count: the same column no longer holds the bar.
    layout(958, 670);
    expect(placement()).toBe('docked');
  });

  it('keeps the confirm disabled until a reason is given', async () => {
    const user = userEvent.setup();
    vi.mocked(runsAPI.list).mockResolvedValue(listOf(['Run One']));
    renderWithProviders(<RunsView />);
    await user.click(await screen.findByRole('checkbox', { name: 'Select Run One' }));
    await user.click(screen.getByTestId('archive-runs-button'));

    expect(await screen.findByRole('button', { name: 'Archive run' })).toBeDisabled();

    await user.type(screen.getByLabelText('Reason'), 'Superseded');
    expect(screen.getByRole('button', { name: 'Archive run' })).toBeEnabled();
  });
});


describe('groupByExperiment with missing experimentId', () => {
  it('groups runs with undefined experimentId under no-experiment', () => {
    const runs = generateTestRuns(2);
    runs[0].experimentId = undefined;
    runs[1].experimentId = undefined;

    const groups = groupByExperiment(runs, new Set());
    const groupHeaders = groups.filter((r) => r.rowType === 'group');

    expect(groupHeaders).toHaveLength(1);
    expect(groupHeaders[0].groupKey).toBe('experiment-no-experiment');
  });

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
  });

  it('correctly counts runs in no-experiment group', () => {
    const runs = [
      { id: '1', name: 'R1', status: RunStatus.COMPLETED, createdAt: new Date(), tags: [] },
      { id: '2', name: 'R2', status: RunStatus.RUNNING, createdAt: new Date(), tags: [] },
    ];

    const groups = groupByExperiment(runs, new Set());
    const noExpGroup = groups.find((r) => r.groupKey === 'experiment-no-experiment');

    expect(noExpGroup?.groupCount).toBe(2);
  });
});

// The three states the list can be in when it has nothing to show, which are three
// different problems: an empty workspace, a filter that matches nothing, and a load
// that failed after the reader already had rows.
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
    navigationMocks.searchParams = new URLSearchParams();
    authMocks.role = 'admin';
    authMocks.workspaces = [];
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
    vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  vi.mocked(runsAPI.summary).mockResolvedValue(EMPTY_SUMMARY_RESPONSE);
  });

  it('replaces the whole list with onboarding when the workspace has no runs', async () => {
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
    // Nothing to filter, so no filter bar and no density control — and the page's one
    // orange action has moved into the empty state, so the header's cta goes with it.
    expect(screen.queryByTestId('runs-filter-chips')).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Upload' })).not.toBeInTheDocument();
  });

  // The demo is a workspace, not a route: the only honest "See a demo run" is the one that
  // switches to a demo membership the reader actually holds.
  it('offers the demo workspace in the header when the reader is a member of it', async () => {
    const user = userEvent.setup();
    authMocks.workspaces = [
      { id: 'active-workspace', slug: 'acme-bio', name: 'Acme Bio', role: 'admin' },
      { id: 'demo-workspace', slug: 'demo-lab', name: 'Demo Lab', role: 'viewer' },
    ];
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

  // The demo workspace is where the reader already is: switching would land them on the
  // same empty list.
  it('omits the demo action when the empty workspace is itself the demo one', async () => {
    authMocks.workspaces = [
      { id: 'active-workspace', slug: 'demo-lab', name: 'Demo Lab', role: 'viewer' },
    ];
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'See a demo run' })).not.toBeInTheDocument();
  });

  it('keeps the filters and the table header when the filters match nothing', async () => {
    navigationMocks.searchParams = new URLSearchParams('status=aborted');
    vi.mocked(runsAPI.list).mockResolvedValue(EMPTY_LIST_RESPONSE);

    renderWithProviders(<RunsView />);

    expect(await screen.findByTestId('runs-no-matches')).toBeInTheDocument();
    expect(screen.getByTestId('filter-chip-status')).toHaveTextContent('Aborted');
    expect(screen.getAllByRole('columnheader').length).toBeGreaterThan(0);
    expect(screen.queryByText('No runs yet')).not.toBeInTheDocument();
  });

  // Throwing away a readable list because the *next* request failed loses the reader
  // more than a banner does.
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
});
