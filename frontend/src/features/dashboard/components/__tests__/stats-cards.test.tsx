import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { StatsCards } from '../stats-cards';

const mocks = vi.hoisted(() => ({
  stats: {
    runsTotal: undefined as number | undefined,
    completedRunsTotal: undefined as number | undefined,
    recentIngestionsTotal: undefined as number | undefined,
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch: vi.fn(),
  },
}));

vi.mock('@/features/dashboard/hooks/use-dashboard-data', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboard/hooks/use-dashboard-data')>()),
  useDashboardStats: () => mocks.stats,
}));

function linkFor(title: string): HTMLAnchorElement {
  const link = screen.getByText(title).closest('a');
  if (!link) throw new Error(`No link wraps the "${title}" card`);
  return link as HTMLAnchorElement;
}

beforeEach(() => {
  mocks.stats = {
    runsTotal: 42,
    completedRunsTotal: 17,
    recentIngestionsTotal: 5,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
});

describe('StatsCards', () => {
  it('shows exactly the three workspace KPIs, each card carrying its own value', async () => {
    await renderAt('/', <StatsCards />);

    expect(screen.getAllByRole('link')).toHaveLength(3);
    expect(within(linkFor('Runs in workspace')).getByText('42')).toBeInTheDocument();
    expect(within(linkFor('Completed runs')).getByText('17')).toBeInTheDocument();
    expect(within(linkFor('Ingestions, last 7 days')).getByText('5')).toBeInTheDocument();
  });

  it('links each KPI to the view that reports the same number', async () => {
    await renderAt('/', <StatsCards />);

    expect(linkFor('Runs in workspace')).toHaveAttribute('href', '/runs');
    expect(linkFor('Completed runs')).toHaveAttribute('href', '/runs?status=completed');
    expect(linkFor('Ingestions, last 7 days')).toHaveAttribute('href', '/upload');
  });

  it('renders skeletons instead of placeholder numbers while loading', async () => {
    mocks.stats = {
      runsTotal: undefined,
      completedRunsTotal: undefined,
      recentIngestionsTotal: undefined,
      isLoading: true,
      isError: false,
      error: null,
      refetch: vi.fn(),
    };
    const { container } = await renderAt('/', <StatsCards />);

    expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(3);
    expect(screen.queryByText('--')).not.toBeInTheDocument();
  });

  it('offers a retry rather than numbers when the workspace data fails to load', async () => {
    const refetch = vi.fn();
    mocks.stats = {
      ...mocks.stats,
      isError: true,
      error: new Error('Workspace unreachable'),
      refetch,
    };
    await renderAt('/', <StatsCards />);

    expect(screen.getByText('Workspace stats unavailable')).toBeInTheDocument();
    expect(screen.getByText('Workspace unreachable')).toBeInTheDocument();
    expect(screen.queryByText('42')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});
