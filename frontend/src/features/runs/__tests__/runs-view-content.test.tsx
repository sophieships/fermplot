import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { formatDate } from '../components/runs-table';
import { groupByExperiment } from '../lib/grouping';
import RunsView from '../runs-view';
import { RunStatus } from '../types';
import { generateTestRuns, renderWithProviders } from './test-utils';

const navigationMocks = vi.hoisted(() => ({
  push: vi.fn(),
}));

const toastMocks = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    list: vi.fn(),
    facets: vi.fn(),
    archive: vi.fn(),
  },
}));

vi.mock('sonner', () => ({ toast: { success: toastMocks.success, error: toastMocks.error } }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: navigationMocks.push, replace: vi.fn() }),
  usePathname: () => '/runs',
  useSearchParams: () => new URLSearchParams(),
}));

// RunsView gates its bulk archive on the workspace role; the gate is dormant here because
// NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED is unset, which is the deployed default.
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: 'admin' } },
  }),
}));

const EMPTY_LIST_RESPONSE = { runs: [], total: 0, limit: 50, offset: 0 };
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
      expect(screen.getByText(/Error loading runs/)).toBeInTheDocument();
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

    await user.click(screen.getByRole('button', { name: /retry/i }));

    expect(vi.mocked(runsAPI.list)).toHaveBeenCalledTimes(2);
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
    await user.click(await screen.findByTestId('row-checkbox-page-one'));
    await user.click(screen.getByRole('button', { name: /next/i }));
    await user.click(await screen.findByTestId('row-checkbox-page-two'));

    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ limit: 50, offset: 50 }),
      expect.anything()
    );
    expect(screen.getByText('2 runs selected')).toBeInTheDocument();
    expect(screen.getByText('Showing 51–51 of 51')).toBeInTheDocument();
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
    for (const [index] of names.entries()) {
      await user.click(await screen.findByTestId(`row-checkbox-run-${index}`));
    }
    await user.click(screen.getByTestId('archive-runs-button'));
    return user;
  }

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
  });

  it('names the selected runs and archives nothing until confirmed', async () => {
    const user = await selectAllAndOpenDialog(['Run One', 'Run Two']);

    // Scoped to the dialog: the same names are on the grid rows behind it.
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Archive 2 runs?')).toBeInTheDocument();
    expect(within(dialog).getByText('Run One')).toBeInTheDocument();
    expect(within(dialog).getByText('Run Two')).toBeInTheDocument();
    expect(runsAPI.archive).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Archive runs' }));
    await waitFor(() => expect(runsAPI.archive).toHaveBeenCalledTimes(2));
  });

  it('counts the overflow instead of listing every selected run', async () => {
    await selectAllAndOpenDialog(Array.from({ length: 12 }, (_, i) => `Run ${i}`));

    const dialog = await screen.findByRole('dialog');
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
    expect(runsAPI.archive).toHaveBeenNthCalledWith(1, 'run-0');
    expect(runsAPI.archive).toHaveBeenNthCalledWith(2, 'run-1');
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

    await user.click(await screen.findByRole('button', { name: 'Archive runs' }));

    await waitFor(() =>
      expect(toastMocks.error).toHaveBeenCalledWith('Archived 2 of 3 runs. Failed: Run Two.')
    );
    expect(toastMocks.success).not.toHaveBeenCalled();
  });
});

describe('formatDate', () => {
  it('returns -- for undefined', () => {
    expect(formatDate(undefined)).toBe('--');
  });

  it('returns -- for invalid date', () => {
    expect(formatDate(new Date('not-a-date'))).toBe('--');
  });

  it('formats a valid date as YYYY-MM-DD HH:MM', () => {
    expect(formatDate(new Date('2024-03-15T10:30:00Z'))).toBe('2024-03-15 10:30');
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
