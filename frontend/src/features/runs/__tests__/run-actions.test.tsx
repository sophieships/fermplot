import type { QueryClient } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { toast } from '@/__tests__/toast-mock';
import { renderPage } from '@/features/runs/__tests__/run-detail-page';
import type { RunDetail, RunReceipt, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';

const runId = 'run-a';
const runUrl = `/runs/${runId}`;

const state = vi.hoisted(() => ({
  get: vi.fn<typeof runsAPI.get>(),
  getEvents: vi.fn<typeof runsAPI.getEvents>(),
  update: vi.fn<typeof runsAPI.update>(),
  archive: vi.fn<typeof runsAPI.archive>(),
  listAnalysisRuns: vi.fn(),
  role: 'admin' as string | undefined,
}));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: state.get,
        getConditional: vi.fn<typeof runsAPI.getConditional>(async (id, _etag, config) => ({
          notModified: false,
          data: await state.get(id, config),
          etag: null,
        })),
        getEvents: state.getEvents,
        update: state.update,
        archive: state.archive,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: {
        list: state.listAnalysisRuns,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);

const signedInAs = () => ({ role: state.role });
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return runDetailFixture({ id: runId, ...overrides });
}

function receipt(operation: RunReceipt['operation']): RunReceipt {
  return {
    receipt_id: '11111111-1111-4111-8111-111111111111',
    operation,
    idempotency_key: 'ui-test',
    status_code: 200,
    committed_at: '2026-08-17T00:00:00Z',
    result: { kind: 'run', id: runId, data_revision: '0' },
  };
}

/** The server applies the body; the page reads the result back after the receipt. */
async function applyUpdate(_runId: string, body: Partial<RunDetail>): Promise<RunReceipt> {
  state.get.mockResolvedValue(run({ ...(await state.get(runId)), ...body }));
  return receipt('run.update');
}

const experimentRunsKey = ['experiment', 'person:workspace', 'E1', 'runs', {}];
const otherWorkspaceRunsKey = ['experiment', 'principal:other', 'E1', 'runs', {}];

function clientWithCachedRunListing(): QueryClient {
  const client = createTestQueryClient();
  client.setQueryData(experimentRunsKey, { runs: [{ id: runId, name: 'Run A' }], total: 1 });
  client.setQueryData(otherWorkspaceRunsKey, { runs: [], total: 0 });
  return client;
}

async function openActionsMenu(): Promise<ReturnType<typeof userEvent.setup>> {
  const user = userEvent.setup();
  await user.click(await screen.findByTestId('run-actions-menu'));
  return user;
}

async function openArchiveForm(
  reasonLabel: string | null = 'Cleanup',
  note = 'Superseded by the _1004 re-run'
): Promise<ReturnType<typeof userEvent.setup>> {
  const user = await openActionsMenu();
  await user.click(await screen.findByRole('menuitem', { name: 'Archive run…' }));
  if (reasonLabel) {
    await user.click(await screen.findByRole('radio', { name: reasonLabel }));
    if (note) {
      await user.type(
        await screen.findByLabelText(
          reasonLabel === 'Other' ? 'Note (required)' : 'Note (optional)'
        ),
        note
      );
    }
  }
  return user;
}

beforeEach(() => {
  state.role = 'admin';
  state.update.mockReset();
  state.archive.mockReset();
  state.get.mockResolvedValue(run());
  state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
  state.listAnalysisRuns.mockResolvedValue({ analysis_runs: [], total: 0, has_more: false });
});

