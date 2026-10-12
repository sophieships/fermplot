import { useQueryClient } from '@tanstack/react-query';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { type ExperimentsListParams, experimentsAPI } from '@/lib/api/endpoints/experiments';
import { APIError } from '@/lib/api/errors';
import type { Experiment } from '@/lib/validation/experiments.schema';
import ExperimentsView from '../experiments-view';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const navigation = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  searchParams: new URLSearchParams(),
}));

vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { list: vi.fn(), get: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>);

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: navigation.push, replace: navigation.replace }),
  usePathname: () => '/experiments',
  useSearchParams: () => navigation.searchParams,
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: 'scientist' } },
    isSwitching: false,
  }),
}));

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => true,
    retains: () => true,
    writeUnavailableReason: null,
  }),
}));

const listExperiments = vi.mocked(experimentsAPI.list);

function experiment(index: number, overrides: Partial<Experiment> = {}): Experiment {
  return {
    id: `${String(index).padStart(8, '0')}-1111-4222-8333-444444444444`,
    name: `Experiment ${index}`,
    description: null,
    status: 'active',
    run_count: index,
    created_at: '2026-08-01T09:00:00Z',
    updated_at: '2026-08-02T09:00:00Z',
    objective: null,
    experiment_type: 'unknown',
    program: null,
    legacy_status: null,
    owner_membership_id: null,
    predecessor_id: null,
    record_revision: '0',
    context_revision: '0',
    planned_unit_count: 0,
    bound_unit_count: 0,
    started_at: null,
    completed_at: null,
    archived_at: null,
    archived_from_status: null,
    ...overrides,
  };
}

function serveExperiments(all: readonly Experiment[]) {
  listExperiments.mockImplementation(async (params?: ExperimentsListParams) => {
    const offset = params?.offset ?? 0;
    const limit = params?.limit ?? 50;
    const search = params?.search?.toLowerCase();
    const matching = all.filter(
      (item) =>
        (!params?.status || item.status === params.status) &&
        (!search ||
          item.name.toLowerCase().includes(search) ||
          (item.description?.toLowerCase().includes(search) ?? false))
    );
    return {
      experiments: matching.slice(offset, offset + limit),
      total: matching.length,
      limit,
      offset,
    };
  });
}

function lastListParams(): ExperimentsListParams | undefined {
  return listExperiments.mock.lastCall?.[0];
}

const tableRows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1);

function RefreshQueries() {
  const client = useQueryClient();
  return (
    <button type="button" onClick={() => void client.invalidateQueries()}>
      Refresh queries
    </button>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  navigation.searchParams = new URLSearchParams();
});

