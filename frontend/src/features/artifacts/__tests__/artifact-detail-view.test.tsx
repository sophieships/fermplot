import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import ArtifactDetailView from '../artifact-detail-view';
import { ArtifactVersionDialog } from '../components/artifact-version-dialog';
import {
  artifactRead,
  freshness,
  ids,
  materializationRead,
  requestRead,
  versionRead,
  versionedDetail,
} from './artifact-test-fixtures';

vi.mock('@/lib/api/endpoints/artifacts', () => ({
  artifactsAPI: {
    get: vi.fn(),
    versions: vi.fn(),
    requests: vi.fn(),
    refresh: vi.fn(),
    archive: vi.fn(),
    addVersion: vi.fn(),
    cancelRequest: vi.fn(),
    preview: vi.fn(),
    create: vi.fn(),
    kinds: vi.fn(),
    list: vi.fn(),
  },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('../components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string; series: { name: string }[] } }) => (
    <div data-testid="chart">
      {chart.metricName}
      <span data-testid="drawn-runs">{chart.series.map((series) => series.name).join(', ')}</span>
    </div>
  ),
}));

const read = vi.mocked(artifactsAPI.get);

beforeEach(() => {
  vi.clearAllMocks();
  read.mockResolvedValue(versionedDetail());
  vi.mocked(artifactsAPI.versions).mockResolvedValue({
    schema_version: 1,
    items: [versionRead(), versionRead({ id: ids.manifest, version_number: 1 })],
    next_cursor: null,
  });
  vi.mocked(artifactsAPI.requests).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
});

afterEach(() => vi.useRealTimers());

function render() {
  return renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />);
}

describe('artifact evidence', () => {
  it('draws the chart and repeats every retained point in its table', async () => {
    render();
    expect(await screen.findByTestId('chart')).toHaveTextContent('Synthetic artifact titer');
    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('row')).toHaveLength(7);
    expect(within(table).getByText('Data points: Synthetic artifact titer (g/L-artifact)'));
    expect(within(table).getAllByText('Artifact run 0')).toHaveLength(3);
    expect(screen.getByText(/6 retained of 6, 0 excluded/)).toBeInTheDocument();
  });

  it('keeps the data table behind a control and names every run on the chart', async () => {
    render();
    await screen.findByTestId('chart');

    const disclosure = screen.getByText('Show data: Synthetic artifact titer (g/L-artifact)');
    expect(disclosure.closest('details')).not.toHaveAttribute('open');
    const legend = screen.getByRole('list', { name: 'Runs on this chart' });
    expect(within(legend).getAllByRole('button').map((entry) => entry.textContent)).toEqual([
      'Artifact run 0',
      'Artifact run 1',
    ]);
    const chart = screen.getByRole('region', {
      name: 'Chart: Synthetic artifact titer (g/L-artifact)',
    });
    expect(within(chart).getByText('Elapsed hours')).toBeInTheDocument();
  });

  it('drops a run from the chart when its legend entry is switched off', async () => {
    render();
    await screen.findByTestId('chart');
    expect(screen.getByTestId('drawn-runs').textContent).toBe('Artifact run 0, Artifact run 1');

    await userEvent.click(screen.getByRole('button', { name: 'Artifact run 0' }));
    expect(screen.getByTestId('drawn-runs').textContent).toBe('Artifact run 1');

    await userEvent.click(screen.getByRole('button', { name: 'Artifact run 0' }));
    expect(screen.getByTestId('drawn-runs').textContent).toBe('Artifact run 0, Artifact run 1');
  });

  it('holds a skeleton while the artifact is in flight', () => {
    read.mockReturnValue(new Promise(() => undefined));
    const { container } = render();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
    expect(screen.queryByRole('tab', { name: 'Evidence' })).not.toBeInTheDocument();
  });

  it('shows the payload hash, the renderer identity and the dependency edges', async () => {
    render();
    expect(await screen.findAllByText('a'.repeat(64))).not.toHaveLength(0);
    expect(
      screen.getByText('captured for interactive-v1 as artifact-payload-1, drawn by interactive-v1')
    ).toBeInTheDocument();
    expect(screen.getByText('run')).toBeInTheDocument();
  });

  it('reads a capture warning out instead of printing its JSON', async () => {
    read.mockResolvedValue(
      versionedDetail({
        head_materialization: materializationRead({
          warnings: [
            {
              code: 'prepared_cohort_incomplete',
              message: 'The selected cohort is truncated',
            },
          ],
        }),
      })
    );
    render();
    expect(
      await screen.findByText('Prepared cohort incomplete: The selected cohort is truncated')
    ).toBeInTheDocument();
  });

  it('reports a stale artifact and why', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'stale', reasons: ['run_changed'] }),
        }),
      })
    );
    render();
    expect(await screen.findByTitle('Stale: a consumed run changed')).toBeInTheDocument();
  });

  it('keeps an unavailable artifact readable while saying refresh is blocked', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'unavailable', reasons: ['run_archived'] }),
        }),
      })
    );
    render();
    expect(
      await screen.findByTitle('Unavailable: a consumed run was archived')
    ).toBeInTheDocument();
    expect(screen.getByTestId('chart')).toBeInTheDocument();
  });

  it('says a citation was archived, never that its evidence was deleted', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'unavailable', reasons: ['citation_removed'] }),
        }),
      })
    );
    render();
    expect(
      await screen.findByTitle('Unavailable: the artifact a citation names was archived')
    ).toBeInTheDocument();
  });

  it('retains an unsupported payload with its hash instead of reinterpreting it', async () => {
    read.mockResolvedValue(
      versionedDetail({
        head_materialization: materializationRead({
          payload: { kind: 'timeseries:v1', schema_version: 2 },
          freshness: freshness({ render_state: 'unsupported' }),
        }),
        artifact: artifactRead({ freshness: freshness({ render_state: 'unsupported' }) }),
      })
    );
    render();
    expect(
      await screen.findByText(/does not match any schema this build renders/)
    ).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('says an artifact has no evidence yet and points at its preparation requests', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ head_materialization_id: null, freshness: null }),
        head_materialization: null,
      })
    );
    render();
    expect(await screen.findByText(/no saved evidence yet/)).toBeInTheDocument();
  });

  it('reports an artifact that is not visible in this workspace', async () => {
    read.mockRejectedValue(new APIError(404, 'Not found'));
    render();
    expect(
      await screen.findByText('This artifact is not visible in this workspace.')
    ).toBeInTheDocument();
  });
});