describe('rename from run detail', () => {
  it('submits the trimmed body and shows the new title', async () => {
    state.update.mockImplementation(applyUpdate);
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    const nameField = await screen.findByLabelText('Name');
    await user.clear(nameField);
    await user.type(nameField, '  Run A renamed  ');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { name: 'Run A renamed', description: 'The first run', change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A renamed');
  });

  it('sends a fresh key when a lost rename is repeated after a later receipt', async () => {
    state.update
      .mockImplementationOnce(async (id, body) => {
        await applyUpdate(id, body);
        throw new TypeError('Connection lost');
      })
      .mockImplementation(applyUpdate);
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();
    const submitName = async (name: string) => {
      const field = await screen.findByLabelText('Name');
      await user.clear(field);
      await user.type(field, name);
      await user.click(screen.getByRole('radio', { name: 'Correction' }));
      await user.click(screen.getByRole('button', { name: 'Save' }));
    };

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await submitName('First name');
    await screen.findByText(/The result could not be confirmed/);
    await submitName('Second name');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Second name');

    await user.click(screen.getByTestId('run-actions-menu'));
    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await submitName('First name');
    await waitFor(() =>
      expect(screen.getByTestId('run-detail-title')).toHaveTextContent('First name')
    );

    expect(state.update.mock.calls.map(([, body]) => body.name)).toEqual([
      'First name',
      'Second name',
      'First name',
    ]);
    expect(new Set(state.update.mock.calls.map(([, , key]) => key)).size).toBe(3);
  });

  it('marks cached run listings in this workspace stale', async () => {
    state.update.mockImplementation(applyUpdate);
    const client = clientWithCachedRunListing();
    await renderPage(runUrl, { auth: signedInAs, queryClient: client });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(await screen.findByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true));
    expect(client.getQueryState(otherWorkspaceRunsKey)?.isInvalidated).toBe(false);
  });

  it('clears a description with null rather than an empty string', async () => {
    state.update.mockImplementation(applyUpdate);
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.clear(await screen.findByLabelText('Description'));
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { name: 'Run A', description: null, change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
  });

  it('refuses a blank name without calling the API', async () => {
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.clear(await screen.findByLabelText('Name'));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Name must not be blank.')).toBeInTheDocument();
    expect(state.update).not.toHaveBeenCalled();
  });

  it('requires a change reason before renaming', async () => {
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Select a change reason.');
    expect(state.update).not.toHaveBeenCalled();
  });

  it('does not blame permissions for a failure that is not a 403', async () => {
    state.update.mockRejectedValue(new APIError(500, 'Server Error', { detail: 'boom' }));
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(await screen.findByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText(
        'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.'
      )
    ).toBeInTheDocument();
    expect(
      screen.queryByText('Renaming a run needs the scientist role in this workspace.')
    ).not.toBeInTheDocument();
  });

  it('explains a 403 rather than reporting a generic failure', async () => {
    state.update.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(await screen.findByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText('Renaming a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
  });
});

describe('archive from run detail', () => {
  it('confirms first, then archives with the reason and leaves the run', async () => {
    state.archive.mockResolvedValue(receipt('run.archive'));
    const { router } = await renderPage(runUrl, { auth: signedInAs });
    const user = await openArchiveForm();

    expect(state.archive).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() =>
      expect(state.archive).toHaveBeenCalledWith(
        runId,
        expect.stringMatching(/^ui-/),
        { change_reason: 'cleanup', change_reason_note: 'Superseded by the _1004 re-run' },
        'Superseded by the _1004 re-run'
      )
    );
    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(2);
  });

  it('marks cached run listings stale after archiving', async () => {
    state.archive.mockResolvedValue(receipt('run.archive'));
    const client = clientWithCachedRunListing();
    const { router } = await renderPage(runUrl, { auth: signedInAs, queryClient: client });
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true);
  });

  it.each([
    ['response is lost', new TypeError('Connection lost'), /The result could not be confirmed/],
    [
      'server returns 429',
      new APIError(429, 'Too Many Requests', { detail: 'Archive rate limit reached.' }),
      'Archive rate limit reached.',
    ],
  ] as const)('reuses the archive key when the %s', async (_name, failure, message) => {
    state.archive.mockRejectedValueOnce(failure).mockResolvedValueOnce(receipt('run.archive'));
    const { router } = await renderPage(runUrl, { auth: signedInAs });
    const user = await openArchiveForm('Other', 'Probe drift');

    await user.click(screen.getByRole('button', { name: 'Archive run' }));
    await screen.findByText(message);
    expect(state.archive).toHaveBeenCalledWith(
      runId,
      expect.stringMatching(/^ui-/),
      { change_reason: 'other', change_reason_note: 'Probe drift' },
      'Probe drift'
    );
    const key = state.archive.mock.calls[0][1];

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(state.archive).toHaveBeenCalledTimes(2);
    expect(state.archive).toHaveBeenLastCalledWith(
      runId,
      key,
      { change_reason: 'other', change_reason_note: 'Probe drift' },
      'Probe drift'
    );
  });

  it('leaves cached run listings alone when the archive fails', async () => {
    state.archive.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    const client = clientWithCachedRunListing();
    await renderPage(runUrl, { auth: signedInAs, queryClient: client });
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await screen.findByText('Archiving a run needs the admin role in this workspace.');
    expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(false);
  });

  it('is not offered for a run that is already archived', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    await renderPage(runUrl, { auth: signedInAs });
    await screen.findByTestId('run-archived-banner');
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
  });

  it('refuses to archive without a reason', async () => {
    await renderPage(runUrl, { auth: signedInAs });
    const user = await openArchiveForm(null, '');

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Select a change reason.');
    expect(state.archive).not.toHaveBeenCalled();
  });

  it.each([
    ['names the run it is about to archive', 'Archive run Run A?'],
    ['says the run stays reachable', /It stays in Compare and exports until it is restored/],
  ])('%s', async (_name, shown) => {
    await renderPage(runUrl, { auth: signedInAs });
    await openArchiveForm(null, '');

    expect(screen.getByText(shown)).toBeInTheDocument();
  });

  it('keeps the form usable inside the menu', async () => {
    // Radix menu content prevents Tab and feeds every character to its own typeahead.
    await renderPage(runUrl, { auth: signedInAs });
    await openArchiveForm('Other', 'Probe drift');

    expect(await screen.findByLabelText('Note (required)')).toHaveValue('Probe drift');
  });

  it('stays on the run when the archive fails', async () => {
    state.archive.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    const { router } = await renderPage(runUrl, { auth: signedInAs });
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    expect(
      await screen.findByText('Archiving a run needs the admin role in this workspace.')
    ).toBeInTheDocument();
    expect(router.state.location.href).toBe(runUrl);
  });
});