describe('Experiment library', () => {
  it('lists each experiment with its status, run count and a link to its page', async () => {
    serveExperiments([
      experiment(1, {
        name: 'Glucose feed screen',
        description: 'Two-factor DOE on feed rate and pH',
        run_count: 4,
      }),
      experiment(2, {
        name: 'Legacy pilot',
        status: 'legacy',
        legacy_status: 'pilot_2019',
        run_count: 0,
      }),
    ]);

    renderWithProviders(<ExperimentsView />);

    const link = await screen.findByRole('link', {
      name: 'Glucose feed screen',
    });
    expect(link).toHaveAttribute('href', '/experiments/00000001-1111-4222-8333-444444444444');
    expect(screen.getByText('Two-factor DOE on feed rate and pH')).toBeInTheDocument();
    const [first, second] = tableRows();
    expect(within(first).getByText('Active')).toBeInTheDocument();
    expect(within(first).getAllByRole('cell')[2]).toHaveTextContent('4');
    expect(within(second).getByText('Unclassified')).toBeInTheDocument();
    expect(screen.getByText('experiments in this workspace')).toBeInTheDocument();
    expect(lastListParams()).toEqual({ limit: 50, offset: 0 });
  });

  it('searches on the server after a pause and starts again from the first page', async () => {
    const user = userEvent.setup();
    navigation.searchParams = new URLSearchParams('page=2');
    serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));

    renderWithProviders(<ExperimentsView />);

    await screen.findByRole('link', { name: 'Experiment 51' });
    expect(lastListParams()).toEqual({ limit: 50, offset: 50 });

    await user.type(screen.getByRole('searchbox', { name: 'Search experiments' }), 'glucose');

    await waitFor(() =>
      expect(lastListParams()).toEqual({
        limit: 50,
        offset: 0,
        search: 'glucose',
      })
    );
    await waitFor(() =>
      expect(navigation.replace).toHaveBeenLastCalledWith('/experiments?search=glucose')
    );
    expect(navigation.push).not.toHaveBeenCalled();

    await user.clear(screen.getByRole('searchbox', { name: 'Search experiments' }));

    await waitFor(() => expect(lastListParams()).toEqual({ limit: 50, offset: 0 }));
  });

  it('filters by status with the two values the server accepts', async () => {
    const user = userEvent.setup();
    serveExperiments([experiment(1), experiment(2, { status: 'archived' })]);

    renderWithProviders(<ExperimentsView />);

    await screen.findByRole('link', { name: 'Experiment 1' });
    await user.click(screen.getByRole('radio', { name: 'Archived' }));

    await waitFor(() =>
      expect(lastListParams()).toEqual({
        limit: 50,
        offset: 0,
        status: 'archived',
      })
    );
    expect(navigation.replace).toHaveBeenLastCalledWith('/experiments?status=archived');

    await user.click(screen.getByRole('radio', { name: 'All' }));

    await waitFor(() => expect(lastListParams()).toEqual({ limit: 50, offset: 0 }));
    expect(navigation.replace).toHaveBeenLastCalledWith('/experiments');
  });

  it('pages through the workspace with Next and Previous', async () => {
    const user = userEvent.setup();
    serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));

    renderWithProviders(<ExperimentsView />);

    await screen.findByRole('link', { name: 'Experiment 1' });
    const pages = screen.getByRole('navigation', {
      name: 'Experiment library pages',
    });
    expect(within(pages).getByRole('button', { name: 'Previous' })).toBeDisabled();
    expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 1–50 of 120 experiments');

    await user.click(within(pages).getByRole('button', { name: 'Next' }));

    await screen.findByRole('link', { name: 'Experiment 51' });
    expect(lastListParams()).toEqual({ limit: 50, offset: 50 });
    expect(navigation.push).toHaveBeenLastCalledWith('/experiments?page=2');
    expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 51–100 of 120 experiments');
  });

  it('moves a page past the end back to the last one without a history entry', async () => {
    navigation.searchParams = new URLSearchParams('page=9');
    serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));

    renderWithProviders(<ExperimentsView />);

    await waitFor(() => expect(navigation.replace).toHaveBeenLastCalledWith('/experiments?page=3'));
    await screen.findByRole('link', { name: 'Experiment 101' });
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('shows the workspace has no experiments when nothing is filtered', async () => {
    serveExperiments([]);

    renderWithProviders(<ExperimentsView />);

    const card = await screen.findByTestId('experiments-onboarding');
    expect(within(card).getByRole('heading', { name: 'No experiments yet' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Go to Runs' })).toBeNull();
    expect(screen.queryByText('No experiments yet in this workspace')).toBeNull();
    expect(screen.queryByRole('searchbox')).toBeNull();
  });

  it('offers the only New experiment action inside the empty card', async () => {
    serveExperiments([]);

    renderWithProviders(<ExperimentsView />);

    const card = await screen.findByTestId('experiments-onboarding');
    expect(screen.getAllByRole('button', { name: 'New experiment' })).toHaveLength(1);
    expect(within(card).getByRole('button', { name: 'New experiment' })).toBeInTheDocument();
  });

  it('keeps New experiment in the header once the workspace holds experiments', async () => {
    serveExperiments([experiment(1)]);

    renderWithProviders(<ExperimentsView />);

    await screen.findByRole('link', { name: 'Experiment 1' });
    const create = screen.getByRole('button', { name: 'New experiment' });
    expect(create.closest('[data-slot="page-header"]')).not.toBeNull();
  });

  it('offers to clear the filters when nothing matches them', async () => {
    const user = userEvent.setup();
    navigation.searchParams = new URLSearchParams('search=zzz&status=archived');
    serveExperiments([experiment(1)]);

    renderWithProviders(<ExperimentsView />);

    expect(await screen.findByTestId('experiments-no-matches')).toBeInTheDocument();
    expect(lastListParams()).toEqual({
      limit: 50,
      offset: 0,
      search: 'zzz',
      status: 'archived',
    });
    expect(screen.getByText('experiments match these filters')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Clear filters' }));

    await waitFor(() => expect(lastListParams()).toEqual({ limit: 50, offset: 0 }));
    expect(navigation.replace).toHaveBeenLastCalledWith('/experiments');
    expect(await screen.findByRole('link', { name: 'Experiment 1' })).toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: 'Search experiments' })).toHaveValue('');
  });

  it('shows the failure and retries on request', async () => {
    const user = userEvent.setup();
    listExperiments.mockRejectedValue(new Error('connection reset'));

    renderWithProviders(<ExperimentsView />);

    expect(
      await screen.findByText('Could not load experiments: connection reset', {}, { timeout: 3000 })
    ).toBeVisible();
    serveExperiments([experiment(1)]);

    await user.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('link', { name: 'Experiment 1' })).toBeInTheDocument();
    expect(screen.queryByText(/Could not load/)).toBeNull();
  });
});

