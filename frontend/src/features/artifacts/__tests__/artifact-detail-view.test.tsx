import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  artifactRead,
  freshness,
  ids,
  materializationRead,
  requestRead,
  versionedDetail,
  versionRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import ArtifactDetailView from '../artifact-detail-view';
import { ArtifactVersionDialog } from '../components/artifact-version-dialog';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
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
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
const session = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: session.role } },
    isSwitching: false,
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));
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
  session.role = 'technician';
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
  return renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />, {
    url: `/artifacts/${ids.artifact}`,
  });
}

describe('artifact evidence', () => {
  it('draws the chart and repeats every retained point in its table', async () => {
    await render();
    expect(await screen.findByTestId('chart')).toHaveTextContent('Synthetic artifact titer');
    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('row')).toHaveLength(7);
    expect(within(table).getByText('Data points: Synthetic artifact titer (g/L-artifact)'));
    expect(within(table).getAllByText('Artifact run 0')).toHaveLength(3);
    expect(screen.getByText(/6 retained of 6, 0 excluded/)).toBeInTheDocument();
  });

  it('keeps the data table behind a control and names every run on the chart', async () => {
    await render();
    await screen.findByTestId('chart');

    const disclosure = screen.getByText('Show data: Synthetic artifact titer (g/L-artifact)');
    expect(disclosure.closest('details')).not.toHaveAttribute('open');
    const legend = screen.getByRole('list', { name: 'Runs on this chart' });
    expect(
      within(legend)
        .getAllByRole('button')
        .map((entry) => entry.textContent)
    ).toEqual(['Artifact run 0', 'Artifact run 1']);
  });

  it('drops a run from the chart when its legend entry is switched off', async () => {
    await render();
    await screen.findByTestId('chart');
    expect(screen.getByTestId('drawn-runs').textContent).toBe('Artifact run 0, Artifact run 1');

    await userEvent.click(screen.getByRole('button', { name: 'Artifact run 0' }));
    expect(screen.getByTestId('drawn-runs').textContent).toBe('Artifact run 1');

    await userEvent.click(screen.getByRole('button', { name: 'Artifact run 0' }));
    expect(screen.getByTestId('drawn-runs').textContent).toBe('Artifact run 0, Artifact run 1');
  });

  it('holds a skeleton while the artifact is in flight', async () => {
    read.mockReturnValue(new Promise(() => undefined));
    const { container } = await render();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
    expect(screen.queryByRole('tab', { name: 'Results' })).not.toBeInTheDocument();
  });

  it('says when the data was captured and from which runs', async () => {
    await render();
    const captured = await screen.findByText(/^Captured/);
    expect(captured.querySelector('time')).toHaveAttribute('dateTime', '2026-09-02T00:00:00Z');
    expect(
      within(screen.getByRole('region', { name: 'Provenance' })).getByText(
        'Artifact run 0, Artifact run 1'
      )
    ).toBeInTheDocument();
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
    await render();
    expect(
      await screen.findByText('Prepared cohort incomplete: The selected cohort is truncated')
    ).toBeInTheDocument();
  });

  it.each([
    ['run_changed', 'a consumed run changed'],
    ['condition_changed', 'a plotted condition changed'],
  ] as const)('reports why an artifact is stale (%s)', async (reason, label) => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'stale', reasons: [reason] }),
        }),
      })
    );
    await render();
    expect(await screen.findByTitle(`Data changed: ${label}`)).toBeInTheDocument();
  });

  it('keeps an unavailable artifact readable while saying refresh is blocked', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'unavailable', reasons: ['run_archived'] }),
        }),
      })
    );
    await render();
    expect(
      await screen.findByTitle('Data unavailable: a consumed run was archived')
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
    await render();
    expect(
      await screen.findByTitle('Data unavailable: the artifact a citation names was archived')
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
    await render();
    expect(
      await screen.findByText(/This version of fermPlot cannot display this evidence\./)
    ).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('says an artifact has no results yet', async () => {
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ head_materialization_id: null, freshness: null }),
        head_materialization: null,
      })
    );
    await render();
    expect(await screen.findByText('This artifact has no results yet.')).toBeInTheDocument();
  });

  it('reports an artifact that is not visible in this workspace', async () => {
    read.mockRejectedValue(new APIError(404, 'Not found'));
    await render();
    expect(
      await screen.findByText('This artifact is not visible in this workspace.')
    ).toBeInTheDocument();
  });

  it('shows a failed artifact read and loads the artifact on retry', async () => {
    read.mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    await render();
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
  });

  it('shows a failed history read and lists the versions on retry', async () => {
    vi.mocked(artifactsAPI.versions).mockRejectedValueOnce(new APIError(503, 'Unavailable'));
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('tab', { name: 'History' }));
    expect(
      await screen.findByText('The server is unavailable. Try again shortly.')
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('v1')).toBeInTheDocument();
  });
});

