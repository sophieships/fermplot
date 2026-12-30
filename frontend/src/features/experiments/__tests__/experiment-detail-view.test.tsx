import type { QueryClient } from '@tanstack/react-query';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import type { TestUser } from '@/__tests__/test-auth';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';
import ExperimentDetailView from '../experiment-detail-view';
import { connectionLost, renderStudy, serveCapabilities, versioned } from './api-fixtures';
import { serveTreatments } from './experiment-treatment-fixtures';

const STUDY = '/api/experiments/{experiment_id}';
const experimentId = 'ffffffff-1111-4222-8333-444444444444';
let api: ApiFetchStub;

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
    timezone: null,
    origin_ts_utc: null,
    origin_kind: null,
    run_end_ts_utc: null,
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
    campaign: null,
    seed: null,
    tags: null,
  };
}

function serveRuns(all: readonly RunListItem[]) {
  api.on('get', '/api/runs', ({ query }) => {
    const offset = Number(query.get('offset') ?? 0);
    const limit = Number(query.get('limit') ?? 50);
    return { runs: all.slice(offset, offset + limit), total: all.length, limit, offset };
  });
}

const runRows = () =>
  within(screen.getByRole('table', { name: 'Runs in this experiment' }))
    .getAllByRole('row')
    .slice(1);

function openStudy(role: TestUser['role'] = 'viewer', url?: string) {
  return renderStudy(<ExperimentDetailView experimentId={experimentId} />, {
    auth: { role },
    url,
  });
}

const refresh = (client: QueryClient) => act(() => client.invalidateQueries());

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', STUDY, experiment());
  const page = { total: 0, limit: 20, offset: 0 };
  api.on('get', '/api/experiments/{experiment_id}/activity', { ...page, changes: [] });
  api.on('get', '/api/experiments/{experiment_id}/completion-snapshots', {
    ...page,
    snapshots: [],
  });
  api.on('get', '/api/experiments/{experiment_id}/reference-runs', () =>
    versioned({ ...page, references: [] }, '0')
  );
  serveRuns([run(1), run(2), run(3)]);
  serveTreatments(api, []);
});

