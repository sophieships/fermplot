import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { formatDate } from '../components/runs-table';
import { groupByExperiment } from '../lib/grouping';
import RunsView from '../runs-view';
import { RunStatus } from '../types';
import { generateTestRuns, renderWithProviders } from './test-utils';

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    list: vi.fn(),
  },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/runs',
  useSearchParams: () => new URLSearchParams(),
}));

const EMPTY_LIST_RESPONSE = { runs: [], total: 0, limit: 50, offset: 0 };

describe('RunsViewContent', () => {
  beforeEach(() => {
    vi.clearAllMocks();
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
      { id: '1', name: 'R1', status: RunStatus.COMPLETED, createdAt: new Date() },
      { id: '2', name: 'R2', status: RunStatus.RUNNING, createdAt: new Date() },
    ];

    const groups = groupByExperiment(runs, new Set());
    const noExpGroup = groups.find((r) => r.groupKey === 'experiment-no-experiment');

    expect(noExpGroup?.groupCount).toBe(2);
  });
});
