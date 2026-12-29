import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import type { RenderAppOptions } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import { toast } from '@/__tests__/toast-mock';
import { RUN, renderPage, serveRunPage } from '@/features/runs/__tests__/run-detail-page';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const runUrl = '/runs/run-1';
const archivedRun = runDetailFixture({ status: RunStatus.ARCHIVED });
const forbidden = refusal(403, { code: 'x' });
const UI_KEY = expect.stringMatching(/^ui-/);
const lostResponse = () => {
  throw new TypeError('Connection lost');
};

const experimentRunsKey = ['experiment', 'person:workspace', 'E1', 'runs', {}];
const otherWorkspaceRunsKey = ['experiment', 'principal:other', 'E1', 'runs', {}];

function clientWithCachedRunListing() {
  const client = createTestQueryClient();
  client.setQueryData(experimentRunsKey, { runs: [{ id: 'run-1', name: 'Run A' }], total: 1 });
  client.setQueryData(otherWorkspaceRunsKey, { runs: [], total: 0 });
  return client;
}

function openRun(
  role: TestUser['role'] = 'admin',
  options: Omit<RenderAppOptions, 'url' | 'auth'> = {}
) {
  return renderPage(runUrl, { ...options, auth: { role } });
}

/** Applies each update to the run the page reads back. */
function applyUpdates(api: ApiFetchStub, run: RunDetail = runDetailFixture()) {
  let current = run;
  return ({ body }: { body: unknown }) => {
    current = { ...current, ...(body as Partial<RunDetail>) };
    api.on('get', RUN, current);
    return commandReceipt('run.update', 'run', run.id);
  };
}

async function openActionsMenu() {
  await userEvent.click(await screen.findByTestId('run-actions-menu'));
}

async function openRenameForm() {
  await openActionsMenu();
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Rename run' }));
  return screen.findByLabelText('Name');
}

async function save() {
  await userEvent.click(screen.getByRole('radio', { name: 'Correction' }));
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
}

async function openArchiveForm() {
  await openActionsMenu();
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Archive run…' }));
}

async function archive() {
  await userEvent.click(screen.getByRole('button', { name: 'Archive run' }));
}

async function restore() {
  await screen.findByTestId('run-archived-banner');
  await userEvent.click(screen.getByRole('button', { name: 'Restore' }));
  await userEvent.click(await screen.findByRole('radio', { name: 'Correction' }));
  await userEvent.click(screen.getByRole('button', { name: 'Restore run' }));
}

