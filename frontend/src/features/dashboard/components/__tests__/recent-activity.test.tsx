import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import type { ActivityEvent } from '@/lib/api/endpoints/activity';
import { RecentActivity } from '../recent-activity';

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

const mocks = vi.hoisted(() => ({
  activity: {
    events: [] as ActivityEvent[],
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch: vi.fn(),
  },
}));

vi.mock('@/features/dashboard/hooks/use-dashboard-data', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboard/hooks/use-dashboard-data')>()),
  useDashboardActivity: () => mocks.activity,
}));

function rowTexts(): string[] {
  return screen.getAllByRole('listitem').map((item) => item.textContent ?? '');
}

beforeEach(() => {
  mocks.activity = {
    events: [],
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
});

describe('RecentActivity', () => {
  it('shows a bulk load as one line and single events with their run', async () => {
    mocks.activity.events = [
      event({
        kind: 'analyses',
        latest_at: '2026-08-15T12:00:00Z',
        run_id: 'r1',
        label: 'growth_rate',
      }),
      event({ latest_at: '2026-08-15T11:00:00Z', run_id: 'r1', label: 'Fed-batch A' }),
      event({ kind: 'analyses', count: 24, latest_at: '2026-08-15T10:00:00Z' }),
      event({ count: 180, latest_at: '2026-08-14T09:29:50Z' }),
    ];
    await renderAt('/', <RecentActivity />);

    const texts = rowTexts();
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
    mocks.activity.events = [unfamiliar];

    await renderAt('/', <RecentActivity />);

    expect(screen.getByRole('listitem')).toHaveTextContent('Workspace activity · Workspace update');
  });

  it('prints times without a zone and names the local zone once in the heading', async () => {
    mocks.activity.events = [
      event({ latest_at: '2025-02-19T12:00:00Z', run_id: 'r1', label: 'A' }),
      event({ latest_at: '2025-02-18T12:00:00Z', run_id: 'r2', label: 'B' }),
    ];
    await renderAt('/', <RecentActivity />);

    const times = screen
      .getAllByRole('listitem')
      .map((item) => item.querySelector('time')?.textContent);
    expect(times[0]).toMatch(/^19 Feb 2025, \d{2}:\d{2}$/);
    expect(times[1]).toMatch(/^18 Feb 2025, \d{2}:\d{2}$/);
    expect(screen.getAllByText(/^Local time \(.+\)$/)).toHaveLength(1);
  });

  it('renders skeletons rather than an empty state while loading', async () => {
    mocks.activity = { ...mocks.activity, isLoading: true };
    const { container } = await renderAt('/', <RecentActivity />);

    expect(container.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0);
    expect(screen.queryByText('No activity yet')).toBeNull();
  });

  it('says there is no activity in an empty workspace and names no zone', async () => {
    await renderAt('/', <RecentActivity />);

    expect(screen.getByText('No activity yet')).toBeInTheDocument();
    expect(screen.queryByText(/^Local time/)).toBeNull();
  });

  it('offers a retry when the activity fails to load', async () => {
    const refetch = vi.fn();
    mocks.activity = {
      ...mocks.activity,
      isError: true,
      error: new Error('Activity unreachable'),
      refetch,
    };
    await renderAt('/', <RecentActivity />);

    expect(screen.getByText('Activity unreachable')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});
