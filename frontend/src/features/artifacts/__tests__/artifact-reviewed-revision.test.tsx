import './artifact-detail-view-setup';

import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import {
  artifactRead,
  ids,
  materializationRead,
  requestRead,
  versionedDetail,
  versionRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { renderWithProviders } from '@/__tests__/test-utils';
import { ArtifactVersionDialog } from '../components/artifact-version-dialog';
import { artifacts, read, render } from './artifact-detail-view-setup';

describe('committing against a reviewed revision', () => {
  const receipt = {
    receipt_id: ids.request,
    operation: 'artifacts.refresh',
    idempotency_key: 'k',
    status_code: 200,
    committed_at: '2026-09-02T00:00:00Z',
    result: { kind: 'artifact' as const, id: ids.artifact, record_revision: '5' },
  };

  it('adopts the revision published by its queued data update', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    artifacts.refresh.mockResolvedValue({
      ...receipt,
      status_code: 202,
      result: { kind: 'artifact_request', id: ids.request, record_revision: '1' },
    });
    const user = userEvent.setup();
    await render();
    const updateData = await screen.findByRole('button', { name: 'Update data' });

    const requests = artifacts.requests;
    requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead()],
      next_cursor: null,
    });
    await user.click(updateData);
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    await screen.findByText('Running');
    await user.click(screen.getByRole('tab', { name: 'Results' }));

    const materialization = materializationRead({
      id: ids.manifest,
      warnings: [{ code: 'test_capture', message: 'Evidence was recaptured.' }],
    });
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ record_revision: 4, head_materialization_id: materialization.id }),
        head_materialization: materialization,
      })
    );
    requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'succeeded', materialization_id: materialization.id })],
      next_cursor: null,
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });

    expect(
      await screen.findByText('Evidence was recaptured.', { exact: false })
    ).toBeInTheDocument();
    expect(screen.queryByText(/changed while it was open/)).not.toBeInTheDocument();
    expect(updateData).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeEnabled();
  });

  it('stops a command against a revision that moved while the page was open', async () => {
    read.mockResolvedValueOnce(versionedDetail());
    read.mockResolvedValue(
      versionedDetail({ artifact: artifactRead({ record_revision: 4, version_count: 3 }) })
    );
    artifacts.requests.mockResolvedValue({
      schema_version: 1,
      items: [requestRead({ state: 'succeeded', materialization_id: ids.materialization })],
      next_cursor: null,
    });
    artifacts.refresh.mockResolvedValue(receipt);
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
      expect(artifacts.refresh).toHaveBeenCalledWith(
        ids.artifact,
        expect.stringMatching(/^ui-/),
        `"artifact:${ids.artifact}:4"`
      )
    );
  });

  it('holds a new version at the definition the dialog opened on', async () => {
    artifacts.addVersion.mockResolvedValue({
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
      expect(artifacts.addVersion).toHaveBeenCalledWith(
        ids.artifact,
        expect.objectContaining({ kind: 'timeseries:v1' }),
        expect.stringMatching(/^ui-/),
        `"artifact:${ids.artifact}:4"`
      )
    );
  });
});