describe('artifact commands', () => {
  it('sends the current revision and a fresh idempotency key with a refresh', async () => {
    vi.mocked(artifactsAPI.refresh).mockResolvedValue({
      receipt_id: ids.request,
      operation: 'artifacts.refresh',
      idempotency_key: 'k',
      status_code: 200,
      committed_at: '2026-09-02T00:00:00Z',
      result: { kind: 'artifact', id: ids.artifact, record_revision: '4' },
    });
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Refresh' }));
    await waitFor(() =>
      expect(artifactsAPI.refresh).toHaveBeenCalledWith(
        ids.artifact,
        'inline',
        expect.stringMatching(/^ui-/),
        `"artifact:${ids.artifact}:3"`
      )
    );
    expect(await screen.findByText(/Committed as receipt/)).toBeInTheDocument();
  });

  it('says a version conflict saved nothing and offers a reload', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(412, 'Precondition failed', { detail: { code: 'precondition_failed' } })
    );
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/Nothing was saved/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
  });

  it('keeps a lost command key for that command and no other', async () => {
    const receipt = {
      receipt_id: ids.request,
      operation: 'artifacts.archive' as const,
      idempotency_key: 'k',
      status_code: 200,
      committed_at: '2026-09-02T00:00:00Z',
      result: { kind: 'artifact' as const, id: ids.artifact, record_revision: '4' },
    };
    vi.mocked(artifactsAPI.refresh).mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    vi.mocked(artifactsAPI.refresh).mockResolvedValueOnce({
      ...receipt,
      operation: 'artifacts.refresh',
    });
    vi.mocked(artifactsAPI.archive).mockResolvedValue(receipt);
    const user = userEvent.setup();
    render();

    await user.click(await screen.findByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Archive' }));
    await waitFor(() => expect(artifactsAPI.archive).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(artifactsAPI.refresh).toHaveBeenCalledTimes(2));

    const [lost, replayed] = vi.mocked(artifactsAPI.refresh).mock.calls.map((call) => call[2]);
    expect(replayed).toBe(lost);
    expect(vi.mocked(artifactsAPI.archive).mock.calls[0][1]).not.toBe(lost);
  });

  it('shows a neutral refusal when an artifact command names unavailable evidence', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'not_found' } })
    );
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Refresh' }));
    expect(
      await screen.findByText('This resource is unavailable in this workspace.')
    ).toBeInTheDocument();
  });

  it('names a metric the catalogue no longer carries', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'metric_not_found' } })
    );
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Refresh' }));
    expect(
      await screen.findByText('A metric this selection names is not in the current catalogue.')
    ).toBeInTheDocument();
  });

  it('explains a changed input vector as a refusal, not a partial save', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'inputs_changed' } })
    );
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('button', { name: 'Refresh' }));
    expect(
      await screen.findByText(/The inputs changed while this command was being prepared/)
    ).toBeInTheDocument();
  });

  it('takes no command on an archived artifact', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ state: 'archived', archived_at: '2026-09-03T00:00:00Z' }),
      })
    );
    render();
    expect(await screen.findByRole('button', { name: 'Refresh' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'New version' })).toBeDisabled();
  });
});