describe('restore banner', () => {
  it('is absent for a live run', async () => {
    await renderPage(runUrl, { auth: signedInAs });

    await screen.findByTestId('run-detail-title');
    expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument();
  });

  it('keeps the banner and reports the reason when a restore fails', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    state.update.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    await renderPage(runUrl, { auth: signedInAs });
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore' }));
    await user.click(await screen.findByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Restore run' }));

    expect(
      (await screen.findAllByText('Restoring a run needs the scientist role in this workspace.'))
        .length
    ).toBeGreaterThan(0);
    expect(screen.getByTestId('run-archived-banner')).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('disables restore for a viewer and says why', async () => {
    state.role = 'viewer';
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    await renderPage(runUrl, { auth: signedInAs });

    await screen.findByTestId('run-archived-banner');
    expect(screen.getByRole('button', { name: 'Restore' })).toBeDisabled();
    expect(
      screen.getByText('Restoring a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
  });

  it.each([
    [true, 'completed'],
    [false, 'draft'],
  ])('restores an archived run with curated data %s to %s', async (curated, status) => {
    state.get.mockResolvedValue(
      run({ status: RunStatus.ARCHIVED, has_curated_generation: curated })
    );
    state.update.mockImplementation(applyUpdate);
    await renderPage(runUrl, { auth: signedInAs });
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore' }));
    await user.click(await screen.findByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Restore run' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { status, change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
    await waitFor(() =>
      expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument()
    );
  });

  it('marks cached run listings stale after restoring', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    state.update.mockImplementation(applyUpdate);
    const client = clientWithCachedRunListing();
    await renderPage(runUrl, { auth: signedInAs, queryClient: client });
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore' }));
    await user.click(await screen.findByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Restore run' }));

    await waitFor(() => expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true));
  });
});

describe('role gating', () => {
  it('disables rename for a viewer and says why, and offers no archive at all', async () => {
    state.role = 'viewer';
    await renderPage(runUrl, { auth: signedInAs });
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(
      screen.getByText('Renaming a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
    expect(
      screen.queryByText('Archiving a run needs the admin role in this workspace.')
    ).not.toBeInTheDocument();
  });

  it('leaves rename open to a scientist and archive out of the menu', async () => {
    state.role = 'scientist';
    await renderPage(runUrl, { auth: signedInAs });
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
  });
});
