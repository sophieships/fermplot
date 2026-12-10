import './artifact-detail-view-setup';

import { act, screen, waitFor, within } from '@testing-library/react';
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
    expect(updateData).toBeDisabled();
    expect(screen.getByRole('button', { name: 'New version' })).toBeDisabled();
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
    expect(screen.getByRole('button', { name: 'New version' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Archive' })).toBeEnabled();
  });

  it.each(['in place', 'after return'])('adopts its queued version %s', async (visit) => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    const nextVersion = versionRead({
      id: '77777777-7777-4777-8777-777777777777',
      title: 'Revised titer',
      version_number: 3,
    });
    const materialization = materializationRead({
      id: '88888888-8888-4888-8888-888888888888',
      version_id: nextVersion.id,
    });
    const running = requestRead({ target_version_id: nextVersion.id });
    artifacts.addVersion.mockImplementationOnce(async () => {
      read.mockResolvedValue(
        versionedDetail({ artifact: artifactRead({ record_revision: 4, version_count: 3 }) })
      );
      artifacts.requests.mockResolvedValue({
        schema_version: 1,
        items: [running],
        next_cursor: null,
      });
      return {
        ...receipt,
        operation: 'artifacts.version',
        status_code: 202,
        result: { kind: 'artifact_request', id: ids.request, record_revision: '1' },
      };
    });
    const user = userEvent.setup();
    const view = await render();
    await user.click(await screen.findByRole('button', { name: 'New version' }));
    const dialog = screen.getByRole('dialog', { name: 'New definition' });
    const title = within(dialog).getByRole('textbox', { name: 'Title' });
    await user.clear(title);
    await user.type(title, 'Revised titer');
    await user.click(within(dialog).getByRole('button', { name: 'Save version' }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
    await screen.findByText('Running');
    if (visit === 'after return') {
      view.unmount();
      await render();
      await user.click(await screen.findByRole('tab', { name: 'Jobs' }));
      await screen.findByText('Running');
    }
    expect(screen.queryByText(/changed while it was open/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update data' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'New version' })).toBeDisabled();
    expect(screen.getByText('Waiting for the queued preparation.')).toBeInTheDocument();

    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          title: 'Revised titer',
          record_revision: 5,
          version_count: 3,
          head_version_id: nextVersion.id,
          head_materialization_id: materialization.id,
        }),
        head_version: nextVersion,
        head_materialization: materialization,
      })
    );
    artifacts.requests.mockResolvedValue({
      schema_version: 1,
      items: [{ ...running, state: 'succeeded', materialization_id: materialization.id }],
      next_cursor: null,
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });

    expect(await screen.findByRole('heading', { name: 'Revised titer' })).toBeInTheDocument();
    expect(screen.queryByText(/changed while it was open/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update data' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'New version' })).toBeEnabled();
    expect(screen.queryByText('Waiting for the queued preparation.')).not.toBeInTheDocument();
  });

  it('adopts the revision published by its inline new version', async () => {
    const nextVersion = versionRead({
      id: '77777777-7777-4777-8777-777777777777',
      title: 'Revised titer',
      version_number: 3,
    });
    const materialization = materializationRead({
      id: '88888888-8888-4888-8888-888888888888',
      version_id: nextVersion.id,
    });
    artifacts.addVersion.mockImplementationOnce(async () => {
      read.mockResolvedValue(
        versionedDetail({
          artifact: artifactRead({
            title: 'Revised titer',
            record_revision: 4,
            version_count: 3,
            head_version_id: nextVersion.id,
            head_materialization_id: materialization.id,
          }),
          head_version: nextVersion,
          head_materialization: materialization,
        })
      );
      return {
        ...receipt,
        operation: 'artifacts.version',
        result: { kind: 'artifact', id: ids.artifact, record_revision: '4' },
      };
    });
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'New version' }));
    const dialog = screen.getByRole('dialog', { name: 'New definition' });
    const title = within(dialog).getByRole('textbox', { name: 'Title' });
    await user.clear(title);
    await user.type(title, 'Revised titer');
    await user.click(within(dialog).getByRole('button', { name: 'Save version' }));
    await waitFor(() => expect(dialog).not.toBeInTheDocument());

    expect(await screen.findByRole('heading', { name: 'Revised titer' })).toBeInTheDocument();
    expect(screen.queryByText(/changed while it was open/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update data' })).toBeEnabled();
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
