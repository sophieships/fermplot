import './artifact-detail-view-setup';

import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { describe, expect, it } from 'vitest';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import {
  artifactRead,
  freshness,
  ids,
  materializationRead,
  requestRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { ARCHIVE, ARTIFACT, CANCEL_REQUEST, REFRESH, sent, unavailable } from './artifact-api-stub';
import { api, render, serveArtifact, serveJobs } from './artifact-detail-view-setup';

const refreshes = () => api.requestsTo('post', REFRESH).map(sent);
const receipt = {
  receipt_id: ids.request,
  operation: 'artifacts.refresh' as const,
  idempotency_key: 'k',
  status_code: 200,
  committed_at: '2026-09-02T00:00:00Z',
  result: { kind: 'artifact' as const, id: ids.artifact, record_revision: '4' },
};

describe('artifact evidence', () => {
  it('draws the chart and repeats every retained point in its table', async () => {
    await render();
    expect(await screen.findByTestId('chart')).toHaveTextContent('Synthetic artifact titer');
    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('row')).toHaveLength(7);
    expect(within(table).getByText('Data points: Synthetic artifact titer (g/L-artifact)'));
    expect(within(table).getAllByText('Artifact run 0')).toHaveLength(3);
    expect(screen.getByText(/6 of 6 eligible points retained/)).toBeInTheDocument();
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

  it('reads a capture warning out instead of printing its JSON', async () => {
    serveArtifact({
      head_materialization: materializationRead({
        warnings: [
          {
            code: 'prepared_cohort_incomplete',
            message: 'The selected cohort is truncated',
          },
        ],
      }),
    });
    await render();
    expect(
      await screen.findByText('Prepared cohort incomplete: The selected cohort is truncated')
    ).toBeInTheDocument();
  });

  it.each([['run_changed', 'a consumed run changed']] as const)(
    'reports why an artifact is stale (%s)',
    async (reason, label) => {
      serveArtifact({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'stale', reasons: [reason] }),
        }),
      });
      await render();
      expect(await screen.findByTitle(`Data changed: ${label}`)).toBeInTheDocument();
    }
  );

  it('retains an unsupported payload with its hash instead of reinterpreting it', async () => {
    serveArtifact({
      head_materialization: materializationRead({
        payload: { kind: 'timeseries:v1', schema_version: 2 },
        freshness: freshness({ render_state: 'unsupported' }),
      }),
      artifact: artifactRead({ freshness: freshness({ render_state: 'unsupported' }) }),
    });
    await render();
    expect(
      await screen.findByText(/This version of fermPlot cannot display this evidence\./)
    ).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('reports an artifact that is not visible in this workspace', async () => {
    api.on('get', ARTIFACT, refusal(404, 'Not found'));
    await render();
    expect(
      await screen.findByText('This artifact is not visible in this workspace.')
    ).toBeInTheDocument();
  });
});

describe('artifact access by workspace role', () => {
  const writes = ['New version', 'Update data', 'Archive', 'Cancel'];

  it('shows a viewer the artifact and its jobs with no control that writes', async () => {
    serveJobs(requestRead());
    const user = userEvent.setup();
    await render('viewer');
    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    expect(await screen.findByText('Running')).toBeInTheDocument();

    for (const name of writes) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    }
  });
});

describe('artifact commands', () => {
  it('sends the current revision and a fresh idempotency key with a refresh', async () => {
    api.on('post', REFRESH, receipt);
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    await waitFor(() =>
      expect(refreshes()).toEqual([
        {
          path: `/api/artifacts/${ids.artifact}/refresh`,
          body: null,
          key: expect.stringMatching(/^ui-/),
          etag: `"artifact:${ids.artifact}:3"`,
        },
      ])
    );
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Data updated'));
    expect(screen.queryByText(new RegExp(ids.request))).toBeNull();
  });

  it('says a version conflict saved nothing and offers a reload', async () => {
    api.on('post', REFRESH, refusal(412, { code: 'precondition_failed' }));
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    expect(await screen.findByText(/Nothing was saved/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
  });

  it('sends a fresh refresh key after an archive receipt settles the lost command', async () => {
    api.on('post', REFRESH, inTurn(unavailable(), receipt));
    api.on('post', ARCHIVE, { ...receipt, operation: 'artifacts.archive' });
    const user = userEvent.setup();
    await render();

    await user.click(await screen.findByRole('button', { name: 'Update data' }));
    expect(await screen.findByText(/it will not be applied twice/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Archive' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Artifact archived'));
    await user.click(screen.getByRole('button', { name: 'Update data' }));
    await waitFor(() => expect(refreshes()).toHaveLength(2));

    const [lost, repeated] = refreshes().map(({ key }) => key);
    expect(repeated).not.toBe(lost);
    expect(sent(api.lastRequest('post', ARCHIVE)).key).not.toBe(lost);
  });

  it('takes no command on an archived artifact', async () => {
    serveArtifact({
      artifact: artifactRead({ state: 'archived', archived_at: '2026-09-03T00:00:00Z' }),
    });
    await render();
    expect(await screen.findByRole('button', { name: 'Update data' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'New version' })).toBeDisabled();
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
    serveJobs(requestRead());
    api.on('post', CANCEL_REQUEST, {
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
    await waitFor(() =>
      expect(api.requestsTo('post', CANCEL_REQUEST).map(sent)).toEqual([
        {
          path: `/api/artifact-materialization-requests/${ids.request}/cancel`,
          body: null,
          key: expect.any(String),
          etag: `"artifact_request:${ids.request}:2"`,
        },
      ])
    );
  });
});
