import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { useQueryClient } from '@tanstack/react-query';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { RunStatus } from '@/lib/run-status';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { type RunsListParams, runsAPI } from '@/lib/api/endpoints/runs';
import { capabilitiesAPI } from '@/lib/api/endpoints/capabilities';
import { APIError, NetworkError, ValidationError } from '@/lib/api/errors';
import type { ExperimentDetail } from '@/lib/validation/experiments.schema';
import type { RunListItem } from '@/lib/validation/runs.schema';
import ExperimentDetailView from '../experiment-detail-view';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';

const realCapabilities = vi.hoisted(() => ({ current: false }));
const auth = vi.hoisted(() => ({
  principal: null as { active_workspace: { role: string; id?: string } } | null,
}));

vi.mock('@/lib/api/endpoints/experiment-actions', () => ({
  experimentActionsAPI: { snapshots: vi.fn(), references: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>);

vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { list: vi.fn(), get: vi.fn(), activity: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>);

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { list: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>);

vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));

vi.mock('@/lib/api/endpoints/experiment-responses', () => ({
  experimentResponsesAPI: { list: vi.fn(), save: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>);
vi.mock('@/lib/api/endpoints/capabilities', () => ({ capabilitiesAPI: { get: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/capabilities')>);
vi.mock('@/hooks/use-session-capabilities', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/hooks/use-session-capabilities')>();
  return { useSessionCapabilities: () => {
    const state = actual.useSessionCapabilities();
    return realCapabilities.current ? state : {
      can: () => true, retains: () => true,
      writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
    };
  } };
});
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: auth.principal }),
}));

const experimentId = 'ffffffff-1111-4222-8333-444444444444';
const getExperiment = vi.mocked(experimentsAPI.get);
const listRuns = vi.mocked(runsAPI.list);

function experiment(overrides: Partial<ExperimentDetail> = {}): ExperimentDetail {
  return experimentFixture({
    id: experimentId,
    name: 'Glucose feed screen',
    description: 'Two-factor DOE on feed rate and pH.\nSecond line.',
    experiment_type: 'process_development',
    status: 'active',
    run_count: 3,
    created_at: '2026-08-01T09:00:00Z',
    updated_at: '2026-08-02T09:00:00Z',
    record_revision: '0',
    context_revision: '0',
    ...overrides,
  });
}

function run(index: number): RunListItem {
  return {
    id: `run-${index}`,
    name: `Run ${index}`,
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: '2026-08-10T00:00:00Z',
    run_start_ts_utc: '2026-08-12T08:00:00Z',
    duration_hours: 36,
    experiment_id: experimentId,
    experiment_name: 'Detail experiment',
    program: 'mAb-1',
    site: 'Basel',
    scale_l: null,
    organism: null,
    product: null,
    model_key: null,
    operation_mode: null,
    anomaly_profile: null,
    campaign: null,
    seed: null,
    tags: null,
  };
}

function serveRuns(all: readonly RunListItem[]) {
  listRuns.mockImplementation(async (params?: RunsListParams) => {
    const offset = params?.offset ?? 0;
    const limit = params?.limit ?? 50;
    return {
      runs: all.slice(offset, offset + limit),
      total: all.length,
      limit,
      offset,
    };
  });
}

const runRows = () =>
  within(screen.getByRole('table', { name: 'Runs in this experiment' }))
    .getAllByRole('row')
    .slice(1);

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
  navigation.pathname = '/experiments/ffffffff-1111-4222-8333-444444444444';
  realCapabilities.current = false;
  auth.principal = null;
  getExperiment.mockResolvedValue(experiment());
  vi.mocked(experimentsAPI.activity).mockResolvedValue({
    changes: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  vi.mocked(experimentActionsAPI.snapshots).mockResolvedValue({
    snapshots: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${experimentId}:0"`,
  });
  serveRuns([run(1), run(2), run(3)]);
});

describe('Experiment page', () => {
  it('shows the identity, description, status and run count', async () => {
    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    expect(await screen.findByTestId('experiment-detail-title')).toHaveTextContent(
      'Glucose feed screen'
    );
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(screen.getByTestId('experiment-description')).toHaveTextContent(
      'Two-factor DOE on feed rate and pH. Second line.'
    );
    const facts = screen.getByTestId('experiment-detail-facts');
    expect(facts).toHaveTextContent('3 runs');
    expect(screen.getByText('Process development')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View in runs' })).toHaveAttribute(
      'href',
      `/runs?experiment_id=${experimentId}`
    );
  });

  it('lists the linked runs with a way into each one and into Compare', async () => {
    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(await screen.findByRole('link', { name: 'Run 1' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(listRuns.mock.lastCall?.[0]).toMatchObject({
      experiment_id: experimentId,
      offset: 0,
      limit: 25,
    });
    const [first] = runRows();
    expect(within(first).getByText('Completed')).toBeInTheDocument();
    expect(within(first).getByText('mAb-1 · Basel')).toBeInTheDocument();
    expect(within(first).getByText('12 Aug 2026')).toBeInTheDocument();
    expect(within(first).getByText('36 h')).toBeInTheDocument();
    expect(within(first).getByRole('link', { name: 'Compare Run 1' })).toHaveAttribute(
      'href',
      '/analytics/compare?runs=run-1'
    );
  });

  it('offers Compare for the whole set when it fits the cap', async () => {
    const user = userEvent.setup();
    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await user.click(await screen.findByRole('button', { name: 'Compare 3 runs' }));

    expect(navigation.push).toHaveBeenCalledWith('/analytics/compare?runs=run-1%2Crun-2%2Crun-3');
  });

  it('never hands Compare a subset when the experiment has more runs than it takes', async () => {
    serveRuns(Array.from({ length: 13 }, (_, index) => run(index + 1)));

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    const cap = await screen.findByTestId('experiment-compare-cap');
    expect(cap).toHaveTextContent('Compare takes at most 12 runs.');
    expect(within(cap).getByRole('link', { name: 'Choose a set in Runs' })).toHaveAttribute(
      'href',
      `/runs?experiment_id=${experimentId}`
    );
    expect(screen.queryByRole('button', { name: /^Compare/ })).toBeNull();
  });

  it('says so when no runs are linked', async () => {
    getExperiment.mockResolvedValue(experiment({ run_count: 0 }));
    serveRuns([]);

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(await screen.findByTestId('experiment-runs-empty')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Compare/ })).toBeNull();
    expect(screen.queryByRole('navigation', { name: 'Experiment run pages' })).toBeNull();
  });

  it('pages the linked runs', async () => {
    const user = userEvent.setup();
    serveRuns(Array.from({ length: 30 }, (_, index) => run(index + 1)));

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await screen.findByRole('link', { name: 'Run 1' });
    expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 1–25 of 30 runs');
    const pages = screen.getByRole('navigation', {
      name: 'Experiment run pages',
    });

    await user.click(within(pages).getByRole('button', { name: 'Next' }));

    expect(await screen.findByRole('link', { name: 'Run 26' })).toBeInTheDocument();
    expect(listRuns.mock.lastCall?.[0]).toMatchObject({
      experiment_id: experimentId,
      offset: 25,
    });
    expect(screen.queryByRole('button', { name: /^Compare/ })).toBeNull();
  });

  it('reads as not found on a 404 and asks for no runs', async () => {
    getExperiment.mockRejectedValue(new APIError(404, 'Not Found'));

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    expect(await screen.findByText('Experiment not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to experiments' })).toHaveAttribute(
      'href',
      '/experiments'
    );
    expect(listRuns).not.toHaveBeenCalled();
    expect(getExperiment).toHaveBeenCalledTimes(1);
  });

  it('reads a malformed id as not found without asking the server', () => {
    renderWithProviders(<ExperimentDetailView experimentId="not-an-experiment" />);

    expect(screen.getByText('Experiment not found')).toBeInTheDocument();
    expect(getExperiment).not.toHaveBeenCalled();
    expect(listRuns).not.toHaveBeenCalled();
  });

  it('falls back to a prefix of the id for a blank name', async () => {
    getExperiment.mockResolvedValue(experiment({ name: '   ', description: null }));

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    expect(await screen.findByTestId('experiment-detail-title')).toHaveTextContent('ffffffff');
    expect(screen.getByText('No description.')).toBeInTheDocument();
  });

  it('keeps the experiment on screen when the run list fails, and retries', async () => {
    const user = userEvent.setup();
    listRuns.mockRejectedValue(new Error('connection reset'));

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(
      await screen.findByText('Could not load runs: connection reset', {}, { timeout: 3000 })
    ).toBeVisible();
    expect(screen.getByTestId('experiment-detail-title')).toHaveTextContent('Glucose feed screen');

    serveRuns([run(1), run(2), run(3)]);
    await user.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('link', { name: 'Run 1' })).toBeInTheDocument();
  });

  it('retries a failed experiment read', async () => {
    const user = userEvent.setup();
    getExperiment
      .mockRejectedValueOnce(new Error('connection reset'))
      .mockRejectedValueOnce(new Error('connection reset'));

    renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);

    // One automatic retry a second later comes first; the button is the second chance.
    await user.click(await screen.findByRole('button', { name: 'Retry' }, { timeout: 3000 }));

    expect(await screen.findByTestId('experiment-detail-title')).toHaveTextContent(
      'Glucose feed screen'
    );
    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await waitFor(() => expect(listRuns).toHaveBeenCalled());
  });
});

