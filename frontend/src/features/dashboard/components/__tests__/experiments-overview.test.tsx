import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { ExperimentsOverview } from '../experiments-overview';

function experiment(id: string, overrides: Partial<Experiment> = {}): Experiment {
  return {
    id,
    name: `Experiment ${id}`,
    description: null,
    status: 'active',
    editable: true,
    run_count: 3,
    created_at: '2026-08-01T10:00:00Z',
    updated_at: '2026-08-01T10:00:00Z',
    objective: null,
    experiment_type: 'optimization',
    program: null,
    legacy_status: null,
    owner_membership_id: null,
    predecessor_id: null,
    record_revision: '1',
    context_revision: '1',
    planned_unit_count: 0,
    bound_unit_count: 0,
    started_at: null,
    completed_at: null,
    archived_at: null,
    archived_from_status: null,
    ...overrides,
  };
}

const mocks = vi.hoisted(() => ({
  experiments: {
    experiments: [] as Experiment[],
    activeTotal: undefined as number | undefined,
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch: vi.fn(),
  },
}));

vi.mock('@/features/dashboard/hooks/use-dashboard-data', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboard/hooks/use-dashboard-data')>()),
  useDashboardExperiments: () => mocks.experiments,
}));

beforeEach(() => {
  mocks.experiments = {
    experiments: [],
    activeTotal: undefined,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
});

describe('ExperimentsOverview', () => {
  it('links each experiment and shows its status, runs and start', async () => {
    mocks.experiments.experiments = [
      experiment('e1', {
        name: 'Titre ramp',
        program: 'Pichia',
        run_count: 1,
        started_at: '2026-08-03T08:00:00Z',
      }),
      experiment('e2', { name: 'Feed screen', status: 'planned', run_count: 0 }),
    ];
    mocks.experiments.activeTotal = 1;
    await renderAt('/', <ExperimentsOverview />);

    expect(screen.getByText('1 active')).toBeInTheDocument();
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

  it('offers to create an experiment when there are none', async () => {
    await renderAt('/', <ExperimentsOverview />);

    expect(screen.getByText('No experiments yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Create an experiment' })).toHaveAttribute(
      'href',
      '/experiments'
    );
  });

  it('offers a retry when the experiments fail to load', async () => {
    mocks.experiments.isError = true;
    mocks.experiments.error = new Error('Experiments unreachable');
    await renderAt('/', <ExperimentsOverview />);

    expect(screen.getByText('Experiments unreachable')).toBeInTheDocument();
    expect(screen.queryByText('No experiments yet')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(mocks.experiments.refetch).toHaveBeenCalledTimes(1);
  });
});