it('hides loaded rows when a refetch denies access', async () => {
  const user = userEvent.setup();
  serveExperiments([experiment(1)]);
  renderWithProviders(
    <>
      <ExperimentsView />
      <RefreshQueries />
    </>
  );
  await screen.findByRole('link', { name: 'Experiment 1' });
  listExperiments.mockRejectedValue(new APIError(404, 'Not Found'));
  await user.click(screen.getByRole('button', { name: 'Refresh queries' }));
  await screen.findByText(/Could not load experiments/);
  expect(screen.queryByRole('link', { name: 'Experiment 1' })).toBeNull();
  listExperiments.mockImplementation(() => new Promise(() => {}));
  await user.type(screen.getByRole('searchbox'), 'another');
  await waitFor(() => expect(lastListParams()?.search).toBe('another'));
  expect(screen.queryByRole('link', { name: 'Experiment 1' })).toBeNull();
});

it('keeps search usable after a failed filter request', async () => {
  const user = userEvent.setup();
  serveExperiments([experiment(1)]);
  renderWithProviders(<ExperimentsView />);
  await screen.findByRole('link', { name: 'Experiment 1' });
  listExperiments.mockRejectedValue(new Error('offline'));
  await user.type(screen.getByRole('searchbox'), 'new query');
  await screen.findByText(/Could not load experiments: offline/, {}, { timeout: 3000 });
  serveExperiments([experiment(1)]);
  await user.clear(screen.getByRole('searchbox'));
  expect(await screen.findByRole('link', { name: 'Experiment 1' })).toBeVisible();
});

it('follows external URL changes while a search write is pending', async () => {
  const user = userEvent.setup();
  serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));
  const { rerender } = renderWithProviders(<ExperimentsView />);
  await screen.findByRole('link', { name: 'Experiment 1' });
  await user.type(screen.getByRole('searchbox'), 'abandoned');
  navigation.searchParams = new URLSearchParams('search=Experiment&page=2');
  rerender(<ExperimentsView />);
  await screen.findByRole('link', { name: 'Experiment 51' });
  expect(screen.getByRole('searchbox')).toHaveValue('Experiment');
  await waitFor(() =>
    expect(lastListParams()).toEqual({
      search: 'Experiment',
      limit: 50,
      offset: 50,
    })
  );
  expect(navigation.replace).not.toHaveBeenCalledWith('/experiments?search=abandoned');
});