it('clears assignment editors and denied run data after a successful load', async () => {
  auth.principal = { active_workspace: { role: 'scientist' } };
  const user = userEvent.setup();
  renderWithProviders(
    <>
      <ExperimentDetailView experimentId={experimentId} />
      <RefreshQueries />
    </>
  );
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('button', { name: 'Compare 3 runs' });
  await user.click(screen.getByRole('button', { name: 'Assign existing runs' }));
  expect(screen.getByRole('region', { name: 'Assign runs to planned units' })).toBeVisible();
  listRuns.mockRejectedValue(new APIError(403, 'Forbidden'));
  await user.click(screen.getByRole('button', { name: 'Refresh queries' }));
  await screen.findByText('This experiment is unavailable.');
  expect(screen.queryByRole('region', { name: 'Assign runs to planned units' })).toBeNull();
  expect(screen.queryByRole('link', { name: 'Run 1' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Compare 3 runs' })).toBeNull();
});

it('says in the row why a running or archived run cannot be unassigned', async () => {
  auth.principal = { active_workspace: { role: 'scientist' } };
  serveRuns([
    run(1),
    { ...run(2), status: RunStatus.RUNNING },
    { ...run(3), status: RunStatus.ARCHIVED },
  ]);
  const user = userEvent.setup();
  renderWithProviders(<ExperimentDetailView experimentId={experimentId} />);
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('link', { name: 'Run 1' });

  const [completed, running, archived] = runRows();
  expect(within(completed).getByRole('button', { name: 'Unassign Run 1' })).toBeEnabled();
  expect(running).toHaveTextContent('Unassign after the run ends');
  expect(within(running).queryByRole('button', { name: 'Unassign Run 2' })).toBeNull();
  expect(archived).toHaveTextContent('Archived runs cannot be unassigned');
  expect(within(archived).queryByRole('button', { name: 'Unassign Run 3' })).toBeNull();
});

it('warns when a run refetch fails and recovers through Retry', async () => {
  const user = userEvent.setup();
  renderWithProviders(
    <>
      <ExperimentDetailView experimentId={experimentId} />
      <RefreshQueries />
    </>
  );
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('link', { name: 'Run 1' });
  listRuns.mockRejectedValue(new Error('offline'));
  await user.click(screen.getByRole('button', { name: 'Refresh queries' }));
  await screen.findByText('Could not refresh runs: offline', {}, { timeout: 3000 });
  expect(screen.getByRole('link', { name: 'Run 1' })).toBeVisible();
  serveRuns([run(2)]);
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByText('Could not refresh runs: offline')).toBeNull());
  expect(screen.queryByRole('link', { name: 'Run 1' })).toBeNull();
});

it('returns to the last valid run page when the cohort shrinks', async () => {
  const user = userEvent.setup();
  serveRuns(Array.from({ length: 30 }, (_, index) => run(index + 1)));
  renderWithProviders(
    <>
      <ExperimentDetailView experimentId={experimentId} />
      <RefreshQueries />
    </>
  );
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('link', { name: 'Run 1' });
  await user.click(screen.getByRole('button', { name: 'Next' }));
  await screen.findByRole('link', { name: 'Run 26' });
  serveRuns([run(1), run(2), run(3)]);
  await user.click(screen.getByRole('button', { name: 'Refresh queries' }));
  expect(await screen.findByRole('button', { name: 'Compare 3 runs' })).toBeVisible();
  expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 1–3 of 3 runs');
  expect(screen.queryByText('No runs are linked to this experiment.')).toBeNull();
});

it.each([
  ['network', new NetworkError('offline')],
  ['server', new APIError(500, 'Server Error')],
  ['schema', new ValidationError('invalid capabilities', [])],
])('hides the screening link after a successful capability read then %s failure', async (_kind, error) => {
  realCapabilities.current = true;
  auth.principal = { active_workspace: { id: experimentId, role: 'scientist' } };
  const disabled = { enabled: false, operations: [] };
  vi.mocked(capabilitiesAPI.get).mockResolvedValue({
    schema_version: 1, schema_digest: 'a'.repeat(64), workspace_id: experimentId,
    context_required: false, limits: {}, delegated: null,
    capabilities: {
      planning: { enabled: true, operations: ['experiments.read', 'experiments.bind'] },
      screening: { enabled: true, operations: ['screening.imports.read'] },
      responses: disabled, artifacts: disabled, reports: disabled, agent_access: disabled,
    },
  });
  renderWithProviders(<><ExperimentDetailView experimentId={experimentId} /><RefreshQueries /></>);
  const link = await screen.findByRole('link', { name: /screening import/i });
  expect(link).toHaveAttribute('href', `/experiments/${experimentId}/imports`);
  vi.mocked(capabilitiesAPI.get).mockRejectedValue(error);
  await userEvent.click(screen.getByRole('button', { name: 'Refresh queries' }));
  await waitFor(() => expect(screen.queryByRole('link', { name: /screening import/i })).toBeNull());
});
