import './artifact-detail-view-setup';

import { onlineManager } from '@tanstack/react-query';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import {
  artifactRead,
  ids,
  materializationRead,
  page,
  requestRead,
  versionRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { renderApp } from '@/__tests__/test-app';
import type { ArtifactReceipt } from '@/lib/api/endpoints/artifacts';
import type { ArtifactSpec } from '@/lib/validation/artifacts.schema';
import { ArtifactVersionDialog } from '../components/artifact-version-dialog';
import {
  ARTIFACT,
  ARTIFACTS,
  forArtifact,
  METRIC_ID,
  REFRESH,
  sent,
  VERSIONS,
} from './artifact-api-stub';
import { api, artifactReply, render, serveArtifact, serveJobs } from './artifact-detail-view-setup';

const savedVersions = () =>
  api
    .requestsTo('post', VERSIONS)
    .map((request) => ({ ...sent(request), spec: (request.body as { spec: ArtifactSpec }).spec }));

describe('committing against a reviewed revision', () => {
  const receipt: ArtifactReceipt = {
    receipt_id: ids.request,
    operation: 'artifacts.refresh',
    idempotency_key: 'k',
    status_code: 200,
    committed_at: '2026-09-02T00:00:00Z',
    result: { kind: 'artifact', id: ids.artifact, record_revision: '5' },
  };

  it('lets an editor replace an empty metric list without silently requesting all metrics', async () => {
    const version = versionRead();
    if (version.spec.kind !== 'timeseries:v1') throw new Error('Expected a chart');
    version.spec.query.metric_ids = [];
    serveArtifact({ head_version: version });
    api.on('post', VERSIONS, { ...receipt, operation: 'artifacts.version' });
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'New version' }));
    const save = screen.getByRole('button', { name: 'Save version' });
    await user.click(save);
    expect(await screen.findByText('Choose at least one metric for this chart.')).toBeVisible();
    expect(savedVersions()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Find metrics' }));
    await user.click(await screen.findByRole('option', { name: /^Titer/ }));
    await user.keyboard('{Escape}');
    expect(
      screen.queryByText('Choose at least one metric for this chart.')
    ).not.toBeInTheDocument();
    await user.click(save);
    await waitFor(() => expect(savedVersions()).toHaveLength(1));
    expect(savedVersions()[0].spec).toMatchObject({
      query: { metric_ids: [METRIC_ID], run_ids: [ids.run] },
    });
  });

  it('adopts the revision published by its queued data update', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    api.on('post', REFRESH, {
      ...receipt,
      status_code: 202,
      result: { kind: 'artifact_request', id: ids.request, record_revision: '1' },
    });
    const user = userEvent.setup();
    await render();
    const updateData = await screen.findByRole('button', { name: 'Update data' });

    serveJobs(requestRead());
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
    serveArtifact({
      artifact: artifactRead({ record_revision: 4, head_materialization_id: materialization.id }),
      head_materialization: materialization,
    });
    serveJobs(requestRead({ state: 'succeeded', materialization_id: materialization.id }));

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
    api.on('post', VERSIONS, (): ArtifactReceipt => {
      serveArtifact({ artifact: artifactRead({ record_revision: 4, version_count: 3 }) });
      serveJobs(running);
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

    serveArtifact({
      artifact: artifactRead({
        title: 'Revised titer',
        record_revision: 5,
        version_count: 3,
        head_version_id: nextVersion.id,
        head_materialization_id: materialization.id,
      }),
      head_version: nextVersion,
      head_materialization: materialization,
    });
    serveJobs({ ...running, state: 'succeeded', materialization_id: materialization.id });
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
    api.on('post', VERSIONS, (): ArtifactReceipt => {
      serveArtifact({
        artifact: artifactRead({
          title: 'Revised titer',
          record_revision: 4,
          version_count: 3,
          head_version_id: nextVersion.id,
          head_materialization_id: materialization.id,
        }),
        head_version: nextVersion,
        head_materialization: materialization,
      });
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
    serveArtifact({}, { artifact: artifactRead({ record_revision: 4, version_count: 3 }) });
    serveJobs(requestRead({ state: 'succeeded', materialization_id: ids.materialization }));
    api.on('post', REFRESH, receipt);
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
      expect(api.requestsTo('post', REFRESH).map(sent)).toEqual([
        {
          path: `/api/artifacts/${ids.artifact}/refresh`,
          body: null,
          key: expect.stringMatching(/^ui-/),
          etag: `"artifact:${ids.artifact}:4"`,
        },
      ])
    );
  });

  function narrative(revision: number, value: string) {
    return (
      <ArtifactVersionDialog
        artifactId={ids.artifact}
        kind="markdown:v1"
        liveEtag={`"artifact:${ids.artifact}:${revision}"`}
        spec={{
          kind: 'markdown:v1',
          schema_version: 1,
          title: 'Evidence',
          blocks: [{ type: 'paragraph', content: [{ type: 'text', value }] }],
        }}
        disabled={false}
      />
    );
  }

  async function submitNarrative() {
    api.on('get', ARTIFACTS, page([]));
    const user = userEvent.setup();
    const { rerender } = await renderApp(narrative(4, 'Alpha'));
    await user.click(screen.getByRole('button', { name: 'New version' }));
    const field = screen.getByLabelText('Paragraph');
    await user.clear(field);
    await user.type(field, 'Draft');
    await user.click(screen.getByRole('button', { name: 'Save version' }));
    return { user, rerender, field };
  }

  it('saves edits typed during a pending save against the revision it committed', async () => {
    const reply = deferredReply<ArtifactReceipt>();
    api.on('post', VERSIONS, inTurn(reply.promise, receipt));
    const { user, rerender, field } = await submitNarrative();
    await user.type(field, 'x');
    await act(async () => reply.resolve({ ...receipt, operation: 'artifacts.version' }));
    rerender(narrative(5, 'Draft'));

    expect(screen.getByLabelText('Paragraph')).toHaveValue('Draftx');
    await user.click(screen.getByRole('button', { name: 'Save version' }));
    await waitFor(() => expect(savedVersions()).toHaveLength(2));
    expect(savedVersions()[1]).toMatchObject({
      path: `/api/artifacts/${ids.artifact}/versions`,
      spec: { blocks: [{ type: 'paragraph', content: [{ type: 'text', value: 'Draftx' }] }] },
      key: expect.stringMatching(/^ui-/),
      etag: `"artifact:${ids.artifact}:5"`,
    });
  });

  it('keeps the original save and raw edits through a failed reconnect and review', async () => {
    api.on(
      'post',
      VERSIONS,
      inTurn(() => Promise.reject(new TypeError('Lost reply')), {
        ...receipt,
        operation: 'artifacts.version',
      })
    );
    const user = userEvent.setup();
    await render();
    await user.click(await screen.findByRole('button', { name: 'New version' }));
    const title = screen.getByRole('textbox', { name: 'Title' });
    await user.clear(title);
    await user.type(title, 'Draft');
    await user.click(screen.getByRole('button', { name: 'Save version' }));
    await screen.findByRole('button', { name: 'Retry original save' });
    await user.type(title, 'x  ');

    api.on(
      'get',
      ARTIFACT,
      forArtifact(
        refusal(503, 'Transient read'),
        artifactReply({ artifact: artifactRead({ record_revision: 6 }) })
      )
    );
    await act(async () => {
      onlineManager.setOnline(false);
      onlineManager.setOnline(true);
    });
    await screen.findByText('Transient read');
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Draftx  ');
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText(/changed while it was open/);
    await user.click(screen.getByRole('button', { name: 'New version' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New definition' }));
    expect(dialog.getByRole('textbox', { name: 'Title' })).toHaveValue('Draftx  ');
    await user.click(dialog.getByRole('button', { name: 'Retry original save' }));

    await waitFor(() => expect(savedVersions()).toHaveLength(2));
    const [original, retried] = savedVersions();
    expect(retried).toEqual(original);
    expect(dialog.getByRole('textbox', { name: 'Title' })).toHaveValue('Draftx  ');
    expect(dialog.getByRole('button', { name: 'Save version' })).toBeDisabled();
    await user.click(dialog.getByRole('button', { name: 'Review and continue' }));
    await user.click(dialog.getByRole('button', { name: 'Save version' }));
    await waitFor(() => expect(savedVersions()).toHaveLength(3));
    const reviewed = savedVersions()[2];
    expect(reviewed.spec.title).toBe('Draftx');
    expect(reviewed.etag).toBe(`"artifact:${ids.artifact}:6"`);
    expect(reviewed.key).not.toBe(original.key);
  });

  it('holds a new version at the definition the dialog opened on', async () => {
    api.on('post', VERSIONS, {
      ...receipt,
      operation: 'artifacts.add_version',
    });
    const user = userEvent.setup();
    const { rerender } = await renderApp(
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
    await waitFor(() => expect(savedVersions()).toHaveLength(1));
    expect(savedVersions()[0]).toMatchObject({
      path: `/api/artifacts/${ids.artifact}/versions`,
      spec: { kind: 'timeseries:v1' },
      key: expect.stringMatching(/^ui-/),
      etag: `"artifact:${ids.artifact}:4"`,
    });
  });
});