describe('Experiment page', () => {
  it.each(['__proto__', 'paused'])(
    'keeps metadata and run writes unavailable for study state %s',
    async (status) => {
      api.on(
        'get',
        STUDY,
        experiment({
          status: status as ExperimentDetail['status'],
          editable: true,
        })
      );
      await openStudy('scientist');
      const user = userEvent.setup();

      expect(await screen.findByText('Unknown', { exact: true })).toBeVisible();
      expect(screen.getByText('Experiment metadata is read-only.')).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Edit metadata' })).not.toBeInTheDocument();
      await user.click(screen.getByRole('tab', { name: 'Runs' }));
      const runs = within(screen.getByRole('region', { name: /^Runs/ }));
      expect(
        runs.getByText('Unknown experiment status. This experiment is read-only.')
      ).toBeVisible();
      expect(screen.getByRole('button', { name: 'Add reference run' })).toBeDisabled();
      expect(runs.queryByRole('button', { name: 'Assign existing runs' })).not.toBeInTheDocument();
    }
  );

  it('shows the identity, description, status and run count', async () => {
    await openStudy();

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

  it('opens a Results link while capability discovery is pending', async () => {
    api.on('get', '/api/capabilities', () => new Promise<never>(() => {}));
    await renderWithProviders(<ExperimentDetailView experimentId={experimentId} />, {
      auth: { role: 'viewer' },
      url: `/experiments/${experimentId}?tab=results`,
    });
    expect(await screen.findByRole('tab', { name: 'Results', selected: true })).toBeVisible();
  });

  it('lists the linked runs with a way into each one and into Compare', async () => {
    await openStudy();

    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(await screen.findByRole('link', { name: 'Run 1' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(Object.fromEntries(api.lastRequest('get', '/api/runs').query)).toMatchObject({
      experiment_id: experimentId,
      offset: '0',
      limit: '25',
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
    const { router } = await openStudy('viewer', `/experiments/${experimentId}`);

    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await user.click(await screen.findByRole('button', { name: 'Compare 3 runs' }));

    await waitFor(() =>
      expect(router.state.location.href).toBe('/analytics/compare?runs=run-1%2Crun-2%2Crun-3')
    );
  });

  it.each([
    { name: 'nine treatments', sizes: [4, 4, 4, 4, 4, 2, 2, 2, 2] },
    {
      name: 'twelve occupied treatments',
      sizes: [0, ...Array.from({ length: 8 }, () => 2), ...Array.from({ length: 4 }, () => 3)],
    },
  ])('opens Compare by treatment with all 28 home runs in $name', async ({ sizes }) => {
    const runs = Array.from({ length: 28 }, (_, index) => run(index + 1));
    serveRuns(runs);
    serveTreatments(api, sizes);
    const { router } = await openStudy();
    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(runRows()).toHaveLength(25);
    await userEvent.click(await screen.findByRole('link', { name: 'Compare by treatment' }));
    expect(router.state.location.pathname).toBe('/analytics/compare');
    const search = new URLSearchParams(router.state.location.searchStr);
    expect(search.get('runs')?.split(',')).toEqual(runs.map(({ id }) => id));
    expect(search.get('group')).toBe('treatment');
  });

  it.each([
    { name: '49 home runs', runCount: 49, sizes: [49] },
    {
      name: '32 home runs in 16 treatments',
      runCount: 32,
      sizes: Array.from({ length: 16 }, () => 2),
    },
  ])('disables Compare by treatment for $name', async ({ runCount, sizes }) => {
    serveRuns(Array.from({ length: runCount }, (_, index) => run(index + 1)));
    serveTreatments(api, sizes);
    await openStudy();
    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    const action = await screen.findByRole('button', { name: 'Compare by treatment' });
    expect(action).toBeDisabled();
    expect(action).toHaveAccessibleDescription(
      'Treatment comparisons accept up to 48 runs and 12 treatments.'
    );
  });

  it('never hands Compare a subset when the experiment has more runs than it takes', async () => {
    serveRuns(Array.from({ length: 13 }, (_, index) => run(index + 1)));

    await openStudy();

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
    api.on('get', STUDY, experiment({ run_count: 0 }));
    serveRuns([]);

    await openStudy();

    await userEvent.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(await screen.findByTestId('experiment-runs-empty')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Compare/ })).toBeNull();
    expect(screen.queryByRole('navigation', { name: 'Experiment run pages' })).toBeNull();
  });

  it('pages the linked runs', async () => {
    const user = userEvent.setup();
    serveRuns(Array.from({ length: 30 }, (_, index) => run(index + 1)));

    await openStudy();

    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await screen.findByRole('link', { name: 'Run 1' });
    expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 1–25 of 30 runs');
    const pages = screen.getByRole('navigation', {
      name: 'Experiment run pages',
    });

    await user.click(within(pages).getByRole('button', { name: 'Next' }));

    expect(await screen.findByRole('link', { name: 'Run 26' })).toBeInTheDocument();
    expect(Object.fromEntries(api.lastRequest('get', '/api/runs').query)).toMatchObject({
      experiment_id: experimentId,
      offset: '25',
    });
    expect(screen.queryByRole('button', { name: /^Compare/ })).toBeNull();
  });

  it('reads as not found on a 404 and asks for no runs', async () => {
    api.on('get', STUDY, refusal(404, 'Not Found'));

    await openStudy();

    expect(await screen.findByText('Experiment not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to experiments' })).toHaveAttribute(
      'href',
      '/experiments'
    );
    expect(api.requestsTo('get', '/api/runs')).toHaveLength(0);
    expect(api.requestsTo('get', STUDY)).toHaveLength(1);
  });

  it('reads a malformed id as not found without asking the server', async () => {
    await renderStudy(<ExperimentDetailView experimentId="not-an-experiment" />);

    expect(screen.getByText('Experiment not found')).toBeInTheDocument();
    expect(api.requestsTo('get', STUDY)).toHaveLength(0);
    expect(api.requestsTo('get', '/api/runs')).toHaveLength(0);
  });

  it('falls back to a prefix of the id for a blank name', async () => {
    api.on('get', STUDY, experiment({ name: '   ', description: null }));

    await openStudy();

    expect(await screen.findByTestId('experiment-detail-title')).toHaveTextContent('ffffffff');
    expect(screen.getByText('No description.')).toBeInTheDocument();
  });

  it('keeps the experiment on screen when the run list fails, and retries', async () => {
    const user = userEvent.setup();
    api.on('get', '/api/runs', connectionLost);

    await openStudy();

    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    expect(await screen.findByText('Network request failed')).toBeVisible();
    expect(screen.getByTestId('experiment-detail-title')).toHaveTextContent('Glucose feed screen');

    serveRuns([run(1), run(2), run(3)]);
    await user.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('link', { name: 'Run 1' })).toBeInTheDocument();
  });

  it('retries a failed experiment read', async () => {
    const user = userEvent.setup();
    api.on('get', STUDY, inTurn(connectionLost, connectionLost, experiment()));

    await openStudy();

    // One automatic retry comes first; the button is the second chance.
    await user.click(await screen.findByRole('button', { name: 'Retry' }));

    expect(await screen.findByTestId('experiment-detail-title')).toHaveTextContent(
      'Glucose feed screen'
    );
    await user.click(await screen.findByRole('tab', { name: 'Runs' }));
    await waitFor(() => expect(api.requestsTo('get', '/api/runs')).not.toHaveLength(0));
  });
});

it('clears assignment editors and denied run data after a successful load', async () => {
  const user = userEvent.setup();
  const { queryClient } = await openStudy('scientist');
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('button', { name: 'Compare 3 runs' });
  await user.click(screen.getByRole('button', { name: 'Assign existing runs' }));
  expect(screen.getByRole('region', { name: 'Assign runs to planned units' })).toBeVisible();
  api.on('get', '/api/runs', refusal(403, 'Forbidden'));
  await refresh(queryClient);
  await screen.findByText('This experiment is unavailable.');
  expect(screen.queryByRole('region', { name: 'Assign runs to planned units' })).toBeNull();
  expect(screen.queryByRole('link', { name: 'Run 1' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Compare 3 runs' })).toBeNull();
});

it('says in the row why a running or archived run cannot be unassigned', async () => {
  serveRuns([
    run(1),
    { ...run(2), status: RunStatus.RUNNING },
    { ...run(3), status: RunStatus.ARCHIVED },
  ]);
  const user = userEvent.setup();
  await openStudy('scientist');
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
  const { queryClient } = await openStudy();
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('link', { name: 'Run 1' });
  api.on('get', '/api/runs', connectionLost);
  await refresh(queryClient);
  await screen.findByText('Network request failed');
  expect(screen.getByRole('link', { name: 'Run 1' })).toBeVisible();
  serveRuns([run(2)]);
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByText('Network request failed')).toBeNull());
  expect(screen.queryByRole('link', { name: 'Run 1' })).toBeNull();
});

it('returns to the last valid run page when the cohort shrinks', async () => {
  const user = userEvent.setup();
  serveRuns(Array.from({ length: 30 }, (_, index) => run(index + 1)));
  const { queryClient } = await openStudy();
  await user.click(await screen.findByRole('tab', { name: 'Runs' }));
  await screen.findByRole('link', { name: 'Run 1' });
  await user.click(screen.getByRole('button', { name: 'Next' }));
  await screen.findByRole('link', { name: 'Run 26' });
  serveRuns([run(1), run(2), run(3)]);
  await refresh(queryClient);
  expect(await screen.findByRole('button', { name: 'Compare 3 runs' })).toBeVisible();
  expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 1–3 of 3 runs');
  expect(screen.queryByText('No runs are linked to this experiment.')).toBeNull();
});
