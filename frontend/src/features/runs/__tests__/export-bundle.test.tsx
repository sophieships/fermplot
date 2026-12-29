import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply, refusal } from '@/__tests__/fetch-stub';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { signedIn, type TestUser } from '@/__tests__/test-auth';
import { toast } from '@/__tests__/toast-mock';
import { renderPage, serveRunPage } from '@/features/runs/__tests__/run-detail-page';
import { ExportBundleDialog } from '@/features/runs/components/export-bundle-dialog';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const EXPORT = '/api/runs/{run_id}/export';
const saved = vi.fn<(filename: string, href: string) => void>();

const zip = (content = 'PK') =>
  new Response(content, {
    headers: {
      'Content-Type': 'application/zip',
      'Content-Disposition': 'attachment; filename="run-a-1234abcd.zip"',
    },
  });

beforeEach(() => {
  saved.mockReset();
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    saved(this.download, this.href);
  });
});

async function openDialog(role: TestUser['role'] = 'admin') {
  const api = serveRunPage();
  api.on('get', EXPORT, zip());
  await renderPage('/runs/run-1', { auth: { role } });
  await userEvent.click(await screen.findByTestId('export-bundle-button'));
  // Scoped to the dialog: "Events" is also a tab on the page behind it.
  return { api, dialog: within(await screen.findByRole('dialog')) };
}

const download = () => userEvent.click(screen.getByRole('button', { name: 'Download' }));

describe('export bundle dialog', () => {
  it('requests every component as one value and saves under the name the server chose', async () => {
    const { api } = await openDialog();

    await download();

    await waitFor(() =>
      expect(saved).toHaveBeenCalledWith('run-a-1234abcd.zip', expect.stringMatching(/^blob:/))
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const { pathParams, query } = api.lastRequest('get', EXPORT);
    expect(pathParams).toEqual({ run_id: 'run-1' });
    expect([...query]).toEqual([
      ['include', 'metadata,timeseries,assays,events,phases,sources,audit'],
    ]);
  });

  it('drops the components the user unticked, keeping the server order', async () => {
    const { api, dialog } = await openDialog();

    await userEvent.click(dialog.getByLabelText('Time series'));
    await userEvent.click(dialog.getByLabelText('Original files'));
    await download();

    await waitFor(() =>
      expect(api.lastRequest('get', EXPORT).query.get('include')).toBe(
        'metadata,assays,events,phases,audit'
      )
    );
  });

  it('refuses to request an empty bundle, and says why', async () => {
    const { api, dialog } = await openDialog();

    for (const checkbox of dialog.getAllByRole('checkbox')) {
      await userEvent.click(checkbox);
    }

    expect(dialog.getByRole('button', { name: 'Download' })).toBeDisabled();
    expect(dialog.getByText('Select at least one component to export.')).toBeInTheDocument();
    expect(api.requestsTo('get', EXPORT)).toHaveLength(0);
  });

  it('withholds the audit trail from a non-admin and says so', async () => {
    const { api, dialog } = await openDialog('scientist');

    expect(dialog.getByLabelText('Time series')).toBeInTheDocument();
    expect(dialog.queryByLabelText('Audit trail')).not.toBeInTheDocument();
    expect(
      dialog.getByText('The audit trail travels only for a workspace admin.')
    ).toBeInTheDocument();

    await download();
    await waitFor(() =>
      expect(api.lastRequest('get', EXPORT).query.get('include')).toBe(
        'metadata,timeseries,assays,events,phases,sources'
      )
    );
  });

  it('keeps every component ticked when the role resolves after mount', async () => {
    const run = runDetailFixture();
    const { rerender } = render(<ExportBundleDialog run={run} workspaceRole={undefined} />, {
      wrapper: signedIn(),
    });
    await userEvent.click(screen.getByTestId('export-bundle-button'));
    expect(screen.queryByLabelText('Audit trail')).not.toBeInTheDocument();

    rerender(<ExportBundleDialog run={run} workspaceRole="admin" />);

    expect(await screen.findByLabelText('Audit trail')).toBeChecked();
  });

  it('starts from the default selection again when reopened', async () => {
    const { dialog } = await openDialog();
    await userEvent.click(dialog.getByLabelText('Time series'));
    await userEvent.click(dialog.getByRole('button', { name: 'Cancel' }));

    await userEvent.click(await screen.findByTestId('export-bundle-button'));

    expect(within(await screen.findByRole('dialog')).getByLabelText('Time series')).toBeChecked();
  });

  it.each([
    [
      'an empty archive',
      () => zip(''),
      'The export came back empty. Try again, or select fewer components.',
    ],
    [
      'a 403',
      () => refusal(403, { code: 'x' }),
      'Exporting this run needs access to its workspace.',
    ],
    [
      'a gateway failure',
      () => new Response('<html>gateway</html>', { status: 500 }),
      'The server could not build the bundle. Try again shortly.',
    ],
    [
      'a lost connection',
      () => Promise.reject(new TypeError('Failed to fetch')),
      'Could not reach the server. Check your connection and try again.',
    ],
  ])('explains %s and saves no file', async (_case, reply, shown) => {
    const { api } = await openDialog();
    api.on('get', EXPORT, reply);

    await download();

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(shown));
    expect(saved).not.toHaveBeenCalled();
  });

  it.each([
    ['Escape', () => userEvent.keyboard('{Escape}')],
    // The close button calls onOpenChange directly and bypasses the Radix handler props.
    ['the close button', () => userEvent.click(screen.getByRole('button', { name: 'Close' }))],
    ['Cancel', () => userEvent.click(screen.getByRole('button', { name: 'Cancel' }))],
  ])('cancels the download when dismissed with %s', async (_name, dismiss) => {
    const { api } = await openDialog();
    api.on('get', EXPORT, () => new Promise(() => {}));
    await download();
    await screen.findByRole('status');

    await dismiss();

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(api.lastRequest('get', EXPORT).signal?.aborted).toBe(true);
    expect(saved).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('says the bundle is building, and gives a large run two minutes', async () => {
    const { api } = await openDialog();
    const reply = deferredReply<never>();
    api.on('get', EXPORT, reply.promise);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      await userEvent
        .setup({ advanceTimers: vi.advanceTimersByTime })
        .click(screen.getByRole('button', { name: 'Download' }));
      expect(screen.getByRole('status')).toHaveTextContent('Building the bundle');
      expect(screen.getByRole('button', { name: 'Preparing…' })).toBeDisabled();

      await vi.advanceTimersByTimeAsync(110_000);
      expect(screen.getByRole('status')).toBeInTheDocument();
      expect(toast.error).not.toHaveBeenCalled();

      await vi.advanceTimersByTimeAsync(11_000);
      expect(toast.error).toHaveBeenCalledWith(
        'The bundle took too long to build. Try exporting fewer components.'
      );
    } finally {
      vi.useRealTimers();
    }
  });
});