describe('rename from run detail', () => {
  it('submits the trimmed body, shows the new title and marks cached listings stale', async () => {
    const api = serveRunPage();
    api.on('patch', RUN, applyUpdates(api));
    const { queryClient } = await openRun('admin', { queryClient: clientWithCachedRunListing() });

    const nameField = await openRenameForm();
    await userEvent.clear(nameField);
    await userEvent.type(nameField, '  Run A renamed  ');
    await save();

    await waitFor(() =>
      expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Run A renamed')
    );
    const { pathParams, body, headers } = api.lastRequest('patch', RUN);
    expect(pathParams).toEqual({ run_id: 'run-1' });
    expect(body).toEqual({
      name: 'Run A renamed',
      description: 'The first run',
      change_reason: 'correction',
    });
    expect(headers.get('Idempotency-Key')).toEqual(UI_KEY);
    expect(queryClient.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(otherWorkspaceRunsKey)?.isInvalidated).toBe(false);
  });

  it('sends a fresh key when a lost rename is repeated after a later receipt', async () => {
    const api = serveRunPage();
    const apply = applyUpdates(api);
    api.on(
      'patch',
      RUN,
      inTurn((request) => {
        apply(request);
        return lostResponse();
      }, apply)
    );
    await openRun();
    const submitName = async (name: string) => {
      const field = await screen.findByLabelText('Name');
      await userEvent.clear(field);
      await userEvent.type(field, name);
      await save();
    };

    await openRenameForm();
    await submitName('First name');
    await screen.findByText(/The result could not be confirmed/);
    await submitName('Second name');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Second name');

    await openRenameForm();
    await submitName('First name');
    await waitFor(() =>
      expect(screen.getByTestId('run-detail-title')).toHaveTextContent('First name')
    );

    const sent = api.requestsTo('patch', RUN);
    expect(sent.map(({ body }) => (body as RunDetail).name)).toEqual([
      'First name',
      'Second name',
      'First name',
    ]);
    expect(new Set(sent.map(({ headers }) => headers.get('Idempotency-Key'))).size).toBe(3);
  });

  it('clears a description with null rather than an empty string', async () => {
    const api = serveRunPage();
    api.on('patch', RUN, applyUpdates(api));
    await openRun();

    await openRenameForm();
    await userEvent.clear(screen.getByLabelText('Description'));
    await save();

    await waitFor(() =>
      expect(api.lastRequest('patch', RUN).body).toEqual({
        name: 'Run A',
        description: null,
        change_reason: 'correction',
      })
    );
  });

  it('refuses a missing change reason, then a blank name, without sending', async () => {
    const api = serveRunPage();
    await openRun();

    const nameField = await openRenameForm();
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Select a change reason.');

    await userEvent.clear(nameField);
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Name must not be blank.')).toBeInTheDocument();
    expect(api.requestsTo('patch', RUN)).toHaveLength(0);
  });

  it.each([
    [
      'an unconfirmed result',
      refusal(500, 'boom'),
      'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.',
    ],
    ['a 403', forbidden, 'Renaming a run needs the scientist role in this workspace.'],
  ])('explains %s in the open form', async (_case, reply, shown) => {
    const api = serveRunPage();
    api.on('patch', RUN, reply);
    await openRun();

    await openRenameForm();
    await save();

    expect(await screen.findByText(shown)).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});

describe('archive from run detail', () => {
  it('confirms first, then archives with the reason and leaves the run', async () => {
    const api = serveRunPage();
    api.on('delete', RUN, commandReceipt('run.archive', 'run', 'run-1'));
    const { router, queryClient } = await openRun('admin', {
      queryClient: clientWithCachedRunListing(),
    });

    await openArchiveForm();
    expect(screen.getByText('Archive run Run A?')).toBeInTheDocument();
    expect(
      screen.getByText(/It stays in Compare and exports until it is restored/)
    ).toBeInTheDocument();
    await archive();
    expect(await screen.findByRole('alert')).toHaveTextContent('Select a change reason.');
    expect(api.requestsTo('delete', RUN)).toHaveLength(0);

    await userEvent.click(screen.getByRole('radio', { name: 'Cleanup' }));
    await userEvent.type(
      await screen.findByLabelText('Note (optional)'),
      'Superseded by the _1004 re-run'
    );
    await archive();

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(2);
    const { pathParams, query, headers } = api.lastRequest('delete', RUN);
    expect(pathParams).toEqual({ run_id: 'run-1' });
    expect(Object.fromEntries(query)).toEqual({
      change_reason: 'cleanup',
      change_reason_note: 'Superseded by the _1004 re-run',
      reason: 'Superseded by the _1004 re-run',
    });
    expect(headers.get('Idempotency-Key')).toEqual(UI_KEY);
    expect(queryClient.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true);
  });

  it.each([
    ['response is lost', lostResponse, /The result could not be confirmed/],
    [
      'server returns 429',
      refusal(429, 'Archive rate limit reached.'),
      'Archive rate limit reached.',
    ],
  ])('reuses the archive key when the %s', async (_name, failure, message) => {
    const api = serveRunPage();
    api.on('delete', RUN, inTurn(failure, commandReceipt('run.archive', 'run', 'run-1')));
    const { router } = await openRun();

    await openArchiveForm();
    await userEvent.click(await screen.findByRole('radio', { name: 'Other' }));
    // Radix menu content prevents Tab and feeds every character to its own typeahead.
    const note = await screen.findByLabelText('Note (required)');
    await userEvent.type(note, 'Probe drift');
    expect(note).toHaveValue('Probe drift');
    await archive();
    await screen.findByText(message);
    await archive();

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    const sent = api.requestsTo('delete', RUN);
    expect(sent).toHaveLength(2);
    for (const { pathParams, query } of sent) {
      expect(pathParams).toEqual({ run_id: 'run-1' });
      expect(Object.fromEntries(query)).toEqual({
        change_reason: 'other',
        change_reason_note: 'Probe drift',
        reason: 'Probe drift',
      });
    }
    expect(sent[0].headers.get('Idempotency-Key')).toEqual(UI_KEY);
    expect(sent[1].headers.get('Idempotency-Key')).toBe(sent[0].headers.get('Idempotency-Key'));
  });

  it('stays on the run and leaves cached listings alone when the archive is refused', async () => {
    const api = serveRunPage();
    api.on('delete', RUN, forbidden);
    const { router, queryClient } = await openRun('admin', {
      queryClient: clientWithCachedRunListing(),
    });

    await openArchiveForm();
    await userEvent.click(await screen.findByRole('radio', { name: 'Cleanup' }));
    await archive();

    expect(
      await screen.findByText('Archiving a run needs the admin role in this workspace.')
    ).toBeInTheDocument();
    expect(router.state.location.href).toBe(runUrl);
    expect(queryClient.getQueryState(experimentRunsKey)?.isInvalidated).toBe(false);
  });
});

describe('restore banner', () => {
  it('keeps the banner and reports the reason when a restore fails', async () => {
    const api = serveRunPage(archivedRun);
    api.on('patch', RUN, forbidden);
    await openRun();

    await restore();

    expect(
      (await screen.findAllByText('Restoring a run needs the scientist role in this workspace.'))
        .length
    ).toBeGreaterThan(0);
    expect(screen.getByTestId('run-archived-banner')).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('disables restore for a viewer and says why', async () => {
    serveRunPage(archivedRun);
    await openRun('viewer');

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
    const run = { ...archivedRun, has_curated_generation: curated };
    const api = serveRunPage(run);
    api.on('patch', RUN, applyUpdates(api, run));
    const { queryClient } = await openRun('admin', { queryClient: clientWithCachedRunListing() });

    await restore();

    await waitFor(() =>
      expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument()
    );
    const { pathParams, body, headers } = api.lastRequest('patch', RUN);
    expect(pathParams).toEqual({ run_id: 'run-1' });
    expect(body).toEqual({ status, change_reason: 'correction' });
    expect(headers.get('Idempotency-Key')).toEqual(UI_KEY);
    expect(queryClient.getQueryState(experimentRunsKey)?.isInvalidated).toBe(true);
  });
});

describe('actions offered', () => {
  it('disables rename for a viewer and says why, and offers no archive at all', async () => {
    serveRunPage();
    await openRun('viewer');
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
    expect(screen.queryByTestId('run-archived-banner')).not.toBeInTheDocument();
  });

  it.each([
    ['a scientist', 'scientist', runDetailFixture()],
    ['an admin on an archived run', 'admin', archivedRun],
  ] as const)('offers %s rename but not archive', async (_case, role, run) => {
    serveRunPage(run);
    await openRun(role);
    await openActionsMenu();

    expect(await screen.findByRole('menuitem', { name: 'Rename run' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(screen.queryByRole('menuitem', { name: 'Archive run…' })).not.toBeInTheDocument();
  });
});
