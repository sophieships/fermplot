import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { shortcutMocks } from '@/__tests__/keyboard-shortcuts-mock';
import { renderAt } from '@/__tests__/memory-router';
import { toast } from '@/__tests__/toast-mock';
import type { workspaceExportAPI } from '@/lib/api/endpoints/workspace-export';
import { APIError, NetworkError, TimeoutError } from '@/lib/api/errors';
import { SettingsModal } from '../settings-modal';

const access = vi.hoisted(() => ({
  role: 'scientist',
  agentAccess: true,
  downloadWorkspace: vi.fn<typeof workspaceExportAPI.download>(),
  downloadFile: vi.fn(),
}));

const signedInAs = () => ({ role: access.role });
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    enabled: (capability: string) => capability === 'agent_access' && access.agentAccess,
  }),
}));

vi.mock(
  '@/components/keyboard-shortcuts-provider',
  () => import('@/__tests__/keyboard-shortcuts-mock')
);

vi.mock('@/components/theme-provider', () => ({
  useTheme: () => ({ theme: 'system', resolvedTheme: 'light', setTheme: vi.fn() }),
}));

vi.mock(
  '@/lib/api/endpoints/workspace-export',
  () =>
    ({
      workspaceExportAPI: {
        download: access.downloadWorkspace,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/workspace-export')>
);
vi.mock('@/lib/download', () => ({ downloadFile: access.downloadFile }));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

describe('SettingsModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'settings');
    access.role = 'scientist';
    access.agentAccess = true;
    access.downloadWorkspace.mockResolvedValue({
      blob: new Blob(['PK'], { type: 'application/zip' }),
      filename: 'sandbox-12345678-workspace.zip',
    });
  });

  it('links to agent credentials only for a scientist or admin with the capability on', async () => {
    const { unmount } = await renderAt('/', <SettingsModal />, { auth: signedInAs });
    expect(screen.getByRole('link', { name: 'Agent credentials' })).toHaveAttribute(
      'href',
      '/settings/agent-credentials'
    );
    unmount();

    access.role = 'technician';
    const technician = await renderAt('/', <SettingsModal />, { auth: signedInAs });
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
    technician.unmount();

    access.role = 'admin';
    access.agentAccess = false;
    await renderAt('/', <SettingsModal />, { auth: signedInAs });
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
  });

  it('links to the workspace audit log and workspace export only for workspace admins', async () => {
    access.role = 'admin';
    access.agentAccess = false;
    const admin = await renderAt('/', <SettingsModal />, { auth: signedInAs });
    expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/settings/audit-log'
    );
    expect(screen.getByRole('button', { name: 'Export workspace ZIP' })).toBeInTheDocument();
    admin.unmount();

    for (const role of ['scientist', 'technician', 'viewer']) {
      access.role = role;
      access.agentAccess = true;
      const rendered = await renderAt('/', <SettingsModal />, { auth: signedInAs });
      expect(screen.queryByRole('link', { name: 'Audit log' })).not.toBeInTheDocument();
      expect(
        screen.queryByRole('button', { name: 'Export workspace ZIP' })
      ).not.toBeInTheDocument();
      rendered.unmount();
    }
  });

  it('downloads the workspace ZIP archive with one click', async () => {
    access.role = 'admin';
    const user = userEvent.setup();
    await renderAt('/', <SettingsModal />, { auth: signedInAs });

    await user.click(screen.getByRole('button', { name: 'Export workspace ZIP' }));

    await waitFor(() =>
      expect(access.downloadWorkspace).toHaveBeenCalledWith({
        signal: expect.any(AbortSignal),
      })
    );
    await waitFor(() =>
      expect(access.downloadFile).toHaveBeenCalledWith(
        expect.any(Blob),
        'sandbox-12345678-workspace.zip'
      )
    );
  });

  it('disables the button while exporting and aborts if the modal closes', async () => {
    access.role = 'admin';
    let signal: AbortSignal | null | undefined;
    access.downloadWorkspace.mockImplementation((config) => {
      signal = config?.signal;
      return new Promise(() => {});
    });
    const user = userEvent.setup();
    await renderAt('/', <SettingsModal />, { auth: signedInAs });

    await user.click(screen.getByRole('button', { name: 'Export workspace ZIP' }));
    expect(screen.getByRole('button', { name: 'Exporting…' })).toBeDisabled();

    await user.keyboard('{Escape}');
    expect(signal?.aborted).toBe(true);
    expect(access.downloadFile).not.toHaveBeenCalled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it.each([
    [
      new APIError(413, 'Payload Too Large', {
        detail: {
          code: 'workspace_export_too_large',
          message:
            'Workspace export exceeded the 256 MiB uncompressed size limit. Export individual runs or use pg_dump for larger workspaces.',
        },
      }),
      'Workspace export exceeded the 256 MiB uncompressed size limit. Export individual runs or use pg_dump for larger workspaces.',
    ],
    [
      new APIError(503, 'Service Unavailable', {
        detail: {
          code: 'scientific_read_unavailable',
          message:
            'Workspace export exceeded the 30 s preparation budget or the read snapshot was unavailable. Retry shortly, export individual runs, or use pg_dump.',
        },
      }),
      'Workspace export exceeded the 30 s preparation budget or the read snapshot was unavailable. Retry shortly, export individual runs, or use pg_dump.',
    ],
    [
      new APIError(403, 'Forbidden', { detail: { code: 'workspace_permission_denied' } }),
      'Only a workspace admin can export a workspace archive.',
    ],
    [
      new TimeoutError('Request timed out after 120000ms', 120_000),
      'The workspace export timed out. Export individual runs or use pg_dump.',
    ],
    [
      new NetworkError('Network request failed'),
      'Could not reach the server. Check your connection and try again.',
    ],
  ])('surfaces refusal and transport errors without saving a file: %s', async (error, expected) => {
    access.role = 'admin';
    access.downloadWorkspace.mockRejectedValue(error);
    const user = userEvent.setup();
    await renderAt('/', <SettingsModal />, { auth: signedInAs });

    await user.click(screen.getByRole('button', { name: 'Export workspace ZIP' }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expected));
    expect(access.downloadFile).not.toHaveBeenCalled();
  });

  it('refuses to save a zero-byte workspace archive', async () => {
    access.role = 'admin';
    access.downloadWorkspace.mockResolvedValue({
      blob: new Blob([]),
      filename: 'empty.zip',
    });
    const user = userEvent.setup();
    await renderAt('/', <SettingsModal />, { auth: signedInAs });

    await user.click(screen.getByRole('button', { name: 'Export workspace ZIP' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'The workspace export came back empty. Try again shortly.'
      )
    );
    expect(access.downloadFile).not.toHaveBeenCalled();
  });

  it('opens from the shared modal registry rather than a trigger of its own', async () => {
    shortcutMocks.isModalOpen.mockReturnValue(false);
    const { unmount } = await renderAt('/', <SettingsModal />, { auth: signedInAs });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    unmount();

    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'settings');
    await renderAt('/', <SettingsModal />, { auth: signedInAs });
    expect(screen.getByRole('dialog', { name: 'Settings' })).toBeInTheDocument();
  });

  it('describes itself, so Radix has an aria-describedby to point at', async () => {
    await renderAt('/', <SettingsModal />, { auth: signedInAs });

    expect(screen.getByRole('dialog')).toHaveAccessibleDescription('Preferences for this browser.');
  });

  it('offers the theme control and nothing that is only a promise', async () => {
    await renderAt('/', <SettingsModal />, { auth: signedInAs });

    expect(screen.getByRole('radio', { name: 'System theme' })).toBeInTheDocument();
    expect(screen.queryByText(/Other Settings/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/will be available here in the future/i)).not.toBeInTheDocument();
  });
});
