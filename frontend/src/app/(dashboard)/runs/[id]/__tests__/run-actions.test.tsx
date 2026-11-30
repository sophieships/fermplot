import type { QueryClient } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { openRun, renderPage } from '@/__tests__/run-detail-page';
import { toast } from '@/__tests__/toast-mock';
import type { RunDetail, RunReceipt } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
import { RunStatus } from '@/lib/run-status';

const runId = 'run-a';

const state = vi.hoisted(() => ({
  get: vi.fn(),
  getEvents: vi.fn(),
  update: vi.fn(),
  archive: vi.fn(),
  listAnalysisRuns: vi.fn(),
  role: 'admin' as string | undefined,
}));

vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: state.get,
        getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
          notModified: false as const,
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
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: state.role } },
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    server_release: null,
    timezone: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    duration_hours: null,
    organism: null,
    strain: null,
    experiment_id: null,
    id: runId,
    name: 'Run A',
    description: 'The first run',
    status: RunStatus.COMPLETED,
    has_curated_generation: true,
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    metadata: {},
    ...overrides,
  };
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

const experimentRunsKey = ['experiment', 'principal:workspace', 'E1', 'runs', {}];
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
  reason = 'Superseded by the _1004 re-run'
): Promise<ReturnType<typeof userEvent.setup>> {
  const user = await openActionsMenu();
  await user.click(await screen.findByRole('menuitem', { name: 'Archive run…' }));
  if (reason) await user.type(await screen.findByLabelText('Reason'), reason);
  return user;
}

beforeEach(() => {
  state.role = 'admin';
  openRun(runId);
  state.update.mockReset();
  state.archive.mockReset();
  state.get.mockResolvedValue(run());
  state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
  state.listAnalysisRuns.mockResolvedValue({ analysis_runs: [], total: 0, has_more: false });
});

describe('rename from run detail', () => {
  it('submits the trimmed body and shows the new title', async () => {
    state.update.mockImplementation(applyUpdate);
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    const nameField = await screen.findByLabelText('Name');
    await user.clear(nameField);
    await user.type(nameField, '  Run A renamed  ');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { name: 'Run A renamed', description: 'The first run' },
        expect.stringMatching(/^ui-/)
      )
    );
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A renamed');
  });

  it('marks cached run listings in this workspace stale', async () => {
    state.update.mockImplementation(applyUpdate);
    const client = clientWithCachedRunListing();
    renderPage(client);
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true));
    expect(client.getQueryState(otherWorkspaceRunsKey)?.isInvalidated).toBe(false);
  });

  it('clears a description with null rather than an empty string', async () => {
    state.update.mockImplementation(applyUpdate);
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.clear(await screen.findByLabelText('Description'));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { name: 'Run A', description: null },
        expect.stringMatching(/^ui-/)
      )
    );
  });

  it('refuses a blank name without calling the API', async () => {
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.clear(await screen.findByLabelText('Name'));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Name must not be blank.')).toBeInTheDocument();
    expect(state.update).not.toHaveBeenCalled();
  });

  it('does not blame permissions for a failure that is not a 403', async () => {
    state.update.mockRejectedValue(new APIError(500, 'Server Error', { detail: 'boom' }));
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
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
    renderPage();
    const user = await openActionsMenu();

    await user.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText('Renaming a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
  });
});

describe('archive from run detail', () => {
  it('confirms first, then archives with the reason and leaves the run', async () => {
    state.archive.mockResolvedValue(receipt('run.archive'));
    renderPage();
    const user = await openArchiveForm();

    expect(state.archive).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() =>
      expect(state.archive).toHaveBeenCalledWith(
        runId,
        expect.stringMatching(/^ui-/),
        'Superseded by the _1004 re-run'
      )
    );
    expect(navigation.push).toHaveBeenCalledWith('/runs');
  });

  it('marks cached run listings stale after archiving', async () => {
    state.archive.mockResolvedValue(receipt('run.archive'));
    const client = clientWithCachedRunListing();
    renderPage(client);
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/runs'));
    expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true);
  });

  it('leaves cached run listings alone when the archive fails', async () => {
    state.archive.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    const client = clientWithCachedRunListing();
    renderPage(client);
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    await screen.findByText('Archiving a run needs the admin role in this workspace.');
    expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(false);
  });

  it('is not offered for a run that is already archived', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    renderPage();
    await screen.findByTestId('run-archived-banner');
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
  });

  it('refuses to archive without a reason', async () => {
    renderPage();
    const user = await openArchiveForm('');

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    expect(await screen.findByText('A reason is required.')).toBeInTheDocument();
    expect(state.archive).not.toHaveBeenCalled();
  });

  it.each([
    ['names the run it is about to archive', 'Archive run Run A?'],
    ['says the run stays reachable', /It stays in Compare and exports until it is restored/],
  ])('%s', async (_name, shown) => {
    renderPage();
    await openArchiveForm('');

    expect(screen.getByText(shown)).toBeInTheDocument();
  });

  it('keeps the form usable inside the menu', async () => {
    // Radix menu content prevents Tab and feeds every character to its own typeahead.
    renderPage();
    await openArchiveForm('Probe drift');

    expect(await screen.findByLabelText('Reason')).toHaveValue('Probe drift');
  });

  it('stays on the run when the archive fails', async () => {
    state.archive.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    renderPage();
    const user = await openArchiveForm();

    await user.click(screen.getByRole('button', { name: 'Archive run' }));

    expect(
      await screen.findByText('Archiving a run needs the admin role in this workspace.')
    ).toBeInTheDocument();
    expect(navigation.push).not.toHaveBeenCalledWith('/runs');
  });
});

describe('restore banner', () => {
  it('is absent for a live run', async () => {
    renderPage();

    await screen.findByTestId('run-detail-title');
    expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument();
  });

  it('keeps the banner and reports the reason when a restore fails', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    state.update.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    renderPage();
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore' }));

    expect(
      await screen.findByText('Restoring a run needs the scientist role in this workspace.')
    ).toBeInTheDocument();
    expect(screen.getByTestId('run-archived-banner')).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('disables restore for a viewer and says why', async () => {
    state.role = 'viewer';
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    renderPage();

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
    renderPage();
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(runId, { status }, expect.stringMatching(/^ui-/))
    );
    await waitFor(() =>
      expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument()
    );
  });

  it('marks cached run listings stale after restoring', async () => {
    state.get.mockResolvedValue(run({ status: RunStatus.ARCHIVED }));
    state.update.mockImplementation(applyUpdate);
    const client = clientWithCachedRunListing();
    renderPage(client);
    const user = userEvent.setup();

    await screen.findByTestId('run-archived-banner');
    await user.click(screen.getByRole('button', { name: 'Restore' }));

    await waitFor(() => expect(client.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true));
  });
});

describe('role gating', () => {
  it('disables rename for a viewer and says why, and offers no archive at all', async () => {
    state.role = 'viewer';
    renderPage();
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
    renderPage();
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
  });
});