describe('artifact access by workspace role', () => {
  const writes = ['New version', 'Update data', 'Archive', 'Cancel'];

  function serveRunningJob() {
    vi.mocked(artifactsAPI.requests).mockResolvedValue({
      schema_version: 1,
      items: [requestRead()],
      next_cursor: null,
    });
  }

  it('shows a viewer the artifact and its jobs with no control that writes', async () => {
    session.role = 'viewer';
    serveRunningJob();
    const user = userEvent.setup();
    await render();
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    expect(await screen.findByText('Running')).toBeInTheDocument();

    for (const name of writes) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
  });

  it('gives a technician every artifact control', async () => {
    serveRunningJob();
    const user = userEvent.setup();
    await render();
    await screen.findByTestId('chart');
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    await screen.findByText('Running');

    for (const name of writes) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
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
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    await waitFor(() =>
      expect(artifactsAPI.refresh).toHaveBeenCalledWith(
        ids.artifact,
        'inline',
        expect.stringMatching(/^ui-/),
        `"artifact:${ids.artifact}:3"`
      )
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Data updated'));
    expect(screen.queryByText(new RegExp(ids.request))).toBeNull();
  });

  it('says a version conflict saved nothing and offers a reload', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(412, 'Precondition failed', { detail: { code: 'precondition_failed' } })
    );
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    expect(await screen.findByText(/Nothing was saved/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
  });

  it('sends a fresh refresh key after an archive receipt settles the lost command', async () => {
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
    await render();

    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Archive' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Artifact archived'));
    await user.click(screen.getByRole('button', { name: 'Update data' }));
    await waitFor(() => expect(artifactsAPI.refresh).toHaveBeenCalledTimes(2));

    const [lost, repeated] = vi.mocked(artifactsAPI.refresh).mock.calls.map((call) => call[2]);
    expect(repeated).not.toBe(lost);
    expect(vi.mocked(artifactsAPI.archive).mock.calls[0][1]).not.toBe(lost);
  });

  it('shows a neutral refusal when an artifact command names unavailable evidence', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'not_found' } })
    );
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    expect(
      await screen.findByText('This resource is unavailable in this workspace.')
    ).toBeInTheDocument();
  });

  it('names a metric the catalogue no longer carries', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(404, 'Not Found', { detail: { code: 'metric_not_found' } })
    );
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    expect(
      await screen.findByText('A metric this selection names is not in the current catalog.')
    ).toBeInTheDocument();
  });

  it('explains a changed input vector as a refusal, not a partial save', async () => {
    vi.mocked(artifactsAPI.refresh).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'inputs_changed' } })
    );
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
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
    await render();
    expect(await screen.findByRole('button', { name: 'Update data' })).toBeDisabled();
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
    await render();

    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    await user.click(await screen.findByRole('button', { name: 'View results' }));

    expect(await screen.findByText(/changed while it was open/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update data' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Review and continue' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Update data' })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: 'Update data' }));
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
    const { rerender } = await renderWithProviders(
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
    await render();
    await user.click(await screen.findByRole('tab', { name: 'History' }));
    const row = await screen.findByRole('row', { name: /^v2/ });
    expect(within(row).getByText('Current')).toBeInTheDocument();
  });

  it('cancels a rediscovered preparation with its displayed revision', async () => {
    vi.mocked(artifactsAPI.requests).mockResolvedValue({
      schema_version: 1,
      items: [requestRead()],
      next_cursor: null,
    });
    vi.mocked(artifactsAPI.cancelRequest).mockResolvedValue({
      receipt_id: ids.manifest,
      operation: 'artifacts.cancel_materialization',
      idempotency_key: 'cancel-key',
      status_code: 200,
      committed_at: '2026-09-02T00:00:00Z',
      result: {
        kind: 'artifact_request',
        id: ids.request,
        record_revision: null,
        context_revision: null,
        control_revision: '3',
      },
    });
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    expect(await screen.findByText('Running')).toBeInTheDocument();
    expect(screen.getByText('no output yet')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(artifactsAPI.cancelRequest).toHaveBeenCalledWith(
      ids.request,
      expect.any(String),
      `"artifact_request:${ids.request}:2"`
    );
  });

  it('shows a neutral job badge for a state outside the preparation vocabulary', async () => {
    const request = requestRead();
    Reflect.set(request, 'state', 'constructor');
    vi.mocked(artifactsAPI.requests).mockResolvedValue({
      schema_version: 1,
      items: [request],
      next_cursor: null,
    });
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('tab', { name: /Jobs/ }));
    expect(await screen.findByText('Unknown status')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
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
    await render();
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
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
    await render();
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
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

  it('offers no jobs tab when no background job was ever requested', async () => {
    await render();
    await screen.findByTestId('chart');
    await waitFor(() => expect(artifactsAPI.requests).toHaveBeenCalled());
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Results',
      'History',
    ]);
  });
});

describe('keyboard operability', () => {
  it('reaches the tabs and the commands with the keyboard alone', async () => {
    const user = userEvent.setup();
    await render();
    await screen.findByTestId('chart');

    const results = screen.getByRole('tab', { name: 'Results' });
    results.focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'History' })).toHaveFocus();

    screen.getByRole('button', { name: 'Update data' }).focus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Archive' })).toHaveFocus();
  });
});
