import { screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { shortcutMocks } from '@/__tests__/keyboard-shortcuts-mock';
import { renderAt } from '@/__tests__/memory-router';
import { SettingsModal } from '../settings-modal';

const access = vi.hoisted(() => ({ role: 'scientist', agentAccess: true }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ principal: { active_workspace: { id: 'w', role: access.role } } }),
}));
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

describe('SettingsModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'settings');
    access.role = 'scientist';
    access.agentAccess = true;
  });

  it('links to agent credentials only for a scientist or admin with the capability on', async () => {
    const { unmount } = await renderAt('/', <SettingsModal />);
    expect(screen.getByRole('link', { name: 'Agent credentials' })).toHaveAttribute(
      'href',
      '/settings/agent-credentials'
    );
    unmount();

    access.role = 'technician';
    const technician = await renderAt('/', <SettingsModal />);
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
    technician.unmount();

    access.role = 'admin';
    access.agentAccess = false;
    await renderAt('/', <SettingsModal />);
    expect(screen.queryByRole('link', { name: 'Agent credentials' })).not.toBeInTheDocument();
  });

  it('links to the workspace audit log only for workspace admins', async () => {
    access.role = 'admin';
    access.agentAccess = false;
    const admin = await renderAt('/', <SettingsModal />);
    expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/settings/audit-log'
    );
    admin.unmount();

    for (const role of ['scientist', 'technician', 'viewer']) {
      access.role = role;
      access.agentAccess = true;
      const rendered = await renderAt('/', <SettingsModal />);
      expect(screen.queryByRole('link', { name: 'Audit log' })).not.toBeInTheDocument();
      rendered.unmount();
    }
  });

  it('opens from the shared modal registry rather than a trigger of its own', async () => {
    shortcutMocks.isModalOpen.mockReturnValue(false);
    const { unmount } = await renderAt('/', <SettingsModal />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    unmount();

    shortcutMocks.isModalOpen.mockImplementation((modalId: string) => modalId === 'settings');
    await renderAt('/', <SettingsModal />);
    expect(screen.getByRole('dialog', { name: 'Settings' })).toBeInTheDocument();
  });

  it('describes itself, so Radix has an aria-describedby to point at', async () => {
    await renderAt('/', <SettingsModal />);

    expect(screen.getByRole('dialog')).toHaveAccessibleDescription('Preferences for this browser.');
  });

  it('offers the theme control and nothing that is only a promise', async () => {
    await renderAt('/', <SettingsModal />);

    expect(screen.getByRole('radio', { name: 'System theme' })).toBeInTheDocument();
    expect(screen.queryByText(/Other Settings/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/will be available here in the future/i)).not.toBeInTheDocument();
  });
});
