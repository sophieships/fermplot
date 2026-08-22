import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runsAPI } from '@/lib/api/endpoints/runs';
import RunsView from '../runs-view';
import { renderWithProviders } from './test-utils';

const mocks = vi.hoisted(() => ({
  searchParams: new URLSearchParams(),
  replace: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn(), facets: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { list: vi.fn(), get: vi.fn() },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: mocks.replace }),
  usePathname: () => '/runs',
  useSearchParams: () => mocks.searchParams,
}));

// RunsView gates its bulk archive on the workspace role; the gate is dormant here because
// NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED is unset, which is the deployed default.
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: 'admin' } },
  }),
}));

const EMPTY_FACET_FIELD = { buckets: [], missing_count: 0 };
const EXPERIMENT_ID = 'ffffffff-1111-4222-8333-444444444444';
const EXPERIMENT = {
  id: EXPERIMENT_ID,
  name: 'Glucose feed screen',
  description: 'Two-factor DOE',
  status: 'active',
  run_count: 4,
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-02T00:00:00Z',
};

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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(runsAPI.facets).mockResolvedValue(EMPTY_FACETS_RESPONSE);
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [], total: 0, limit: 50, offset: 0 });
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [EXPERIMENT],
    total: 1,
    limit: 200,
    offset: 0,
  });
});

// The command palette's only lever on this view is the URL it lands on, so the params it
// writes have to survive all the way into the request.
describe('RunsView with palette filter params in the URL', () => {
  it('forwards organism, product, and campaign to the runs request', async () => {
    mocks.searchParams = new URLSearchParams('organism=E.+coli&product=mAb-1&campaign=C-7');

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ organism: 'E. coli', product: 'mAb-1', campaign: 'C-7' }),
        expect.anything()
      )
    );
  });
});

// Run detail links here, so `/runs?experiment_id=` has to arrive as a filter and say so.
describe('RunsView with an experiment_id in the URL', () => {
  it('forwards experiment_id to the runs request', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);

    renderWithProviders(<RunsView />);

    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenCalledWith(
        expect.objectContaining({ experiment_id: EXPERIMENT_ID }),
        expect.anything()
      )
    );
  });

  it('shows a removable chip naming the filtered experiment', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('Experiment: Glucose feed screen')).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText('Clear experiment filter'));

    // Debounced, so the assertion waits the write out rather than asserting on the click.
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/runs'));
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ experiment_id: EXPERIMENT_ID }),
        expect.anything()
      )
    );
  });

  it('falls back to a prefix of the id when the name is not in the page it read', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);
    vi.mocked(experimentsAPI.list).mockResolvedValue({
      experiments: [],
      total: 0,
      limit: 200,
      offset: 0,
    });

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('Experiment: ffffffff')).toBeInTheDocument();
  });

  it('drops a malformed experiment_id instead of turning the list into an error', async () => {
    mocks.searchParams = new URLSearchParams('experiment_id=not-a-uuid');

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(runsAPI.list).toHaveBeenLastCalledWith(
      expect.not.objectContaining({ experiment_id: expect.anything() }),
      expect.anything()
    );
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
    expect(experimentsAPI.list).not.toHaveBeenCalled();
  });

  it('keeps the chip and the list when the names read fails', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}`);
    vi.mocked(experimentsAPI.list).mockRejectedValue(new Error('names unavailable'));

    renderWithProviders(<RunsView />);

    expect(await screen.findByText('Experiment: ffffffff')).toBeInTheDocument();
    expect(screen.queryByText(/Error loading runs/)).toBeNull();
  });

  it('drops the experiment filter with Clear all', async () => {
    mocks.searchParams = new URLSearchParams(`experiment_id=${EXPERIMENT_ID}&status=completed`);

    renderWithProviders(<RunsView />);
    await screen.findByText('Experiment: Glucose feed screen');

    await userEvent.click(screen.getByRole('button', { name: /Clear all/ }));

    await waitFor(() => expect(screen.queryByText(/^Experiment:/)).toBeNull());
    await waitFor(() =>
      expect(runsAPI.list).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ experiment_id: expect.anything() }),
        expect.anything()
      )
    );
  });

  it('reads no experiment names for an unfiltered list', async () => {
    mocks.searchParams = new URLSearchParams();

    renderWithProviders(<RunsView />);

    await waitFor(() => expect(runsAPI.list).toHaveBeenCalled());
    expect(experimentsAPI.list).not.toHaveBeenCalled();
  });
});