describe('committing against a reviewed revision', () => {
  const receipt = {
    receipt_id: ids.request,
    operation: 'artifacts.refresh',
    idempotency_key: 'k',
    status_code: 200,
    committed_at: '2026-09-02T00:00:00Z',
    result: { kind: 'artifact' as const, id: ids.artifact, record_revision: '5' },
  };

  it('stops a command against a revision that moved while the page was open', async () => {
    read.mockResolvedValueOnce(versionedDetail());
    read.mockResolvedValue(
      versionedDetail({ artifact: artifactRead({ record_revision: 4, version_count: 3 }) })
    );
    vi.mocked(artifactsAPI.requests).mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'succeeded', materialization_id: ids.materialization })],
      next_cursor: null,
    });
    vi.mocked(artifactsAPI.refresh).mockResolvedValue(receipt);
    const user = userEvent.setup();
    render();

    await user.click(await screen.findByRole('tab', { name: 'Preparation' }));
    await user.click(await screen.findByRole('button', { name: 'View evidence' }));

    expect(await screen.findByText(/changed while it was open/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Review and continue' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() =>
      expect(artifactsAPI.refresh).toHaveBeenCalledWith(
        ids.artifact,
        'inline',
        expect.stringMatching(/^ui-/),
        `"artifact:${ids.artifact}:4"`
      )
    );
  });

  it('holds a new version at the definition the dialog opened on', async () => {
    vi.mocked(artifactsAPI.addVersion).mockResolvedValue({
      ...receipt,
      operation: 'artifacts.add_version',
    });
    const user = userEvent.setup();
    const { rerender } = renderWithProviders(
      <ArtifactVersionDialog
        artifactId={ids.artifact}
        kind="timeseries:v1"
        liveEtag={`"artifact:${ids.artifact}:3"`}
        spec={versionRead().spec}
        disabled={false}
      />
    );
    await user.click(screen.getByRole('button', { name: 'New version' }));

    rerender(
      <ArtifactVersionDialog
        artifactId={ids.artifact}
        kind="timeseries:v1"
        liveEtag={`"artifact:${ids.artifact}:4"`}
        spec={versionRead().spec}
        disabled={false}
      />
    );
    expect(await screen.findByText(/changed since this dialog opened/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save version' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Review and continue' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save version' })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: 'Save version' }));
    await waitFor(() =>
      expect(artifactsAPI.addVersion).toHaveBeenCalledWith(
        ids.artifact,
        expect.objectContaining({ kind: 'timeseries:v1' }),
        'inline',
        expect.stringMatching(/^ui-/),
        `"artifact:${ids.artifact}:4"`
      )
    );
  });
});

describe('artifact history and preparation', () => {
  it('marks the head definition in the version history', async () => {
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('tab', { name: 'History' }));
    const row = await screen.findByRole('row', { name: /^2/ });
    expect(within(row).getByText('Head')).toBeInTheDocument();
  });

  it('rediscovers a running preparation and offers to cancel it', async () => {
    vi.mocked(artifactsAPI.requests).mockResolvedValue({
      schema_version: 1,
      items: [requestRead()],
      next_cursor: null,
    });
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('tab', { name: 'Preparation' }));
    expect(await screen.findByText('Running')).toBeInTheDocument();
    expect(screen.getByText('no output yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();
  });

  it('names the failure of a failed preparation', async () => {
    vi.mocked(artifactsAPI.requests).mockResolvedValue({
      schema_version: 1,
      items: [
        requestRead({
          state: 'failed',
          failure_code: 'inputs_changed',
          attempt_count: 3,
          finished_at: '2026-09-02T01:00:00Z',
        }),
      ],
      next_cursor: null,
    });
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('tab', { name: 'Preparation' }));
    expect(await screen.findByText('Failed')).toBeInTheDocument();
    expect(screen.getByText('Inputs changed')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
  });

  it('re-reads the artifact once a background preparation stops running', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    const requests = vi.mocked(artifactsAPI.requests);
    requests.mockResolvedValueOnce({
      schema_version: 1,
      items: [requestRead()],
      next_cursor: null,
    });
    requests.mockResolvedValue({
      schema_version: 1,
      items: [
        requestRead({
          state: 'succeeded',
          materialization_id: ids.materialization,
          finished_at: '2026-09-02T01:00:00Z',
        }),
      ],
      next_cursor: null,
    });
    read.mockResolvedValueOnce(versionedDetail());
    read.mockResolvedValue(
      versionedDetail({ artifact: artifactRead({ title: 'Republished titer' }) })
    );
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('tab', { name: 'Preparation' }));
    await screen.findByText('Running');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3999);
    });
    expect(requests).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(await screen.findByText('Succeeded')).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(requests).toHaveBeenCalledTimes(2);
    expect(await screen.findByRole('heading', { name: 'Republished titer' })).toBeInTheDocument();
  });

  it('says no preparation has been requested rather than showing an empty table', async () => {
    const user = userEvent.setup();
    render();
    await user.click(await screen.findByRole('tab', { name: 'Preparation' }));
    expect(
      await screen.findByText('No background preparation has been requested for this artifact.')
    ).toBeInTheDocument();
  });
});

describe('keyboard operability', () => {
  it('reaches the tabs and the commands with the keyboard alone', async () => {
    const user = userEvent.setup();
    render();
    await screen.findByTestId('chart');

    const evidence = screen.getByRole('tab', { name: 'Evidence' });
    evidence.focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'History' })).toHaveFocus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'Preparation' })).toHaveFocus();

    screen.getByRole('button', { name: 'Refresh' }).focus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Archive' })).toHaveFocus();
  });
});
