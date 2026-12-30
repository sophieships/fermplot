import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { assert, beforeEach, describe, expect, it, vi } from 'vitest';
import { openModalId, renderInChrome } from '@/__tests__/app-chrome';
import { captureDownloads } from '@/__tests__/downloads';
import { type ApiFetchStub, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { toast } from '@/__tests__/toast-mock';
import { SettingsModal } from '../settings-modal';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const workspaceId = 'ffffffff-1111-4222-8333-444444444444';
const EXPORT = '/api/workspace-export';

let api: ApiFetchStub;

function answerCapabilities({ agentAccess }: { agentAccess: boolean }) {
  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({
      workspaceId,
      capabilities: { agent_access: { enabled: agentAccess, operations: [] } },
    })
  );
}

async function renderSettings(role = 'scientist') {
  const view = await renderInChrome(<SettingsModal />, {
    auth: { role, workspaceId },
    open: 'settings',
  });
  await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
  return view;
}

function archive(bytes: string[], filename: string) {
  return new Response(new Blob(bytes, { type: 'application/zip' }), {
    headers: { 'Content-Disposition': `attachment; filename="${filename}"` },
  });
}

const exportButton = () => screen.getByRole('button', { name: 'Export workspace ZIP' });

describe('SettingsModal', () => {
  beforeEach(() => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    api = stubApiFetch();
    answerCapabilities({ agentAccess: true });
    return () => vi.restoreAllMocks();
  });

  it('links to agent credentials only for a scientist or admin with the capability on', async () => {
    const { unmount } = await renderSettings('scientist');
    expect(screen.getByRole('link', { name: 'Agent credentials' })).toHaveAttribute(
      'href',
      '/settings/agent-credentials'
    );
    unmount();

    const technician = await renderSettings('technician');
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
    technician.unmount();

    answerCapabilities({ agentAccess: false });
    await renderSettings('admin');
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
  });

  it('links to the workspace audit log and workspace export only for workspace admins', async () => {
    answerCapabilities({ agentAccess: false });
    const admin = await renderSettings('admin');
    expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/settings/audit-log'
    );
    expect(exportButton()).toBeInTheDocument();
    admin.unmount();

    answerCapabilities({ agentAccess: true });
    for (const role of ['scientist', 'technician', 'viewer']) {
      const rendered = await renderSettings(role);
      expect(screen.queryByRole('link', { name: 'Audit log' })).not.toBeInTheDocument();
      expect(
        screen.queryByRole('button', { name: 'Export workspace ZIP' })
      ).not.toBeInTheDocument();
      rendered.unmount();
    }
  });

  it('downloads the workspace ZIP archive with one click', async () => {
    const downloads = captureDownloads();
    api.on('get', EXPORT, archive(['PK'], 'sandbox-12345678-workspace.zip'));
    await renderSettings('admin');

    await userEvent.click(exportButton());

    await waitFor(() => expect(downloads).toHaveLength(1));
    const [{ filename, source }] = downloads;
    expect(filename).toBe('sandbox-12345678-workspace.zip');
    assert(source instanceof Blob);
    expect(await source.text()).toBe('PK');
    expect(api.requestsTo('get', EXPORT)).toHaveLength(1);
  });

  it('disables the button while exporting and aborts if the modal closes', async () => {
    const downloads = captureDownloads();
    api.on('get', EXPORT, new Promise<Response>(() => {}));
    const user = userEvent.setup();
    await renderSettings('admin');

    await user.click(exportButton());
    expect(screen.getByRole('button', { name: 'Exporting…' })).toBeDisabled();
    const { signal } = api.lastRequest('get', EXPORT);
    expect(signal?.aborted).toBe(false);

    await user.keyboard('{Escape}');
    expect(signal?.aborted).toBe(true);
    expect(openModalId()).toBe('none');
    expect(downloads).toEqual([]);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it.each([
    [
      'an archive over the size limit',
      () =>
        refusal(413, {
          code: 'workspace_export_too_large',
          message:
            'Workspace export exceeded the 256 MiB uncompressed size limit. Export individual runs or use pg_dump for larger workspaces.',
        }),
      'Workspace export exceeded the 256 MiB uncompressed size limit. Export individual runs or use pg_dump for larger workspaces.',
    ],
    [
      'an exhausted preparation budget',
      () =>
        refusal(503, {
          code: 'scientific_read_unavailable',
          message:
            'Workspace export exceeded the 30 s preparation budget or the read snapshot was unavailable. Retry shortly, export individual runs, or use pg_dump.',
        }),
      'Workspace export exceeded the 30 s preparation budget or the read snapshot was unavailable. Retry shortly, export individual runs, or use pg_dump.',
    ],
    [
      'a refused role',
      () => refusal(403, { code: 'workspace_permission_denied' }),
      'Only a workspace admin can export a workspace archive.',
    ],
    [
      'an unreachable server',
      () => Promise.reject(new TypeError('Failed to fetch')),
      'Could not reach the server. Check your connection and try again.',
    ],
  ])('reports %s without saving a file', async (_case, reply, expected) => {
    const downloads = captureDownloads();
    api.on('get', EXPORT, reply);
    await renderSettings('admin');

    await userEvent.click(exportButton());

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expected));
    expect(downloads).toEqual([]);
  });

  it('reports an export that outlasts its two-minute timeout without saving a file', async () => {
    const downloads = captureDownloads();
    api.on('get', EXPORT, new Promise<Response>(() => {}));
    await renderSettings('admin');
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(exportButton());
      await vi.advanceTimersByTimeAsync(119_000);
      expect(toast.error).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1_000);
      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith(
          'The workspace export timed out. Export individual runs or use pg_dump.'
        )
      );
    } finally {
      vi.useRealTimers();
    }
    expect(downloads).toEqual([]);
  });

  it('refuses to save a zero-byte workspace archive', async () => {
    const downloads = captureDownloads();
    api.on('get', EXPORT, archive([], 'empty.zip'));
    await renderSettings('admin');

    await userEvent.click(exportButton());

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'The workspace export came back empty. Try again shortly.'
      )
    );
    expect(downloads).toEqual([]);
  });

  it('opens from the shared modal registry rather than a trigger of its own', async () => {
    const { unmount } = await renderInChrome(<SettingsModal />, { auth: { workspaceId } });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    unmount();

    await renderSettings();
    expect(screen.getByRole('dialog', { name: 'Settings' })).toBeInTheDocument();
  });

  it('describes itself, so Radix has an aria-describedby to point at', async () => {
    await renderSettings();

    expect(screen.getByRole('dialog')).toHaveAccessibleDescription('Preferences for this browser.');
  });

  it('offers the theme control and nothing that is only a promise', async () => {
    await renderSettings();

    expect(screen.getByRole('radio', { name: 'System theme' })).toBeInTheDocument();
    expect(screen.queryByText(/Other Settings/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/will be available here in the future/i)).not.toBeInTheDocument();
  });
});
